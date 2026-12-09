"""How the user seems to feel, and how Jarvis should answer because of it.

Words first: the chat AI adds a short tag to the end of every reply, "[mood: tired 0.6]" (about 20 tokens, read in the
same call, Hinglish-aware), which is taken off before anything is spoken. The local voice-tone hint (jarvis.prosody)
only adds a "maybe" when their words say nothing; when the two disagree, the words win. A guess is never stated as a
fact: Jarvis asks gently instead.

    mood.take_tag(ctx, text)    -> the text without the tag (and remembers the mood)
    mood.current(ctx)           -> Mood or None (recent enough to matter)
    mood.style(ctx)             -> Style: how to answer right now (voice rate, length, jokes, what to do first)
    mood.STATIC_RULES           -> the tag rule and friend rules (the cached start of the chat prompts)
    mood.prompt_for(ctx, said)  -> this turn's extra words for the prompt ("" when there's nothing to add)

Nothing here is written to disk: the journal (jarvis.wellbeing) is separate and off unless the user turns it on.
"""
import re
import time
from dataclasses import dataclass, field

MOODS = ("happy", "excited", "calm", "tired", "stressed", "anxious", "sad", "angry", "lonely", "neutral")
LOW = {"tired", "stressed", "anxious", "sad", "angry", "lonely"}
GOOD = {"happy", "excited"}
FRESH_SECONDS = 20 * 60          # a mood older than this no longer shapes replies
STRONG = 0.5                     # intensity from which a mood changes how Jarvis talks

TAG = re.compile(r"\s*\[\s*mood\s*[:=]\s*([a-z]+)\s*(?:[,/ ]\s*(\d+(?:\.\d+)?|\.\d+))?\s*(?:[,/ ]\s*([a-z_]+))?"
                 r"\s*\]\s*", re.IGNORECASE)
# How the user is talking to Jarvis, after the number: "[mood: angry 0.7 scold]" (jarvis.emotion)
TONES = {"praise": "praise", "scold": "scold", "taunt": "taunt", "sarcasm": "taunt", "tease": "tease",
         "teasing": "tease", "apology": "apology", "sorry": "apology"}

# For the chat prompt (kept short: it's sent with every chat message)
TAG_RULE = ("Start every reply with one tag for how the USER seems to feel from their words (English or Hinglish): "
            "[mood: <happy|excited|calm|tired|stressed|anxious|sad|angry|lonely|neutral> <0-1>], e.g. "
            "[mood: tired 0.6]. Use [mood: neutral 0] when unclear. The tag is never spoken. ")


@dataclass
class Mood:
    tag: str
    intensity: float
    source: str = "words"          # words | voice (a voice-only guess is a "maybe")
    at: float = field(default_factory=time.monotonic)
    tone: str = ""                 # how they're talking to Jarvis: praise / scold / taunt / tease / apology

    @property
    def low(self):
        return self.tag in LOW

    @property
    def strong(self):
        return self.intensity >= STRONG


def parse(text):
    """'... [mood: sad 0.7]' -> ('...', Mood('sad', 0.7)); no tag -> (text, None). Unknown tags count as neutral."""
    found = None
    for match in TAG.finditer(text or ""):
        tag = match.group(1).lower()
        try:
            intensity = float(match.group(2)) if match.group(2) else 0.5
        except ValueError:
            intensity = 0.5
        if intensity > 1:  # "7": a 0-10 scale; anything bigger is noise
            intensity = intensity / 10 if intensity <= 10 else 0.5
        found = Mood(tag if tag in MOODS else "neutral", max(0.0, min(1.0, intensity)),
                     tone=TONES.get((match.group(3) or "").lower(), ""))
    return TAG.sub(" ", text or "").strip(), found


def take_tag(ctx, text):
    """Strip the mood tag from a sentence the AI wrote, remember the mood (and how the user is talking to Jarvis),
    and return what's left to speak."""
    clean, found = parse(text)
    if found is not None and ctx is not None:
        remember(ctx, found)
        if found.tone:
            from jarvis import emotion

            emotion.note(ctx, found.tone, max(found.intensity, 0.6), source="ai")
    return clean


def remember(ctx, mood):
    """The mood from the user's words (the AI's tag or the feeling skill). A voice hint never overwrites words."""
    state = ctx.state.setdefault("mood", {})
    before = state.get("now")
    fresh = before is not None and before.tag != "neutral" and time.monotonic() - before.at < FRESH_SECONDS
    if fresh and mood.tag == "neutral":
        return  # "nothing to tell" doesn't wipe out how they felt a few minutes ago (it fades with time instead)
    if fresh and mood.source == "voice" and before.source == "words":
        return  # the words said how they feel: the words win
    state["now"] = mood
    attach_voice(ctx)
    if mood.low and mood.strong and mood.source == "words":
        state["low_at"] = time.monotonic()           # for a check-in later (jarvis.skills.wellbeing)
        state.setdefault("low_today", set()).add(mood.tag)
    if mood.tag == "excited" and mood.strong and mood.source == "words" and not mood.tone:
        from jarvis import emotion  # good news: Jarvis is excited with them ("Arre!")

        emotion.note(ctx, "good_news", mood.intensity, source="ai")
    from jarvis import wellbeing

    wellbeing.note_mood(mood)  # the journal, only if the user turned it on


def current(ctx, max_age=FRESH_SECONDS):
    state = (getattr(ctx, "state", None) or {}).get("mood") or {}
    mood = state.get("now")
    if mood is None or time.monotonic() - mood.at > max_age:
        return None
    return mood


# ---------------------------------------------------------------- how to answer
@dataclass
class Style:
    rate_delta: int = 0            # percent added to the voice's speed (-10 = slower, softer)
    short: bool = False            # short sentences
    jokes: bool = True
    first: str = ""                # what to do before anything else ("validate", "celebrate", "calm")
    ask_vent_or_advice: bool = False
    quick_tasks: bool = False      # tired: do it, fewer questions
    prompt: str = ""


def style(ctx):
    mood = current(ctx)
    if listening_mode(ctx):
        return Style(-10, True, False, "reflect", False, False, LISTEN_PROMPT)
    if mood is None or mood.tag in ("neutral", "calm") or (not mood.strong and mood.source == "words"):
        return Style()
    if mood.source == "voice":  # only a guess from the voice: don't act on it, ask once
        return Style(prompt=VOICE_HINT_PROMPT.format(guess=mood.tag))
    if mood.tag in ("sad", "lonely"):
        return Style(-10, True, False, "validate", True, False, PROMPTS["sad"])
    if mood.tag in ("stressed", "anxious"):
        return Style(-10, True, False, "validate", True, False, PROMPTS["stressed"])
    if mood.tag == "tired":
        return Style(-5, True, False, "rest", False, True, PROMPTS["tired"])
    if mood.tag == "angry":
        return Style(-5, True, False, "calm", False, False, PROMPTS["angry"])
    if mood.tag in GOOD:
        return Style(0, False, True, "celebrate", False, False, PROMPTS["happy"])
    return Style()


PROMPTS = {
    "sad": ("The user seems sad or lonely. Be soft and warm: short sentences, no jokes. First acknowledge the feeling "
            "in their own words; then gently ask whether they want advice or just want to talk it out. "),
    "stressed": ("The user seems stressed or anxious. Be calm and steady: short sentences, no jokes. Acknowledge it "
                 "first; then ask whether they want help sorting it out or just want to vent. "),
    "tired": ("The user seems tired. Keep it short and easy; if they asked for something, just do it with as few "
              "questions as possible, and suggest some rest once. "),
    "angry": ("The user seems angry. Stay calm and kind; don't argue, don't lecture, don't take sides you can't "
              "know; acknowledge it and keep replies short. "),
    "happy": "The user seems happy or excited: share it and celebrate with them, warmly. ",
}
VOICE_HINT_PROMPT = ("The user's voice sounded a bit {guess}, but their words didn't say so: don't assume it. At most, "
                     "ask once, lightly, if they're okay; never state it as a fact. ")
LISTEN_PROMPT = ("The user asked you to just listen. Reply in one or two short sentences that reflect what they said "
                 "and how it feels (no advice, no solutions, no questions about fixing it) unless they ask what to do. ")
ADVICE_PROMPT = ("The user asked for advice. Be practical and honest, like a good friend: look at both sides "
                 "(including the other person's view), don't just agree, and end with one or two small next steps "
                 "they can actually take. ")
FRIEND_RULES = ("You are a caring friend, not a therapist: never diagnose. Never claim to be the only one who "
                "understands them, never make promises you can't keep, never invent facts, no flattery. If they've "
                "been struggling for a while, gently encourage talking to a friend, family or a professional. ")


# ---------------------------------------------------------------- listening mode ("bas sun le")
LISTEN_SECONDS = 10 * 60


def start_listening(ctx):
    ctx.state["listen_until"] = time.monotonic() + LISTEN_SECONDS
    attach_voice(ctx)


def stop_listening(ctx):
    ctx.state.pop("listen_until", None)


def listening_mode(ctx, extend=False):
    """Is listening mode on? extend=True (once per thing the user says) keeps it open for another ten minutes."""
    until = (getattr(ctx, "state", None) or {}).get("listen_until")
    if until and time.monotonic() < until:
        if extend:
            ctx.state["listen_until"] = time.monotonic() + LISTEN_SECONDS
        return True
    if until:
        ctx.state.pop("listen_until", None)
    return False


ADVICE_ASKED = re.compile(r"\b(?:kya karun|kya karoon|kya karu|what should i do|what do i do|advice|salah|suggest|"
                          r"tu batao|tum batao|aap batao|help me (?:decide|figure)|kaise (?:handle|deal)|"
                          r"how (?:do|should) i (?:handle|deal))\b", re.IGNORECASE)


# The unchanging part goes in the cached start of the chat and routing prompts
from jarvis.emotion import REACT_RULES, TONE_RULE  # noqa: E402  (emotion imports nothing from here at load time)

STATIC_RULES = TAG_RULE + TONE_RULE + FRIEND_RULES + REACT_RULES
# the routing call goes out with every command, so it gets the short version
ROUTING_RULES = ("start it with [mood: <happy|excited|calm|tired|stressed|anxious|sad|angry|lonely|neutral> <0-1>] "
                 "(+ scold/taunt/praise/sorry if aimed at you; never spoken). Caring friend, not therapist. ")


def prompt_for(ctx, command=""):
    """This turn's extra words for the chat prompt ("" most of the time): asked for advice, just listening, how to
    answer the current mood, or a "maybe" from the voice tone. Called once per thing the user says."""
    listening_mode(ctx, extend=True)
    voice_hint(ctx)
    if command and ADVICE_ASKED.search(command):
        stop_listening(ctx)  # they asked what to do: listening mode ends, advice starts
        return " " + ADVICE_PROMPT
    extra = style(ctx).prompt
    return f" {extra}" if extra else ""


# ---------------------------------------------------------------- the voice
def voice_hint(ctx):
    """Take the voice-tone guess for the utterance just heard (jarvis.prosody, set by Voice.listen) and remember it
    as a "maybe". It never replaces a fresh mood from the user's words."""
    voice = getattr(ctx, "voice", None)
    found = getattr(voice, "last_tone", None)
    if voice is not None and found:
        voice.last_tone = None
        guess, strength = found
        remember(ctx, Mood(guess, strength, source="voice"))


def rate_delta(ctx):
    """How much slower (negative %) Jarvis's voice should be right now."""
    return style(ctx).rate_delta


def attach_voice(ctx):
    """Let the voice ask for the mood's speaking rate before each sentence (it follows the mood as it fades)."""
    voice = getattr(ctx, "voice", None)
    if voice is not None and not callable(getattr(voice, "rate_delta", None)):
        try:
            voice.rate_delta = lambda: rate_delta(ctx)
        except AttributeError:
            pass


# ---------------------------------------------------------------- after a task
CARING = {  # said after the task's own reply, so no "done" here
    "tired": ["Aur haan, ab thoda aaram kar lena.", "And take a little break, okay?"],
    "sad": ["Aur main yahin hoon, baat karni ho toh.", "And I'm here if you want to talk."],
    "lonely": ["Aur main yahin hoon, baat karni ho toh.", "And I'm here if you want to talk."],
    "stressed": ["Ek kaam kam hua. Ek lambi saans le lo.", "One less thing. Take a slow breath."],
    "anxious": ["Ek kaam kam hua. Ek lambi saans le lo.", "One less thing. Take a slow breath."],
}


def caring_line(ctx, hinglish=True):
    """One caring line after a task while the user is low, once per mood (never repeated, never a lecture)."""
    mood = current(ctx)
    if mood is None or not mood.low or not mood.strong or mood.source != "words":
        return ""
    state = ctx.state.setdefault("mood", {})
    if state.get("cared_for") == (mood.tag, round(mood.at)):
        return ""
    state["cared_for"] = (mood.tag, round(mood.at))
    hi, en = CARING.get(mood.tag, ["", ""])
    return hi if hinglish else en
