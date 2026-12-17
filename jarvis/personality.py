"""Jarvis's personality: the system prompt in jarvis/personality.txt (friend mode), and Rule 1's "shall I look it
up?" offer.

    personality.text()              -> the prompt: notes (# lines) removed, {assistant} {name} {from_city} filled in
    personality.version()           -> changes when the file is saved, so the chat prompt is rebuilt on the next reply
    personality.offers_lookup(text) -> does this reply offer to look something up online?
    personality.note_offer(ctx, command, reply) -> if it does, "haan" runs a web search, answered by voice
    personality.name_opening(ctx, text) -> "Arre <name>, ..." at most one reply in five, never twice in a row

The file is read again whenever it changes. If it's missing or empty, a one-line fallback keeps Jarvis talking.
"""
import logging
import re

import config

log = logging.getLogger(__name__)

FILE = config.BASE_DIR / "jarvis" / "personality.txt"  # bundled with the installer too (packaging/jarvis.spec)
FALLBACK = ("You are {assistant}: {name}'s personal assistant and close friend{from_city}. Polite, warm and casual; "
            "answer every question properly first.")
_cache = {}


def version():
    try:
        return FILE.stat().st_mtime_ns
    except OSError:
        return 0


def _raw():
    stamp = version()
    if _cache.get("version") != stamp:
        try:
            lines = FILE.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            log.warning("[personality] couldn't read %s (%s); using a short fallback", FILE, exc)
            lines = []
        body = " ".join(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))
        _cache.update(version=stamp, text=body or FALLBACK)
    return _cache["text"]


def text():
    """The personality prompt, filled in for the current settings."""
    from jarvis import persona

    city = persona.city()
    fields = {"{assistant}": config.ASSISTANT_NAME, "{name}": persona.nickname() or "the user",
              "{from_city}": f" from {city}" if city else ""}
    out = _raw()
    for placeholder, value in fields.items():
        out = out.replace(placeholder, value)
    return out


# ---------------------------------------------------------------- Rule 1: "don't know? offer to look it up"
# English and Hinglish (Hindi words come back from the AI in Devanagari: matched after romanising)
_LOOKUP = re.compile(
    r"\b(?:look (?:it|that|this) up|look (?:that|it) up online|check (?:it |that |this )?online|"
    r"search (?:for )?(?:it|that|this) online|search (?:online|the web)|google (?:it|that)|"
    r"(?:online|internet|net|google|web) (?:pe|par|per) (?:check|dekh|search|dhoondh|dhund|pata)\w*|"
    r"online (?:check|dekh|search)\w*)\b", re.IGNORECASE)


def offers_lookup(reply):
    from jarvis import devanagari

    return bool(reply) and bool(_LOOKUP.search(devanagari.to_roman(reply)))


NAME_EVERY = 5  # at most one AI reply in five opens with their name
_CALL = r"(?:arre|are|arey|areh|oye|oh|hey|hi|acha|achha|accha|haan|अरे|अरी|ओए|ओह|अच्छा|हाँ)"
_EDGE = r"(?![\wऀ-ॿ])"


def _opening(text):
    """The '(Arre) <name>, ' at the very start of `text` (the name said to them, not '<name> ka exam'), or None."""
    from jarvis import devanagari, persona

    names = {n.strip() for n in (persona.nickname(), config.NICKNAME, config.USER_NAME) if n and n.strip()}
    names |= {devanagari.to_devanagari(n).strip() for n in list(names)} - {""}
    if not names:
        return None
    alternatives = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    match = re.match(rf"\s*(?P<call>{_CALL}{_EDGE}[\s,!.]*)?(?:{alternatives}){_EDGE}\s*(?P<mark>[,!।]+)?\s*",
                     text or "", re.IGNORECASE)
    return match if match and (match.group("call") or match.group("mark")) else None


def name_opening(ctx, text):
    """The start of an AI reply, with '(Arre) <name>, ' taken off when the last reply opened with the name too, or
    when keeping it would make more than one reply in five open with it. A name later in the sentence is left
    alone. Each reply's opening is remembered in ctx.state["name_openings"]."""
    seen = ctx.state.setdefault("name_openings", [])
    match = _opening(text)
    opened = bool(match)
    if match and any(seen[-(NAME_EVERY - 1):]):
        rest = text[match.end():]
        log.info("(dropped the name opening %r: it opened a reply %s)", match.group(0).strip(),
                 "last time" if seen[-1] else "too recently")
        text, opened = rest[:1].upper() + rest[1:], False
    seen.append(opened)
    del seen[:-NAME_EVERY * 2]
    return text


def note_offer(ctx, command, reply):
    """The reply offered to look it up online: a "haan" next searches the web and reads the answer out (the web
    search skill, which never opens the browser). Does nothing if another offer is already waiting."""
    if not command or ctx.state.get("offer") or not offers_lookup(reply):
        return False
    ctx.state["offer"] = f"search the web for {command}"
    log.info("(offered: %s)", ctx.state["offer"])
    return True
