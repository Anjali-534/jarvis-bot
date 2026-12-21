"""You stay in control of what Jarvis learns (jarvis.learning): see it, forget it, pause it, reset it, teach it your
words, and (opt-in) let it write in your style."""
import logging
import re

from jarvis import hinglish as hi, learning, my_words, persona, profile
from jarvis.router import skill

log = logging.getLogger(__name__)


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


@skill("what you learned",
       r"\bwhat (?:have|did) you learn(?:ed|t)? about me\b", r"\bwhat do you learn(?:ed|t)? (?:about|from) me\b",
       r"\b(?:tune|tumne|aapne)\s+mere\s+(?:baare|bare)\s+(?:mein|me)\s+kya\s+(?:seekha|sikha|seekhi)\b",
       r"\bkya\s+(?:seekha|sikha)\s+(?:mere|mujhse)\b", r"\bwhat have you learned\b",
       category="memory", help=["what have you learned about me", "tune mere baare mein kya seekha"])
def what_you_learned(ctx, command, match):
    found = learning.items()
    for item in found:
        log.info("  [learned %s] %s%s", item["type"], item["text"], "  (pinned)" if item["pinned"] else "")
    if learning.paused():
        return learning.summary(persona.hinglish()) + hl(" (Seekhna abhi band hai.)", " (Learning is paused.)")
    return learning.summary(persona.hinglish())


@skill("forget learned", rf"{hi.LEAD}(?:ye|yeh|wo|woh)\s+mat\s+yaad\s+rakh\w*$",
       r"^(?:please\s+)?(?:don'?t|do not)\s+(?:learn|remember)\s+(?:that|this)$",
       category="memory", help=["ye mat yaad rakh", "don't learn that"])
def forget_learned(ctx, command, match):
    """("forget that" is the memory skill's: it forgets what was just learned first.)"""
    text = learning.forget_last()
    if text is None:
        return hl("Abhi maine kuch naya nahi seekha tha.", "I hadn't just learned anything.")
    return hl(f"Theek hai, bhool gaya: {text}", f"Okay, forgotten: {text}")


@skill("pause learning", r"^(?:please\s+)?(?:pause|stop|turn off|disable)\s+learning$",
       rf"{hi.LEAD}(?:learning|seekhna)\s+(?:band|bandh|ruk\w*|off){hi.KAR}$",
       category="memory", help=["pause learning", "learning band kar"])
def pause_learning(ctx, command, match):
    learning.set_paused(True)
    return hl("Theek hai, ab kuch nahi seekhunga. 'Learning chalu kar' bolna jab chaho.",
              "Okay, I've stopped learning. Say 'resume learning' whenever you like.")


@skill("resume learning", r"^(?:please\s+)?(?:resume|restart|start|turn on|enable)\s+learning$",
       rf"{hi.LEAD}(?:learning|seekhna)\s+(?:chalu|shuru|on|wapas\s+chalu){hi.KAR}$",
       category="memory", help=["resume learning", "learning chalu kar"])
def resume_learning(ctx, command, match):
    learning.set_paused(False)
    return hl("Seekhna phir se chalu.", "Learning is back on.")


@skill("reset learning", r"^(?:please\s+)?(?:reset|forget|erase|delete|clear)\s+(?:everything|all)\s+(?:you(?:'ve)?\s+)?"
                         r"(?:have\s+)?learn(?:ed|t)(?:\s+about\s+me)?$",
       rf"{hi.LEAD}(?:jo\s+)?(?:sab|sabkuch|sab\s+kuch)\s+(?:jo\s+)?(?:seekha|sikha)\s+(?:hai\s+)?(?:wo\s+)?(?:bhool|bhul|mita|delete)\w*"
       rf"(?:\s+(?:ja|jao|do|de))?$",
       category="memory", help=["reset everything you learned"], risky=True, confirms=True)
def reset_learning(ctx, command, match):
    if not ctx.confirm(hl("Jo kuch bhi maine khud seekha hai, sab mita doon? (Jo tumne 'yaad rakhna' bola, wo rahega.)",
                          "Erase everything I learned on my own? (What you asked me to remember stays.)")):
        return hl("Theek hai, kuch nahi mitaya.", "Okay, nothing erased.")
    learning.reset()
    return hl("Ho gaya, sab bhool gaya jo seekha tha.", "Done. Everything I learned is gone.")


@skill("export learning", r"\b(?:export|save|download|back ?up)\s+(?:everything\s+)?(?:what\s+)?you(?:'ve)?\s+(?:have\s+)?"
                          r"learn(?:ed|t)(?:\s+about\s+me)?\b",
       category="memory", help=["export what you learned"])
def export_learning(ctx, command, match):
    path = learning.export()
    return hl(f"Documents mein save kar diya: {path.name}.", f"Saved it in Documents: {path.name}.")


# ---------------------------------------------------------------- your words
TEACH = [
    re.compile(r"^(?:jab\s+main\s+)?['\"]?(?P<phrase>.{2,40}?)['\"]?\s+(?:bolun|bolu|bolti\s+hoon|bolta\s+hoon|kahun)\s+"
               r"(?:to|toh)\s+(?:uska\s+matlab\s+)?(?P<value>.+?)(?:\s+(?:samajhna|samjhna|samjho|hai|h))?$"),
    re.compile(r"^(?:when\s+i\s+say|by)\s+['\"]?(?P<phrase>.{2,40}?)['\"]?\s*,?\s+i\s+mean\s+(?P<value>.+)$"),
    re.compile(r"^['\"]?(?P<phrase>[^?]{2,40}?)['\"]?\s+(?:ka\s+matlab|matlab)\s+(?P<value>(?!kya\b)[^?]+?)\s+(?:hai|h)$"),
    re.compile(r"^['\"]?(?P<phrase>[^?]{2,40}?)['\"]?\s+(?:ka\s+matlab|matlab|means)\s+"
               r"(?P<value>(?!kya\b)[^?]*\b(?:folder|file|project)[^?]*)$"),
]


@skill("teach word", *[p.pattern for p in TEACH], category="memory",
       help=["jab main office folder bolun to D:\\Work samajhna", "when I say mummy I mean Mummy Ji",
                                           "galat, acme matlab mera project folder"])
def teach_word(ctx, command, match):
    original = ctx.state.get("original") or command
    found = match.re.search(original) if original.lower() == command else None
    phrase = (found or match).group("phrase").strip(" '\"")
    value = (found or match).group("value").strip(" '\".")
    if not phrase or not value or phrase.lower() in my_words.NOT_A_WORD:
        return None
    return my_words.teach(ctx, phrase, value)[1]


# ---------------------------------------------------------------- writing style (opt-in)
OFF = ("Mere style mein likhne ke liye pehle Settings > Learned mein 'Learn my writing style' on karo. Main sirf tumhare "
       "bheje hue messages se ek chhota sa style summary banata hoon, messages save nahi karta.",
       "To write in your style, turn on 'Learn my writing style' in Settings > Learned first. I only keep a short "
       "summary of how you write, never the messages.")


@skill("update writing style", r"^(?:please\s+)?(?:learn|update|refresh)\s+my\s+writing\s+style$",
       rf"{hi.LEAD}(?:mera|meri)\s+(?:likhne\s+ka\s+)?(?:style|tareeka|tarika)\s+(?:seekh|sikh|update)\w*{hi.KAR}$",
       category="memory", help=["update my writing style"])
def update_writing_style(ctx, command, match):
    if not profile.switch("LEARN_WRITING_STYLE"):
        return hl(*OFF)
    summary = learning.update_writing_style()
    if not summary:
        return hl("Abhi itne messages nahi mile. Gmail connect karo, ya Jarvis se kuch WhatsApp bhejo, phir bolna.",
                  "I don't have enough of your messages yet. Connect Gmail, or send a few WhatsApps through me.")
    return hl(f"Samajh gaya tumhara style: {summary}", f"Got your style: {summary}")


DRAFT_PROMPT = ("Write a short WhatsApp reply FROM the user to the message below. Write it the way the user writes: "
                "{style} Reply with the message text only, no quotes, no explanation.")


@skill("reply in my style",
       r"^(?:please\s+)?(?:reply|write back|answer)\s+(?:to\s+)?(.+?)\s+in\s+my\s+style(?:\s+on\s+whatsapp)?$",
       rf"{hi.LEAD}(.+?)\s+ko\s+(?:mere|meri)\s+(?:style|tarah|andaaz)\s+(?:mein|me)\s+(?:reply|jawab)\s+(?:likh|bhej|de)\w*"
       rf"(?:\s+(?:do|de|dena))?$",
       category="whatsapp", help=["Riya ko mere style mein reply likh", "reply to Riya in my style"], risky=True,
       confirms=True)
def reply_in_my_style(ctx, command, match):
    from jarvis import wa_desktop
    from jarvis.skills import ai, whatsapp

    if not profile.switch("LEARN_WRITING_STYLE"):
        return hl(*OFF)
    style = learning.writing_style()
    if not style:
        return hl("Pehle 'update my writing style' bolo, taaki main tumhara style seekh loon.",
                  "Say 'update my writing style' first, so I know how you write.")
    contact = re.sub(r"^(?:my|to)\s+", "", match.group(1).strip())
    found = whatsapp.find_number(contact)

    def attempt():
        opened = whatsapp.desktop_chat(ctx, found[0] if found else contact, found[1] if found else None)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        incoming = [text for direction, text in session.messages() if direction == "in"]
        if not incoming:
            return hl(f"{chat} ka koi message nahi dikh raha jiska reply karun.", f"I can't see a message from {chat}.")
        status, draft = ai.complete(DRAFT_PROMPT.format(style=style), [], incoming[-1], max_tokens=120)
        draft = (draft or "").strip().strip('"') if status < 400 else ""
        if not draft:
            return hl("Reply likh nahi paya, AI se jawab nahi aaya.", "I couldn't draft it; the AI didn't answer.")
        return whatsapp.deliver(ctx, session, chat, draft)

    try:
        return whatsapp.with_focus_retry(ctx, attempt)
    except wa_desktop.WhatsAppError as exc:
        return str(exc)
