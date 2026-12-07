"""Friend mode: just listening, the mood journal (off unless turned on), the weekly mood summary, and rare check-ins.

    "bas sun le" / "just listen" / "mujhe vent karna hai ..."   -> listening mode: short reflections, no advice
    "bas ho gaya" / "I'm done" (while listening)                -> back to normal
    "mera mood kaisa raha is hafte?" / "how was my mood"       -> the week from the journal (if it's on)
    "delete my mood history"                                     -> wipes the journal (asks first)
    "mood journal on" / "mood journal band karo"                 -> the switch (Settings > Wellbeing too)
    "mood note: ..." / "aaj ka note: ..."                        -> today's one-line note (journal on only)
    "I'm fine" / "theek hoon"                                    -> no check-in today
    "chhodo" / "not now" after a check-in                        -> that topic isn't brought up again for a week

How the replies themselves change with the mood (slower voice, no jokes, validate first, celebrate) is in
jarvis.mood; the limits and the journal are in jarvis.wellbeing.
"""
import re
import time

import config
from jarvis import mood, persona, wellbeing
from jarvis.router import skill

CHECK_IN_ANSWER_SECONDS = 120   # "chhodo" / "I'm fine" counts as the answer to a check-in for this long
CHECK_IN_AFTER = 30 * 60        # a check-in comes at least this long after the low moment


def _hi():
    return persona.hinglish()


def _forms():
    return persona._verb_forms()


# ---------------------------------------------------------------- listening mode
_VENT = (r"^(?:(?:yaar|please|jarvis)\s+)*(?:(?:bas|sirf|just)\s+sun\s+(?:le|lo|na|lena|lijiye)|"
         r"sun\s+(?:le|lo|na)(?=\s*(?:yaar|please)?\s*$)|"
         r"(?:mujhe|mujhko)\s+(?:bas\s+|thoda\s+)?vent\s+karna\s+(?:hai|h)|(?:i\s+)?(?:just\s+)?(?:need|want)\s+to\s+vent|"
         r"(?:can\s+you\s+|could\s+you\s+)?just\s+listen(?:\s+to\s+me)?|(?:bas|sirf)\s+(?:suno|sunna|sun)(?=\s*$))"
         r"\b[\s,.:;!?…-]*(.*)$")


@skill("just listen", _VENT, category="general",
       help=["bas sun le", "mujhe vent karna hai", "just listen"])
def just_listen(ctx, command, match):
    """Listening mode: Jarvis reflects what was said in a sentence or two, no advice, until "bas ho gaya" or ten
    quiet minutes. Whatever came after "vent karna hai ..." is answered right away."""
    mood.start_listening(ctx)
    rest = (match.group(1) or "").strip()
    if len(rest.split()) >= 3 and config.AI_API_KEY:
        from jarvis.skills import ai

        return ai.ai(ctx, rest)
    forms = _forms()
    return (f"Haan, bolo. Main sun rah{forms['a']} hoon, beech mein advice nahi dun{forms['ga']}." if _hi() else
            "Sure, go ahead. I'm listening, no advice unless you ask.")


_DONE_VENTING = (r"^(?:(?:bas|ok|okay|accha|achha)\s+)*(?:ho\s+gaya|itna\s+hi(?:\s+tha)?|ab\s+(?:theek|thik|better)\s+"
                 r"(?:hoon|hu|hun|lag\s+raha\s+hai)|i'?m\s+done(?:\s+venting)?|that'?s\s+(?:all|it)|thanks?\s+for\s+"
                 r"listening|sunne\s+ke\s+liye\s+(?:thanks|shukriya))[.!]?$")


@skill("done venting", _DONE_VENTING, category="general")
def done_venting(ctx, command, match):
    if not mood.listening_mode(ctx):
        return None  # "ho gaya" means something else outside listening mode
    mood.stop_listening(ctx)
    return ("Accha kiya jo bol diya. Jab bhi baat karni ho, bata dena." if _hi() else
            "I'm glad you got it out. Whenever you want to talk, I'm here.")


# ---------------------------------------------------------------- the journal
@skill("mood summary", r"\bmera\s+mood\s+(?:kaisa|kesa)\s+(?:raha|tha|rha)\b", r"\bhow\s+(?:was|has\s+been)\s+my\s+mood\b",
       r"\b(?:weekly\s+)?mood\s+(?:summary|report)\b", r"\bmy\s+mood\s+this\s+week\b",
       category="general", help=["mera mood kaisa raha is hafte?", "how was my mood this week"])
def mood_summary(ctx, command, match):
    hinglish = _hi() or bool(re.search(r"\b(?:mera|kaisa|hafte)\b", command))
    return wellbeing.week_summary(hinglish)


@skill("delete mood history", r"\b(?:delete|clear|erase|wipe|remove|reset)\s+(?:all\s+)?(?:of\s+)?(?:my\s+)?mood\s+"
       r"(?:history|journal|data|log)\b", r"\bmood\s+(?:history|journal|data)\s+(?:delete|mita|hata|clear|saaf)\w*",
       category="general", confirms=True, help="delete my mood history")
def delete_mood_history(ctx, command, match):
    days = len(wellbeing.journal())
    if not days:
        wellbeing.delete_history()
        return "Mood history pehle se khaali hai." if _hi() else "There's no mood history to delete."
    ask = (f"Mood journal ke {days} din mita doon? Ye wapas nahi aayenge." if _hi() else
           f"Delete {days} day{'s' if days != 1 else ''} of mood history? This can't be undone.")
    if not ctx.confirm(ask):
        return "Theek hai, kuch nahi mitaya." if _hi() else "Okay, nothing deleted."
    wellbeing.delete_history()
    return "Mood history mita di." if _hi() else "Your mood history is deleted."


_JOURNAL_SWITCH = (r"\b(?:turn\s+)?(?P<v1>on|off|enable|disable|start|stop)\s+(?:the\s+|my\s+)?mood\s+journal\b",
                   r"\bmood\s+journal\s+(?P<v2>on|off|chalu|shuru|band|start|stop|enable|disable)\b")


@skill("mood journal switch", *_JOURNAL_SWITCH, category="general", help=["mood journal on", "mood journal band karo"])
def mood_journal_switch(ctx, command, match):
    word = (match.groupdict().get("v1") or match.groupdict().get("v2") or "").lower()
    on = word in ("on", "enable", "start", "chalu", "shuru")
    from jarvis import settings_store

    settings_store.update({"MOOD_JOURNAL": on})
    config.MOOD_JOURNAL = on
    if on:
        return ("Mood journal on. Roz sirf taareekh aur ek mood likha jaayega, isi laptop par. \"Delete my mood history\" "
                "se sab mit jaata hai." if _hi() else
                "Mood journal on. Each day I keep just the date and one mood word, on this laptop only. "
                "Say \"delete my mood history\" to wipe it.")
    return ("Mood journal band. Jo pehle likha hai woh rahega, mitana ho toh \"delete my mood history\" bolo." if _hi()
            else "Mood journal off. What's already there stays; say \"delete my mood history\" to wipe it.")


@skill("mood note", r"^(?:mood\s+note|journal\s+note|aaj\s+ka\s+note|journal\s+(?:mein|me)\s+likh\w*)\s*:?\s+(.+)$",
       category="general", help="mood note: interview went well")
def mood_note(ctx, command, match):
    original = ctx.state.get("original") or command
    text = original[match.start(1):] if len(original) == len(command) else match.group(1)
    if not wellbeing.add_note(text):
        return ("Mood journal band hai. \"Mood journal on\" bolo, phir note likh sakte hain." if _hi() else
                "The mood journal is off. Say \"mood journal on\" first.")
    return "Likh liya." if _hi() else "Noted in your journal."


# ---------------------------------------------------------------- check-ins
_FINE = (r"^(?:i'?m|i\s+am|main|mai|mein)\s+(?:(?:totally|bilkul|ekdum)\s+)?(?:fine|ok|okay|theek|thik|good|alright|"
         r"better)(?:\s+(?:hoon|hu|hun|hai|now|ab))?[.!]?$", r"^(?:sab\s+)?(?:theek|thik)\s+(?:hai|hoon|hu)[.!]?$",
         r"^(?:all\s+good|i'?m\s+fine\s+now|don'?t\s+worry)[.!]?$")


@skill("i'm fine", *_FINE, category="general")
def im_fine(ctx, command, match):
    """No check-in today once the user says they're fine. Only answers if a check-in was just asked; otherwise the
    note is taken and the usual reply (greetings, the AI) still comes."""
    wellbeing.said_fine()
    if _pending_check_in(ctx, pop=True):
        return "Accha, good. Kuch chahiye toh bata dena." if _hi() else "Good to hear. Tell me if you need anything."
    return None


_BRUSH_OFF = (r"^(?:(?:abhi|please|yaar)\s+)?(?:chhodo|chodo|chhod\s+do|chod\s+do|rehne\s+do|rehne\s+de|rahne\s+do|"
              r"not\s+now|baad\s+mein|baad\s+me|leave\s+it|drop\s+it|i\s+don'?t\s+want\s+to\s+talk(?:\s+about\s+it)?|"
              r"baat\s+nahi\s+karni|is\s+baare\s+mein\s+baat\s+nahi)\b")


@skill("brush off check-in", _BRUSH_OFF, category="general")
def brush_off(ctx, command, match):
    topic = _pending_check_in(ctx, pop=True)
    if not topic:
        return None  # "rehne do" for something else
    wellbeing.drop_topic(topic)
    return "Theek hai." if _hi() else "Okay."


def _pending_check_in(ctx, pop=False):
    pending = ctx.state.get("check_in")
    if not pending or time.monotonic() - pending[1] > CHECK_IN_ANSWER_SECONDS:
        ctx.state.pop("check_in", None)
        return None
    if pop:
        ctx.state.pop("check_in", None)
    return pending[0]


CHECK_IN_LINES = {
    "hi": "Waise, pehle thoda {word} lag raha tha. Ab kaisa lag raha hai?",
    "en": "By the way, earlier you seemed a bit {word}. How are you feeling now?",
}
CHECK_IN_WORDS = {"hi": {"tired": "thakaan wala", "stressed": "stress", "anxious": "pareshaani wala", "sad": "low",
                         "angry": "gussa", "lonely": "akelapan"},
                  "en": {"tired": "tired", "stressed": "stressed", "anxious": "anxious", "sad": "low",
                         "angry": "upset", "lonely": "lonely"}}


def check_in_line(ctx):
    """A gentle "how are you now?" after a low moment earlier this session: at most once a day, at least half an
    hour later, never after "I'm fine", never about a topic that was brushed off, and only if check-ins are on.
    Returns "" when it's not the time. Called on a plain greeting or an empty "Hey Jarvis"."""
    state = (ctx.state.get("mood") or {})
    low_at = state.get("low_at")
    topics = state.get("low_today") or set()
    if not low_at or not topics or time.monotonic() - low_at < CHECK_IN_AFTER:
        return ""
    now = mood.current(ctx)
    if now is not None and now.low and now.source == "words":
        return ""  # still low right now: the reply itself already takes care of it
    topic = sorted(topics)[0]
    if not wellbeing.check_in_due(topic):
        return ""
    wellbeing.mark_checked_in()
    state.pop("low_at", None)
    ctx.state["check_in"] = (topic, time.monotonic())
    lang = "hi" if _hi() else "en"
    return CHECK_IN_LINES[lang].format(word=CHECK_IN_WORDS[lang].get(topic, "low"))


REAL_PEOPLE = {
    "hi": ("Ek baat bolun? Kuch dinon se mann bhaari lag raha hai. Kisi apne se, dost ya family se, baat karke dekho. "
           "Aur zyada mushkil lage toh Tele-MANAS 14416 pe free mein baat kar sakte ho."),
    "en": ("Can I say something? The last few days seem to have been heavy. It might help to talk to a friend or "
           "someone in your family. And if it gets hard, Tele-MANAS on 14416 is free to call."),
}


def real_people_line(ctx):
    """After several heavy days: one gentle nudge toward real people (and real help), at most once a week."""
    if not wellbeing.needs_real_help_nudge():
        return ""
    wellbeing.mark_encouraged()
    return REAL_PEOPLE["hi" if _hi() else "en"]
