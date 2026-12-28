"""Roasts: now and then, after the real answer, one short playful line about the situation. HOW to roast is in
jarvis/personality.txt (Rule 2); this module decides WHEN, and says the line itself after fixed skill replies.

    roast.start_turn(ctx, command)      -> at the start of each thing the user says: may this reply roast?
    roast.prompt_for(ctx, brief=False)  -> " Roast this turn." for the AI prompt on those turns (else "")
    roast.after_skill(ctx, sk, result)  -> after a fixed reply (time, date, weather, joke, maths, open): the roast
                                           line to say, or None
    roast.end_turn(ctx)                 -> remembers whether this reply roasted (never twice in a row)
    roast.set_enabled(on) / set_serious(on) -> "roast on/off" (saved) and "serious mode" (this session)

A reply may roast about one time in four or five (ROAST_CHANCE, with never twice in a row), and never when:
  * roasts are off ("roast off"), serious mode is on, or Jarvis is in professional mode;
  * the command says "no roast" or "serious";
  * the user sounds stressed, sad, angry or rushed: their words now, or a low mood from the last 20 minutes;
  * it's about safety, health, money or an emergency, or touches what a roast must never touch (looks, family,
    religion, studies, work).
"""
import random
import re
from datetime import date, datetime

import config
from jarvis import persona

chance = random.random       # tests pin this
_serious = False             # "serious mode": no roasts for the rest of this session

# The AI answered this turn (so a "Roast this turn." in its prompt was used)
AI_REPLIES = {"ai", "chat direct", "chat follow-up", "feeling", "roast me", "roast again", "roast friend", "file answer"}

NO_ROAST = re.compile(r"\b(?:no|without|bina|koi)\s+roast\w*|\broast\s+(?:mat|nahi|nahin|off)\b|\bserious\w*\b",
                      re.IGNORECASE)

# Heavy moments and off-limits topics (English and Hinglish). Matching only ever stops a roast, so it errs wide.
HEAVY = re.compile(r"\b(?:" + "|".join((
    # stressed, sad, angry
    r"stress\w*|anxious|anxiety|panic\w*|worr(?:y|ied|ying)|tense|tension|overwhelm\w*|nervous|scared|afraid|"
    r"sad|upset|depress\w*|lonely|alone|cry\w*|crie[sd]|hurt\w*|heartbr\w*|miserable|low|down|"
    r"angry|furious|pissed|annoy\w*|frustrat\w*|irritat\w*|hate|fed up|sick of|"
    r"pareshan\w*|udaas|udas|dukhi|rona|ro rah\w*|gussa\w*|dar lag\w*|ghabra\w*",
    # failure and loss
    r"fail\w*|flunk\w*|bombed|didn'?t pass|did not pass|reject\w*|lost my|breakup|broke up|dumped|died|death|"
    r"passed away|funeral",
    # rushed
    r"quick(?:ly)?|hurry|urgent\w*|asap|jaldi|turant|abhi ke abhi|no time|running late|i'?m late",
    # safety and emergencies
    r"emergency|help me|accident|fire|police|ambulance|danger\w*|unsafe|threat\w*|harass\w*|stalk\w*|abuse\w*|"
    r"bachao|madad|suicid\w*|kill myself|end my life|marna|mar ja\w*|self ?harm",
    # health
    r"doctor|hospital|medicine\w*|tablet|pills?|pain\w*|fever|sick|ill|injur\w*|bleed\w*|vomit\w*|pregnan\w*|"
    r"periods?|symptom\w*|headache|migraine|health\w*|dawai|dawa|dard|bukhar|tabiyat|tabiyet",
    # money
    r"money|paisa|paise|paison|rupees?|loan|emi|salary|rent|debt|bank\w*|upi|payment|pay|credit|invest\w*|budget|"
    r"kharch\w*|fees|udhaar",
    # never roasted: looks, family, religion, studies, work
    r"fat|ugly|weight|skin|pimples?|looks|dress|outfit",
    r"mom|mummy|mumma|maa|mother|dad|papa|father|brother|sister|bhai|didi|bhaiya|family|parents?|husband|wife|"
    r"boyfriend|girlfriend|nani|nana|dadi|dada",
    r"god|bhagwan|bhagvan|puja|pooja|mandir|temple|church|mosque|masjid|namaz|religion|pray\w*|vrat",
    r"exams?|tests?|quiz\w*|marks|results?|study|studies|studying|padhai|assignments?|homework|college|school|class|"
    r"teacher|syllabus",
    r"office|boss|job|interview|meeting|deadline|work|manager|client",
)) + r")\b", re.IGNORECASE)

# Fixed skill replies that may get a roast line (skill name -> kind of situation)
LIGHT = {"time": "time", "date": "date", "weather": "weather", "joke": "joke", "calculator": "maths", "open": "open"}
# "That's the third time you've asked me {what} today" (English / Hinglish)
WHAT = {"time": ("the time", "time"), "date": ("the date", "date"), "weather": ("about the weather", "weather"),
        "joke": ("for a joke", "joke"), "maths": ("to do maths", "maths")}
REPEAT_FROM = 3
_ORDINALS = {3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}
# A reply that didn't work out ("Sorry, I couldn't get the weather") is never roasted
_FAILED = re.compile(r"\b(?:sorry|couldn'?t|can'?t|cannot|unable|error|not found|nahi mil\w*|gadbad|oops)\b",
                     re.IGNORECASE)


def ordinal(n):
    return _ORDINALS.get(n, f"{n}th")


def _state(ctx):
    state = ctx.state.setdefault("roast", {})
    today = date.today()
    if state.get("day") != today:
        state.update(day=today, asked={})
    return state


def _roman(text):
    from jarvis import devanagari

    return devanagari.to_roman(text or "")


# ---------------------------------------------------------------- switches
def enabled():
    return bool(getattr(config, "ROAST", True)) and not _serious and persona.casual()


def set_enabled(on):
    """'roast on' / 'roast off': saved, so it lasts after a restart. 'roast on' also ends serious mode."""
    global _serious
    from jarvis import settings_store

    settings_store.update({"ROAST": bool(on)})
    config.ROAST = bool(on)
    if on:
        _serious = False


def set_serious(on):
    global _serious
    _serious = bool(on)


def serious():
    return _serious


# ---------------------------------------------------------------- may this reply roast?
def allowed(ctx, said=None):
    """No switch, word or mood stands in the way (the chance and "twice in a row" aside)."""
    from jarvis import roast_rules

    if not enabled() or roast_rules.hushed(ctx):  # "hurt ho gaya" a little while ago: no jokes for a bit
        return False
    if said:
        text = _roman(said)
        if NO_ROAST.search(text) or HEAVY.search(text):
            return False
    return not feels_low(ctx)


def feels_low(ctx):
    """Stressed, sad, angry... in the last 20 minutes (their words, or a strong guess from the voice), or Jarvis is
    just listening to them vent."""
    from jarvis import mood

    now = mood.current(ctx)
    if now is not None and now.low and (now.source == "words" or now.strong):
        return True
    return mood.listening_mode(ctx)


def start_turn(ctx, command):
    state = _state(ctx)
    state["last"] = state.get("roasted", False)
    turns = ctx.state.get("turns") or []
    state.update(roasted=False, said=False, told=False, requested=False, mark=turns[-1] if turns else None)
    state["turn"] = (not state["last"] and allowed(ctx, command)
                     and chance() < float(getattr(config, "ROAST_CHANCE", 0.3)))


def end_turn(ctx):
    state = _state(ctx)
    turns = ctx.state.get("turns") or []
    newest = turns[-1] if turns else None
    by_ai = newest is not None and newest is not state.get("mark") and newest.get("skill") in AI_REPLIES
    state["roasted"] = bool(state.get("said") or (state.get("told") and by_ai))
    state["turn"] = state["requested"] = False


def request(ctx, kind="roast", about=""):
    """This reply IS the roast ("roast me"; about: a friend who's in on it), or a compliment round."""
    from jarvis import emotion, roast_rules

    _state(ctx).update(requested=kind, about=about)
    if kind == "roast":
        roast_rules.mark(ctx)
        emotion.attach_voice(ctx)
        emotion.set_emotion(ctx, "playful", 0.8)
        emotion.sound(ctx, "laugh")


def requested(ctx):
    """"roast" / "compliment" while a reply that was asked for is being made, else None."""
    return _state(ctx).get("requested") or None


# ---------------------------------------------------------------- the AI's part
def _material(ctx):
    """A few true things about the situation for the roast to use (never anything personal)."""
    asked = _state(ctx).get("asked") or {}
    facts = [f"asked {WHAT[kind][0]} {n} times today" for kind, n in asked.items() if kind in WHAT and n >= 2]
    hour = datetime.now().hour
    if 0 <= hour < 5:
        facts.append(f"it's {hour or 12} AM and they're still up")
    return f" Roast material: {'; '.join(facts)}." if facts else ""


def prompt_for(ctx, brief=False):
    """This turn's roast words for the chat prompt (brief: the routing prompt, which doesn't carry the whole
    personality), or "" when this reply mustn't roast."""
    state = _state(ctx)
    who = persona.nickname() or "The user"
    if state.get("requested"):
        from jarvis import roast_rules

        if state["requested"] == "compliment":
            return (f" {who} wants a compliment round: two or three short, warm, true compliments about how they do "
                    "things, from what you know of them; never about looks, no jokes, no exaggeration.")
        state["told"] = True
        if feels_low(ctx):  # "roast me" right after "I failed my test": not today
            return (f" {who} asked you to roast them, but they sounded low or stressed a little while ago: warmly say "
                    "the roast can wait for a better day, in one or two short lines. No roast.")
        if state.get("about"):
            return (f" {who} asked you to roast a friend of theirs, an adult who agreed to it: one or two short, playful "
                    "roasts using only what was said about them. " + roast_rules.limits())
        facts = roast_rules.material(ctx)
        return (f" {who} asked you to roast them: one or two short, light, affectionate roasts about harmless habits "
                "only (repeated questions, procrastination, odd requests, typing habits). Leave out anything they said "
                "about feelings, exams, tests, studies, work, health, money, family or other people, and never call "
                "them dumb. " + roast_rules.limits() + (f"True about them: {'; '.join(facts)}." if facts else "")
                + _material(ctx))
    if not state.get("turn") or not allowed(ctx, ctx.state.get("heard")):
        return ""
    state["told"] = True
    if brief:
        return (" Roast this turn: if you reply, answer fully first, then ONE short, light roast about the situation "
                "(never looks, family, health, money, religion, studies, work or people they mention)."
                + _material(ctx))
    return (" Roast this turn, if the situation gives you something light (a repeated or odd request, the hour, "
            "procrastination): one short line after the answer, never about the topic itself, studies, work or how "
            "well they understand things. If nothing fits, skip it." + _material(ctx))


# ---------------------------------------------------------------- fixed replies
def _count(ctx, kind):
    asked = _state(ctx)["asked"]
    asked[kind] = asked.get(kind, 0) + 1
    return asked[kind]


def after_skill(ctx, sk, result):
    """The roast line to say after a fixed skill's reply, or None. Counts the light questions either way, so "that's
    the third time today" is true."""
    kind = LIGHT.get(getattr(sk, "name", ""))
    if kind is None or not isinstance(result, str) or not result.strip():
        return None
    if kind != "joke" and (result.rstrip().endswith("?") or _FAILED.search(_roman(result))):
        return None  # a question back, or it didn't work: no roast (a joke may well say "can't" or end with "?")
    count = _count(ctx, kind)
    state = _state(ctx)
    if not state.get("turn") or state.get("said") or not allowed(ctx, ctx.state.get("heard")):
        return None
    if count >= REPEAT_FROM and kind in WHAT:
        what = WHAT[kind][1] if persona.is_friend() else WHAT[kind][0]
        line = persona.line("roast_repeat", nth=ordinal(count), what=what)
    else:
        line = persona.line("roast_" + kind)
    state["said"] = True
    return line
