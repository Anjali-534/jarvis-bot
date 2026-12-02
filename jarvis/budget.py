"""Groq's token budget, read from its rate-limit headers, so Jarvis sees running out coming.

Every Groq response carries x-ratelimit-remaining-tokens (tokens left in this minute) and x-ratelimit-reset-tokens
("7.66s", "1m2.5s": when the minute refills). With fewer than LOW_TOKENS left, obvious commands are routed by
keywords instead of the AI, and the AI calls that remain go to Gemini first.
"""
import logging
import re
import threading
import time

log = logging.getLogger(__name__)

LOW_TOKENS = 2000
_state = {"remaining": None, "until": 0.0}
_lock = threading.Lock()


def parse_reset(text):
    """'7.66s' -> 7.66, '1m2.5s' -> 62.5, '120ms' -> 0.12; None if unreadable."""
    text = (text or "").strip()
    if not text:
        return None
    total, found = 0.0, False
    for number, unit in re.findall(r"([\d.]+)\s*(ms|h|m|s)", text):
        found = True
        total += float(number) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
    return total if found else None


def note(response):
    """Remember the budget a Groq response reports. Never raises."""
    try:
        headers = getattr(response, "headers", None) or {}
        remaining = headers.get("x-ratelimit-remaining-tokens")
        if remaining is None:
            return
        reset = parse_reset(headers.get("x-ratelimit-reset-tokens")) or 60.0
        with _lock:
            _state["remaining"] = int(float(remaining))
            _state["until"] = time.monotonic() + reset
        if int(float(remaining)) < LOW_TOKENS:
            log.info("[budget] Groq has %s tokens left this minute (refills in %.0f s)", remaining, reset)
    except Exception:
        log.debug("couldn't read Groq's rate-limit headers", exc_info=True)


def remaining():
    """Tokens left this minute, or None if unknown (or the minute has refilled since)."""
    with _lock:
        if _state["remaining"] is None or time.monotonic() >= _state["until"]:
            return None
        return _state["remaining"]


def low():
    left = remaining()
    return left is not None and left < LOW_TOKENS


def reset():
    with _lock:
        _state.update(remaining=None, until=0.0)
