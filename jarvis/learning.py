"""Learning from you, over time, like ChatGPT's or Claude's memory. Everything stays in the data folder.

a) Auto-memories: every few turns, the AI picks out DURABLE facts and preferences you stated (people, places,
   routines, likes, work, how you like things done). They're saved as "learned" memories (memory.json, source
   "learned"), separate from what you asked Jarvis to remember. Never learned on its own: passwords / OTPs / card,
   Aadhaar or PAN numbers, health, money, religion / caste / politics, other people's private details, or anything
   said in a low moment. Those are only kept if you say "yaad rakhna". A "(learned: ...)" line goes to the log.
b) Corrections: "nahi, mera matlab tha X" right after an action runs X, and remembers that what you said means X
   (an exact-match shortcut next time, and an example for the AI router).
c) Your words: aliases ("mummy" -> a contact, "office folder" -> D:\\Work), confirmed once before they're used.
d) Habits: what you do when (from data/learning/events.jsonl) ranks choices, fills the usual alarm time, and at most
   once a week suggests a routine; a dismissed suggestion never comes back.
e) Reply style: "chhota bol", "English mein bata" and how you usually talk.
f) Retrieval: each request gets only the most relevant few things (about 250 tokens at most).

Controls: "what have you learned about me", "forget that", "pause learning", "resume learning", "reset everything you
learned", "export what you learned", and Settings > Learned (view, edit, delete, pin, switches).
Writing style (opt-in, off by default): a short summary of how YOU write, from your own sent messages; never the
messages themselves.
"""
import difflib
import json
import queue
import logging
import re
import threading
import time
from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path

import config
from jarvis import profile

log = logging.getLogger(__name__)

EXTRACT_EVERY = 4            # turns between auto-memory passes
MIN_CONFIDENCE = 0.7
CORRECTION_SECONDS = 120     # "nahi, mera matlab tha X" counts as a correction this long after an action
CONTEXT_CHARS = 1000         # ~250 tokens for the chat prompt
ROUTING_CHARS = 200          # ~50 tokens for the routing prompt (routing stays under ~900 tokens)
EVENTS_KEPT = 5000
SUGGEST_EVERY = timedelta(days=7)
HABIT_DAYS = 21
HABIT_MIN_DAYS = 4
CHAT_SKILLS = {"ai", "chat follow-up", "chat direct", "offer", "feeling", "crisis", None}
NOT_CORRECTABLE = {"correction", "crisis", "what you learned", "forget learned", "pause learning",
                   "resume learning", "reset learning", "export learning", "teach word", "forget memory",
                   "reaction", "feelings", "sing", "song again"}  # praise or a song isn't an action to correct
_lock = threading.RLock()
_state = {"since_extract": 0, "last_action": None, "last_learned": None}
_recent = deque(maxlen=12)       # your recent messages for the next auto-memory pass (in memory only)
_style_buffer = deque(maxlen=60)  # your own outgoing messages for the writing style (in memory only, opt-in)


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


# ---------------------------------------------------------------- storage
def folder():
    return config.DATA_DIR / "learning"


def store_path():
    return folder() / "learned.json"


def events_path():
    return folder() / "events.jsonl"


def _default():
    return {"version": 1, "paused": False, "next_id": 1, "corrections": [], "aliases": [],
            "style": {}, "writing_style": {}, "habits": {"dismissed": [], "suggested_at": ""}}


_cache = {"key": None, "data": None}


def load():
    """The learned store (a fresh copy; cached in memory until the file changes: it's read several times a turn)."""
    import copy

    with _lock:
        path = store_path()
        fresh = (_cache["data"] is not None and _cache.get("path") == str(path)
                 and time.monotonic() - _cache.get("checked", 0) < 1.0)
        if fresh:  # checked the file less than a second ago (a stat costs ~2 ms on some PCs)
            return copy.deepcopy(_cache["data"])
        try:
            stat = path.stat()
            key = (str(path), stat.st_mtime_ns, stat.st_size)
        except OSError:
            key = (str(path), None, None)
        _cache.update(checked=time.monotonic(), path=str(path))
        if _cache["key"] == key and _cache["data"] is not None:
            return copy.deepcopy(_cache["data"])
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        base = _default()
        for name, value in base.items():
            data.setdefault(name, value)
        for name, value in base["habits"].items():
            data["habits"].setdefault(name, value)
        _cache.update(key=key, data=copy.deepcopy(data))
        return data


def save(data):
    import copy

    with _lock:
        folder().mkdir(parents=True, exist_ok=True)
        tmp = store_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(store_path())
        try:  # keep the cache: the next load needn't read the file again (file IO is slow on some PCs)
            stat = store_path().stat()
            _cache.update(key=(str(store_path()), stat.st_mtime_ns, stat.st_size), data=copy.deepcopy(data),
                          checked=time.monotonic(), path=str(store_path()))
        except OSError:
            _cache.update(key=None, data=None)


def _new_id(data, prefix):
    item_id = f"{prefix}{data['next_id']}"
    data["next_id"] += 1
    return item_id


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def paused():
    return bool(load().get("paused"))


def set_paused(value):
    data = load()
    data["paused"] = bool(value)
    save(data)


def enabled(switch):
    """A learning switch from Settings (LEARN_CONVERSATIONS, ...), unless learning is paused."""
    return profile.switch(switch) and not paused()


def announce(text, item):
    """Learned something: a line in the terminal and the log, no spoken announcement."""
    _state["last_learned"] = item
    log.info("(learned: %s)", text)


def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s:\\./-]", " ", (text or "").lower())).strip()


# ---------------------------------------------------------------- a) auto-memories
EXTRACT_PROMPT = (
    "You read a user's recent messages to their voice assistant and pick out DURABLE facts or preferences about the "
    "user that will still be true and useful in weeks: people in their life (relation and name), places, routines, "
    "likes and dislikes, work context, how they like things done. Skip anything temporary, questions, commands to the "
    "assistant, trivial or obvious facts ('the user has a mother'), and anything sensitive: passwords or numbers, "
    "health, money or finances, religion, caste, politics, other people's private details. Write each fact as a short sentence about 'the user' (e.g. 'The user's sister is "
    "Riya', 'The user likes filter coffee'). Reply with JSON only: {\"facts\": [{\"fact\": \"...\", \"category\": "
    "\"people|places|routine|preferences|work|other\", \"confidence\": 0.0}]}. If nothing durable: {\"facts\": []}.")
NEVER_LEARN = re.compile(
    r"\b(?:salary|income|loan|emi|debt|credit|bank|invest\w*|stocks?|crypto|money|rupees?|rs\.?|lakhs?|crores?|tax|"
    r"religion|religious|hindu|muslim|christian|sikh|jain|caste|dalit|brahmin|politics?|political|bjp|congress|"
    r"aap\b|vote|voting|election|password|otp|pin|aadhaa?r|pan\b|card|account number|health|disease|medicine|"
    r"therapy|pregnan\w*|period|weight|diet pills?)\b", re.IGNORECASE)
EXCLUDED_CATEGORIES = {"health", "finance", "money", "religion", "politics", "sensitive", "private"}


def low_moment(text, skill=None):
    """Said in a sad or worrying moment: never learned from automatically."""
    from jarvis import persona
    from jarvis.skills import memory

    return (skill in ("crisis", "feeling") or persona.feeling(text) in ("sad", "stressed")
            or bool(memory._HEALTH_SAD.search(text or "")))


FRIEND_SKILLS = {"just listen", "done venting", "mood note", "mood summary", "i'm fine", "brush off check-in"}


def emotional(ctx, skill=None):
    """A feeling was in this turn (the chat AI's mood tag, set moments ago, or listening mode): never learned on its
    own, happy or sad. Only an explicit "yaad rakhna" keeps it."""
    from jarvis import mood

    if skill in FRIEND_SKILLS or mood.listening_mode(ctx):
        return True
    now = mood.current(ctx, max_age=90)
    return now is not None and now.source == "words" and now.tag != "neutral" and now.intensity >= 0.3


def acceptable(fact):
    """Is this extracted fact OK to learn on its own? (Sensitive things need an explicit "yaad rakhna".)"""
    from jarvis.skills import memory

    text = str(fact.get("fact") or "").strip()
    try:
        confidence = float(fact.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0
    category = str(fact.get("category") or "other").lower()
    if not 8 <= len(text) <= 200 or confidence < MIN_CONFIDENCE or category in EXCLUDED_CATEGORIES:
        return False
    if memory.is_secret(text) or memory.is_sensitive(text) or NEVER_LEARN.search(text):
        return False
    known = [m["text"].lower() for m in memory.memories()]
    if difflib.get_close_matches(text.lower(), known, n=1, cutoff=0.8):
        return False
    # the same fact in other words ("The user's sister Riya lives in Pune" vs "meri sister Riya Pune mein rehti hai")
    mine = _content_words(text)
    return not any(mine and len(mine & _content_words(k)) >= 0.7 * len(mine) for k in known)


_FILLER = {"the", "user", "users", "user's", "is", "are", "has", "have", "a", "an", "of", "in", "at", "to", "and", "her",
           "his", "their", "likes", "lives", "named", "name", "meri", "mera", "ka", "ki", "ke", "hai", "wo", "mein"}


def _content_words(text):
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) > 2 and w not in _FILLER}


def parse_facts(text):
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return []
    try:
        facts = json.loads(match.group(0)).get("facts") or []
    except (ValueError, AttributeError):
        return []
    return [f for f in facts if isinstance(f, dict)]


def extract(messages, complete=None):
    """Ask the AI for durable facts in these messages. Returns the raw fact dicts ([] on any problem)."""
    if not messages:
        return []
    if complete is None:
        from jarvis.skills import ai

        def complete(system, command):
            status, text = ai.complete(system, [], command, max_tokens=300)
            return text if status < 400 else ""
    try:
        return parse_facts(complete(EXTRACT_PROMPT, "\n".join(f"- {m}" for m in messages)))
    except Exception as exc:
        log.info("[learning] couldn't extract memories: %s", exc)
        return []


def learn_facts(facts):
    """Save the acceptable facts as learned memories. Returns the saved memory entries."""
    from jarvis.skills import memory

    saved = []
    for fact in facts:
        if not acceptable(fact):
            continue
        entry = memory.add(str(fact["fact"]).strip(), source="learned",
                           confidence=round(float(fact.get("confidence", 0)), 2))
        announce(entry["text"], ("memory", entry["id"]))
        saved.append(entry)
    return saved


def run_extraction(complete=None):
    """One auto-memory pass over the messages collected since the last one (low moments already left out)."""
    with _lock:
        # not low moments, and not what you just asked to remember (live: it was learned a second time)
        messages = [m["text"] for m in _recent if not m["low"] and not m.get("saved")]
        _recent.clear()
        _state["since_extract"] = 0
    if not messages or not enabled("LEARN_CONVERSATIONS"):
        return []
    return learn_facts(extract(messages, complete))


def _extract_in_background():
    from jarvis import budget

    if budget.low():  # Groq's minute is nearly used up: try again after the next few turns
        return
    threading.Thread(target=run_extraction, name="learning-extract", daemon=True).start()


# ---------------------------------------------------------------- watching each turn
def observe(ctx, command, skill):
    """After every handled command: habits, reply style, the auto-memory schedule, routine suggestions."""
    try:
        understood = ctx.state.get("understood") or command
        profile.note_language(command)
        if not paused():
            learn_style(command)
            if profile.switch("LEARN_HABITS"):
                record_event(command, understood, skill)
            if profile.switch("LEARN_CONVERSATIONS"):
                _recent.append({"text": command, "low": low_moment(command, skill) or emotional(ctx, skill),
                                "saved": skill in ("remember", "update memory", "forget memory")})
                _state["since_extract"] += 1
                if _state["since_extract"] >= EXTRACT_EVERY:
                    _extract_in_background()
        # what "nahi, mera matlab tha X" corrects: the last turn, whoever answered it (live: "music chala" was taken
        # as chat, and the correction went to the alarm before it). Not learning's own commands, not a crisis.
        if skill and skill not in NOT_CORRECTABLE:
            _state["last_action"] = {"you": command, "understood": understood, "skill": skill, "at": time.time()}
        maybe_suggest_routine(ctx, skill, understood)
    except Exception:
        log.debug("learning observe failed", exc_info=True)


# ---------------------------------------------------------------- d) habits
_events = queue.Queue()
_writer = {"thread": None}


def record_event(heard, understood, skill, when=None):
    """Note what you asked for (for habits). Written by a background thread: the listening loop never waits on disk."""
    _events.put((events_path(), json.dumps({"at": (when or datetime.now()).isoformat(timespec="seconds"),
                                            "heard": heard, "understood": understood, "skill": skill},
                                           ensure_ascii=False)))
    with _lock:
        if _writer["thread"] is None or not _writer["thread"].is_alive():
            _writer["thread"] = threading.Thread(target=_write_events, name="learning-events", daemon=True)
            _writer["thread"].start()


def _write_events():
    while True:
        try:
            batch = [_events.get(timeout=30)]
        except queue.Empty:
            return
        while True:
            try:
                batch.append(_events.get_nowait())
            except queue.Empty:
                break
        try:
            for path in {p for p, _ in batch}:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, "a", encoding="utf-8") as out:
                    out.writelines(line + "\n" for p, line in batch if p == path)
                _state["events_written"] = _state.get("events_written", 0) + len(batch)
                if _state["events_written"] >= 200:  # trimming reads the whole file: only now and then
                    _state["events_written"] = 0
                    lines = path.read_text(encoding="utf-8").splitlines()
                    if len(lines) > EVENTS_KEPT * 1.2:
                        path.write_text("\n".join(lines[-EVENTS_KEPT:]) + "\n", encoding="utf-8")
        except OSError:
            log.debug("couldn't write learning events", exc_info=True)
        finally:
            for _ in batch:
                _events.task_done()


def flush_events():
    """Wait until every noted event is on disk (before reading them)."""
    _events.join()


def events(days=HABIT_DAYS, now=None):
    flush_events()
    cutoff = (now or datetime.now()) - timedelta(days=days)
    found = []
    try:
        for line in events_path().read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
                if datetime.fromisoformat(event["at"]) >= cutoff:
                    found.append(event)
            except (ValueError, KeyError):
                continue
    except OSError:
        pass
    return found


def habit_count(name, days=HABIT_DAYS):
    """How often you've asked for this (a file, contact, app) lately: ranks choices."""
    key = norm(name)
    if not key or not profile.switch("LEARN_HABITS"):
        return 0
    return sum(key in norm(e.get("understood", "")) or key in norm(e.get("heard", "")) for e in events(days))


def rank_by_habit(items, label=lambda x: x):
    """Most-used first, keeping the given order among equals."""
    counts = {id(item): habit_count(label(item)) for item in items}
    return sorted(items, key=lambda item: -counts[id(item)])


_ALARM_TIME = re.compile(r"\balarm\b.*?\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", re.IGNORECASE)


def usual_alarm_time():
    """The alarm time you set most often ('7:00 am'), if you've set the same one at least twice."""
    times = Counter()
    for event in events(60):
        if event.get("skill") != "set alarm":
            continue
        match = _ALARM_TIME.search(event.get("understood") or event.get("heard") or "")
        if match:
            hour, minute, half = int(match.group(1)), match.group(2) or "00", (match.group(3) or "am").lower()
            times[f"{hour}:{minute} {half}"] += 1
    if not times:
        return None
    when, count = times.most_common(1)[0]
    return when if count >= 2 else None


_OPEN = re.compile(r"^(?:please\s+)?(?:open|launch|start)\s+(.+)$|^(.+?)\s+(?:khol|kholo|khol do|chalu kar\w*)$")


def routine_candidate(now=None):
    """(hour, [apps]) when 2+ apps are opened in the same hour on HABIT_MIN_DAYS+ different days lately."""
    days_by = {}
    for event in events(HABIT_DAYS, now):
        if event.get("skill") not in ("open", "open app"):
            continue
        match = _OPEN.match(norm(event.get("understood") or event.get("heard") or ""))
        if not match:
            continue
        app = (match.group(1) or match.group(2) or "").strip()
        at = datetime.fromisoformat(event["at"])
        days_by.setdefault((at.hour, app), set()).add(at.date())
    by_hour = {}
    for (hour, app), days in days_by.items():
        if len(days) >= HABIT_MIN_DAYS:
            by_hour.setdefault(hour, []).append(app)
    best = max(by_hour.items(), key=lambda kv: len(kv[1]), default=None)
    return (best[0], sorted(best[1])) if best and len(best[1]) >= 2 else None


def maybe_suggest_routine(ctx, skill, understood, now=None):
    """At most once a week, right after you open one of the apps you always open at this hour: offer a routine."""
    if skill not in ("open", "open app") or not enabled("SUGGEST_ROUTINES") or not profile.switch("LEARN_HABITS"):
        return False
    now = now or datetime.now()
    found = routine_candidate(now)
    if not found or found[0] != now.hour:
        return False
    hour, apps = found
    key = f"{hour}:{'+'.join(apps)}"
    data = load()
    habits = data["habits"]
    last = habits.get("suggested_at")
    if key in habits["dismissed"] or key in habits.get("accepted", []) or (
            last and now - datetime.fromisoformat(last) < SUGGEST_EVERY):
        return False
    from jarvis import persona
    from jarvis.router import join_and

    habits["suggested_at"] = now.isoformat(timespec="seconds")
    save(data)
    verb = {"female": "kholti hai", "male": "kholta hai"}.get(persona.user_gender(), "kholte ho")
    spoken_hour = f"{hour % 12 or 12} baje"
    if not ctx.confirm(hl(f"Tu roz {spoken_hour} {join_and(apps).replace(' and ', ' aur ')} {verb}. Routine bana doon?",
                          f"You open {join_and(apps)} around {hour % 12 or 12} {'am' if hour < 12 else 'pm'} every "
                          "day. Shall I make that a routine?")):
        data = load()
        data["habits"]["dismissed"].append(key)
        save(data)
        log.info("[learning] routine suggestion dismissed; it won't come back (%s)", key)
        return True
    from jarvis.skills import routines

    name = f"{hour % 12 or 12} baje"
    routine_data = routines.load()
    routine_data["routines"][name] = {"steps": [f"open {app}" for app in apps]}
    routines.save(routine_data)
    data = load()
    data["habits"].setdefault("accepted", []).append(key)
    save(data)
    announce(f"routine '{name}' = open {', '.join(apps)}", ("routine", name))
    ctx.say(hl(f"Ban gaya! Bas 'start {name}' bolna.", f"Done! Just say 'start {name}'."))
    return True


# ---------------------------------------------------------------- e) reply style
STYLE_RULES = [
    (re.compile(r"\b(?:chhota|chota|short|brief|kam shabdon)\s*(?:mein\s+)?(?:bol\w*|bata\w*|answer\w*|reply|rakh\w*)\b|"
                r"\bshort answers?\b|\bseedha bol\w*\b|\bzyada mat bol\w*\b|\bless words\b", re.IGNORECASE),
     "length", "short"),
    (re.compile(r"\bdetail\s+(?:mein|me)\s+(?:bata\w*|bol\w*)|\bin detail\b|\bexplain (?:fully|properly)\b",
                re.IGNORECASE), "length", "detailed"),
    (re.compile(r"\benglish\s+(?:mein|me)\s+(?:bol\w*|bata\w*|baat\w*|reply)\b|\b(?:speak|reply|talk) in english\b",
                re.IGNORECASE), "language", "english"),
    (re.compile(r"\bhinglish\s+(?:mein|me)\s+(?:bol\w*|bata\w*|baat\w*|reply)\b|"
                r"\b(?:speak|reply|talk) in hinglish\b", re.IGNORECASE), "language", "hinglish"),
    (re.compile(r"\bhindi\s+(?:mein|me)\s+(?:bol\w*|bata\w*|baat\w*|reply|jawab)\b|"
                r"\b(?:speak|reply|talk) in hindi\b", re.IGNORECASE), "language", "hindi"),
]


def learn_style(command):
    """Your reply preferences: what you ask for, and how you usually talk."""
    from jarvis import grammar

    words = re.findall(r"[a-z]+", (command or "").lower())
    pending = _state.setdefault("talk", Counter())
    if len(words) >= 3:
        pending["hinglish" if grammar._is_hinglish(words) else "english"] += 1
    rules = [(key, value) for pattern, key, value in STYLE_RULES if pattern.search(command or "")]
    from jarvis import language

    asked = language.request(command)
    if asked and asked[0] == "once":  # "isko Hindi mein bata": this answer only, not a preference
        rules = [(key, value) for key, value in rules if key != "language"]
    if not rules and sum(pending.values()) < 20:
        return  # how you talk is saved every 20 messages, not every time (disk writes are slow)
    data = load()
    style = data["style"]
    for key, value in rules:
        if style.get(key) != value:
            style[key] = value
            announce(f"you prefer {value} {'answers' if key == 'length' else 'replies'}", ("style", key))
    counts = style.setdefault("talk", {"hinglish": 0, "english": 0})
    for key, count in pending.items():
        counts[key] = counts.get(key, 0) + count
    pending.clear()
    style["updated"] = now_iso()
    save(data)


def style_text():
    style = load().get("style") or {}
    parts = []
    if style.get("length"):
        parts.append({"short": "short answers", "detailed": "detailed answers"}[style["length"]])
    if style.get("language"):
        parts.append(f"replies in {style['language'].title()}")
    talk = style.get("talk") or {}
    total = sum(talk.values())
    if total >= 10 and not style.get("language"):
        share = talk.get("hinglish", 0) / total
        if share >= 0.7:
            parts.append("usually talks in Hinglish")
        elif share <= 0.3:
            parts.append("usually talks in English")
    return ("The user prefers: " + ", ".join(parts) + ".") if parts else ""


# ---------------------------------------------------------------- b) corrections
CORRECTION = re.compile(
    r"^(?:(?:no|nope|nahi|nahin|na|galat|wrong)\b[\s,.!]*)*"
    r"(?:mera\s+matlab|matlab|i\s+meant|i\s+mean|meant|i\s+said)\s+(?:tha\s+|hai\s+|was\s+|that\s+)?(?P<x>.+)$",
    re.IGNORECASE)
WRONG_ONLY = re.compile(r"^(?:galat|wrong|wrong one|galat hai|galat kiya|ye nahi|yeh nahi|not this(?: one)?|"
                        r"not that(?: one)?|(?:not this,?\s+)?the other(?: one)?|dusra wala|doosra wala)[.!]?$",
                        re.IGNORECASE)


def correction_target(command):
    """(is a correction, what was meant or ""). Needs an explicit "mera matlab tha X" / "I meant X", or a clear
    "galat" / "wrong one" / "not this, the other" (then Jarvis asks what was meant). A plain "nahi" is just an
    answer, and "nahi, X hai, update kar" stays a memory update."""
    text = (command or "").strip()
    if WRONG_ONLY.match(text):
        return True, ""
    match = CORRECTION.match(text)
    if not match:
        return False, ""
    meant = match.group("x").strip(" ,.!")
    return True, "" if meant.lower() in ("tha", "hai", "was", "that") else meant


def _matches_a_skill(text):
    from jarvis import router

    return any(sk is not router.FALLBACK and any(p.search(text) for p in sk.patterns) for sk in router.SKILLS)


def handle_correction(ctx, command):
    """"nahi, mera matlab tha X" right after an action: do X, and remember what the earlier words meant.
    Returns the skill that handled it, or None if this isn't a correction."""
    from jarvis import my_words

    taught = my_words.handle_correction(ctx, command)  # "galat, gooble matlab mera project folder"
    if taught:
        return taught
    last = _state.get("last_action")
    if not last or time.time() - last["at"] > CORRECTION_SECONDS:
        return None
    is_correction, meant = correction_target(command)
    if not is_correction:
        return None
    if not meant:
        meant = (ctx.ask(hl("Toh kya matlab tha?", "What did you mean?")) or "").strip()
        if not meant:
            ctx.say(hl("Theek hai.", "Okay."))
            return "correction"
    candidate = meant if _matches_a_skill(meant) or len(meant.split()) > 3 else f"{last['you']} {meant}"
    log.info("[learning] correction: %r should have been %r", last["you"], candidate)
    _state["last_action"] = None
    from jarvis import router

    handled = router.handle(ctx, candidate)
    if handled and handled not in CHAT_SKILLS and enabled("LEARN_CORRECTIONS"):
        remember_correction(last["you"], ctx.state.get("understood") or candidate, handled)
    return handled or "correction"


def remember_correction(phrase, command, skill=None):
    data = load()
    key = norm(phrase)
    data["corrections"] = [c for c in data["corrections"] if norm(c["phrase"]) != key]
    item = {"id": _new_id(data, "c"), "phrase": phrase, "command": command, "skill": skill, "created": now_iso(),
            "uses": 0, "pinned": False}
    data["corrections"].append(item)
    save(data)
    announce(f"'{phrase}' = {command}", ("correction", item["id"]))
    return item


def shortcut(command):
    """A phrase you corrected before: what it means (used before any other routing). None if not learned."""
    if paused():
        return None
    data = load()
    key = norm(command)
    for item in data["corrections"]:
        if norm(item["phrase"]) == key:
            item["uses"] = item.get("uses", 0) + 1
            save(data)
            log.info("(using what you taught me: '%s' = %s)", item["phrase"], item["command"])
            return item["command"]
    return None


# ---------------------------------------------------------------- c) your words (aliases)
ALIAS_KINDS = ("contact", "path", "app", "thing")


def aliases(kind=None, confirmed=True):
    return [a for a in load()["aliases"] if (kind is None or a["kind"] == kind)
            and (not confirmed or a.get("confirmed"))]


def alias_for(kind, text):
    """The value of a confirmed alias of this kind said in text ("office folder" -> D:\\Work), or None."""
    if paused():
        return None
    said = f" {norm(text)} "
    for alias in sorted(aliases(kind), key=lambda a: -len(a["phrase"])):
        if f" {norm(alias['phrase'])} " in said:
            return alias["value"]
    return None


def apply_aliases(command):
    """Your words for contacts, apps and things, replaced by what they mean (paths are used by the file search)."""
    if paused():
        return command
    text = command
    for alias in sorted((a for a in aliases() if a["kind"] != "path"), key=lambda a: -len(a["phrase"])):
        phrase = norm(alias["phrase"])
        new = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", alias["value"].lower(), text)
        if new != text:
            log.info("(your word: '%s' = %s)", alias["phrase"], alias["value"])
            text = new
    return text


def known_alias(kind, phrase):
    key = norm(phrase)
    return next((a for a in load()["aliases"] if a["kind"] == kind and norm(a["phrase"]) == key), None)


def propose_alias(ctx, kind, phrase, value, label=None):
    """The first time: "'office folder' matlab D:\\Work hai na?" Yes -> used from now on; no -> never asked again.
    Returns True if the alias is (now) confirmed."""
    phrase = (phrase or "").strip()
    if not phrase or not value or paused() or not profile.switch("LEARN_CORRECTIONS"):
        return False
    existing = known_alias(kind, phrase)
    if existing:
        return bool(existing.get("confirmed")) and existing["value"] == value
    yes = ctx.confirm(hl(f"'{phrase}' matlab {label or value} hai na? Agli baar seedha yahi.",
                         f"By '{phrase}' you mean {label or value}, right? I'll use that next time."))
    data = load()
    item = {"id": _new_id(data, "a"), "kind": kind, "phrase": phrase, "value": value, "confirmed": bool(yes),
            "created": now_iso(), "pinned": False}
    data["aliases"].append(item)
    save(data)
    if yes:
        announce(f"'{phrase}' = {label or value}", ("alias", item["id"]))
    return bool(yes)


def set_alias(kind, phrase, value):
    """Learn it without asking (you just confirmed it, or typed it in Settings). An older meaning goes."""
    data, key = load(), norm(phrase)
    data["aliases"] = [a for a in data["aliases"] if norm(a["phrase"]) != key]
    item = {"id": _new_id(data, "a"), "kind": kind, "phrase": phrase.strip(), "value": value, "confirmed": True,
            "created": now_iso(), "pinned": False}
    data["aliases"].append(item)
    save(data)
    announce(f"'{phrase}' = {value}", ("alias", item["id"]))
    return item


def guess_kind(value):
    """What a taught word points to: a folder or file path, a saved contact, an installed app, or just words."""
    if re.match(r"^[a-z]:[\\/]", value.strip(), re.IGNORECASE) or Path(value).expanduser().exists():
        return "path"
    try:
        from jarvis.skills import whatsapp

        if value.strip().lower() in whatsapp.load_contacts():
            return "contact"
    except Exception:
        pass
    try:
        from jarvis.skills import app_index

        if any(app_index.score(value, app["name"]) >= 0.9 for app in app_index.load()):
            return "app"
    except Exception:
        pass
    return "thing"


# ---------------------------------------------------------------- f) retrieval
def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2}


def _relevance(query_words, text, created="", pinned=False):
    mine = _words(text)
    if not mine:
        return 0.0
    hits = 0.0
    for w in query_words:
        if w in mine:
            hits += 1
        elif difflib.get_close_matches(w, mine, n=1, cutoff=0.85):
            hits += 0.6
    score = hits / max(1, len(query_words))
    try:
        age = (datetime.now() - datetime.fromisoformat(created)).days if created else 365
    except ValueError:
        age = 365
    return score + (0.1 if age < 14 else 0.0) + (0.5 if pinned else 0.0)


def context_for(command, limit=CONTEXT_CHARS, routing=False):
    """Only what's relevant to this request: your reply style, pinned and matching learned facts, corrections and
    aliases. At most `limit` characters (~250 tokens; ~90 for routing)."""
    if paused():
        return ""
    try:
        from jarvis.skills import memory

        query = _words(command)
        candidates = []
        if not routing:
            for m in memory.memories():
                if m.get("source") == "learned" and not m.get("sensitive"):
                    score = _relevance(query, m["text"], m.get("created", ""), m.get("pinned"))
                    if score >= 0.3 or m.get("pinned"):
                        candidates.append((score, m["text"]))
        data = load()
        for c in data["corrections"]:
            score = _relevance(query, c["phrase"], c.get("created", ""), c.get("pinned"))
            if score >= 0.3:
                candidates.append((score + 0.2, f"'{c['phrase']}' means: {c['command']}"))
        for a in data["aliases"]:
            if a.get("confirmed"):
                score = _relevance(query, a["phrase"], a.get("created", ""), a.get("pinned"))
                if score >= 0.3:
                    candidates.append((score + 0.2, f"'{a['phrase']}' means {a['value']}"))
    except Exception:
        log.debug("learning context failed", exc_info=True)
        return ""
    candidates.sort(key=lambda c: -c[0])
    style = "" if routing else style_text()
    lines, used = [], len(style)
    for _, text in candidates:
        if used + len(text) + 2 > limit:
            break
        lines.append(text)
        used += len(text) + 2
    if not lines and not style:
        return ""
    learned = ("Learned from the user (use only if it helps with this request): " + "; ".join(lines) + "."
               if lines else "")
    return " ".join(p for p in (learned, style) if p)


# ---------------------------------------------------------------- controls
def items():
    """Everything learned, for "what have you learned" and Settings > Learned: [{id, type, text, pinned}]."""
    from jarvis.skills import memory

    data = load()
    found = [{"id": m["id"], "type": "fact", "text": m["text"], "pinned": bool(m.get("pinned")),
              "created": m.get("created", "")} for m in memory.memories() if m.get("source") == "learned"]
    found += [{"id": c["id"], "type": "correction", "text": f"'{c['phrase']}' = {c['command']}",
               "pinned": bool(c.get("pinned")), "created": c.get("created", "")} for c in data["corrections"]]
    found += [{"id": a["id"], "type": "alias", "text": f"'{a['phrase']}' = {a['value']}", "pinned": bool(a.get("pinned")),
               "created": a.get("created", "")} for a in data["aliases"] if a.get("confirmed")]
    style = style_text()
    if style:
        found.append({"id": "style", "type": "style", "text": style, "pinned": False, "created": ""})
    if data["writing_style"].get("summary"):
        found.append({"id": "writing", "type": "writing style", "text": data["writing_style"]["summary"],
                      "pinned": False, "created": data["writing_style"].get("updated", "")})
    return found


def delete_item(item_id):
    from jarvis.skills import memory

    if item_id == "style":
        data = load()
        data["style"] = {}
        save(data)
        return True
    if item_id == "writing":
        data = load()
        data["writing_style"] = {}
        save(data)
        return True
    if item_id.startswith("m"):
        return memory.delete(item_id) is not None
    data = load()
    before = len(data["corrections"]) + len(data["aliases"])
    data["corrections"] = [c for c in data["corrections"] if c["id"] != item_id]
    data["aliases"] = [a for a in data["aliases"] if a["id"] != item_id]
    save(data)
    return len(data["corrections"]) + len(data["aliases"]) < before


def pin_item(item_id, pinned=True):
    from jarvis.skills import memory

    if item_id.startswith("m"):
        mem = memory.load()
        for m in mem["memories"]:
            if m["id"] == item_id:
                m["pinned"] = bool(pinned)
        memory.save(mem)
        return
    data = load()
    for item in data["corrections"] + data["aliases"]:
        if item["id"] == item_id:
            item["pinned"] = bool(pinned)
    save(data)


def edit_item(item_id, text):
    """Change a learned fact's words, or what a correction / alias means."""
    from jarvis.skills import memory

    text = (text or "").strip()
    if not text:
        return False
    if item_id.startswith("m"):
        old, new = memory.replace(item_id, text)
        if new is not None:
            pin_item(item_id, old.get("pinned", False))
            mem = memory.load()
            for m in mem["memories"]:
                if m["id"] == item_id:
                    m["source"] = "learned"
            memory.save(mem)
        return new is not None
    data = load()
    for item in data["corrections"]:
        if item["id"] == item_id:
            item["command"] = text.split("=", 1)[-1].strip() if "=" in text else text
    for item in data["aliases"]:
        if item["id"] == item_id:
            item["value"] = text.split("=", 1)[-1].strip() if "=" in text else text
    save(data)
    return True


def forget_last():
    """"Forget that": the most recent thing learned in this session. Returns its text, or None."""
    last = _state.get("last_learned")
    if not last:
        return None
    kind, item_id = last
    text = next((i["text"] for i in items() if i["id"] == item_id), str(item_id))
    if kind == "routine":
        from jarvis.skills import routines

        data = routines.load()
        data["routines"].pop(item_id, None)
        routines.save(data)
    elif kind == "style":
        data = load()
        data["style"].pop(item_id, None)
        save(data)
    else:
        delete_item(item_id)
    _state["last_learned"] = None
    return text


def reset():
    """Forget everything learned (not what you explicitly asked Jarvis to remember)."""
    from jarvis.skills import memory

    mem = memory.load()
    mem["memories"] = [m for m in mem["memories"] if m.get("source") != "learned"]
    memory.save(mem)
    paused_now = paused()
    save({**_default(), "paused": paused_now})
    try:
        events_path().unlink()
    except OSError:
        pass
    _recent.clear()
    _style_buffer.clear()
    _state.update(since_extract=0, last_action=None, last_learned=None)


def export(target=None):
    """A readable JSON copy of everything learned, in Documents. Returns the path."""
    from jarvis.skills import files

    documents = files.known_folders().get("Documents") or Path.home() / "Documents"
    path = Path(target or documents / f"Jarvis learned {datetime.now():%Y-%m-%d}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"exported": now_iso(), "learned": items()}, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return path


_SPOKEN = [(r"\bThe user's\b", "your"), (r"\bthe user's\b", "your"), (r"\bThe user is\b", "you're"),
           (r"\bThe user has\b", "you have"), (r"\bThe user (\w+?)s\b", r"you \1"), (r"\bThe user\b", "you"),
           (r"\b(?:her|his|their) (office|work|home|team|family|sister|brother|mother|father|friend)\b", r"your \1")]


def spoken_fact(text):
    """'The user's sister is Riya' -> 'your sister is Riya' (to say back to you)."""
    for pattern, repl in _SPOKEN:
        text = re.sub(pattern, repl, text)
    return text


def summary(hinglish=True):
    """One or two spoken sentences about what was learned."""
    found = items()
    if not found:
        return hl("Abhi tak kuch khaas nahi seekha. Baat karte raho, seekh jaunga.",
                  "I haven't learned much yet. Keep talking to me and I will.")
    counts = Counter(i["type"] for i in found)
    facts = [i["text"] for i in found if i["type"] == "fact"]
    from jarvis.skills import memory

    picked = sorted(facts, key=len, reverse=True)[:3] if facts else [i["text"] for i in found[:2]]
    examples = "; ".join(spoken_fact(f).rstrip(".") for f in picked)
    parts = []
    names = {"fact": ("baatein", "facts"), "correction": ("sudhaar", "corrections"), "alias": ("tere shabd", "words of yours")}
    for kind, (hi_name, en_name) in names.items():
        if counts.get(kind):
            parts.append(f"{counts[kind]} {hi_name if hinglish else en_name}")
    return (hl(f"Maine {', '.join(parts)} seekhe hain. Jaise: {examples}. Poori list terminal aur Settings mein hai.",
               f"I've learned {', '.join(parts)}. For example: {examples}. The full list is in the terminal and "
               "Settings > Learned."))


# ---------------------------------------------------------------- writing style (opt-in)
WRITING_PROMPT = (
    "Below are messages the user wrote. Describe HOW they write in at most 60 words, for an assistant that will "
    "draft messages in their style: greetings, sign-offs, typical length, Hindi/English mix, emoji use, tone, "
    "punctuation habits. Don't quote or repeat the messages and don't mention names, numbers or topics.")


def note_own_message(text):
    """One of your own sent messages (WhatsApp, opted in): kept in memory only until the next style summary."""
    if profile.switch("LEARN_WRITING_STYLE") and not paused() and text and text.strip():
        _style_buffer.append(text.strip()[:400])


def gmail_sent(limit=30):
    """The bodies of your last sent emails (only for the style summary; never stored)."""
    from jarvis.skills import gmail

    service = gmail.gmail()
    texts = []
    for message_id in gmail.list_ids(service, "in:sent", limit):
        message = service.users().messages().get(userId="me", id=message_id, format="full").execute()
        body = gmail.strip_quoted(gmail.body_text(message.get("payload", {})))
        if body.strip():
            texts.append(body.strip()[:600])
    return texts


def update_writing_style(complete=None, gmail_texts=None):
    """Summarise how you write from your own sent messages (opt-in). Stores only the summary. Returns it."""
    if not profile.switch("LEARN_WRITING_STYLE"):
        return None
    texts = list(_style_buffer)
    if gmail_texts is None:
        try:
            gmail_texts = gmail_sent()
        except Exception as exc:
            log.info("[learning] Gmail sent folder not available: %s", exc)
            gmail_texts = []
    texts += gmail_texts
    if len(texts) < 5:
        return None
    if complete is None:
        from jarvis.skills import ai

        def complete(system, command):
            status, text = ai.complete(system, [], command, max_tokens=150)
            return text if status < 400 else ""
    summary_text = re.sub(r"\s+", " ", complete(WRITING_PROMPT, "\n---\n".join(texts[-40:])) or "").strip()[:400]
    _style_buffer.clear()
    if not summary_text:
        return None
    data = load()
    data["writing_style"] = {"summary": summary_text, "updated": now_iso(), "samples": len(texts)}
    save(data)
    announce("your writing style", ("item", "writing"))
    return summary_text


def writing_style():
    return (load().get("writing_style") or {}).get("summary", "")
