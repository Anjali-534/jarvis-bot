"""Natural-language actions: when no regex skill matches, let the AI pick one of the registered skills.

Every skill registered with params= becomes a tool (OpenAI-compatible "tools" for Groq/OpenAI,
functionDeclarations for Gemini). If the AI calls a tool, its arguments are turned back into a canonical
English command ("remind me tomorrow at 9 am to go to the gym") that runs through the normal skill, so all
existing confirmations still apply. The AI can only reach registered skills: the canonical command must be
handled by the tool's own skill (or the few listed in also=), and risky tools always ask first.

Anything that isn't a skill is never a dead end. The AI must call one tool:
  a) current or real-world facts                 -> web_search (answered from the sources)
  b) knowledge, advice, opinions, maths, chat    -> reply (spoken directly: one AI call, not two)
  c) an action Jarvis can't do                   -> cant_do: says so casually and offers the closest thing it
                                                    CAN do; "haan" runs it (only safe skills: open, search...)
  d) too unclear to act on                       -> clarify: ONE short question, like a friend would ask
The last 3 turns are sent along so follow-ups work: "what about Noida?", "and tomorrow?". Chat follow-ups
("aur?", "kyun?") go straight to the chat AI with its own 10-turn memory (skills/ai.py).

Two-stage routing keeps each call small (Groq's free tier allows 7,000 input tokens a minute): a local
pre-filter (keywords, Hinglish synonyms, fuzzy matching against each skill's name, examples and parameters)
picks the 5 likeliest tools, and only those go to the AI, with web_search, the previous turn's tool and the
reply / cant_do / clarify tools. About 800 input tokens per routed question instead of 2,500. A skill's keywords=
("number save", "alarm laga") always put it on the shortlist when all their words are in the command.

Never "no tool" for something a skill can do: if the AI answers "can't do" (or says so in a reply) while a skill's
keywords match the command, routing is retried once with only that skill's tool, before anything is said.
"""
import difflib
import json
import logging
import re

import config
from jarvis import budget, http, mood, persona, personality, roast, timing, turns

log = logging.getLogger(__name__)

# Phrases that point back at the conversation ("what about Noida?", "make it 5 minutes instead")
FOLLOW_UP = re.compile(r"\b(?:what about|how about|and (?:for|in|on)?|instead|same|again|also|too|that|this|it|"
                       r"him|her|them|there|wahan|waha|bhi|wala|wali)\b|^and\b")
TYPES = {"string": "string", "integer": "integer", "number": "number", "boolean": "boolean"}
MAX_ARG = 200

RULES = (
    "Call ONE tool.\n"
    "1) Actions: args in plain English ('kal subah 9 baje' = 'tomorrow at 9 am'); follow-ups ('what about Noida?') "
    "reuse the last command with the change; music: no platform unless Spotify is named; notes in short English, "
    "WhatsApp/email text in the user's words.\n"
    "2) Live data (news, prices, scores, people, places, 'is X still...', anything after your training data): "
    "web_search, never from memory.\n"
    "3) Knowledge, advice, opinions, maths, code, chat, questions about you: reply (spoken).\n"
    "4) No tool does it (order food, book a cab): reply kind=cant_do, alternative=closest doable command.\n"
    "5) Too unclear: reply kind=clarify, ONE short question on what THIS request lacks."
)
# Never write sample replies into the prompts: the model repeats them word for word (live, 2026-12-24: "where were
# you" got "Kaunsa match? India wala?", the old clarify example). Describe the behaviour; parroting() is the guard.
# The sample replies our prompts used to carry: a reply that IS one of these was copied, not meant.
OLD_EXAMPLES = ("Kaunsa match? India wala?", "Pakka nahi pata yaar", "CA/lawyer se confirm kar lena",
                "Yes, I can open Chrome. Your hands were busy, I assume.", "ठीक है, file save कर दी।",
                "Haan, photosynthesis mein plants sunlight se apna khana banate hain.")
PARROT = 0.85  # this alike (letters, after Devanagari is read back in Roman) = copied
NO_PARROT_HINT = ("\nAnswer what the user actually said, in your own words; never reuse wording from these "
                  "instructions.")
_QUOTED = re.compile(r"(?:(?<=[\s(])|^)'([^'\n]{4,80}?)'(?=[\s).,;:]|$)")


def _plain(text):
    from jarvis import devanagari

    return " ".join(re.findall(r"[a-z0-9]+", devanagari.to_roman(text or "").lower()))


def prompt_examples(prompt=""):
    """Phrases a reply must not copy: the old sample replies, and anything still quoted in `prompt` (2+ words)."""
    quoted = [q for q in _QUOTED.findall(prompt or "") if len(q.split()) >= 2]
    return list(OLD_EXAMPLES) + quoted


def parroting(reply, prompt=""):
    """The prompt example `reply` copies nearly word for word, or None. A whole reply that is the example (or
    the example plus a word or two), not a reply that merely uses a common phrase inside a real answer."""
    said = _plain(reply)
    if not said:
        return None
    for example in prompt_examples(prompt):
        plain = _plain(example)
        if not plain:
            continue
        alike = difflib.SequenceMatcher(None, said, plain, autojunk=False).ratio()
        if alike >= PARROT or (plain in said and len(plain) >= 0.7 * len(said)):
            return example
    return None


# ---------------------------------------------------------------- tools from the skill registry
def _skills():
    from jarvis import router

    return [sk for sk in router.SKILLS if sk.params is not None]


def tool_name(sk):
    return re.sub(r"[^a-z0-9_]+", "_", (sk.tool or sk.name).lower()).strip("_")


def schema(params):
    """{"place?": "city", "day?": ["today", "tomorrow"], "amount?": ("integer", "percent")} -> JSON schema."""
    properties, required = {}, []
    for raw, spec in (params or {}).items():
        name = raw.rstrip("?")
        if isinstance(spec, (list, tuple)) and spec and spec[0] in TYPES and len(spec) == 2 and \
                not isinstance(spec, list):
            prop = {"type": TYPES[spec[0]], "description": spec[1]}
        elif isinstance(spec, list):
            prop = {"type": "string", "enum": list(spec)}
        else:
            prop = {"type": "string", "description": str(spec)}
        properties[name] = prop
        if not raw.endswith("?"):
            required.append(name)
    return {"type": "object", "properties": properties, "required": required}


def description(sk):
    """Kept short on purpose: the tool list is sent with every routed command (free tiers count tokens)."""
    text = f'e.g. "{sk.examples[0]}"' if sk.examples else sk.name
    return text + (" (asks first)" if sk.risky else "")


def tools():
    """[(name, description, JSON schema, Skill)] for every actionable skill."""
    seen, result = set(), []
    for sk in _skills():
        name = tool_name(sk)
        if name in seen:
            continue
        seen.add(name)
        params = schema(sk.params)
        key = text_param(sk)
        if key and not sk.risky and key in params["required"]:  # lenient: a missing one is the user's own words
            params["required"].remove(key)
            params["properties"][key]["description"] += " (default: the user's words)"
        result.append((name, description(sk), params, sk))
    return result


# The model must always call a tool: a skill, or "reply" for chat. Forcing an explicit choice stops it from
# answering live-data questions from memory ("Noida ka AQI abhi 142 hai") instead of calling air_quality.
REPLY_TOOL = "reply"
# One small tool covers answers, "can't do" offers and clarifying questions: every tool definition costs ~115
# input tokens on Groq, and this one goes with every routed question.
REPLY_SCHEMA = {"type": "object", "properties": {
    "text": {"type": "string", "description": "what to say"},
    "kind": {"type": "string", "enum": ["answer", "cant_do", "clarify"]},
    "alternative": {"type": "string", "description": "cant_do: a command a tool can run"}},
    "required": ["text"]}
CANT_DO_TOOL, CLARIFY_TOOL = "cant_do", "clarify"  # older names, still understood
EXTRA_TOOLS = [(REPLY_TOOL, "speak: answer, cant_do or clarify", REPLY_SCHEMA)]


# ---------------------------------------------------------------- stage 1: the local pre-filter
SHORTLIST = 3           # at most this many skill tools go to the AI (plus web_search and the previous turn's)
KEEP_RATIO = 0.5        # ...and only those scoring at least half as well as the best match
ALWAYS = ("web_search",)
# Hinglish and everyday words -> words found in the skills' names, examples and parameters
SYNONYMS = {
    "awaaz": "volume", "aawaz": "volume", "awaz": "volume", "sound": "volume", "loud": "volume", "louder": "volume up",
    "quiet": "volume down", "dheere": "volume down", "badha": "up increase", "badhao": "up increase",
    "kam": "down decrease", "ghata": "down", "ghatao": "down", "mute": "mute volume",
    "gaana": "play song music", "gaane": "play song music", "song": "play music", "songs": "play music",
    "bajao": "play", "chalao": "play open", "sunao": "play", "music": "play", "playlist": "playlist spotify",
    "kholo": "open", "khol": "open", "launch": "open", "band": "close shut", "bandh": "close shut",
    "yaad": "remind reminder remember recall memory", "dila": "remind", "bola": "tell told recall",
    "bataya": "tell told recall", "bhool": "forget", "bhul": "forget", "baare": "about recall", "dilana": "remind",
    "remind": "reminder", "alarm": "alarm", "alarms": "alarm", "uthana": "alarm wake", "utha": "alarm wake",
    "uthao": "alarm wake", "jagana": "alarm wake", "jaga": "alarm wake", "wake": "alarm", "snooze": "alarm snooze",
    "laga": "set", "lagao": "set", "lagado": "set",
    "baje": "at", "subah": "morning am", "shaam": "evening pm", "kal": "tomorrow",
    "mausam": "weather", "barish": "rain weather", "baarish": "rain weather", "garmi": "weather temperature",
    "thand": "weather temperature", "temperature": "weather", "hawa": "air quality aqi", "pradushan": "pollution aqi",
    "pollution": "aqi air quality", "smog": "aqi", "mask": "aqi",
    "message": "whatsapp message send", "msg": "message whatsapp", "bhejo": "send message", "bhej": "send message",
    "messages": "message whatsapp", "sms": "message whatsapp", "call": "call whatsapp", "padh": "read", "padho": "read",
    "contact": "contact contacts number save", "contacts": "contact contacts", "number": "number contact phone",
    "nambar": "number contact", "naya": "new add save", "nayi": "new add save", "save": "save add",
    "daal": "save add", "dal": "save add", "hata": "delete remove cancel", "hatao": "delete remove cancel",
    "mita": "delete remove", "badal": "change update", "badlo": "change update", "kitne": "how many count",
    "mail": "email", "emails": "email", "inbox": "email",
    "meeting": "calendar meeting schedule", "meetings": "calendar", "event": "calendar", "schedule": "calendar",
    "likh": "note write type", "likho": "note write type", "note": "note", "notes": "note",
    "notepad": "notepad app", "calculator": "calculator app", "calc": "calculator app",
    "roshni": "brightness", "screen": "brightness screenshot", "battery": "battery",
    "shutdown": "shut down shutdown laptop", "restart": "restart laptop", "lock": "lock laptop",
    "agla": "next", "agle": "next", "pichla": "previous", "ruko": "pause", "roko": "pause",
    "project": "project code", "repo": "project pull", "git": "pull project", "code": "code project",
}
_STOP = {"the", "a", "an", "to", "for", "of", "in", "on", "at", "and", "or", "is", "it", "me", "my", "i", "you", "please",
         "can", "could", "do", "kar", "karo", "kardo", "de", "do", "na", "yaar", "thoda", "zara", "ka", "ki", "ke", "ko",
         "hai", "se", "mein", "par", "pe", "jarvis", "what", "whats", "e", "g", "with", "about", "this", "that",
         "le", "chal"}  # helper words: "likh le", "le chal", "kya chal raha" carry no meaning of their own
_index = {}


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in _STOP and len(w) > 1]


def _doc_words(sk):
    """Words describing a skill tool: its names, examples and parameter descriptions (and its also= skills')."""
    from jarvis import router

    parts = [sk.name, sk.tool or "", *sk.examples, *sk.keywords]
    for key, spec in (sk.params or {}).items():
        parts += [key.rstrip("?"), " ".join(spec) if isinstance(spec, (list, tuple)) else str(spec)]
    for other in router.SKILLS:
        if other.name in sk.also:
            parts += [other.name, *other.examples]
    return set(_words(" ".join(parts)))


def _tool_index():
    """{tool name: words}, and how many tools each word appears in (rare words count more)."""
    key = tuple(name for name, *_ in tools())
    if _index.get("key") != key:
        docs = {name: _doc_words(sk) for name, _, _, sk in tools()}
        frequency = {}
        for words in docs.values():
            for w in words:
                frequency[w] = frequency.get(w, 0) + 1
        _index.update(key=key, docs=docs, frequency=frequency, vocabulary=sorted(frequency))
    return _index


def keyword_tools(command, min_words=1):
    """Tools with a keyword phrase whose words ALL appear in the command ("number save" in "riya ka number save kar").
    min_words=2: only phrases of two or more words (the "can't do" retry ignores single words like "khol")."""
    said = set(re.findall(r"[a-z0-9]+", (command or "").lower()))
    hits = []
    for name, _, _, sk in tools():
        for phrase in sk.keywords:
            words = set(re.findall(r"[a-z0-9]+", phrase.lower()))
            if len(words) >= min_words and words <= said:
                hits.append(name)
                break
    return hits


def shortlist(ctx, command, limit=SHORTLIST):
    """Stage 1: the tool names most likely to be needed for `command`, scored locally (no AI)."""
    index = _tool_index()
    said = set(_words(command))
    for w in list(said):
        said.update(_words(SYNONYMS.get(w, "")))
    fuzzy = {}
    for w in said:
        if len(w) >= 4 and w not in index["frequency"]:
            for close in difflib.get_close_matches(w, index["vocabulary"], n=2, cutoff=0.84):
                fuzzy[close] = 0.6  # "reminde", "whatsap", "brightnes"
    scores = {}
    for name, words in index["docs"].items():
        score = sum(1.0 / index["frequency"][w] for w in said & words)
        score += sum(weight / index["frequency"][w] for w, weight in fuzzy.items() if w in words)
        if score > 0:
            scores[name] = score
    ranked = sorted(scores, key=lambda n: -scores[n])
    picked = [n for n in ranked[:limit] if scores[n] >= KEEP_RATIO * scores[ranked[0]]]
    for name in keyword_tools(command)[:2]:  # an exact keyword hit always goes to the AI
        if name not in picked:
            picked.append(name)
    previous = _previous_tool(ctx)
    for name in (*ALWAYS, previous):
        if name and name not in picked and name in index["docs"]:
            picked.append(name)
    return picked


def _previous_tool(ctx):
    """The tool behind the last turn, so "make it 5 minutes instead" can reuse it."""
    turns = ctx.state.get("turns") or [] if ctx is not None else []
    if not turns:
        return None
    last = turns[-1]["skill"]
    for name, _, _, sk in tools():
        if last == sk.name or last in sk.also:
            return name
    return None


def openai_tools(names=None):
    skills = [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
              for n, d, s, _ in tools() if names is None or n in names]
    return skills + [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
                     for n, d, s in EXTRA_TOOLS]


def _decision(name, args):
    args = args if isinstance(args, dict) else {}
    if name == REPLY_TOOL:
        text = str(args.get("text", "")).strip()
        kind = str(args.get("kind") or "answer").lower()
        if kind == "cant_do":
            return ("offer", text, str(args.get("alternative", "")).strip())
        if kind == "clarify" and text:
            return ("clarify", text)
        return ("text", text) if text else None
    if name == CANT_DO_TOOL:
        return ("offer", str(args.get("text", "")).strip(), str(args.get("alternative", "")).strip())
    if name == CLARIFY_TOOL:
        question = str(args.get("question", "")).strip()
        return ("clarify", question) if question else None
    return ("tool", name, args if isinstance(args, dict) else {})


def _gemini_schema(value):
    if isinstance(value, dict):
        return {k: (v.upper() if k == "type" and isinstance(v, str) else _gemini_schema(v)) for k, v in value.items()
                if not (k == "required" and not v)}
    if isinstance(value, list):
        return [_gemini_schema(v) for v in value]
    return value


def gemini_tools(names=None):
    declarations = []
    for name, desc, params, _ in tools():
        if names is not None and name not in names:
            continue
        decl = {"name": name, "description": desc}
        if params["properties"]:
            decl["parameters"] = _gemini_schema(params)
        declarations.append(decl)
    for name, desc, params in EXTRA_TOOLS:
        declarations.append({"name": name, "description": desc, "parameters": _gemini_schema(params)})
    return [{"functionDeclarations": declarations}]


# ---------------------------------------------------------------- arguments -> canonical command
_SEGMENT = re.compile(r"\[([^\[\]]*)\]")


def clean_args(args, params):
    """Keep only declared arguments, as short single-line strings (or ints)."""
    allowed = {k.rstrip("?") for k in (params or {})}
    cleaned = {}
    for key, value in (args or {}).items():
        if key not in allowed or value is None or value == "":
            continue
        if isinstance(value, bool):
            value = "yes" if value else ""
        elif isinstance(value, float) and value.is_integer():
            value = int(value)
        if not isinstance(value, int):
            value = re.sub(r"\s+", " ", str(value)).strip()[:MAX_ARG]
        if value != "":
            cleaned[key] = value
    return cleaned


def fill(template, args):
    """'weather[ in {place}][ {day}]' -> 'weather in noida tomorrow'. A [segment] is kept only if all its
    fields were given; a missing required field (outside brackets) gives None."""
    def segment(match):
        fields = re.findall(r"\{(\w+)\}", match.group(1))
        return match.group(1).format(**args) if all(f in args for f in fields) else ""

    text = _SEGMENT.sub(segment, template)
    try:
        return text.format(**args)
    except KeyError:
        return None


def canonical(sk, args):
    args = clean_args(args, sk.params)
    command = sk.command(args) if callable(sk.command) else fill(sk.command or sk.name, args)
    return re.sub(r"\s+", " ", command).strip().lower() if command else None


def target_for(tool_skill, command):
    """The skill (tool_skill itself, or one of its also=) that will handle command, with the regex match."""
    from jarvis import router

    allowed = {tool_skill.name, *tool_skill.also}
    for sk in router.SKILLS:
        if sk.name not in allowed:
            continue
        match = next((m for m in (p.search(command) for p in sk.patterns) if m), None)
        if match:
            return sk, match
    return None, None


# ---------------------------------------------------------------- asking the AI
def _context(ctx):
    """The last 3 turns. Action turns show which command ran, NOT Jarvis's reply text: otherwise the model
    copies old answers and invents live data ("the AQI in Gurgaon is 291") instead of calling the tool."""
    lines = []
    for turn in ctx.state.get("turns", [])[-3:]:
        if turn["skill"] in CHAT_SKILLS:
            lines.append(f"User: {turn['you']}")
            if turn.get("jarvis"):
                lines.append(f"You replied: {turn['jarvis'][:120]}")
        else:
            lines.append(f"User: {turn['you']}  ->  ran command: {turn['understood']}")
    return "\n".join(lines)


CHAT_SKILLS = {"ai", "chat follow-up", "chat direct", "offer", "feeling"}


_static = {}


def _static_text():
    """The routing prompt's unchanging part (name, rules, abilities, style), built once per settings and sent first
    so Groq's prompt cache can reuse it."""
    from jarvis import profile

    key = (config.ASSISTANT_NAME, config.USER_NAME, persona.ai_style(brief=True), profile.prompt_text(brief=True))
    if _static.get("key") != key:
        _static.update(key=key, text=(
            f"You are {config.ASSISTANT_NAME}, voice assistant on {config.USER_NAME}'s laptop in India. " + RULES
            + " If you reply instead of calling a tool, " + mood.ROUTING_RULES
            + "\n" + capability_text(short=True) + "\nStyle for reply: " + key[2] + (f"\n{key[3]}" if key[3] else "")))
    return _static["text"]


def system_text(ctx):
    """A short prompt on purpose: it's sent with the tool list on every routed command. Static part first, then the
    time, relevant memories and the last turns."""
    from datetime import datetime

    from jarvis.skills import memory

    recent = _context(ctx)
    from jarvis import learning

    remembered = memory.context_for(ctx.state.get("heard") or "", count=2, learned=False)  # only when relevant
    learned = learning.context_for(ctx.state.get("heard") or "", learning.ROUTING_CHARS, routing=True)
    return (_static_text() + f"\nNow: {datetime.now():%a %d %b %Y %I:%M %p}." + remembered
            + mood.prompt_for(ctx, ctx.state.get("heard") or "") + roast.prompt_for(ctx, brief=True)
            + (f"\n{learned}" if learned else "")
            + (f"\n\nRecent conversation:\n{recent}" if recent else ""))


def on_groq():
    return "api.groq.com" in (config.AI_BASE_URL or "")


def router_model():
    """AI_ROUTER_MODEL; empty: on Groq the model most reliable at tool calls (benchmarked), elsewhere AI_MODEL."""
    return config.AI_ROUTER_MODEL or (config.GROQ_ROUTER_MODEL if on_groq() else config.AI_MODEL)


def router_fallback_model():
    return config.AI_ROUTER_FALLBACK_MODEL or (config.GROQ_ROUTER_FALLBACK if on_groq() else "")


def count_tokens(kind, reported, payload):
    """Log the request's input tokens (the provider's count, or an estimate) and add them to --timing."""
    estimated = not reported
    tokens = reported or len(json.dumps(payload, ensure_ascii=False)) // 4
    timing.add_tokens(kind, tokens, estimated)
    log.debug("[tokens] %s input: %s%d", kind, "~" if estimated else "", tokens)
    return tokens


# ---------------------------------------------------------------- malformed tool calls (Groq HTTP 400 tool_use_failed)
_FUNCTION = re.compile(r"<function=([^>\n]+)>", re.IGNORECASE)
_PARAMETER = re.compile(r"<parameter=([\w-]+)>\s*(.*?)\s*</parameter>", re.IGNORECASE | re.DOTALL)


def _json_object(text):
    """The first {...} in text that parses as a JSON object, or None."""
    start = text.find("{")
    while start != -1:
        depth = 0
        for end in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                try:
                    value = json.loads(text[start:end + 1])
                    return value if isinstance(value, dict) else None
                except ValueError:
                    break
        start = text.find("{", start + 1)
    return None


def parse_failed_generation(text):
    """(tool name, args) from what the model wrote when its tool call was rejected, or None. Seen from qwen on Groq:
    '<tool_call>\\n<function=web_search>\\n<parameters>\\n{"query": "..."}\\n</parameter>\\n</function>', the
    <parameter=key>value</parameter> form, and plain JSON {"name": ..., "arguments": {...}}."""
    text = (text or "").strip()
    if not text:
        return None
    function = _FUNCTION.search(text)
    if function:
        name = function.group(1).strip()
        body = text[function.end():]
        args = {k: v for k, v in _PARAMETER.findall(body)}
        if not args:
            args = _json_object(body) or {}
        return name, args
    data = _json_object(text)
    if data and data.get("name"):
        args = data.get("arguments", data.get("parameters", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        return str(data["name"]), args if isinstance(args, dict) else {}
    return None


def text_param(sk):
    """The skill's one free-text parameter ("query", "text"...), if it has exactly one parameter and it's free text."""
    params = sk.params or {}
    if len(params) != 1:
        return None
    raw, spec = next(iter(params.items()))
    return raw.rstrip("?") if isinstance(spec, str) else None


def fill_defaults(sk, args, command):
    """Lenient schemas: a missing single-text argument is the user's own words ("query" = what they said). Never for
    risky skills: typing or deleting "the whole command" would be wrong."""
    args = dict(args or {})
    key = text_param(sk)
    if key and not sk.risky and not str(args.get(key) or "").strip() and command:
        args[key] = command
    return args


def coerce_args(args, params_schema):
    """Wrong types from the model, fixed to the schema: "5" -> 5, 5 -> "5", an enum value matched loosely."""
    fixed = {}
    properties = params_schema.get("properties", {})
    for key, value in (args or {}).items():
        prop = properties.get(key)
        if prop is None or value is None:
            continue
        kind = prop.get("type")
        if kind == "integer":
            try:
                value = int(float(str(value).strip()))
            except ValueError:
                continue
        elif kind == "number":
            try:
                value = float(str(value).strip())
            except ValueError:
                continue
        elif kind == "boolean":
            value = str(value).strip().lower() in ("true", "yes", "1", "on")
        else:
            value = value if isinstance(value, str) else (" ".join(map(str, value)) if isinstance(value, list)
                                                         else str(value))
            if prop.get("enum"):
                close = difflib.get_close_matches(value.strip().lower(), prop["enum"], n=1, cutoff=0.6)
                if not close:
                    continue
                value = close[0]
        fixed[key] = value
    return fixed


def repair_call(name, args, names, command):
    """A rejected tool call made valid: the closest offered tool name, coerced arguments, defaults filled in.
    Returns a decision, or None if it can't be made valid."""
    offered = [n for n in (names or []) if n] + [REPLY_TOOL]
    name = re.sub(r"[^a-z0-9_]+", "_", (name or "").lower()).strip("_")
    if name not in offered:
        close = difflib.get_close_matches(name, offered, n=1, cutoff=0.75)
        # invented names seen live: keyboard_action, app_task, webollar -> the one offered tool with that first word
        prefixed = [n for n in offered if len(n.split("_")[0]) >= 3 and name.startswith(n.split("_")[0])]
        if close:
            name = close[0]
        elif len(prefixed) == 1:
            name = prefixed[0]
        else:
            return None
    if name == REPLY_TOOL:
        args = coerce_args(args, REPLY_SCHEMA)
        return _decision(name, args) if str(args.get("text") or "").strip() else None
    found = next(((s, sk) for n, _, s, sk in tools() if n == name), None)
    if found is None:
        return None
    params_schema, sk = found
    args = fill_defaults(sk, coerce_args(args, params_schema), command)
    if any(not str(args.get(key, "")).strip() for key in params_schema.get("required", [])):
        return None
    return _decision(name, args)


def repair_failed_call(status, body, names, command):
    """HTTP 400 tool_use_failed: read "failed_generation" and repair it. A decision, or None."""
    if status != 400 or "tool_use_failed" not in (body or ""):
        return None
    try:
        error = json.loads(body).get("error") or {}
    except ValueError:
        return None
    parsed = parse_failed_generation(error.get("failed_generation") or "")
    if parsed is None:
        name = re.search(r"tool '([^']+)'|tool (\w+) did not match", error.get("message") or "")
        parsed = (next(g for g in name.groups() if g), {}) if name else None
    decision = repair_call(parsed[0], parsed[1], names, command) if parsed else None
    log.info("[intent] malformed tool call %s: %s", "repaired" if decision else "couldn't be repaired",
             (parsed or ("?",))[0])
    return decision


def reasoning_effort(model):
    """The reasoning_effort to send for this model: gpt-oss only takes low / medium / high ("none" is a qwen setting
    and gets HTTP 400 there), and "low" keeps it fast."""
    effort = config.AI_REASONING_EFFORT
    if (model or "").startswith("openai/gpt-oss"):
        return effort if effort in ("low", "medium", "high") else "low"
    return effort


def _system(ctx, hint="", drop=""):
    """The routing prompt (+ a retry's hint), without `drop`: a phrase the last reply copied."""
    text = system_text(ctx)
    return (text.replace(f"'{drop}'", "").replace(drop, "") if drop else text) + hint


def ask_openai(ctx, command, names=None, hint="", model=None, drop=""):
    """Returns (status, decision or None) or (status, error body). names/hint: the "can't do" retry.
    model: another router model (the retry after a malformed tool call). drop: a phrase to leave out of the prompt."""
    names = names or shortlist(ctx, command)
    model = model or router_model()
    body = {
        "model": model,
        "messages": [{"role": "system", "content": _system(ctx, hint, drop)}, {"role": "user", "content": command}],
        "tools": openai_tools(names), "tool_choice": "required", "temperature": 0, "max_tokens": 200,
    }
    effort = reasoning_effort(model)
    if effort:
        body["reasoning_effort"] = effort
    response = http.post_json(f"{config.AI_BASE_URL}/chat/completions", body,
                              headers={"Authorization": f"Bearer {config.AI_API_KEY}"}, timeout=config.AI_ROUTER_TIMEOUT)
    budget.note(response)
    if response.status_code >= 400:
        text = getattr(response, "text", "") or ""
        repaired = repair_failed_call(response.status_code, text, names, command)
        if repaired is not None:
            return 200, repaired
        return response.status_code, text
    data = response.json()
    count_tokens("routing", (data.get("usage") or {}).get("prompt_tokens"), body)
    log.info("[intent] tools offered: %s", ", ".join(list(names) + [REPLY_TOOL]))
    message = data["choices"][0]["message"]
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        try:
            args = json.loads(function.get("arguments") or "{}")
        except ValueError:
            args = {}
        return 200, _decision(function.get("name", ""), args)
    text = (message.get("content") or "").strip()
    return 200, (("text", text) if text else None)


def ask_gemini(ctx, command, model=None, key=None, timeout=None, names=None, hint="", drop=""):
    """Returns (status, decision or None) or (status, error body). model/key/timeout: the backup's."""
    from jarvis.skills import ai

    body = {
        "systemInstruction": {"parts": [{"text": _system(ctx, hint, drop)}]},
        "contents": [{"role": "user", "parts": [{"text": command}]}],
        "tools": gemini_tools(names or shortlist(ctx, command)),
        "toolConfig": {"functionCallingConfig": {"mode": "ANY"}},  # must call a tool (a skill, or "reply")
        "generationConfig": {"temperature": 0, "maxOutputTokens": 200},
    }
    url = f"{ai.GEMINI_BASE}/models/{model or router_model()}:generateContent"
    response = http.post_json(url, body, headers=ai._gemini_headers(key), timeout=timeout or config.AI_ROUTER_TIMEOUT)
    if response.status_code >= 400:
        return response.status_code, getattr(response, "text", "") or ""
    data = response.json()
    count_tokens("routing", (data.get("usageMetadata") or {}).get("promptTokenCount"), body)
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    for part in parts:
        if part.get("functionCall"):
            call = part["functionCall"]
            return 200, _decision(call.get("name", ""), call.get("args") or {})
    text = "".join(p.get("text", "") for p in parts).strip()
    return 200, (("text", text) if text else None)


def ask_backup(ctx, command, names=None, hint="", drop=""):
    """Pick the action with the backup AI (Gemini): slower, so a longer timeout and "One sec." after 1.5 s."""
    from jarvis import router

    with router.one_sec(ctx):
        return ask_gemini(ctx, command, model=config.GEMINI_MODEL, key=config.GEMINI_API_KEY,
                          timeout=config.GEMINI_ROUTER_TIMEOUT, names=names, hint=hint, drop=drop)


def decide(ctx, command, names=None, hint=""):
    """('tool', name, args), ('text', answer) or None (couldn't decide: fall back to normal chat).
    names/hint: offer only these tools, with an extra instruction (the "can't do" retry; never cached)."""
    if not (config.AI_ROUTING and config.AI_API_KEY):
        return None
    key = command if not FOLLOW_UP.search(command) and not names else None  # follow-ups depend on context
    cache = ctx.state.setdefault("intent_cache", {})
    if key in cache:
        return cache[key]
    if budget.low() and not names:  # Groq's minute is nearly used up: obvious commands don't need the AI
        obvious = keyword_decision(command)
        if obvious:
            log.info("[intent] Groq has %s tokens left this minute: keyword routing", budget.remaining())
            return obvious
    done, decision = _route(ctx, command, names, hint)
    copied = _copied(ctx, decision)
    if not done and copied:  # it copied a prompt example: once more, without that phrase
        log.info("[intent] the reply copied a prompt example %r: asking again without it", copied)
        done, decision = _route(ctx, command, names, hint + NO_PARROT_HINT, drop=copied)
        if not done and _copied(ctx, decision):
            log.info("[intent] copied again: plain chat instead")
            return None
    if done:
        return decision
    if decision and decision[0] == "tool" and key is not None:
        cache[key] = decision  # only actions are cached; chat answers should stay fresh
    return decision


def _copied(ctx, decision):
    """The prompt example a spoken decision (answer, clarify, offer) copies, or None."""
    if not decision or decision[0] not in ("text", "clarify", "offer"):
        return None
    return parroting(decision[1], system_text(ctx))


def _route(ctx, command, names, hint, drop=""):
    """One routing ask, with the malformed-call retries. (True, final decision) when routing failed and the keyword
    fallback decided; else (False, the AI's decision)."""
    from jarvis.skills import ai

    gemini = ai.provider() == "gemini"
    ask = ask_gemini if gemini else ask_openai
    fallback = router_fallback_model()
    # A malformed tool call that couldn't be repaired: the same model once more, then a model better at tools
    models = [None, None] + ([fallback] if fallback and fallback != router_model() and not gemini else [])
    status, decision = None, None
    for attempt, model in enumerate(models):
        extra = {"model": model} if model else {}
        try:
            status, decision = ai.failover(lambda: ask(ctx, command, names=names, hint=hint, drop=drop, **extra),
                                           lambda: ask_backup(ctx, command, names=names, hint=hint, drop=drop),
                                           "routing")
        except ai.BothFailed as exc:
            ctx.state["ai_down"] = command  # the chat fallback says so at once instead of trying both again
            ctx.state["ai_busy"] = exc.rate_limited  # only rate limits: "ek second, busy hoon"
            return True, keyword_decision(command)
        except Exception as exc:  # timeout (4 s), offline, odd response
            log.info("[intent] AI router unavailable: %s", exc)
            return True, keyword_decision(command)
        if status < 400 or "tool_use_failed" not in str(decision) or attempt == len(models) - 1:
            break
        log.info("[intent] malformed tool call; retrying %s", f"with {models[attempt + 1]}" if models[attempt + 1]
                 else "once")
    if status >= 400:
        log.info("[intent] AI router HTTP %s: %s", status, (decision or "")[:200])
        return True, keyword_decision(command)
    return False, decision


def keyword_decision(command):
    """Routing failed (malformed calls, timeout, both AIs down): before plain chat, a skill whose keywords match and
    that needs nothing but the user's words. A decision, or None."""
    for name in keyword_tools(command):
        found = next(((s, sk) for n, _, s, sk in tools() if n == name), None)
        if found is None:
            continue
        params_schema, sk = found
        args = fill_defaults(sk, {}, command)
        if all(str(args.get(k, "")).strip() for k in params_schema.get("required", [])):
            log.info("[intent] routing failed; the keywords point to %s", name)
            return ("tool", name, args)
    return None


# ---------------------------------------------------------------- running the decision
CANT = re.compile(r"\b(?:can'?t|cannot|can not|unable to|not able to|no tool|don'?t have (?:a |an |the )?(?:tool|way|"
                  r"option|ability)|nahi?n? kar (?:sakta|sakti|sakte|paunga|paungi|paata)|koi tool nahi|"
                  r"tool nahi?n? hai|abhi nahi kar)\b", re.IGNORECASE)


# "I can't do that" in a reply, in English and Hinglish ("khud delete nahi kar sakta", "Tu delete kar le")
INABILITY = re.compile(
    r"\b(?:can'?t do|cannot do|i'?m not able|i am not able|not able to|unable to|i can'?t (?:delete|type|edit|open|"
    r"close|click|press|send|move|rename|remove|change|write)|nahi?n? kar (?:sakta|sakti|sakte|paunga|paungi|paata|"
    r"pata)|khud (?:hi )?(?:\w+ )?(?:kar|karna|karo|kar lo|kar le|kar do|kar de)\b|(?:tumhe|tujhe|aapko) khud|"
    r"main (?:toh )?(?:sirf|bas) (?:bata|bol|baat)|button (?:main )?nahi?n? daba)", re.IGNORECASE)


def _roman(text):
    """Replies may have Hindi words in Devanagari ("मैं delete नहीं कर सकता"): the patterns are Roman."""
    from jarvis import devanagari

    return devanagari.to_roman(text or "")


def says_cant_text(text):
    text = _roman(text)
    return bool(CANT.search(text) or INABILITY.search(text))


def says_cant(decision):
    """Did the AI decline ("can't do" offer, or a reply that says it can't)?"""
    if not decision:
        return False
    if decision[0] == "offer":
        return True
    return decision[0] in ("text", "clarify") and says_cant_text(decision[1])


# ---------------------------------------------------------------- what Jarvis can do
# action words (English, Hinglish, and their -ed/-ing forms) -> the tools that do them
ACTION_TOOLS = (
    (r"delet\w*|remov\w*|mita\w*|hata\w*|trash|erase|bin", ("delete_file", "edit_text", "app_agent")),
    (r"typ\w*|likh\w*|writ\w*|dictat\w*", ("type_text", "edit_text", "app_agent")),
    (r"edit\w*|chang\w*|replac\w*|badal\w*|badlo|bold|italic|underline|undo|redo|backspace", ("edit_text",
                                                                                             "keyboard_shortcut",
                                                                                             "app_agent")),
    (r"save\w*|copy\w*|paste\w*|select\w*", ("keyboard_shortcut", "edit_text")),
    (r"renam\w*|naam badal\w*", ("rename_file",)),
    (r"mov\w*|shift\w*", ("move_file",)),
    (r"open\w*|khol\w*", ("open", "open_file")),
    (r"clos\w*|band", ("close",)),
    (r"click\w*|press\w*|daba\w*", ("app_agent",)),
    (r"whatsapp|messag\w*|msg", ("whatsapp_message",)),
    (r"e-?mail\w*|mail", ("email_draft",)),
    (r"alarm\w*", ("set_alarm",)),
    (r"remind\w*|yaad dila\w*", ("reminder",)),
    (r"default|browser", ("default_browser",)),
    (r"taskbar", ("taskbar",)),
    (r"wallpaper|background", ("wallpaper",)),
    (r"startup", ("startup_app",)),
    (r"timeout", ("screen_timeout",)),
    (r"setting\w*|toggle|enable|disable", ("settings_task",)),
    (r"uninstall\w*", ("uninstall_app",)),
    (r"install\w*", ("install_app",)),
)
CAPABILITY_SKIP = {"general", "briefing"}
# One short line per category (the token budget: this goes with every routed command). A category without a summary
# here falls back to its skill names, so a new category is never left out.
CATEGORY_SUMMARY = {
    "apps": "open/close apps, install/uninstall/update apps; app agent does anything inside an open app",
    "keyboard": "type, keys, shortcuts, scroll",
    "editing": "delete word/line/all, replace text, bold, save as, edit files",
    "files": "open/find/create/rename/move/zip/delete files",
    "windows": "switch/resize/snap/close windows",
    "click": "click any button by its name or number (show numbers), screen grid, move the mouse, key combos",
    "settings": "any Windows setting: default browser, taskbar, wallpaper, dark mode, night light, notifications, "
                "startup apps, mouse, timeouts, language, bluetooth, wifi, updates, storage",
    "laptop": "volume, media, brightness, screenshot, battery, lock, sleep, shutdown, undo",
    "notes": "notes, reminders, timers, alarms",
    "contacts": "contacts",
    "memory": "remember facts",
    "whatsapp": "WhatsApp message/call/read",
    "email": "email read/draft",
    "calendar": "calendar events",
    "spotify": "Spotify",
    "web": "web search, news, YouTube",
    "routines": "routines",
    "vs code": "VS Code projects, git pull",
    "time and weather": "time, weather",
    "air quality": "AQI",
    "fun": "parrot mode, character voices",
}


def capabilities():
    """Jarvis's real abilities, from the skill registry: one short line per category."""
    from jarvis import router

    lines, seen = [], set()
    for sk in router.SKILLS:
        category = sk.category or "other"
        if category in CAPABILITY_SKIP or category in seen:
            continue
        seen.add(category)
        summary = CATEGORY_SUMMARY.get(category)
        if summary is None:
            summary = ", ".join(s.name for s in router.SKILLS if (s.category or "other") == category)[:80]
        lines.append(summary)
    return "; ".join(lines)


CAPABILITY_RULE = ("You CAN do these on this laptop: {list}. Never say you can't do something on this list; say "
                   "you'll do it.")


def capability_text(short=False):
    """The capability rule. short=True (the routing prompt, sent with every routed command): category names only."""
    if not short:
        return CAPABILITY_RULE.format(list=capabilities())
    from jarvis import router

    names = []
    for sk in router.SKILLS:
        category = sk.category or "other"
        if category not in CAPABILITY_SKIP and category not in names:
            names.append(category)
    return ("You CAN do on this laptop: " + ", ".join(names) + "; the app agent does anything inside an open app. "
            "Never say you can't do these.")


def capable_tools(ctx, command):
    """The tools that can do what the command asks (its keywords, or its action words); also the previous turn's
    words, so "sabka main karungi to tum kya karoge" after "photos ko delete karna hai" still means delete."""
    names = [n for n in keyword_tools(command) if n != "web_search"]
    turns = (ctx.state.get("turns") or []) if ctx is not None else []
    text = command + (" " + turns[-1].get("you", "") if turns else "")
    words = re.findall(r"[a-z]+", text.lower())
    available = {n for n, *_ in tools()}
    for pattern, tool_names in ACTION_TOOLS:
        if any(re.fullmatch(pattern, w) for w in words):
            names += [n for n in tool_names if n in available and n not in names]
    return names[:4]


def reroute_capable(ctx, command, said=""):
    """The AI said Jarvis can't do something it can: route once more with only the capable tools. Returns the
    handling skill's name, or None (then the reply stands)."""
    if ctx.state.get("capability_rerouted") == command:
        return None
    names = capable_tools(ctx, command)
    if not names:
        return None
    ctx.state["capability_rerouted"] = command
    log.info("[intent] capability guard: the reply said it can't (%r), but %s can; re-routing",
             (said or "")[:80], ", ".join(names))
    hint = (f"\n\nJarvis CAN do this with {' / '.join(names)}: call one of those tools (Jarvis asks before anything "
            "risky, and missing details are asked by the tool itself). Don't reply that you can't.")
    decision = decide(ctx, command, names=names, hint=hint)
    if not decision or decision[0] != "tool":
        return None
    return run_decision(ctx, command, decision)


def retry_with_keywords(ctx, command, decision):
    """The AI declined, but a skill's keywords match: ask once more, offering only that skill's tool."""
    if not says_cant(decision):
        return decision
    names = keyword_tools(command, min_words=2) or capable_tools(ctx, command)
    if not names:
        return decision
    log.info("[intent] the AI said it can't, but %s matches: retrying with only that", ", ".join(names))
    hint = (f"\n\nThe user's words match the {' / '.join(names)} tool. Jarvis CAN do this: call that tool "
            "(missing details are asked by the tool itself).")
    ctx.state["capability_rerouted"] = command
    retried = decide(ctx, command, names=names, hint=hint)
    return retried if retried and retried[0] == "tool" else decision


def resolve(ctx, command):
    """Handle a command no regex skill matched. Returns the handling skill's name, or None for plain chat."""
    decision = retry_with_keywords(ctx, command, decide(ctx, command))
    if decision is None:
        return None
    return run_decision(ctx, command, decision)


def run_decision(ctx, command, decision):
    """Carry out a routing decision (answer, offer, or a tool). Returns the handling skill's name, or None."""
    if decision[0] in ("text", "clarify"):
        return _answer(ctx, command, decision[1])
    if decision[0] == "offer":
        return _offer(ctx, command, decision[1], decision[2])
    _, name, args = decision
    sk = next((t[3] for t in tools() if t[0] == name), None)
    if sk is None:
        log.warning("[intent] AI picked an unknown tool %r; ignoring it", name)
        return None
    args = fill_defaults(sk, args, ctx.state.get("heard") or command)
    if sk.run_args is not None:
        return _run_with_args(ctx, sk, args)
    phrase = canonical(sk, args)
    target, match = target_for(sk, phrase) if phrase else (None, None)
    if target is None:
        log.warning("[intent] %s%s didn't produce a command its skill accepts (%r); ignoring it", name, args, phrase)
        return None
    log.info(f"(understood as: {phrase})")
    ctx.state["understood"] = phrase
    from jarvis.skills import ai

    ai.announce_switch(ctx)
    from jarvis import router

    refusal = router.blocked(ctx, target)
    if refusal:
        ctx.say(refusal)
        return target.name
    if ((sk.risky or target.risky) and not target.confirms) or router.must_confirm(ctx, target):
        if not ctx.confirm(persona.line("confirm_action", action=phrase)):
            ctx.say(persona.line("not_done"))
            return target.name
    result = router._run(ctx, target, phrase, match)
    if result is None:
        return None
    return router._deliver(ctx, target, result)


def _run_with_args(ctx, sk, args):
    """Run a tool's skill with the AI's arguments directly: nothing to re-parse, so nothing to mismatch."""
    import dataclasses

    from jarvis import router
    from jarvis.skills import ai

    args = clean_args(args, sk.params)
    shown = canonical(sk, args) or f"{sk.name} {args}"
    log.info(f"(understood as: {shown})")
    ctx.state["understood"] = shown
    ai.announce_switch(ctx)
    refusal = router.blocked(ctx, sk)
    if refusal:
        ctx.say(refusal)
        return sk.name
    if (sk.risky and not sk.confirms) or router.must_confirm(ctx, sk):
        if not ctx.confirm(persona.line("confirm_action", action=shown)):
            ctx.say(persona.line("not_done"))
            return sk.name
    direct = dataclasses.replace(sk, handler=lambda c, command, match: sk.run_args(c, args))
    result = router._run(ctx, direct, shown, None)
    if result is None:
        return None
    return router._deliver(ctx, sk, result)


# Alternatives the AI may offer for "can't do": only harmless skills (open a site or app, search, play music).
SAFE_ALTERNATIVES = {"open", "web search", "web question", "google in browser", "youtube search", "play youtube",
                     "spotify play", "news", "search more",
                     "open file", "open folder", "open settings page", "now playing"}  # opening only; programs still ask


def safe_alternative(command):
    """The command if a harmless skill would run it, else None."""
    from jarvis import router

    command = re.sub(r"\s+", " ", (command or "").strip().lower()).strip(" .?!")
    if not command:
        return None
    for sk in router.SKILLS:
        if any(p.search(command) for p in sk.patterns):
            return command if sk.name in SAFE_ALTERNATIVES else None
    return None


def _offer(ctx, command, text, alternative):
    """c) Can't do it: say so casually, offer the closest thing; "haan" runs it (router.handle)."""
    alternative = safe_alternative(alternative)
    if not alternative:  # the AI offered nothing usable: never a dead end, offer Google
        topic = re.sub(r"^(?:please\s+)?(?:can you\s+|could you\s+)?", "", command).strip(" ?.!")
        alternative = safe_alternative(f"show me {topic} on google")
        if text and alternative:
            text = text.rstrip() + " " + persona.line("offer_google")
    if not text:
        text = persona.line("cant_do", alternative=alternative or "Google pe dhoondh")
    handled = _answer(ctx, command, text)
    if alternative:
        ctx.state["offer"] = alternative
        log.info("(offered: %s)", alternative)
    return "offer" if handled else None


NO_INTERNET = re.compile(
    r"internet (?:par|pe|per|pr)?\s*(?:search|check|dekh)\w* nahi?n? kar (?:sakta|sakti|sakte|paunga|paati)|"
    r"(?:online|internet|web)\s+(?:access|connection)\s+nahi?n?|live (?:info|information|data|update)\w* nahi?n? de|"
    r"can'?t (?:browse|search (?:the )?(?:web|internet|online)|access (?:the )?(?:internet|web)|go online|look (?:it|that|"
    r"this) up)|cannot (?:browse|search (?:the )?(?:web|internet)|access (?:the )?internet)|"
    r"(?:no|don'?t have|do not have|without) (?:internet|web|online|browsing)(?: access)?\b|"
    r"not able to (?:browse|search the (?:web|internet))|unable to (?:browse|search the (?:web|internet))",
    re.IGNORECASE)


def says_no_internet(text):
    return bool(NO_INTERNET.search(_roman(text)))


def reroute_to_web(ctx, command):
    """The AI claimed it can't search: Jarvis can, so look it up on the web (once). Returns the skill's name."""
    if ctx.state.get("rerouted_web") == command:
        return None
    ctx.state["rerouted_web"] = command
    log.info("[intent] the AI said it can't search the internet; searching the web instead")
    from jarvis import router

    return router._try_skills(ctx, f"search the web for {command}")


def _answer(ctx, command, text):
    """The AI answered instead of picking a tool: speak it as the chat reply (its mood tag taken off first)."""
    text = mood.take_tag(ctx, text)
    if says_no_internet(text):
        handled = reroute_to_web(ctx, command)
        if handled:
            return handled
    from jarvis import router
    from jarvis.skills import ai

    from jarvis import grammar

    reply = personality.name_opening(ctx, grammar.fix(ai.strip_markdown(text)))  # not "Arre <name>," every time
    if not reply:
        return None
    ai.announce_switch(ctx)
    history, spoken = ctx.state.setdefault("ai_history", []), []
    try:
        for sentence in ai.sentences([reply]):
            ctx.say(sentence, wait=False)
            spoken.append(sentence)
    except turns.Cancelled:
        ai.remember_reply(ctx, history, command, spoken, stopped=True)
        raise
    wait = getattr(ctx.voice, "wait_idle", None)
    if wait:
        wait()
    if turns.cancelled() and getattr(ctx.voice, "interrupted", False) is True:
        ai.remember_reply(ctx, history, command, spoken)  # talked over: only what was heard
    else:
        ai.remember_reply(ctx, history, command, [reply])
    personality.note_offer(ctx, command, reply)  # "online dekh loon?" -> "haan" searches the web, by voice
    ai._after_reply(ctx)
    ctx.last_skill = "ai"
    ctx.state["last_said"] = reply
    return router.FALLBACK.name if router.FALLBACK else "ai"
