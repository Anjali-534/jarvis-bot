"""Wellbeing: the optional mood journal, rare check-ins, and the once-a-week nudge toward real people.

Mood journal: OFF unless the user turns it on (Settings > Wellbeing, or "mood journal on"). Per day it keeps only the date,
the main mood tag and an optional one-line note they dictate, in data/mood_journal.json on this PC. It's never sent
anywhere, never sent to Telegram unless they ask for it there, and "delete my mood history" wipes it.

Limits (data/wellbeing.json holds dates only, never feelings):
* a check-in at most once a day, only after a low moment, never once they've said they're fine, and never again about a
  topic they brushed off;
* "talk to a friend / family" at most once a week;
* several low days in a row (journal on, or one long session) -> one gentle nudge toward real help, also at most
  once a week.
"""
import datetime as dt
import json
import logging

import config

log = logging.getLogger(__name__)

NOTE_CHARS = 120
DROPPED_DAYS = 7
WEEK = 7
LOW_DAYS_FOR_NUDGE = 3
HEAVY = ("stressed", "anxious", "sad", "lonely")  # what "several low days" counts (being tired isn't one)

_today = {"date": None, "weights": {}}   # today's moods, in memory: only the main one is written (journal on)
_session_low_days = set()                # low days seen while Jarvis has been running (never written)


def today():
    return dt.date.today()


def journal_on():
    return bool(getattr(config, "MOOD_JOURNAL", False))


def check_ins_on():
    return bool(getattr(config, "WELLBEING_CHECKINS", True))


# ---------------------------------------------------------------- files
def _journal_path():
    return config.DATA_DIR / "mood_journal.json"


def _state_path():
    return config.DATA_DIR / "wellbeing.json"


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def journal():
    """[{"date": "2026-12-07", "mood": "tired", "note": "..."}], oldest first."""
    data = _read(_journal_path(), [])
    return data if isinstance(data, list) else []


def state():
    data = _read(_state_path(), {})
    return data if isinstance(data, dict) else {}


def _save_state(data):
    _write(_state_path(), data)


# ---------------------------------------------------------------- the journal
def note_mood(mood, on=None):
    """Called for every mood read from the user's words. Remembers low days for this session; writes the day's main mood
    to the journal only if the user turned the journal on. Voice-only guesses are never written."""
    if mood is None or mood.source != "words" or mood.tag == "neutral":
        return
    day = today()
    if _today["date"] != day:
        _today.update(date=day, weights={})
    _today["weights"][mood.tag] = _today["weights"].get(mood.tag, 0.0) + max(mood.intensity, 0.1)
    if mood.tag in HEAVY and mood.strong:
        _session_low_days.add(day)
    if not (journal_on() if on is None else on):
        return
    main = max(_today["weights"], key=_today["weights"].get)
    entries = journal()
    if entries and entries[-1].get("date") == day.isoformat():
        entries[-1]["mood"] = main
    else:
        entries.append({"date": day.isoformat(), "mood": main})
    _write(_journal_path(), entries)


def add_note(text):
    """Today's one-line note (journal on only). Returns False if the journal is off."""
    if not journal_on():
        return False
    line = " ".join((text or "").split())[:NOTE_CHARS]
    entries = journal()
    day = today().isoformat()
    if entries and entries[-1].get("date") == day:
        entries[-1]["note"] = line
    else:
        entries.append({"date": day, "mood": "neutral", "note": line})
    _write(_journal_path(), entries)
    return True


def delete_history():
    """Wipe the journal. Returns how many days were deleted."""
    count = len(journal())
    try:
        _journal_path().unlink()
    except FileNotFoundError:
        pass
    _today.update(date=None, weights={})
    _session_low_days.clear()
    return count


def week(end=None):
    """The last 7 days' entries."""
    end = end or today()
    start = end - dt.timedelta(days=WEEK - 1)
    return [e for e in journal() if start.isoformat() <= e.get("date", "") <= end.isoformat()]


WORDS_HI = {"happy": "khush", "excited": "excited", "calm": "shaant", "tired": "thaki hui", "stressed": "stressed",
            "anxious": "pareshaan", "sad": "udaas", "angry": "gusse mein", "lonely": "akeli", "neutral": "normal"}


def week_summary(hinglish=True, end=None):
    entries = [e for e in week(end) if e.get("mood")]
    if not journal_on():
        return ("Mood journal band hai, isliye mere paas hafte ka hisaab nahi hai. Settings > Wellbeing mein on kar "
                "sakti ho." if hinglish else
                "The mood journal is off, so I haven't kept track. You can turn it on in Settings > Wellbeing.")
    if not entries:
        return "Is hafte ka abhi kuch likha nahi hai." if hinglish else "Nothing in the journal for this week yet."
    counts = {}
    for entry in entries:
        counts[entry["mood"]] = counts.get(entry["mood"], 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    if hinglish:
        parts = [f"{n} din {WORDS_HI.get(m, m)}" for m, n in ranked]
        text = f"Is hafte {len(entries)} din likhe hain: " + ", ".join(parts) + "."
    else:
        parts = [f"{m} on {n} day{'s' if n != 1 else ''}" for m, n in ranked]
        text = f"This week has {len(entries)} days: " + ", ".join(parts) + "."
    low = sum(n for m, n in counts.items() if m in HEAVY)
    if low >= LOW_DAYS_FOR_NUDGE:
        text += (" Kaafi din bhaari rahe. Kisi apne se baat karna achha rahega." if hinglish else
                 " Quite a few heavy days. Talking to someone close might help.")
    return text


# ---------------------------------------------------------------- check-ins
def said_fine():
    """The user said they're fine: no check-in until tomorrow."""
    data = state()
    data["fine_on"] = today().isoformat()
    _save_state(data)


def drop_topic(topic):
    """The user brushed a check-in off: don't bring this up again for a week."""
    data = state()
    dropped = data.setdefault("dropped", {})
    dropped[topic] = today().isoformat()
    _save_state(data)


def _recent(date_text, days):
    try:
        return (today() - dt.date.fromisoformat(date_text)).days < days
    except (TypeError, ValueError):
        return False


def check_in_due(topic):
    """May Jarvis ask "how are you now?" about this (a mood tag)? At most once a day, never after "I'm fine",
    never about a topic they dropped in the last week."""
    if not check_ins_on() or not topic:
        return False
    data = state()
    if data.get("checked_on") == today().isoformat() or data.get("fine_on") == today().isoformat():
        return False
    if _recent((data.get("dropped") or {}).get(topic), DROPPED_DAYS):
        return False
    return True


def mark_checked_in():
    data = state()
    data["checked_on"] = today().isoformat()
    _save_state(data)


# ---------------------------------------------------------------- real people and real help
def encourage_due():
    """'Talk to a friend or family' at most once a week."""
    return not _recent(state().get("encouraged_on"), WEEK)


def mark_encouraged():
    data = state()
    data["encouraged_on"] = today().isoformat()
    _save_state(data)


def low_days(days=5):
    """How many of the last `days` days were low: the journal (when on) plus this session."""
    since = today() - dt.timedelta(days=days - 1)
    found = {d for d in _session_low_days if d >= since}
    for entry in journal():
        try:
            day = dt.date.fromisoformat(entry.get("date", ""))
        except ValueError:
            continue
        if day >= since and entry.get("mood") in HEAVY:
            found.add(day)
    return len(found)


def needs_real_help_nudge():
    return low_days() >= LOW_DAYS_FOR_NUDGE and encourage_due()
