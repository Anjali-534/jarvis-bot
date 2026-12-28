"""AI fallback: anything no other skill handled goes to Gemini (native API) or an OpenAI-compatible chat API.

If GEMINI_API_KEY is set and the main AI is Groq (or another OpenAI-compatible API), Gemini is the automatic
backup: see failover().
"""
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import config
from jarvis import budget, grammar, http, language, mood, persona, personality, roast, turns
from jarvis.router import fallback, on_startup, skill

log = logging.getLogger(__name__)

MAX_TURNS = 10  # chat memory, separate from the routing context (3 turns)
HISTORY_TOKENS = 600  # ...sent within about this many tokens; older turns become one summary line
CHAT_SKILLS = ("ai", "chat follow-up", "chat direct", "offer", "feeling", "compliment me")


def _tokens(text):
    return len(text) // 4 + 1  # rough: about 4 characters a token


def compact_history(history, budget=HISTORY_TOKENS):
    """(recent messages that fit in `budget` tokens, one-line summary of the older ones or "").

    The newest exchanges are sent whole; older ones are folded into "Earlier: you talked about X; Y", so a long
    chat doesn't eat Groq's per-minute token budget."""
    kept, used = [], 0
    pairs = [history[i:i + 2] for i in range(0, len(history), 2)]
    for pair in reversed(pairs):
        cost = sum(_tokens(m["content"]) for m in pair)
        if used + cost > budget and kept:
            break
        kept[:0] = pair
        used += cost
    older = history[:len(history) - len(kept)]
    topics = [" ".join(m["content"].split()[:8]) for m in older if m["role"] == "user"]
    summary = ("Earlier in this chat the user talked about: " + "; ".join(topics))[:300] if topics else ""
    return kept, summary


_static = {}


def _static_prompt():
    """Everything in the chat prompt that doesn't change from call to call, built once per settings. It goes FIRST,
    so Groq's prompt cache can reuse it; the date and time go last."""
    from jarvis import language

    key = (config.ASSISTANT_NAME, persona.nickname(), persona.is_friend(), persona.casual(),
           getattr(config, "PERSONALITY", ""),
           getattr(config, "USER_GENDER", ""), getattr(config, "LANGUAGE", ""), getattr(config, "TTS_VOICE", ""),
           getattr(config, "VOICE_NAME", ""), getattr(config, "TTS_ENGINE", ""), language.mode(),
           getattr(config, "ADDRESS", ""), personality.version(), _profile())
    if _static.get("key") != key:
        length = ("" if persona.is_friend() else
                  "Answer in 1 or 2 short sentences of plain speech, unless the user asks you to explain in detail. ")
        if persona.casual():  # friend mode: jarvis/personality.txt (in ai_style) says who Jarvis is and how he talks
            start = persona.ai_style() + f"{persona.nickname() or 'The user'} lives in India. " + length
        else:
            start = (f"You are {config.ASSISTANT_NAME}, {persona.nickname()}'s voice assistant; {persona.nickname()} "
                     "lives in India. Your replies are spoken aloud: plain speech, never markdown, bullet points, code "
                     "blocks, emojis or URLs. " + length + persona.ai_style())
        _static.update(key=key, text=(
            start +
            "Follow-ups like 'aur?', 'kyun?', 'uska kya?' refer to the conversation so far. "
            "Never say you can't search, browse or use the internet: Jarvis looks things up online. For live facts "
            "(prices, news, scores, people, current events) don't guess; offer to look it up online. "
            + mood.STATIC_RULES + _capabilities() + (" " + key[-1] if key[-1] else "")))
    return _static["text"]


def _profile():
    """Settings > Profile, compact (~150 tokens at most): who you are, your work, how you want replies."""
    from jarvis import profile

    try:
        return profile.prompt_text()
    except Exception:
        return ""


def _learned(command):
    """What Jarvis learned that's relevant to this message (~250 tokens at most)."""
    from jarvis import learning

    try:
        context = learning.context_for(command)
    except Exception:
        return ""
    return f" {context}" if context else ""


def system_prompt():
    return _static_prompt() + f" Now: {datetime.now():%A %d %B %Y, %I:%M %p}."


def _capabilities():
    from jarvis import intent

    try:
        return intent.capability_text()
    except Exception:  # never let the list break a chat reply
        return ""


KEY_WORDS = ("api key", "auth key", "api_key_invalid", "access_token_type_unsupported", "unauthenticated")


def error_message(status, body=""):
    """A clear spoken message for an HTTP error from the AI service (in the current personality)."""
    body = (body or "").lower()
    if status in (401, 403) or (status == 400 and any(w in body for w in KEY_WORDS)):
        return "My AI key was rejected. Please check it in Settings, AI brain."
    if status == 404:
        return (f"The AI model {config.AI_MODEL} wasn't found. "
                "Please check the AI brain in Settings.")
    if status == 429:
        return persona.line("ai_busy")
    if status >= 500:
        return persona.line("ai_trouble")
    return f"The AI service returned an error, code {status}."


# "[water-cycle-notes.pdf]", "[shared notes.pdf, map.png]": how uploads are labelled for the AI, which repeats it
_LABEL = re.compile(r"\s*[\[\u3010](?:shared\s+)?(?P<name>[^\[\]\u3010\u3011\n]{1,150}?\.[A-Za-z][A-Za-z0-9]{1,4})(?:\s*[,;:|\u2013-][^\[\]\n]*)?"
                    r"[\]\u3011]|\s*\[shared [^\[\]\n]+\]")
_BEFORE_NAME = re.compile(r"\b(?:in|from|to|of|per|by|the|your|and|or|see|about|called|named)$", re.IGNORECASE)
_AFTER_NAME = re.compile(r"^\s*(?:mein|me|ke|ka|ki|ko|se|pe|par|ne|says?|is|are|has|shows?|covers?|explains?|and|or)\b", re.IGNORECASE)


def strip_labels(text):
    """A reply without the bracketed names of shared files; the plain name where the sentence needs it."""
    if not text or ("[" not in text and "\u3010" not in text):
        return text

    def plain(match):
        before, name = text[:match.start()].rstrip(), match.group("name")
        if name and (_BEFORE_NAME.search(before) or _AFTER_NAME.match(text[match.end():])):
            return (" " if before else "") + name
        return ""

    out = _LABEL.sub(plain, text)
    return re.sub(r"\s+([.,!?;:])", r"\1", out).strip(" \t") if out != text else text


def strip_markdown(text):
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*\*|__|\*|_|~~)(.+?)\1", r"\2", text)
    return re.sub(r"\s+", " ", text).strip()


@skill("forget conversation", r"\bforget (?:our|the|this|my) (?:conversation|chat)\b",
       r"\b(?:clear|reset) (?:the |our )?(?:chat|conversation|history)\b", r"\bstart (?:a )?new (?:chat|conversation)\b", category='general', help=['forget our conversation'])
def forget(ctx, command, match):
    ctx.state["ai_history"] = []
    return "Okay, I've forgotten our conversation."


# ---------------------------------------------------------------- providers
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
BLOCKED = "Sorry, I can't help with that one. Let's try something else."


class Blocked(Exception):
    """Gemini refused or returned nothing (safety filter, recitation...)."""


def provider():
    if config.AI_PROVIDER in ("gemini", "openai"):
        return config.AI_PROVIDER
    return "gemini" if "generativelanguage.googleapis.com" in config.AI_BASE_URL else "openai"


def _gemini_headers(key=None):
    return {"x-goog-api-key": key or config.AI_API_KEY}  # works for both AQ. and AIza keys


def gemini_payload(system, history, command):
    contents = [{"role": "model" if turn["role"] == "assistant" else "user", "parts": [{"text": turn["content"]}]}
                for turn in history]
    contents.append({"role": "user", "parts": [{"text": command}]})
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.6, "maxOutputTokens": 300},
    }


def gemini_text(data):
    """The reply text from a generateContent response. Raises Blocked if Gemini refused."""
    if (data.get("promptFeedback") or {}).get("blockReason"):
        raise Blocked(data["promptFeedback"]["blockReason"])
    candidates = data.get("candidates") or []
    if not candidates:
        raise Blocked("no candidates")
    candidate = candidates[0]
    text = "".join(part.get("text", "") for part in (candidate.get("content") or {}).get("parts", []))
    if not text.strip() and candidate.get("finishReason") in ("SAFETY", "RECITATION", "BLOCKLIST",
                                                               "PROHIBITED_CONTENT", "SPII"):
        raise Blocked(candidate["finishReason"])
    return text


def _flash_rank(name):
    """Sort key for 'models/gemini-2.5-flash': stable before preview, newest version first, no lite/tts/image."""
    match = re.fullmatch(r"models/gemini-(\d+(?:\.\d+)?)-flash(-[\w.-]+)?", name)
    if not match:
        return None
    suffix = match.group(2) or ""
    if re.search(r"lite|tts|image|audio|live|thinking|exp|8b", suffix):
        return None
    return (0 if not suffix or re.fullmatch(r"-\d{3}", suffix) else 1, -float(match.group(1)), suffix)


def pick_flash_model(models):
    """The newest current gemini-*-flash model that supports generateContent, e.g. 'gemini-2.5-flash'."""
    ranked = sorted((_flash_rank(m["name"]), m["name"]) for m in models
                    if "generateContent" in m.get("supportedGenerationMethods", []) and _flash_rank(m["name"]))
    return ranked[0][1].removeprefix("models/") if ranked else None


def list_gemini_models():
    data = http.get_json(f"{GEMINI_BASE}/models", params={"pageSize": 1000}, headers=_gemini_headers(), timeout=6)
    return data.get("models", [])


# ---------------------------------------------------------------- reply length
SHORT_TOKENS = 150
DETAIL_TOKENS = 600
_DETAIL = re.compile(r"\b(?:in detail|in depth|detailed|step by step|explain (?:it )?(?:fully|properly|everything)|"
                     r"vistaar se|detail mein|detail me|explain karo|explain kar|samjhao|samjha do|elaborate|"
                     r"tell me more|aur detail)\b")


def max_tokens_for(command):
    return DETAIL_TOKENS if _DETAIL.search(command or "") else SHORT_TOKENS


# ---------------------------------------------------------------- Gemini
def _gemini_url(stream=False, model=None):
    method = "streamGenerateContent?alt=sse" if stream else "generateContent"
    return f"{GEMINI_BASE}/models/{model or config.AI_MODEL}:{method}"


def _gemini_request(payload, stream=False, model=None, key=None):
    """model/key: the backup's (GEMINI_MODEL, GEMINI_API_KEY) instead of AI_MODEL, AI_API_KEY."""
    send = http.post_stream if stream else http.post_json
    return send(_gemini_url(stream, model), payload, headers=_gemini_headers(key), timeout=config.AI_TIMEOUT)


def _gemini_body(system, history, command, max_tokens, model=None, images=None):
    payload = gemini_payload(system, history, command)
    payload["generationConfig"]["maxOutputTokens"] = max_tokens
    if images:  # [(mime, bytes)]: the pictures go with the last user message, before its text
        import base64

        payload["contents"][-1]["parts"][:0] = [
            {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}} for mime, data in images]
    if "2.5-flash" in (model or config.AI_MODEL):  # don't spend the short token budget on hidden "thinking"
        payload["generationConfig"]["thinkingConfig"] = {"thinkingBudget": 0}
    return payload


def ask_gemini(system, history, command, max_tokens=SHORT_TOKENS, model=None, key=None):
    """Returns (status, reply_or_error_body)."""
    response = _gemini_request(_gemini_body(system, history, command, max_tokens, model), model=model, key=key)
    if response.status_code >= 400:
        return response.status_code, getattr(response, "text", "") or ""
    return 200, gemini_text(response.json())


class CutOff(Exception):
    """A streamed reply ended before the reply did: the token cap, a safety stop, an error event in the stream, or
    a stream that just closed. Raised after the text that did arrive, so the unfinished sentence is never spoken."""

    def __init__(self, reason, rate_limited=False, too_long=False, stopped=False):
        super().__init__(reason)
        # too_long: the token cap. stopped: the AI ended it on purpose (a safety stop): neither is carried on
        self.rate_limited, self.too_long, self.stopped = rate_limited, too_long, stopped


_RATE_LIMIT = re.compile(r"rate.?limit|too many requests|per minute|\b(?:TPM|RPM|ITPM|OTPM)\b|RESOURCE_EXHAUSTED|"
                         r"quota|\b429\b", re.IGNORECASE)


def _stream_error(event):
    """A {"error": ...} event in the middle of a stream (Groq and Gemini both send one): CutOff."""
    text = str(event.get("error"))[:200]
    return CutOff(f"error in the stream: {text}", rate_limited=bool(_RATE_LIMIT.search(text)))


def _sse_events(response, end=None):
    """Parsed JSON objects from a server-sent-events response ('data: {...}' lines). end: a dict that gets
    end["done"] = True when the stream says [DONE] (OpenAI-style streams end with it)."""
    import json

    response.encoding = "utf-8"
    try:
        for line in http.lines(response):  # the user's Stop closes it at once
            if not line or not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                if end is not None:
                    end["done"] = True
                return
            try:
                yield json.loads(data)
            except ValueError:
                continue
    except Exception as exc:
        if not _dropped(exc, mid_stream=True):
            raise
        raise CutOff(f"the connection dropped: {str(exc)[:120]}") from exc  # the reply so far stands


def _dropped(exc, mid_stream=False):
    """A dropped connection (reset, SSL EOF, a broken stream; mid_stream: a stream that stalled): worth one more
    try. A plain timeout before anything came back isn't: that would mean waiting AI_TIMEOUT seconds twice."""
    if isinstance(exc, (ConnectionError, TimeoutError)):  # Python's own (ConnectionResetError...)
        return True
    if not http.is_request_error(exc):
        return False
    import requests

    if isinstance(exc, requests.exceptions.Timeout):
        return mid_stream and isinstance(exc, requests.exceptions.ReadTimeout)
    return isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError))


def stream_gemini(system, history, command, max_tokens=SHORT_TOKENS, model=None, key=None, images=None):
    """Returns (status, text chunks) or (status, error body). images: [(mime, bytes)] to look at (vision)."""
    response = _gemini_request(_gemini_body(system, history, command, max_tokens, model, images), stream=True,
                               model=model, key=key)
    if response.status_code >= 400:
        return response.status_code, getattr(response, "text", "") or ""

    def chunks():
        got_text, finish = False, None
        for event in _sse_events(response):
            if (event.get("promptFeedback") or {}).get("blockReason"):
                raise Blocked(event["promptFeedback"]["blockReason"])
            if event.get("error"):
                raise _stream_error(event)
            for candidate in event.get("candidates") or []:
                finish = candidate.get("finishReason") or finish
                for part in (candidate.get("content") or {}).get("parts", []):
                    if part.get("text"):
                        got_text = True
                        yield part["text"]
        if not got_text:
            raise Blocked(finish or "no candidates")
        if finish != "STOP":  # MAX_TOKENS, SAFETY, OTHER... or the stream closed before its last event
            raise CutOff(f"finishReason {finish}" if finish else "the stream closed without a finishReason",
                         too_long=finish == "MAX_TOKENS", stopped=finish not in (None, "MAX_TOKENS"))

    return 200, chunks()


# ---------------------------------------------------------------- OpenAI-compatible (Groq, OpenAI...)
def _openai_body(system, history, command, max_tokens, stream=False, images=None, model=None):
    content = command
    if images:  # [(mime, bytes)]: OpenAI-style image parts (Groq's qwen3.x reads images)
        import base64

        content = [{"type": "text", "text": command}] + [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}
            for mime, data in images]
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": content}]
    body = {"model": model or config.AI_MODEL, "messages": messages, "temperature": 0.6, "max_tokens": max_tokens}
    if config.AI_REASONING_EFFORT:  # reasoning models (Groq gpt-oss / qwen3): keep thinking short or off
        body["reasoning_effort"] = config.AI_REASONING_EFFORT
    if stream:
        body["stream"] = True
    return body


def _openai_headers():
    return {"Authorization": f"Bearer {config.AI_API_KEY}"}


def ask_openai(system, history, command, max_tokens=SHORT_TOKENS):
    response = http.post_json(f"{config.AI_BASE_URL}/chat/completions",
                              _openai_body(system, history, command, max_tokens),
                              headers=_openai_headers(), timeout=config.AI_TIMEOUT)
    budget.note(response)
    if response.status_code >= 400:
        return response.status_code, getattr(response, "text", "") or ""
    return 200, response.json()["choices"][0]["message"]["content"] or ""


def stream_openai(system, history, command, max_tokens=SHORT_TOKENS, images=None, model=None):
    response = http.post_stream(f"{config.AI_BASE_URL}/chat/completions",
                                _openai_body(system, history, command, max_tokens, stream=True, images=images,
                                             model=model),
                                headers=_openai_headers(), timeout=config.AI_TIMEOUT)
    budget.note(response)
    if response.status_code >= 400:
        return response.status_code, getattr(response, "text", "") or ""

    def chunks():
        end, finish = {}, None
        for event in _sse_events(response, end):
            if event.get("error"):
                raise _stream_error(event)
            for choice in event.get("choices") or []:
                finish = choice.get("finish_reason") or finish
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    yield piece
        if finish not in (None, "stop") or (finish is None and not end.get("done")):
            # "length" (the token cap), "content_filter"... or the connection closed without [DONE]
            raise CutOff(f"finish_reason {finish}" if finish else "the stream closed without [DONE]",
                         too_long=finish == "length", stopped=finish not in (None, "length"))

    return 200, chunks()


# ---------------------------------------------------------------- surviving model retirements
SWITCHED = "I switched to a newer AI model."
_RETIRED = re.compile(r"model_decommissioned|decommissioned|model_not_found|model[^\n]{0,80}(?:not found|does not "
                      r"exist|is not supported|no longer)|not found for api version", re.IGNORECASE)
_NOT_CHAT = re.compile(r"whisper|tts|orpheus|guard|embed|moderation|dall-e|image|audio|transcri|realtime|"
                       r"rerank|search|vision-only", re.IGNORECASE)
_switch_pending = False  # say SWITCHED once, with the next answer


def is_retired(status, body):
    """Does this error mean AI_MODEL no longer exists (rather than a bad key or a quota)?"""
    if status in (401, 403, 429) or status < 400:
        return False
    return status == 404 or bool(_RETIRED.search(body or ""))


def list_models():
    """Model names the provider offers for chat right now, in the provider's order."""
    if provider() == "gemini":
        return [m["name"].removeprefix("models/") for m in list_gemini_models()
                if "generateContent" in m.get("supportedGenerationMethods", [])]
    data = http.get_json(f"{config.AI_BASE_URL}/models", headers=_openai_headers(), timeout=6)
    return [m["id"] for m in data.get("data", []) if m.get("id") and m.get("active", True)]


def choose_replacement(available, current):
    """The first AI_MODEL_FALLBACKS entry on offer, else (Gemini) the newest Flash, else the first chat model."""
    offered = set(available)
    for name in config.AI_MODEL_FALLBACKS:
        if name in offered and name != current:
            return name
    if provider() == "gemini":
        flash = pick_flash_model([{"name": f"models/{n}", "supportedGenerationMethods": ["generateContent"]}
                                  for n in available])
        if flash and flash != current:
            return flash
    return next((n for n in available if n != current and not _NOT_CHAT.search(n)), None)


def update_env_model(model, path=None):
    """Rewrite only the AI_MODEL line of .env (append it if missing). Other lines, including keys, are untouched."""
    path = path or config.ENV_FILE
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""
    line = re.compile(r"^(\s*AI_MODEL\s*=)[^\r\n]*", re.MULTILINE)
    if line.search(text):
        text = line.sub(lambda m: m.group(1) + model, text, count=1)
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        text += ("" if not text or text.endswith(("\n", "\r")) else newline) + f"AI_MODEL={model}{newline}"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def recover_model():
    """AI_MODEL was retired: pick a replacement, use it from now on, save it to .env. Returns it, or None."""
    global _switch_pending
    old = config.AI_MODEL
    try:
        replacement = choose_replacement(list_models(), old)
    except Exception as exc:
        log.warning("[ai] couldn't list the provider's models: %s", exc)
        return None
    if not replacement:
        log.warning("[ai] model %s is retired and no replacement is available", old)
        return None
    log.warning("[ai] model %s is retired or unavailable, switching to %s (saved to .env)", old, replacement)
    config.AI_MODEL = replacement
    try:
        from jarvis import settings_store

        has_settings, has_env = config.SETTINGS_FILE.exists(), config.ENV_FILE.exists()
        if has_settings or not has_env:
            settings_store.update({"AI_MODEL": replacement})  # settings.json wins over .env, so it goes there
        if has_env or not has_settings:
            update_env_model(replacement)  # a .env setup (or no settings at all): keep .env right too
    except OSError as exc:
        log.warning("[ai] couldn't save the new AI_MODEL: %s", exc)
    from jarvis import cache

    cache.put(_model_cache_key(), True)
    _switch_pending = True
    return replacement


def _with_recovery(ask, *args):
    status, result = ask(*args)
    if status >= 400 and is_retired(status, result if isinstance(result, str) else "") and recover_model():
        status, result = ask(*args)  # the same question once more, with the new model
    return status, result


# ---------------------------------------------------------------- the backup AI (Gemini behind Groq)
BACKUP_SWITCH = "Switching to my backup brain."
BOTH_DOWN = ("Sorry, my main AI and my backup AI are both unavailable right now. "
             "Please try again in a minute.")
BACKUP_UNTIL = "ai-backup-until"  # data/cache.json: after Groq's daily limit, Gemini goes first until then
IST = timezone(timedelta(hours=5, minutes=30))
_DAILY = re.compile(r"per day|\b(?:TPD|RPD)\b|daily", re.IGNORECASE)
_on_backup = False        # did the last answer come from the backup?
_backup_pending = False   # say BACKUP_SWITCH with the next answer


class BothFailed(Exception):
    """The main AI and the backup both failed. rate_limited: every failure was a 429 (both just busy)."""

    def __init__(self, what="", rate_limited=False):
        super().__init__(what)
        self.rate_limited = rate_limited


def down_line(exc):
    """What to say when both AIs failed: a short "ek second, busy hoon" when it was only rate limits."""
    return persona.line("rate_limited" if getattr(exc, "rate_limited", False) else "ai_down")


def has_backup():
    return bool(config.GEMINI_API_KEY) and provider() != "gemini"


def now():
    return time.time()


def next_midnight_ist(timestamp=None):
    moment = datetime.fromtimestamp(now() if timestamp is None else timestamp, IST)
    return (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def backup_until():
    """While Groq's daily limit is used up: the time (epoch seconds) to go back to Groq. Otherwise None."""
    from jarvis import cache

    until = cache.get(BACKUP_UNTIL, 2 * 24 * 3600)
    return until if until and now() < until else None


def is_daily_limit(status, body):
    return status == 429 and bool(_DAILY.search(body or ""))


def should_fail_over(status, body):
    """Rate limit / quota, server trouble, or a key or model problem: worth asking the other AI."""
    if status < 400:
        return False
    lowered = (body or "").lower()
    return (status in (401, 403, 404, 429) or status >= 500 or is_retired(status, body)
            or (status == 400 and any(w in lowered for w in KEY_WORDS)))


def main_label():
    return f"{provider_name()} ({config.AI_MODEL})"


def backup_label():
    return f"Gemini ({config.GEMINI_MODEL})"


def _answered_by(which):
    global _on_backup, _backup_pending
    if alternating() and not backup_until():
        return  # taking turns on purpose: nothing to announce
    if which == "backup" and not _on_backup:
        _on_backup, _backup_pending = True, True
        log.warning("[ai] switching to the backup AI, %s", backup_label())
    elif which == "main" and _on_backup:
        _on_backup = False
        log.warning("[ai] back on the main AI, %s", main_label())


_turn = {"next": 0}
_answered = {"last": "main"}  # which AI the last successful failover() call used: "main" or "backup"


def alternating():
    return config.AI_ALTERNATE and has_backup()


RETRY_PAUSE = 0.8  # seconds before asking the same AI again after a dropped connection or a 5xx


def _pause():
    turns.sleep(RETRY_PAUSE)


def attempt(call, label, what="chat"):
    """call() -> (status, result); once more after a short pause if the connection dropped or the server had
    trouble (5xx, 503 "high demand"): those are usually gone a second later. Anything else comes back as it is."""
    try:
        status, result = call()
    except Blocked:
        raise
    except Exception as exc:
        if not _dropped(exc):
            raise
        log.warning("[ai] %s %s: %s; trying it again", label, what, str(exc)[:160])
    else:
        if status < 500:
            return status, result
        log.warning("[ai] %s %s: HTTP %s %s; trying it again", label, what, status,
                    (result if isinstance(result, str) else "")[:120])
    _pause()
    return call()


def failover(main, backup, what="chat", backup_first=False):
    """Call main(); if it fails in a way the backup might not (rate limit, 5xx, timeout, key or model error),
    call backup() once. Each returns (status, result). After a daily-limit 429, backup() goes first until
    midnight IST (main() is still tried if the backup fails). With AI_ALTERNATE, calls take turns: Groq, then
    Gemini, then Groq... (each still falls over to the other). Raises BothFailed if neither answers.
    backup_first: try the backup first this time (files and pictures: Gemini has far more room per minute).
    """
    if not has_backup():
        _answered["last"] = "main"
        return attempt(main, main_label(), what)
    sticky = backup_until()
    limited = []  # one True/False per failure: was it a rate limit?
    first_backup = sticky or budget.low() or backup_first  # Groq's minute nearly used up (or a file): Gemini first
    if alternating() and not first_backup:
        first_backup = _turn["next"] % 2 == 1
        _turn["next"] += 1
    order = [("backup", backup), ("main", main)] if first_backup else [("main", main), ("backup", backup)]
    for which, call in order:
        label = backup_label() if which == "backup" else main_label()
        try:
            status, result = attempt(call, label, what)  # a dropped connection or a 5xx: once more, then the other AI
        except Blocked:
            raise
        except Exception as exc:  # timeout, offline, odd response
            log.warning("[ai] %s %s failed: %s", label, what, exc)
            limited.append(False)
            continue
        if status < 400:
            if not backup_first:  # Gemini first on purpose (a file) isn't a switch to announce
                _answered_by(which)
            _answered["last"] = which
            return status, result
        body = result if isinstance(result, str) else ""
        limited.append(status == 429)
        log.warning("[ai] %s %s: HTTP %s %s", label, what, status, body[:200])
        if which == "main" and not sticky and is_daily_limit(status, body):
            from jarvis import cache

            until = next_midnight_ist()
            cache.put(BACKUP_UNTIL, until)
            log.warning("[ai] %s's daily limit is used up: using the backup until %s IST",
                        provider_name(), datetime.fromtimestamp(until, IST).strftime("%d %b %H:%M"))
        if not should_fail_over(status, body):
            return status, result  # e.g. a malformed request: the other AI wouldn't do better
    raise BothFailed(what, rate_limited=bool(limited) and all(limited))


def _backup_args():
    return {"model": config.GEMINI_MODEL, "key": config.GEMINI_API_KEY}


def complete(system, history, command, max_tokens=SHORT_TOKENS):
    """Ask the configured AI. Returns (status, text): text is the reply, or the error body if status >= 400.

    Raises Blocked if Gemini refused to answer, BothFailed if the main AI and the backup both failed.
    A retired model is replaced automatically.
    """
    ask = ask_gemini if provider() == "gemini" else ask_openai
    return failover(lambda: _with_recovery(ask, system, history, command, max_tokens),
                    lambda: ask_gemini(system, history, command, max_tokens, **_backup_args()))


def stream(system, history, command, max_tokens=SHORT_TOKENS):
    """Like complete(), but the reply comes back as an iterator of text chunks as they're generated."""
    ask = stream_gemini if provider() == "gemini" else stream_openai
    return failover(lambda: _with_recovery(ask, system, history, command, max_tokens),
                    lambda: stream_gemini(system, history, command, max_tokens, **_backup_args()))


def stream_again(system, history, command, max_tokens=SHORT_TOKENS):
    """After a reply was cut off before a full sentence: ask once more, on the other AI if there is one (the same
    one may hit the same wall), else the same AI again. Returns (status, chunks) like stream()."""
    if has_backup() and _answered["last"] == "main":
        _answered["last"] = "backup"
        return stream_gemini(system, history, command, max_tokens, **_backup_args())
    _answered["last"] = "main"
    ask = stream_gemini if provider() == "gemini" else stream_openai
    return ask(system, history, command, max_tokens)


CONTINUE_NOTE = ("\n\n(Your answer to this broke off because of a connection problem. What you had already said: "
                 "\"{said}\" Carry on from exactly where it stopped: don't repeat anything, don't start over, no "
                 "greeting or name, just the rest of the answer.)")


def finish_command(command, said):
    """The question again, with the part of the answer already spoken: the next AI carries on from there."""
    return command + CONTINUE_NOTE.format(said=said.replace('"', "'"))


def stream_finish(system, history, command, said, max_tokens=SHORT_TOKENS):
    """A reply broke off half-way (a 503 in the stream, a dropped connection): the other AI, if there is one,
    finishes it from where it stopped (then the same AI, if the other can't). Returns (status, chunks)."""
    asked = finish_command(command, said)
    ask = stream_gemini if provider() == "gemini" else stream_openai
    return failover(lambda: _with_recovery(ask, system, history, asked, max_tokens),
                    lambda: stream_gemini(system, history, asked, max_tokens, **_backup_args()),
                    "the rest of a reply", backup_first=_answered["last"] == "main")


def repeats(sentence, said):
    """The finishing AI said again something already spoken (or nearly): skip it."""
    import difflib

    key = sentence.lower().strip(" .!?")
    return any(difflib.SequenceMatcher(None, key, s.lower().strip(" .!?")).ratio() > 0.85 for s in said)


def _model_cache_key():
    return f"ai-model-ok|{provider()}|{config.AI_BASE_URL}|{config.AI_MODEL}"


MODEL_CHECK_SECONDS = 24 * 3600


def check_model():
    """Make sure AI_MODEL still exists (at most once a day); switch to a replacement if it doesn't.

    Returns True if the model is fine, the new model's name if it switched, or None if it couldn't check.
    """
    from jarvis import cache

    if not config.AI_API_KEY:
        return None
    if cache.get(_model_cache_key(), MODEL_CHECK_SECONDS):
        return True
    try:
        available = list_models()
    except Exception as exc:  # offline: try again next start
        log.debug("[ai] model check skipped: %s", exc)
        return None
    if config.AI_MODEL in available:
        cache.put(_model_cache_key(), True)
        return True
    return recover_model()


@on_startup
def _check_model_in_background(ctx):
    import threading

    if config.AI_API_KEY:
        threading.Thread(target=check_model, name="ai-model-check", daemon=True).start()


def provider_name():
    if provider() == "gemini":
        return "Google Gemini"
    host = re.sub(r"^https?://(?:api\.)?", "", config.AI_BASE_URL).split("/")[0]
    known = {"groq.com": "Groq", "openai.com": "OpenAI", "openrouter.ai": "OpenRouter", "mistral.ai": "Mistral",
             "together.xyz": "Together"}
    return next((label for domain, label in known.items() if host.endswith(domain)), host)


def spoken_model(model=None):
    """'qwen/qwen3.8-27b' -> 'qwen 3.8 27b' (easier to listen to)."""
    name = (model or config.AI_MODEL).split("/")[-1]
    return re.sub(r"(?<=[a-z])(?=\d)", " ", name.replace("-", " ")).strip()


# ---------------------------------------------------------------- speaking as it streams
_SENTENCE_END = re.compile(r"(?<=[.!?।])[\"')\]]*\s+|\n+")
MIN_SENTENCE = 12  # don't speak tiny fragments like "Dr." on their own


def sentences(chunks, min_length=MIN_SENTENCE):
    """Group streamed text chunks into sentences (split on . ! ? and new lines) as soon as each one ends."""
    buffer, search_from = "", 0
    for piece in chunks:
        buffer += piece
        while True:
            end = _SENTENCE_END.search(buffer, search_from)
            if not end:
                break
            head = buffer[:end.start()].strip()
            if len(head) < min_length:
                search_from = end.end()
                continue
            yield head
            buffer, search_from = buffer[end.end():], 0
    if buffer.strip():
        yield buffer.strip()


# ---------------------------------------------------------------- Markdown for typed messages (the chat window)
# Typed questions whose answer reads better formatted; everything else stays plain speech
_RICH = re.compile(r"\b(?:code|coding|program|script|function|snippet|regex|sql|html|css|python|javascript|java|table|"
                   r"bullets?|bullet points|step by step|steps (?:to|for)|pros and cons|compare|comparison|difference between|"
                   r"recipe|markdown|cheat ?sheet|syntax|algorithm|study plan|timetable|(?:make|give|write|list)\b.{0,20}\blist)\b",
                   re.IGNORECASE)
RICH_DIRECT = re.compile(r"^(?:please\s+|can you\s+|jarvis\s+)*(?:write|give|show|make|generate|create|explain)\s+(?:me\s+)?"
                         r"(?:.{0,40}\b)?(?:code|snippet|regex|sql query|python|javascript|java|function|program|algorithm|"
                         r"table|comparison|pros and cons|cheat ?sheet)\b|\bcode\s+(?:likh|bana|de)\w*", re.IGNORECASE)
RICH_TOKENS = 1200
RICH_ALOUD = 450          # characters of a formatted answer read out; the rest is on the screen
RICH_NOTE = (" This answer is shown on screen, typed chat: use Markdown where it helps (short lists, a table, ```language "
             "code blocks), keep the text around it brief.")
ON_SCREEN = {"code": {"hi": "Code screen pe hai.", "en": "The code is on the screen."},
             "table": {"hi": "Table screen pe hai.", "en": "The table is on the screen."},
             "rest": {"hi": "Baaki screen pe hai.", "en": "The rest is on the screen."}}


class Rich(str):
    """A Markdown block for the chat window. spoken: what's said out loud for it ("" for nothing)."""

    spoken = ""

    def __new__(cls, text, spoken=""):
        self = super().__new__(cls, text)
        self.spoken = spoken
        return self


def rich_blocks(chunks):
    """Streamed Markdown -> whole blocks: a paragraph, a list, a table, or a closed code fence."""
    buffer = ""

    def cut(text):
        """(finished blocks, the rest): split at blank lines outside code fences, and after a closing fence."""
        lines, blocks, block, fence = text.split("\n"), [], [], False
        for line in lines[:-1]:  # the last line may still be growing
            marker = line.lstrip().startswith("```")
            if marker and not fence and block:
                blocks.append("\n".join(block))
                block = []
            if marker or fence or line.strip():
                block.append(line)
            if marker:
                fence = not fence
            if (marker and not fence) or (not fence and not line.strip()):
                blocks.append("\n".join(block))
                block = []
        return [b for b in blocks if b.strip()], "\n".join(block + [lines[-1]])

    try:
        for piece in chunks:
            buffer += piece
            done, buffer = cut(buffer)
            yield from done
    except CutOff:
        if buffer.lstrip().startswith("```") and buffer.count("\n") > 1:
            yield buffer.rstrip("`\n ") + "\n```"  # half the code is still worth showing
        raise
    done, buffer = cut(buffer + "\n")
    yield from done
    if buffer.strip():
        yield buffer.strip("\n")


def _rich(ctx, block, said):
    """One Markdown block as Rich, with what to say for it. said: {"chars", "told"} for this reply."""
    kind = ("code" if block.lstrip().startswith("```") else
            "table" if re.search(r"^\s*\|?[\s:|-]*-{2,}[\s:|-]*\|", block, re.MULTILINE) else None)
    if kind != "code":
        block = grammar.fix(mood.take_tag(ctx, block)).strip("\n") if kind is None and "\n" not in block else \
            mood.take_tag(ctx, block).strip("\n")
    aloud = strip_markdown(re.sub(r"\n+(?=\s*(?:[-*+]|\d+\.)\s)", ". ", block)) if kind is None else ""
    if kind is None and said["chars"] + len(aloud) > RICH_ALOUD and said["chars"]:
        kind, aloud = "rest", ""
    if kind and kind not in said["told"] and "rest" not in said["told"]:
        said["told"].add(kind)
        aloud = ON_SCREEN[kind]["hi" if persona.hinglish() else "en"]
    said["chars"] += len(aloud)
    return Rich(block, aloud)


def announce_switch(ctx):
    """Say "Switching to my backup brain." / "I switched to a newer AI model." once after a switch."""
    global _switch_pending, _backup_pending
    if _backup_pending:
        _backup_pending = False
        ctx.say(persona.line("backup_switch"), wait=False)
    if _switch_pending:
        _switch_pending = False
        ctx.say(SWITCHED, wait=False)


# Chat follow-ups go straight to the chat AI (with its 10-turn memory), skipping the routing call
_FOLLOW_UP = (r"^(?:aur|aur\?|aur batao|aur bata|aur bataiye|aur kuch|phir|phir kya|then|and then|and|and\?|kyun|kyu|"
              r"kyon|why|why not|how|kaise|how come|uska kya|uske baare mein|uske bare me|us ka kya|matlab|means|"
              r"really|sach mein|sach me|seriously|accha|achha|okay and|ok and|go on|continue)\??$",
              r"^(?:explain karo|explain kar|detail mein bata\w*|detail me bata\w*|samjhao|samjha do|elaborate|"
              r"explain (?:it |that )?(?:in detail|more)|tell me more|aur detail mein)\??$")


# Small talk and personal questions to Jarvis himself: friendly chat, never a file or web search (live, 2026-12-24:
# "where were you" offered find_file and web_search and got a nonsense "which match?"). Whole sentences only (^...$),
# so "meri file kahan thi" or "what were you doing with my file" aren't caught.
_ME_TAIL = r"(?:\s+(?:jarvis|yaar|yar|bhai|dost|re|today|aaj|all day|itni der|itne din|kal|now|abhi|lately))*\??$"
_YOU = r"(?:(?:tum|tu|aap)\s+)?"
_PERSONAL = (
    r"^(?:hey\s+|arre\s+|oye\s+|so\s+)?(?:where\s+(?:were|have)\s+you(?:\s+been)?|where\s+are\s+you|"
    r"what\s+(?:were|are)\s+you\s+(?:doing|up\s+to)|what\s+have\s+you\s+been\s+(?:doing|up\s+to)|"
    r"how\s+(?:was|is)\s+your\s+day|(?:did\s+you\s+|do\s+you\s+)?miss(?:ed)?\s+me|"
    r"are\s+you\s+(?:okay|ok|alright|bored|angry|mad|upset|sad|happy|lonely|busy|free|awake)|"
    r"do\s+you\s+(?:like|love|hate)\s+me|are\s+you\s+(?:angry|mad|upset)\s+(?:at|with)\s+me)" + _ME_TAIL,
    r"^(?:hey\s+|arre\s+|oye\s+)?" + _YOU + r"(?:kahan|kaha|kahaan|kidhar)\s+(?:the|thi|tha|thay|ho|hai|"
    r"gayab\s+(?:the|tha|thi)|(?:chale\s+)?gaye\s+the|chala\s+gaya\s+tha|chali\s+gayi\s+thi)"
    r"(?:\s+(?:tum|tu|aap))?" + _ME_TAIL,
    r"^" + _YOU + r"kya\s+kar\s+(?:rahe|raha|rahi)\s+(?:ho|hai|hain|the|tha|thi)(?:\s+(?:tum|tu|aap))?" + _ME_TAIL,
    r"^(?:(?:tum|tu|aap)(?:ne)?\s+)?(?:mujhe|muje)\s+miss\s+(?:kiya|kara|kia|karte|karti|kar\s+rahe)"
    r"(?:\s+(?:the|ho|kya|na))?" + _ME_TAIL,
    r"^(?:tumhara|tera|aapka)\s+din\s+kaisa\s+(?:tha|raha|gaya|ja\s+raha)" + _ME_TAIL,
    r"^" + _YOU + r"(?:mujhse|mujh\s+se)\s+(?:naraz|naaraz|gussa|khush)\s+(?:ho|hai)" + _ME_TAIL,
    r"^" + _YOU + r"(?:bore|busy|free|theek|thik|thak)\s+(?:ho|hai)(?:\s+kya)?" + _ME_TAIL,
)


# Obvious chat skips the routing call too (it would only answer with "reply"): opinions, advice, explanations,
# how you feel, health worries, "tu kaisa hai". Greetings, jokes and simple feelings have their own skills.
_DIRECT = (r"\b(?:tu|tum|aap)\s+kya\s+soch\w*", r"\bwhat do you think\b", r"\byour (?:opinion|take|view)\b",
           r"^(?:should i|kya main|kya mujhe|mujhe kya karna)\b", r"^(?:explain|samjhao|samjha do)\b",
           r"\b(?:explain karo|explain kar do)\b", r"\b(?:advice|tips? for|suggest(?:ion)?s? for|kya karun|kya karoon)\b",
           r"^(?:tu|tum|aap)\s+(?:kaisa|kaisi|kaise)\b", r"^(?:kya haal|kya chal raha|what'?s up|sup)\b",
           r"\b(?:neend nahi|can'?t sleep|cannot sleep|insomnia|sar ?dard|headache|dard ho|pain|bukhar|fever|"
           r"khansi|cough|feel(?:ing)? (?:really )?(?:low|sick|unwell|anxious|lonely)|akel[ai] (?:feel|lag)|"
           r"mann nahi lag)\b",
           # bad news ("I failed my test"): a caring reply with the full friend rules, never a "which test?"
           r"^(?:i|main|mai|mein)\s+(?:just\s+|totally\s+)?(?:failed|flunked|bombed)\b",
           r"^i\s+(?:didn'?t|did not)\s+(?:pass|clear|get (?:selected|in))\b", r"^i\s+got\s+rejected\b",
           r"^(?:main|mai|mein)\s+(?:\w+\s+){0,3}(?:fail|reject)\s+ho\s+(?:gayi|gaya|gya|gai)\b",
           *_PERSONAL)


@skill("chat direct", *_DIRECT, category="general", help=["tu kya sochta hai", "explain recursion simply",
                                                           "mujhe neend nahi aa rahi"])
def chat_direct(ctx, command, match):
    """Obvious chat goes straight to the chat AI: one AI call instead of two, and the full good-friend rules."""
    if not config.AI_API_KEY:
        return None
    return ai(ctx, command)


@skill("chat follow-up", *_FOLLOW_UP, category="general", help=["aur?", "kyun?", "detail mein bata"])
def chat_follow_up(ctx, command, match):
    """"aur?", "kyun?", "detail mein bata" right after a chat answer: the chat AI, which remembers 10 turns."""
    turns = ctx.state.get("turns") or []
    if not ctx.state.get("ai_history") or not turns or turns[-1]["skill"] not in CHAT_SKILLS:
        return None  # nothing to follow up on: routing decides
    return ai(ctx, command)


def _no_ai_key(ctx, command):
    """No AI key: still not a dead end. Look it up on the web (read out from the search results)."""
    from jarvis.skills import browse

    answer = browse.look_up(ctx, command, question=command)
    if answer and persona.is_line("nothing_found", answer):
        answer += " Add a free AI key in Settings, AI brain, and I can answer anything."
    return answer


@fallback
def ai(ctx, command, match=None, attach=None):
    """attach: files shared in the chat window (jarvis.frontend.answer.Attachment): its own system note, its own
    streams (Gemini first, with the pictures or the document text), and a short label for the history."""
    if not config.AI_API_KEY and attach is None:
        return _no_ai_key(ctx, command)
    busy = ctx.state.pop("ai_busy", False)
    if ctx.state.pop("ai_down", None) == command:  # the AI router just tried both for this command: don't wait
        return persona.line("rate_limited" if busy else "ai_down")
    history = ctx.state.setdefault("ai_history", [])
    recent, summary = compact_history(history)
    from jarvis.skills import memory

    from jarvis import mimicry

    character = mimicry.prompt_for(ctx)  # a character / "talk like me": instead of the roast (the token budget)
    asked_for = roast.requested(ctx)     # "roast me", a compliment round: always in the prompt, character or not
    rich = bool(ctx.state.get("rich") and not asked_for and _RICH.search(command))
    system = (system_prompt() + memory.context_for(command) + _learned(command) + (f" {summary}." if summary else "")
              + mood.prompt_for(ctx, command) + (character or "")
              + (roast.prompt_for(ctx) if asked_for or not character else "")
              + (attach.system if attach else "") + (RICH_NOTE if rich else "")
              + language.closing_rule(persona.nickname()))  # last on purpose: "reply in Roman Hinglish"
    from jarvis import timing

    timing.add_tokens("chat", _tokens(system) + sum(_tokens(m["content"]) for m in recent) + _tokens(command), True)
    spoken, tokens, opened = [], attach.max_tokens(command) if attach else max_tokens_for(command), False
    first = attach.stream if attach else stream
    again = attach.stream_again if attach else stream_again
    finish = attach.stream_finish if attach else stream_finish
    if rich:
        tokens = max(tokens, RICH_TOKENS)
    held, retried, continued, finishing, dropped = None, False, False, False, False
    aloud = {"chars": 0, "told": set()}
    asked = attach.history_text(command) if attach else command  # "[shared notes.pdf] summarise it", not the file
    try:
        status, chunks = first(system, recent, command, tokens)
        while True:
            if status >= 400:
                if spoken:  # the AI asked to finish a broken-off reply couldn't: what was said stands
                    log.warning("[ai] couldn't get the rest (HTTP %s): kept the %d sentence(s)", status, len(spoken))
                    break
                log.warning("[ai] HTTP %s: %s", status, chunks[:300])
                if is_retired(status, chunks):
                    return (f"The AI model {spoken_model()} has been retired, and I couldn't find a replacement. "
                            "Please pick a current model in Settings.")
                return error_message(status, chunks)
            announce_switch(ctx)
            try:
                for sentence in (rich_blocks(chunks) if rich else sentences(chunks)):
                    if rich:
                        text = _rich(ctx, sentence, aloud)
                        turns.check()
                        if getattr(ctx.voice, "_hushed", False):
                            break
                        if text.strip():
                            ctx.say(text, wait=False)
                            spoken.append(text)
                        continue
                    text = grammar.fix(strip_labels(strip_markdown(mood.take_tag(ctx, sentence))))  # "tu kaisi hai", "main kar dunga"
                    if text and asked_for == "roast":
                        from jarvis import roast_rules

                        if not roast_rules.ok(text):  # never trust the prompt alone with the no-go topics
                            log.info("[roast] dropped a line that broke the roast rules")
                            dropped = True
                            continue
                    if text and (finishing or not opened):
                        # "Haan <name>, main summarize kar deta hoon.": the answer starts with the answer
                        rest = personality.drop_filler(text)
                        if rest != text:
                            log.info("(dropped the filler opening %r)", text[:len(text) - len(rest)].strip())
                            held = held or (None if finishing or rest else text)
                            text = rest
                        if not text:
                            continue
                    if text and finishing and repeats(text, spoken):
                        log.info("(the rest started over with %r: skipped)", text)
                        continue
                    if text and not opened:  # "Arre <name>, ..." at the start of every reply: not again so soon
                        text, opened = personality.name_opening(ctx, text), True
                    if not text:
                        continue
                    finishing = False
                    from jarvis import intent

                    if attach is None and intent.says_no_internet(text):  # never "I can't search": look it up
                        if intent.reroute_to_web(ctx, command) or spoken:
                            return ""  # the web search answered (or part of a reply was already spoken)
                        return None
                    if attach is None and not spoken and intent.says_cant_text(text):  # "delete nahi kar sakta"
                        handled = intent.reroute_capable(ctx, command, said=text)
                        if handled:
                            return ""
                    turns.check()
                    if getattr(ctx.voice, "_hushed", False):
                        break  # barge-in: stop reading the rest
                    ctx.say(text, wait=False)  # speak this sentence while the next one is still being generated
                    spoken.append(text)
                break
            except CutOff as exc:
                # The unfinished sentence was never spoken (sentences() only speaks finished ones before a CutOff)
                if spoken:
                    if continued or exc.too_long or exc.stopped or getattr(ctx.voice, "_hushed", False):
                        log.warning("[ai] reply cut off (%s): kept the %d full sentence(s), dropped the rest",
                                    exc, len(spoken))
                        break
                    # Broke off half-way (a 503 in the stream, a dropped connection): the next AI finishes it, so
                    # the end of the answer (the homework's result) isn't lost. Once.
                    log.warning("[ai] reply broke off after %d sentence(s) (%s): asking for the rest",
                                len(spoken), exc)
                    continued, finishing = True, True
                    try:
                        status, chunks = finish(system, recent, command, " ".join(spoken), tokens)
                    except Exception as err:  # both AIs down too: what was said stands
                        log.warning("[ai] couldn't get the rest (%s): kept the %d sentence(s)", err, len(spoken))
                        break
                    continue
                if retried:
                    log.warning("[ai] reply cut off again (%s)", exc)
                    return persona.line("rate_limited" if exc.rate_limited else "ai_down")
                retried = True
                log.warning("[ai] reply cut off before a full sentence (%s): asking once more", exc)
                if exc.too_long:
                    tokens = DETAIL_TOKENS
                opened = False
                status, chunks = again(system, recent, command, tokens)
                if status == 429:
                    return persona.line("rate_limited")
    except turns.Cancelled:  # Stop, or a new message: what was said so far stays in the conversation, as cut off
        remember_reply(ctx, history, asked, spoken, rich, stopped=True)
        raise
    except BothFailed as exc:
        return down_line(exc)
    except Blocked as exc:
        log.info("[ai] response blocked: %s", exc)
        if not spoken:
            return BLOCKED
    except Exception as exc:
        if not spoken:
            raise  # nothing said yet: the router turns network errors into a spoken message
        log.warning("[ai] stream broke off: %s", exc)
    if not spoken and held:  # the whole reply was "Theek hai, main kar deta hoon": say it after all
        ctx.say(held, wait=False)
        spoken.append(held)
    wait = getattr(ctx.voice, "wait_idle", None)
    if wait:
        wait()  # finish speaking before listening again
    if not spoken:
        return persona.line("roast_me" if dropped else "no_reply")
    reply = remember_reply(ctx, history, asked, spoken, rich)
    if attach is None:
        personality.note_offer(ctx, command, reply)  # "pakka nahi pata, online dekh loon?" -> "haan" searches, by voice
    _after_reply(ctx)
    return ""


INTERRUPTED = " [the user interrupted here]"


def remember_reply(ctx, history, asked, spoken, rich=False, stopped=False):
    """Add this exchange to the AI's history and return the reply as it's remembered. If the user cut it off, only
    what reached them is kept (heard out loud, or shown for a typed message), marked, so it isn't said again."""
    if not spoken:
        return ""
    reply = ("\n\n" if rich else " ").join(spoken)
    if getattr(ctx.voice, "interrupted", False) is True:  # they talked over it: remember only what they heard
        from jarvis.voice import speakable

        played, cut = ctx.voice.reply_cut()
        was_played = getattr(ctx.voice, "was_played", None)
        heard = [s for s in spoken if (was_played(s) if callable(was_played) else False) or s in played
                 or speakable(s) in played or speakable(s, True) in played]
        reply = " ".join(heard + ([cut + "..."] if cut else [])) + INTERRUPTED
    elif stopped:
        reply += INTERRUPTED
    history.extend([{"role": "user", "content": asked}, {"role": "assistant", "content": reply}])
    del history[:-MAX_TURNS * 2]
    return reply


def _after_reply(ctx):
    """While the user is low: after several heavy days, one gentle nudge toward friends, family or real help
    (jarvis.wellbeing keeps it to once a week)."""
    now = mood.current(ctx)
    if now is None or not now.low or not now.strong or now.source != "words":
        return
    from jarvis.skills import wellbeing as friend

    line = friend.real_people_line(ctx)
    if line:
        ctx.say(line)
