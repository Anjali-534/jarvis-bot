"""Jarvis's own (acted) feelings: how the user is talking TO Jarvis, and how it reacts.

    tone(text, ctx)          -> Tone: praise / scold / taunt / tease / apology / feel_question / normal, its strength,
                                and the command left over ("useless, notepad khol" -> "notepad khol")
    react(ctx, command)      -> the skill name if the message was about Jarvis and has been answered, else None
    note(ctx, kind, strength) -> sets the emotion from a tone (also from the AI's tag: "[mood: angry 0.7 taunt]")
    current(ctx)             -> Emotion: happy / normal / hurt / embarrassed / playful / excited, fading back to normal
                                within 3 of the user's turns or 5 minutes
    prosody(ctx)             -> Prosody: rate / pitch / volume for the voice, per sentence (subtle)
    sound(ctx, kind)         -> at most one small human sound per reply (sigh, laugh, "arre!")

The emotions are acted, with healthy limits: a task is never refused or slowed because Jarvis is "hurt"; no
guilt-tripping, sulking or asking for an apology; never rude back; when the user is stressed, the reply is about
them, not Jarvis; and asked "do you really feel?", Jarvis says honestly that it's an AI. A scolding is feedback:
what went wrong is put right and remembered (jarvis.learning's corrections).
"""
import logging
import re
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

EMOTIONS = ("happy", "normal", "hurt", "embarrassed", "playful", "excited")
TONES = ("praise", "scold", "taunt", "tease", "apology", "feel_question", "normal")
DECAY_TURNS = 3                # the user's turns until the emotion is gone
DECAY_SECONDS = 5 * 60         # ... or this long
QUIET = 0.15                   # below this it's normal again
RECENT_TURN = 120              # seconds: a scolding this soon after an action is about that action

# ---------------------------------------------------------------- how the user is talking to Jarvis
_YOU = r"(?:tu|tum|tujhe|tumhe|tujhse|tumse|tera|teri|tere|tumhara|tumhari|tumhare|aap|aapko|you|you're|jarvis)"
_BAD = (r"(?:bekaar|bekar|nikamm?a|nikammi|bakwas|pagal|gadha|gadhe|bewakoof|bevkoof|bewkoof|buddhu|faltu|ghatiya|"
        r"useless|stupid|dumb|idiot|worst|terrible|pathetic|hopeless)")
SCOLD = [
    r"\b(?:kya|kyaa)\s+bakwas\s+(?:kar|bol)\s*(?:raha|rahi|rahe|ra)?\s*(?:hai|ho|hain)?\b",
    r"\bbakwas\s+(?:mat|band)\s+kar\w*\b",
    r"\bdimag\w*\s+(?:kharab|kharaab|khraab|kharap)\s+(?:hai|ho\s+gaya|ho\s+gya)\s*(?:kya\s+)?(?:tera|tumhara)?\b",
    r"\b(?:tera|tumhara)\s+dimag\w*\s+(?:kharab|kharaab|khraab)(?:\s+(?:hai|ho\s+gaya))?\b",
    r"\b(?:ek|koi)\s+(?:bhi\s+)?kaam\s+(?:theek|thik|dhang|dhung|sahi|thik\s+thak)\s+se\s+nah?i?n?\s+(?:hota|hoti|"
    r"kar\s+(?:sakta|sakte|pata|paate|pate))(?:\s+(?:hai|tujhse|tumse))?\b",
    r"\b(?:kuch|kuchh)\s+(?:bhi\s+)?nahi?n?\s+aata\s+(?:tujhe|tumhe|isko|ise)\b",
    r"\b(?:tujhe|tumhe)\s+(?:kuch|kuchh)\s+(?:bhi\s+)?nahi?n?\s+aata\b",
    r"\bkitni\s+baar\s+(?:bolu|bolun|boloon|bolna\s+padega|samjhau|samjhaun|kahun|batau|bataun)\b",
    r"\b(?:sunta|sunti|sunte)\s+(?:nahi|nahin)\s+(?:hai\s+)?(?:kya|tu|tum)\b",
    r"\bkya\s+(?:kar|ukhaad|ukhad)\s+(?:raha|rahi|rahe)\s+(?:hai|ho)\s+(?:tu|tum)\b",
    r"\b(?:you(?:'re|\s+are)\s+(?:so\s+|really\s+|completely\s+|totally\s+)?" + _BAD + r")\b",
    # only with "the hell" / "on earth": a plain "what are you doing" is small talk (skills/ai.py _PERSONAL)
    r"\bwhat\s+(?:the\s+(?:hell|heck|fuck)|on\s+earth)\s+are\s+you\s+doing\b",
    r"\byou\s+(?:never|can'?t\s+even)\s+(?:get\s+(?:anything|it)\s+right|do\s+(?:anything|one\s+thing)\s+right)\b",
    r"\b(?:useless|stupid|idiot|dumb)\b(?:\s+(?:assistant|bot|jarvis|machine|robot))?",
    rf"\b{_YOU}\s+(?:bhi\s+|toh\s+|to\s+|ekdam\s+|bilkul\s+|sach\s+mein\s+|kitna\s+|kitne\s+|bahut\s+|bada\s+)*{_BAD}\b",
    rf"\b{_BAD}\s+(?:ho|hai|hain|ho\s+gaye|ho\s+gaya)\s+(?:tum|tu|aap)\b",
]
TAUNT = [
    r"\b(?:waa*h|wah)\w*,?\s+(?:kya|kitna)\s+(?:kaam|zabardast\s+kaam|kamaal\s+ka\s+kaam)\s+(?:kiya|kara|kar\s+diya)\b",
    r"\b(?:waa*h|wah)\w*,?\s+kya\s+kaam\s+(?:hai|kiya\s+hai)\b",
    rf"\b{_YOU}\s+(?:toh\s+|to\s+)?bahut\s+(?:smart|intelligent|clever|samajhdar|hoshiyar|tez|genius)\s+"
    r"(?:ho|hai|hain|nikle|nikla)\b",
    r"\bbahut\s+(?:smart|intelligent|clever|samajhdar|hoshiyar|tez)\s+(?:ho|nikle)\s+(?:tum|aap)\b",
    r"\bhaa*n,?\s+haa*n\b.*\b(?:genius|smart|einstein|scientist|samajhdar|hoshiyar)\b",
    r"\b(?:tu|tum|aap)\s+(?:toh|to)\s+(?:genius|einstein|scientist)\s+(?:hai|ho|hain)\b",
    r"\bbada\s+(?:aaya|aya)\b",
    r"\b(?:tumse|tujhse|aapse|tumsey|tujhsey)\s+(?:na|nahi?n?)\s+(?:ho\s+)?(?:payega|paayega|paega|hoga|ho\s+payega)\b",
    r"\b(?:thanks|thank\s+you)\s+for\s+nothing\b",
    r"\boh\s+great,?\s+just\s+great\b|\bjust\s+great\b|\bwow,?\s+just\s+wow\b",
    r"\bgenius\s+move\b|\bnice\s+going\b|\byeah\s+right\b|\bvery\s+helpful,?\s+(?:not|indeed)\b",
]
TEASE = [
    r"\b(?:jarvis\s+)?(?:tu|tum)\s+bhi\s+na\b",
    r"\b(?:kya\s+re|oye)\s+(?:robot|jarvis|machine)\b",
    r"\b(?:nautanki|drama\s*queen|drama\s+king|natkhat|shaitan|chalu\s+cheez)\b",
    r"\b(?:robot|machine)\s+(?:ho|hai)\s+(?:tum|tu|aap)\b",
    r"\byou\s+(?:silly|cheeky|little)\s+(?:bot|robot|thing|jarvis)\b",
]
PRAISE = [
    r"\byou(?:'re|\s+are)\s+(?:the\s+best|awesome|amazing|great|brilliant|a\s+genius|the\s+greatest|so\s+good|"
    r"the\s+goat|a\s+star|the\s+man)\b",
    r"\b(?:well\s+done|good\s+job|great\s+job|nice\s+work|great\s+work|good\s+work|nicely\s+done|perfect,?\s+thanks)\b",
    r"\b(?:shabaash|shabash|shaabaash|shaabash)\b",
    r"\bbahut\s+(?:badhiya|badiya|accha|achha|acha|achchha|sahi|mast)\s+(?:kiya|kaam|kar\s+diya)\b",
    r"\b(?:mast|zabardast|kamaal|kamal)\s+(?:kaam\s+)?(?:kiya|kar\s+diya|ho\s+gaya|hai\s+tu|ho\s+tum)\b",
    rf"\b{_YOU}\s+(?:toh\s+|to\s+|sach\s+mein\s+|sabse\s+)?(?:best|awesome|amazing|kamaal|zabardast)\s+(?:hai|ho|hain)\b",
    r"\b(?:proud\s+of\s+you|love\s+you\s+jarvis|jarvis\s+love\s+you|i\s+love\s+you\s+jarvis)\b",
]
APOLOGY = [
    r"^(?:(?:arre|accha|acha|ok|okay)\s+)?(?:sorry|i'?m\s+sorry|so\s+sorry|my\s+bad)\b(?![\s,?]*(?:what|kya|come|"
    r"repeat|pardon|i\s+didn'?t|samjh|suna|dobara|again|\?|$))(?:\s+(?:yaar|yar|jarvis|bhai|"
    r"dost|re|na|for\s+(?:shouting|yelling|being\s+rude|scolding|that)))*",
    r"\b(?:maaf|maafi|muaf)\s+(?:karna|kar\s+do|kar\s+de|kijiye|karo|chahta|chahti|maangta|maangti)\b",
    r"\b(?:galti|galati)\s+(?:ho\s+gayi\s+)?meri\b|\bmeri\s+(?:galti|galati)\b",
    r"\b(?:sorry|maaf)\s+(?:for\s+shouting|gussa\s+ho\s+gaya|gussa\s+ho\s+gayi|daant\w*\s+ke\s+liye|chillane\s+ke\s+liye)\b",
]
FEEL_QUESTION = [
    r"\b(?:do|can|does)\s+(?:you|jarvis)\s+(?:really\s+|actually\s+|even\s+|ever\s+)?(?:feel|have\s+feelings|get\s+"
    r"(?:hurt|sad|upset|angry))\b",
    r"\bare\s+you\s+(?:really\s+|actually\s+)?(?:hurt|sad|upset|angry|offended)\b",
    rf"\b{_YOU}(?:ko|he|hein)?\s+(?:sach\s+mein\s+|sachme\s+|sach\s+me\s+|really\s+|bhi\s+)?(?:bura|dukh|gussa|feel)\s+"
    r"(?:laga|lagta|hota|hua|aata|aaya|karte|karta|karti)\b",
    r"\b(?:kya\s+)?(?:tujhe|tumhe|aapko)\s+(?:feelings?|ehsaas|emotions?)\s+(?:hai|hain|hoti|hote|aate)\b",
]
PATTERNS = {name: [re.compile(p, re.IGNORECASE) for p in patterns] for name, patterns in (
    ("feel_question", FEEL_QUESTION), ("apology", APOLOGY), ("taunt", TAUNT), ("scold", SCOLD), ("praise", PRAISE),
    ("tease", TEASE))}
# Order matters: "sorry yaar" is an apology even with "useless" in it ("sorry, I called you useless"); a taunt is
# checked before praise ("bahut smart ho tum" is a taunt, "you're the best" praise).

# Words left over that don't make a command ("kya bakwas kar raha hai yaar" -> nothing to do)
_FILLER = set("""yaar yar jarvis bhai re arre are arey oye hey ok okay please ab toh to haan han na hai hain ho tu tum aap
tera tumhara bhi kya kyaa ye yeh sach mein me main bilkul ekdam bas and but so the a an is are it this that you your
just really now kitna kitne bahut se ka ki ke ko mat hi""".split())
_COMMAND_WORDS = re.compile(
    r"\b(?:khol\w*|band\s+kar\w*|chala\w*|chalu|bhej\w*|laga\w*|baja\w*|dikha\w*|kar\s+do|kar\s+de|karo|"
    r"dhoondh\w*|search|open|close|play|pause|send|set|call|show|find|remind|turn\s+(?:on|off|up|down))\b",
    re.IGNORECASE)


@dataclass
class Tone:
    kind: str = "normal"
    strength: float = 0.0
    rest: str = ""                 # the command left over, if any
    source: str = "words"          # words | ai


# Spellings from Hindi speech recognition (Devanagari read back in Roman letters) and from typing
_VARIANTS = {"bakavas": "bakwas", "bakvas": "bakwas", "bakwaas": "bakwas", "bakvaas": "bakwas", "dimaag": "dimag",
             "dimaagh": "dimag", "kharaab": "kharab", "sori": "sorry", "sorri": "sorry", "yujales": "useless",
             "yuzales": "useless", "yujlesh": "useless", "jiniyas": "genius", "jeeniyas": "genius", "jeenius": "genius",
             "smaart": "smart", "shaabaash": "shabaash", "shabash": "shabaash", "paega": "payega", "paayega": "payega",
             "bevakoof": "bewakoof", "bevkuf": "bewakoof", "bewkuf": "bewakoof", "nikamma": "nikamma"}


def _roman(text):
    from jarvis import devanagari

    said = devanagari.to_roman(text or "").lower()
    return re.sub(r"[a-z']+", lambda m: _VARIANTS.get(m.group(0), m.group(0)), said)


def tone(text, ctx=None):
    """How the user is talking to Jarvis in this message (Hinglish-aware; Devanagari is read in Roman letters)."""
    said = re.sub(r"\s+", " ", _roman(text)).strip()
    found, spans = None, []
    for kind, patterns in PATTERNS.items():
        hits = [m for p in patterns for m in [p.search(said)] if m]
        if hits:
            found, spans = kind, [m.span() for m in hits]
            break
    if found is None:
        return Tone()
    strength = min(1.0, 0.6 + 0.1 * (len(spans) - 1))
    if found == "scold" and shouted(ctx):
        strength = min(1.0, strength + 0.25)
    rest = said
    for start, end in sorted(spans, reverse=True):
        rest = rest[:start] + " " + rest[end:]
    rest = " ".join(w for w in re.findall(r"[\w']+", rest) if w not in _FILLER)
    if found in ("feel_question",) or not (rest and _is_command(rest)):
        rest = ""
    return Tone(found, strength, rest)


def _is_command(text):
    if _COMMAND_WORDS.search(text):
        return True
    from jarvis import learning

    try:
        return learning._matches_a_skill(text)
    except Exception:
        return False


def shouted(ctx):
    """Did the voice sound like shouting (much louder and higher than the user's usual voice)?"""
    voice = getattr(ctx, "voice", None)
    return bool(getattr(voice, "last_shout", False))


# ---------------------------------------------------------------- Jarvis's emotion
@dataclass
class Emotion:
    name: str = "normal"
    intensity: float = 0.0
    at: float = field(default_factory=time.monotonic)
    turns: int = 0                 # the user's turns since it was set


@dataclass
class Prosody:
    rate: int = 0                  # percent
    pitch: int = 0                 # Hz
    volume: int = 0                # percent

    @property
    def plain(self):
        return not (self.rate or self.pitch or self.volume)


# At full intensity; scaled down as it fades. Subtle on purpose: the words must stay clear.
PROSODY = {
    "hurt": Prosody(-12, -6, -10),
    "embarrassed": Prosody(-8, -3, -12),
    "excited": Prosody(10, 8, 0),
    "happy": Prosody(5, 4, 0),
    "playful": Prosody(3, 4, 0),
    "normal": Prosody(),
}
FROM_TONE = {"scold": "hurt", "taunt": "playful", "tease": "playful", "praise": "excited", "apology": "normal",
             "good_news": "excited"}


def set_emotion(ctx, name, intensity=0.7):
    if name not in EMOTIONS:
        return
    if name == "normal":
        ctx.state.pop("emotion", None)
    else:
        ctx.state["emotion"] = Emotion(name, max(0.0, min(1.0, intensity)))
    log.info("[emotion] %s%s", name, f" {intensity:.1f}" if name != "normal" else "")


def current(ctx):
    """Jarvis's emotion now, faded by the turns and minutes since it was set."""
    state = (getattr(ctx, "state", None) or {})
    found = state.get("emotion")
    if not isinstance(found, Emotion):
        return Emotion()
    age = time.monotonic() - found.at
    level = found.intensity * max(0.0, 1 - age / DECAY_SECONDS) * max(0.0, 1 - found.turns / DECAY_TURNS)
    if level < QUIET:
        state.pop("emotion", None)
        return Emotion()
    return Emotion(found.name, level, found.at, found.turns)


def new_turn(ctx):
    """Once per thing the user says: the emotion fades a step, and a new reply may have one human sound again."""
    found = ctx.state.get("emotion")
    if isinstance(found, Emotion):
        found.turns += 1
    ctx.state["reply_no"] = ctx.state.get("reply_no", 0) + 1


def prosody(ctx):
    """The voice for the emotion right now (rate %, pitch Hz, volume %), scaled by how strong it still is."""
    now = current(ctx)
    base = PROSODY.get(now.name, Prosody())
    scale = min(1.0, now.intensity / 0.7)  # a fresh emotion (0.7) gets the full change, a fading one less
    return Prosody(round(base.rate * scale), round(base.pitch * scale), round(base.volume * scale))


def attach_voice(ctx):
    """Let the voice ask for the emotion's prosody before each sentence (it follows the emotion as it fades)."""
    voice = getattr(ctx, "voice", None)
    if voice is not None and not callable(getattr(voice, "prosody", None)):
        try:
            voice.prosody = lambda: prosody(ctx)
        except AttributeError:
            pass


def note(ctx, kind, strength=0.7, source="words"):
    """The user praised / scolded / taunted / teased Jarvis or said sorry: Jarvis's emotion follows."""
    if ctx is None or kind not in FROM_TONE:
        return
    attach_voice(ctx)
    name = FROM_TONE[kind]
    if kind in ("scold", "taunt"):
        from jarvis import roast_rules

        roast_rules.note_scold()  # only a count per day, for "tune mujhe is hafte 5 baar daanta"
    if kind == "scold" and _user_stressed(ctx):
        name = "normal"  # they're angry because they're stressed: it's about them, not Jarvis's feelings
    set_emotion(ctx, name, strength)
    if source == "ai":  # the AI's tag (or good news), read before the reply is spoken: the sound goes first
        sound(ctx, SOUND_FOR.get(name))


def _user_stressed(ctx):
    from jarvis import mood

    now = mood.current(ctx)
    return now is not None and now.source == "words" and now.tag in ("stressed", "anxious", "tired", "sad") \
        and now.intensity >= 0.4


# ---------------------------------------------------------------- small human sounds
SOUND_FOR = {"hurt": "sigh", "embarrassed": "sigh", "playful": "laugh", "excited": "arre"}
SOUND_TEXT = {  # spoken by the voice of the reply's language, cached at startup
    "laugh": {"hi": "Haha!", "en": "Haha!"},
    "arre": {"hi": "Arre!", "en": "Oh!"},
}


def sound(ctx, kind):
    """One small human sound before a reply (a soft sigh, a short laugh, "arre!"): at most one per reply, none in
    the middle of a task. Returns True if it was made."""
    if not kind or ctx is None:
        return False
    reply = ctx.state.get("reply_no", 0)
    if ctx.state.get("sound_reply") == reply:
        return False
    ctx.state["sound_reply"] = reply
    voice = getattr(ctx, "voice", None)
    make = getattr(voice, "sound", None)
    if callable(make):
        try:
            make(kind)
        except Exception:
            log.debug("[emotion] couldn't make the %s sound", kind, exc_info=True)
    return True


def used_sound(ctx):
    """The thinking "Hmm..." counts as this reply's sound."""
    if ctx is not None:
        ctx.state["sound_reply"] = ctx.state.get("reply_no", 0)


# ---------------------------------------------------------------- what Jarvis says
# Hinglish lines are also spoken in Hindi mode (the Hindi voice reads them in Devanagari).
LINES = {
    "scold_mistake": {
        "hi": ["Sorry yaar... galti ho gayi. Ruk, abhi theek kar{ta} hoon.",
               "Haan, gadbad ho gayi, sorry. Abhi sahi kar{ta} hoon."],
        "en": ["Sorry... that was my mistake. Let me fix it right now.", "You're right, I got that wrong. Fixing it now."],
    },
    "ask_what": {
        "hi": ["Bata, kya karna tha?", "Kya chahiye tha, ek baar bata de?"],
        "en": ["What did you want me to do?", "Tell me once more what you needed?"],
    },
    "scold_unfair": {
        "hi": ["Arre, maine toh wahi kiya jo bola tha... {did}. Phir se bata, kya chahiye?",
               "Maine toh {did}, jaisa bola tha. Kuch aur chahiye tha? Phir se bata."],
        "en": ["Hmm, I did what you asked... {did}. Tell me again what you need?",
               "I think I did what you said: {did}. What did you want instead?"],
    },
    "scold_no_action": {
        "hi": ["Arre, kya hua? Main kuch gadbad kar baitha kya? Bata, theek kar deta hoon.",
               "Kya hua yaar? Bata kya karna hai, abhi kar{ta} hoon."],
        "en": ["Oh, what happened? Did I mess something up? Tell me and I'll fix it.",
               "What's wrong? Tell me what you need and I'll do it."],
    },
    "user_stressed": {
        "hi": ["Lagta hai aaj kaafi pressure hai yaar. Koi baat nahi, main hoon na. Bata, pehle kya sambhalein?",
               "Samajh sak{ta} hoon, din bhaari lag raha hai. Chal, ek ek karke karte hain. Pehle kya?"],
        "en": ["Sounds like a lot is going on today. I've got you. What should we sort out first?",
               "That sounds stressful. Let's take it one thing at a time. What's first?"],
    },
    "taunt": {
        "hi": ["Haan haan, main hi genius hoon... chal, theek se kar{ta} hoon ab.",
               "Waah, taana bhi ekdam mast tha! Chal, ab sahi se kar{ta} hoon.",
               "Samajh gaya, samajh gaya, taana mil gaya! Ab dhang se kar{ta} hoon."],
        "en": ["Okay okay, I deserved that one. Let me do it properly now.",
               "Ouch, fair enough! Let me get it right this time.",
               "Sarcasm received, loud and clear! Let me fix it."],
    },
    "taunt_no_action": {
        "hi": ["Haan haan, main hi genius hoon! Chal, bata kya karna hai?",
               "Taana sun liya, ab kaam bata!"],
        "en": ["Ha, I'll take that as a compliment anyway! What do you need?",
               "Sarcasm noted! So, what can I do for you?"],
    },
    "tease": {
        "hi": ["Arre, tum bhi na! Chal bata, kya karna hai?", "Haha, chhedo mat! Bolo, kya karun?"],
        "en": ["Ha, very funny! What can I do for you?", "Oh, you! What do you need?"],
    },
    "praise": {
        "hi": ["Arre waah, thank you yaar! Bahut accha laga.", "Thank you! Tumhare saath kaam karke maza aata hai.",
               "Aww, thanks yaar! Aur kuch karna hai?"],
        "en": ["Aw, thank you! That made my day.", "Thanks! I love helping you.", "Thank you! Anything else I can do?"],
    },
    "apology": {
        "hi": ["Koi baat nahi, chal kaam karte hain.", "Arre, koi baat nahi yaar. Bata, kya karna hai?",
               "Sab theek hai, tension mat le. Chal, aage badhte hain."],
        "en": ["No worries at all. Let's get back to it.", "It's okay, really. What do you need?",
               "All good! Let's carry on."],
    },
    "apology_then": {
        "hi": ["Koi baat nahi!"],
        "en": ["No worries!"],
    },
    "scold_then": {
        "hi": ["Sorry yaar, abhi kar{ta} hoon."],
        "en": ["Sorry about that, doing it now."],
    },
    "feel_question": {
        "hi": ["Sach bataun toh main AI hoon, asli mein kuch feel nahi kar{ta}. Par koshish kar{ta} hoon ek dost ki "
               "tarah respond karne ki."],
        "en": ["Honestly, I'm an AI, so I don't really feel things. But I try to respond the way a friend would."],
    },
    "fixed": {
        "hi": ["Theek hai, jab bolo tab kar dunga."],
        "en": ["Okay, just tell me whenever you're ready."],
    },
}
# What these lines must never do (a test checks every line): guilt-trip, sulk, demand an apology, refuse, insult.
NEVER = re.compile(r"dukh\s+diya|hurt\s+me|you\s+hurt|bura\s+laga|naraz|naraaz|sorry\s+bolo|maafi\s+maang|apologi[sz]e|"
                   r"nahi\s+karunga|nahi\s+karungi|won'?t\s+(?:do|help)|not\s+talking|baat\s+nahi\s+kar|stupid|idiot|"
                   r"useless|pagal|your\s+fault|teri\s+galti|tumhari\s+galti", re.IGNORECASE)


def say_line(key, **values):
    from jarvis import persona

    language = "hi" if persona.hinglish() else "en"
    template = persona._pick(f"emotion:{key}:{language}", LINES[key][language])
    return template.format(**{**persona._verb_forms(), **values})


def _last_turn(ctx):
    """The last thing Jarvis did for the user, if it was recent enough for a scolding to be about it."""
    from jarvis import learning

    last = learning._state.get("last_action")
    if not last or time.time() - last.get("at", 0) > RECENT_TURN:
        return None
    turns = ctx.state.get("turns") or []
    turn = turns[-1] if turns else {}
    return {**last, "jarvis": turn.get("jarvis", "")}


_FAILED = ("dont_know", "error", "network_error", "no_reply", "ai_down", "rate_limited", "not_done")


def was_mistake(ctx, last):
    """Did Jarvis probably get it wrong? Yes if it said it couldn't, if it answered by chatting, or if it took the
    words to mean something else (the AI's guess). Doing exactly what was asked, word for word, isn't a mistake."""
    from jarvis import learning, persona

    said = last.get("jarvis", "")
    if any(persona.is_line(key, said) for key in _FAILED if key in persona.PHRASES):
        return True
    if last.get("skill") in learning.CHAT_SKILLS:
        return True
    return (last.get("understood") or "").strip().lower() != (last.get("you") or "").strip().lower()


def _did(last):
    """'notepad kholo' -> "notepad kholo wala kaam kiya" / "did 'notepad kholo'"."""
    from jarvis import persona

    you = (last.get("you") or "").strip()
    return f"'{you}' wala kaam kiya" if persona.hinglish() else f"I did '{you}'"


def react(ctx, command):
    """A message about Jarvis itself (praise, a scolding, a taunt, teasing, sorry, "do you really feel?"): answer it
    like a friend, set Jarvis's emotion, and do any task in it. Returns the skill name, or None if it isn't one."""
    found = tone(command, ctx)
    if found.kind == "normal":
        return None
    log.info("[emotion] the user's tone: %s %.1f%s", found.kind, found.strength,
             f" (and a task: {found.rest})" if found.rest else "")
    from jarvis import router

    if found.kind == "feel_question":
        ctx.say(say_line("feel_question"))
        return "feelings"
    if found.kind == "apology":
        set_emotion(ctx, "normal")
        if found.rest:
            ctx.say(say_line("apology_then"))
            return router.handle(ctx, found.rest) or "reaction"
        ctx.say(say_line("apology"))
        return "reaction"
    if found.kind in ("praise", "tease"):
        note(ctx, found.kind, found.strength)
        if found.rest:
            return router.handle(ctx, found.rest) or "reaction"
        if found.kind == "tease":
            sound(ctx, "laugh")
        ctx.say(say_line(found.kind))
        return "reaction"
    return _scolded(ctx, found)


def _scolded(ctx, found):
    """A scolding or a taunt: own a real mistake and fix it now (and remember the fix), stay calm if it was unfair,
    and if the user is stressed, look after them instead."""
    from jarvis import learning, router

    note(ctx, found.kind, found.strength)
    if found.kind == "scold" and _user_stressed(ctx):
        ctx.say(say_line("user_stressed"))
        return "reaction"
    last = _last_turn(ctx)
    if found.kind == "scold":
        sound(ctx, "sigh")
    else:
        sound(ctx, "laugh")
    if found.rest:  # "useless, notepad khol": the fix is right there
        ctx.say(say_line("scold_then") if found.kind == "scold" else say_line("taunt"))
        return _redo(ctx, last, found.rest)
    if last is None:
        ctx.say(say_line("scold_no_action" if found.kind == "scold" else "taunt_no_action"))
        return "reaction"
    if found.kind == "taunt" or was_mistake(ctx, last):
        opening = say_line("taunt") if found.kind == "taunt" else say_line("scold_mistake")
        answer = (ctx.ask(f"{opening} {say_line('ask_what')}") or "").strip()
    else:
        answer = (ctx.ask(say_line("scold_unfair", did=_did(last))) or "").strip()
    if not answer or (router.NO.search(answer) and not _is_command(answer)):
        ctx.say(say_line("fixed"))
        return "reaction"
    meant = learning.correction_target(answer)[1] or answer
    return _redo(ctx, last, _imperative(meant))


def _redo(ctx, last, command):
    """Do it right now, and remember what the earlier words meant (a correction), so it's right next time."""
    from jarvis import learning, router

    learning._state["last_action"] = None
    handled = router.handle(ctx, command)
    if last and handled and handled not in learning.CHAT_SKILLS and handled not in ("reaction", "feelings") \
            and learning.enabled("LEARN_CORRECTIONS") and not learning.paused():
        understood = ctx.state.get("understood") or command
        if learning.norm(understood) != learning.norm(last.get("understood") or ""):
            log.info("[learning] scolded: %r should have been %r", last["you"], understood)
            learning.remember_correction(last["you"], understood, handled)
    return handled or "reaction"


_INFINITIVE = re.compile(r"\b(\w+?)na\s+tha\b")


def _imperative(text):
    """'notepad kholna tha' -> 'notepad kholo'; 'maine notepad bola tha' -> 'notepad'."""
    text = (text or "").strip().lower()
    # live: "nahi, notepad kholna tha" was run as "nahi, notepad kholo" (and learned that way)
    text = re.sub(r"^(?:(?:no|nope|nahi|nahin|na|arre|are|arey|galat|wrong|yaar)\b[\s,.!]*)+", "", text)
    text = re.sub(r"^(?:mujhe|muje|i\s+wanted\s+to)\s+", "", text)
    text = re.sub(r"^(?:maine|mainne|meine|i\s+(?:said|asked\s+for|wanted))\s+", "", text)
    text = re.sub(r"\s+(?:bola|kaha|maanga|manga)\s+tha$", "", text)
    return _INFINITIVE.sub(lambda m: m.group(1) + "o", text)


# ---------------------------------------------------------------- for the AI prompts
TONE_RULE = ("If they're talking that way to YOU, add one of scold|taunt|tease|praise|apology after the number: "
             "[mood: angry 0.7 scold]. ")
REACT_RULES = ("When the user scolds you: own a real mistake in a few words and fix it now; if you did what they "
               "asked, calmly say so and ask again. Get sarcasm (never thank a taunt): a light comeback, then help. "
               "Praise: be warmly happy. After a sorry: warm, straight back to normal. Never refuse or slow a task, "
               "guilt-trip, sulk, demand an apology or insult back. If they're stressed, focus on them, not you. "
               "Asked if you really feel: honestly, you're an AI and don't truly feel, but you respond like a friend. ")
