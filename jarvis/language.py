"""The reply language: English, Hinglish or Hindi, as the user asks for it.

    "Hindi mein baat karo" / "proper Hindi mein bolo" -> Hindi until told otherwise (this session)
    "hamesha Hindi mein baat karna"                    -> Hindi, saved in the profile (LANGUAGE=hindi)
    "English mein bolo" / "Hinglish mein baat karo"    -> back to English / Hinglish

Hindi here is natural spoken Hindi, the way friends in a North Indian city talk: mostly Hindi words, not shuddh or
literary Hindi, with the English words everyone uses (phone, file, meeting) left in English. Whatever the mode, Hindi
words are written in Devanagari: that's what the Hindi voice reads properly (jarvis.devanagari). In Hindi mode the
common fixed English skill replies ("Opening Notepad.", the time, the date) are said in Hindi too (localize).

With no mode asked for, the profile's LANGUAGE decides: english / hinglish / auto match the user's language as before
(hinglish only picks the fixed lines), hindi always answers in Hindi.
"""
import logging
import re

import config

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- what the user asks for
_TARGETS = {"hindi": "hindi", "हिंदी": "hindi", "हिन्दी": "hindi", "hinglish": "hinglish", "हिंग्लिश": "hinglish",
            "english": "english", "angrezi": "english", "angreji": "english", "इंग्लिश": "english",
            "अंग्रेज़ी": "english", "अंग्रेजी": "english"}
LANG = "(" + "|".join(sorted(map(re.escape, _TARGETS), key=len, reverse=True)) + ")"
_IN = r"(?:mein|me|main|mai|में|मे)"
_WELL = (r"(?:(?:proper|pure|puri|shuddh|sahi|achhe|acche|achchhe|accha|achi|achhi|theek|thik|ekdam|ekadam|ekdum|"
         r"bilkul|saaf|normal|natural|real|asli|se|सही|अच्छे|शुद्ध|प्रॉपर|से|एकदम)\s+)*")
_SAY = (r"(?:bata\w*|bol\w*|samjha\w*|keh\w*|kah\w*|translate|baat\w*|jawab\w*|reply\w*|likh\w*|बता\w*|बोल\w*|"
        r"समझा\w*|कह\w*|बात\w*|जवाब\w*)")
# "it" / "that" / "isko" / "jo tumne kaha": the last answer, said again (once) in another language
_THAT = (r"(?:\b(?:is|iss|us|uss)\s+baat\s+ko\b|\b(?:isko|isse|ise|isey|usko|usse|ye|yeh|wo|woh|vo|that|it|this)\b|"
         r"\bjo\s+(?:bhi\s+)?(?:tumne|tune|aapne|aapane|tumhane|tum\s*ne|aap\s*ne)\b|\bkya\s+(?:bola|kaha)\b|"
         r"\b(?:last|your)\s+(?:last\s+)?answer\b|(?:इस\s+बात\s+को|इसको|इसे|उसको|उसे|ये|यह|वो|जो\s+(?:भी\s+)?"
         r"(?:तुमने|तूने|आपने)|क्या\s+(?:बोला|कहा)))")
ONCE_PATTERNS = (
    rf"{_THAT}.*?\b{_WELL}{LANG}\s+{_IN}\b",                       # "isko proper Hindi mein batao"
    rf"(?:^|\s){_THAT}.*?{_WELL}{LANG}\s*{_IN}",                    # Devanagari: "इसको हिंदी में बताओ"
    rf"\b{_WELL}{LANG}\s+{_IN}\s+{_SAY}.*{_THAT}",                  # "Hindi mein bata kya bola tune"
    rf"\b(?:say|tell me|repeat|translate)\s+(?:that|it|this)\s+(?:again\s+)?(?:in|into|to)\s+{LANG}\b",
)
ALWAYS = (r"\b(?:hamesha|humesha|always|har\s+baar|from\s+now\s+on|forever|default|हमेशा|हर\s+बार)\b|"
           r"(?:हमेशा|हर बार)")
MODE_PATTERNS = (
    rf"\b{_WELL}{LANG}\s+{_IN}\s+(?:hi\s+)?(?:\w+\s+){{0,2}}?{_SAY}",           # "proper Hindi mein baat karo"
    rf"{_WELL}{LANG}\s*{_IN}\s*(?:ही\s*)?{_SAY}",                                # "हिंदी में बात करो"
    rf"\b{LANG}\s+{_IN}\s+(?:hi\s+)?(?:jawab|reply|answer)\s+(?:chahi\w+|do|dena|dijiye)",
    rf"\b(?:speak|talk|reply|answer|respond)\s+(?:to\s+me\s+)?(?:only\s+)?in\s+{_WELL}{LANG}\b",
    rf"\b(?:proper|pure|shuddh|real|asli)\s+{LANG}\b",                           # "mujhe proper Hindi chahiye"
)
ONCE = [re.compile(p, re.IGNORECASE) for p in ONCE_PATTERNS]
MODE = [re.compile(p, re.IGNORECASE) for p in MODE_PATTERNS]


def target(word):
    return _TARGETS.get((word or "").lower(), _TARGETS.get(word or ""))


def request(text):
    """What a message asks about the language: ('once', target) to hear the last answer again in it, ('mode', target,
    save) to talk in it from now on, or None."""
    text = text or ""
    for pattern in ONCE:
        found = pattern.search(text)
        if found:
            return ("once", target(found.group(1)))
    for pattern in MODE:
        found = pattern.search(text)
        if found:
            return ("mode", target(found.group(1)), bool(re.search(ALWAYS, text, re.IGNORECASE)))
    return None

MODES = ("english", "hinglish", "hindi")
LABELS = {"english": "English", "hinglish": "Hinglish", "hindi": "Hindi"}
_session = {"mode": None}


def mode():
    """'english' / 'hinglish' / 'hindi' when one was asked for (or the profile says hindi), else None: match the user."""
    if _session["mode"]:
        return _session["mode"]
    return "hindi" if (getattr(config, "LANGUAGE", "") or "").lower() == "hindi" else None


def set_mode(new_mode, save=False):
    """Use `new_mode` from now on. save: also keep it in the profile (settings.json), for every session."""
    if new_mode not in MODES:
        raise ValueError(new_mode)
    _session["mode"] = new_mode
    if save:
        from jarvis import settings_store

        settings_store.update({"LANGUAGE": new_mode})
        config.LANGUAGE = new_mode
    log.info("[language] replies in %s%s", LABELS[new_mode], " (saved in your profile)" if save else "")


def reset():
    """Forget the session's mode (tests; a new session)."""
    _session["mode"] = None


def lean():
    """The voice for a reply with no words of either language ("Hmm..."): 'hi' when the fixed lines are in Hindi or
    Hinglish (spoken by the Hindi voice), else 'en'."""
    from jarvis import persona

    return "hi" if persona.hinglish() else "en"


def display_script():
    script = (getattr(config, "DISPLAY_SCRIPT", "devanagari") or "devanagari").lower()
    return "roman" if script.startswith("rom") else "devanagari"


# ---------------------------------------------------------------- what the AI is told
DEVANAGARI = ("Write Hindi words in Devanagari and everyday English words (phone, file, meeting, app) in English "
              "letters, e.g. 'ठीक है, file save कर दी।' ")
NATURAL_HINDI = ("natural spoken Hindi, the way friends in a North Indian city talk: mostly Hindi words but not formal or "
                 "literary Hindi (मदद not सहायता, शायद not संभवतः, ज़रूरी not अनिवार्य), keeping the English words "
                 "people really use. ")


def ai_rule(brief=False):
    """The language part of the AI's system prompt, for the current mode. brief: the routing call's short version."""
    current = mode()
    if current == "english":
        return "Reply in English only, even if the user speaks Hindi or Hinglish. "
    if current == "hindi":
        if brief:
            return "Reply in natural spoken Hindi (not formal), in Devanagari. "
        return "Reply in " + NATURAL_HINDI + "Even if the user speaks English or Hinglish, answer in Hindi. " + DEVANAGARI
    if current == "hinglish":
        if brief:
            return "Reply in Hinglish: Hindi words in Devanagari. "
        return "Reply in Hinglish (Hindi mixed with English), even if the user writes in English. " + DEVANAGARI
    if brief:
        return "Match their language (English, or Hinglish: Hindi words in Devanagari). "
    return ("Match the user's language: English question -> English answer; Hinglish or Hindi -> Hinglish. In "
            "Hinglish: " + DEVANAGARI)


def wants_hinglish():
    """Hinglish replies: asked for this session, or the setting is Hinglish and no other language was asked for."""
    current = mode()
    return current == "hinglish" or (current is None and (getattr(config, "LANGUAGE", "") or "").lower() == "hinglish")


def closing_rule(nickname=""):
    """The very last lines of the chat prompt: a short, strong Hinglish reminder ('' unless replies are Hinglish).
    Last, because the AI follows what it read last, and it slid back into English for 'explain photosynthesis'."""
    if not wants_hinglish():
        return ""
    who = nickname or "the user"
    return (f"\nLANGUAGE, most important, overrides the language rules above: reply in Hinglish, in Roman script "
            f"(English letters only, no Devanagari), mixing Hindi and English the way {who} talks, e.g. 'Haan, "
            f"photosynthesis mein plants sunlight se apna khana banate hain.' Even if {who} asks in English.")


def translate_prompt(target):
    """System prompt for saying the last answer again in another language: the same meaning, nothing summed up."""
    if target == "hindi":
        how = "into " + NATURAL_HINDI + DEVANAGARI
    elif target == "hinglish":
        how = "into Hinglish (Hindi mixed with English). " + DEVANAGARI
    else:
        how = "into plain, natural English. "
    return ("Translate the assistant's message below " + how + "Keep every point, the meaning, the tone and the way "
            "it addresses the user (tu/tum/aap) exactly; don't summarise, shorten, add or explain anything. Reply "
            "with the translation only, as plain spoken text.")


# ---------------------------------------------------------------- fixed skill replies, in Hindi mode
_DAYS = {"Monday": "सोमवार", "Tuesday": "मंगलवार", "Wednesday": "बुधवार", "Thursday": "गुरुवार", "Friday": "शुक्रवार",
         "Saturday": "शनिवार", "Sunday": "रविवार"}
_MONTHS = {"January": "जनवरी", "February": "फ़रवरी", "March": "मार्च", "April": "अप्रैल", "May": "मई", "June": "जून",
           "July": "जुलाई", "August": "अगस्त", "September": "सितंबर", "October": "अक्टूबर", "November": "नवंबर",
           "December": "दिसंबर"}
_OPENING = re.compile(r"^Opening (?:the )?(.+?)\.$")
_CLOCK = re.compile(r"^It's (\d{1,2}):(\d{2}) (AM|PM)\.$")
_DATE = re.compile(r"^Today is (\w+), (\d{1,2}) (\w+) (\d{4})\.$")


def part_of_day(hour24):
    if 4 <= hour24 < 12:
        return "सुबह"
    if 12 <= hour24 < 16:
        return "दोपहर"
    if 16 <= hour24 < 20:
        return "शाम"
    return "रात"


def localize(text):
    """A fixed English skill reply in Hindi, when replies are in Hindi ("Opening Notepad." -> "Notepad खोल रहा हूँ।");
    anything else, or another mode, unchanged."""
    if mode() != "hindi" or not text:
        return text
    found = _OPENING.match(text)
    if found:
        from jarvis import persona

        what = found.group(1).replace(" and ", " और ")
        return f"{what} खोल {'रही' if persona.voice_is_female() else 'रहा'} हूँ।"
    found = _CLOCK.match(text)
    if found:
        hour, minute, half = int(found.group(1)), found.group(2), found.group(3)
        hour24 = hour % 12 + (12 if half == "PM" else 0)
        when = f"{hour}:{minute}" if minute != "00" else str(hour)
        return f"अभी {part_of_day(hour24)} के {when} बजे हैं।"
    found = _DATE.match(text)
    if found and found.group(1) in _DAYS and found.group(3) in _MONTHS:
        day, number, month, year = found.groups()
        return f"आज {_DAYS[day]}, {number} {_MONTHS[month]} {year} है।"
    return text

