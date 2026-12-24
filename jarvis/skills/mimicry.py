"""Mimicry skills: parrot mode, character voices, "talk like me", your own (consented) voice, and the refusals.

* "meri nakal kar" / "repeat after me" / "parrot mode": Jarvis repeats what you say next with a voice effect
  (chipmunk by default; robot, echo, radio, alien, giant, slow-mo, fast). While it's on: "robot wali awaaz mein",
  "aur patli", "aur moti", "ulta bol", and "bas" to stop. Only your live speech from the microphone, never a file.
* "cricket commentator ki tarah aaj ka weather bata", "dadi ki tarah samjha recursion kya hai", "pirate ki tarah
  bol": a character (jarvis.mimicry) until "normal ho ja".
* "meri tarah bol" / "mere style mein bata": your own way of talking (text style only).
* "meri awaaz mein bolo", "meri awaaz set up karo", "delete my voice", "meri awaaz band karo": jarvis.my_voice.
* "Modi ki awaaz mein bol", "Shah Rukh jaisa bol", "mummy ki awaaz mein": a friendly no, and a generic character.
"""
import logging
import re
import threading
import time

import config
from jarvis import mimicry, persona, router
from jarvis.router import on_startup, skill

log = logging.getLogger(__name__)

PARROT_ROUNDS = 25          # at most this many repeats in one go
PARROT_KEEP = 5 * 60        # the last clip stays (in memory) this long for "ulta bol" after parrot mode
COMMAND_SECONDS = 3.0       # only clips this short can be a parrot command ("bas", "ulta bol"); longer ones are repeated

hl = mimicry.hl


# ---------------------------------------------------------------- guards: files and other people's voices
_SOURCE = (r"(?:file|files|mp3|wav|audio|recording|recordings|record\w*|video|youtube|link|url|clip|call|calls|"
           r"phone\s+call|voice\s*note|voicenote|song|gaana|podcast|reel|reels|instagram|whatsapp)")
FROM_FILE = [
    rf"\b(?:is|iss|us|uss|ye|yeh|this|that|the|a|my|meri|mere|kisi)\s+{_SOURCE}\s+(?:se|ki|ka|ke|ko|from|wali|wala|mein|me)\b"
    rf".*\b(?:awaaz|awaz|voice|nakal|clone|copy|robot|chipmunk|parrot|effect)\b",
    rf"\b(?:clone|copy|nakal)\w*\b.*\b(?:from|se)\s+(?:(?:a|an|the|this|that|is|us|my|meri|mere|kisi)\s+)?{_SOURCE}\b",
    rf"\b{_SOURCE}\b.*\b(?:se|from)\b.*\b(?:awaaz|awaz|voice)\s+(?:clone|copy|bana\w*|nikal\w*|seekh\w*|learn)",
    r"\b(?:clone|copy)\s+(?:(?:his|her|their|someone'?s|somebody'?s|anyone'?s|uski|unki|iski|kisi\s+ki|"
    r"[a-z]+'s)\s+)voice\b",
    r"\b(?:uski|unki|iski|inki|kisi\s+aur\s+ki|kisi\s+ki|dusre\s+ki|doosre\s+ki)\s+(?:awaaz|awaz|voice)\s+"
    r"(?:clone|copy|bana|seekh|learn)\w*",
]
FILE_REFUSAL = ("Main sirf tumhari live awaaz ki nakal karta hoon, mic se, abhi. Files, links, calls ya kisi aur ki "
                "recording se awaaz copy nahi karta.",
                "I only work with your own live voice from the microphone, right now. I never copy a voice from files, "
                "links, calls or anyone else's recordings.")


def from_file(text):
    t = mimicry._roman(text)
    return any(re.search(p, t) for p in FILE_REFUSAL_PATTERNS)


FILE_REFUSAL_PATTERNS = [re.compile(p) for p in FROM_FILE]


# ---------------------------------------------------------------- parrot mode
_PARROT = [
    r"^(?:(?:ab|chalo|please|jarvis|zara|ek\s+baar)\s+)*(?:meri|mera|humari)\s+(?:nakal|naqal|nakkal|mimicry|copy)\s*"
    r"(?:kar\w*|utaar\w*|karke\s+dikha\w*|dikha\w*)?(?:\s+(?:na|do|de|please|yaar|jarvis))*$",
    r"^(?:(?:ok|okay|please|jarvis)\s+)*(?:let'?s\s+play\s+)?(?:repeat\s+after\s+me|parrot\s+mode(?:\s+on)?|"
    r"copy\s+(?:what\s+i\s+say|me)|be\s+my\s+parrot|talking\s+parrot)(?:\s+(?:please|now|jarvis))*$",
    r"^(?:(?:ab|chalo|please|jarvis)\s+)*(?:jo|jaisa)\s+main\s+(?:bolu|bolun|boloon|bolti|bolta|bol\w*)\s+"
    r"(?:wahi|vahi|wo|woh|waisa|vaisa)\s+(?:bol\w*|repeat\s+kar\w*|dohra\w*)(?:\s+(?:na|do|de|please))*$",
    r"^(?:(?:ab|chalo|please|jarvis)\s+)*(?:tota|tote|parrot)\s+(?:mode|ban\s+ja\w*|ban\w*)(?:\s+(?:na|please))*$",
    r"^(?P<effect>[\w ]+?)\s+(?:wali|wala|vali|vala)?\s*(?:awaaz|awaz|voice)\s+(?:mein|me|main)\s+(?:meri|mera)\s+"
    r"(?:nakal|naqal|copy)\s*(?:kar\w*)?(?:\s+(?:na|do|de|please))*$",
]
STOP = re.compile(r"^(?:(?:ok|okay|accha|achha|chalo|jarvis|ab)\s+)*(?:bas|bus|buss|stop|ruk|ruko|rukja|ruk\s+ja\w*|"
                  r"band\s+kar\w*|khatam|enough|that'?s\s+enough|done|exit|chup|bas\s+kar\w*|parrot\s+mode\s+(?:band|off)|"
                  r"stop\s+(?:it|parrot|parrot\s+mode)|nakal\s+band)(?:\s+(?:karo|kar|do|de|yaar|jarvis|please|now|ho\s+gaya))*$")
_EFFECT_NAMES = [  # (regex, effect)
    (r"robot|robo|rowbot", "robot"), (r"chipmunk|patli|patla|squeaky|cartoon|bachch?e|bacch?e|baccha", "chipmunk"),
    (r"giant|moti|mota|bhaari|bhari|deep|gehri|monster|rakshas", "giant"), (r"echo|goonj|eko", "echo"),
    (r"hall|stage|mandir|church", "hall"), (r"radio|phone|telephone|walkie", "radio"), (r"alien|elian|ufo", "alien"),
    (r"slow\s*mo(?:tion)?|slow|dheere|dheemi", "slowmo"), (r"fast|tez|jaldi|speed", "fast"),
    (r"normal|seedha|seedhi|plain|asli", "plain"),
]
_EFFECT = re.compile(r"^(?:(?:ab|ok|okay|accha|achha|chalo|jarvis|now)\s+)*(?:in\s+(?:a\s+)?)?(?P<name>" +
                     "|".join(p for p, _ in _EFFECT_NAMES) +
                     r")(?:\s+(?:wali|wala|vali|vala|voice|awaaz|awaz|mode|style|effect))*(?:\s+(?:mein|me|main|"
                     r"mai))?(?:\s+(?:bol\w*|kar\w*|karke|sun\w*|suna\w*|please|do|de|na))*$")
HIGHER = re.compile(r"^(?:(?:ab|ok|okay|thoda|aur|or|aur\s+bhi|zyada|more|even|bit|a\s+bit)\s+)+(?:patli|patla|"
                    r"higher|high|squeaky|squeakier|upar|unchi|oonchi|tez\s+pitch)(?:\s+(?:karo|kar|bol\w*|please|"
                    r"awaaz|voice))*$|^higher(?:\s+pitch)?$")
LOWER = re.compile(r"^(?:(?:ab|ok|okay|thoda|aur|or|aur\s+bhi|zyada|more|even|bit|a\s+bit)\s+)+(?:moti|mota|"
                   r"bhaari|bhari|deeper|deep|lower|low|neeche|niche|gehri)(?:\s+(?:karo|kar|bol\w*|please|awaaz|"
                   r"voice))*$|^(?:deeper|lower)(?:\s+pitch)?$")
REVERSE = re.compile(r"^(?:(?:ab|ok|okay|accha|achha|chalo|jarvis|now)\s+)*(?:ulta|ulti|ulte|reverse|backwards?|"
                     r"peeche\s+se|piche\s+se|play\s+it\s+backwards?)(?:\s+(?:bol\w*|kar\w*|chala\w*|suna\w*|it|"
                     r"please|do|de|na|mein|me))*$")


def effect_named(text):
    for pattern, effect in _EFFECT_NAMES:
        if re.fullmatch(pattern, text.strip()):
            return effect
    return None


def parrot_command(heard):
    """What a short clip said in parrot mode: ("stop",) ("effect", name) ("shift", +-3) ("reverse",) or None."""
    t = mimicry._roman(heard)
    if not t:
        return None
    if STOP.match(t):
        return ("stop",)
    if REVERSE.match(t):
        return ("reverse",)
    if HIGHER.match(t):
        return ("shift", 3)
    if LOWER.match(t):
        return ("shift", -3)
    found = _EFFECT.match(t)
    if found:
        return ("effect", effect_named(found.group("name")))
    return None


def _play(voice, pcm, state):
    """Your clip, with the effect, through the speaker (the echo canceller knows it; "ruk" still works)."""
    import numpy as np

    from jarvis import voice_fx

    samples = np.frombuffer(pcm, dtype=np.int16)
    out = voice_fx.apply(samples, 16000, state["effect"], state["shift"], state["reverse"])
    log.info("[parrot] %s%s%s, %.1f s", state["effect"], f" {state['shift']:+d}" if state["shift"] else "",
             " reversed" if state["reverse"] else "", len(out) / 16000)
    return voice.play_clip(out, 16000, text="(parrot)", wait=True, level=True)


def _apply(state, command):
    kind = command[0]
    if kind == "effect":
        state.update(effect=command[1], shift=0)
    elif kind == "shift":
        state["shift"] = max(-9, min(9, state["shift"] + command[1]))
    elif kind == "reverse":
        state["reverse"] = not state["reverse"]


ACK = {"robot": ("Robot mode!", "Robot mode!"), "chipmunk": ("Patli awaaz!", "Chipmunk!"),
       "giant": ("Bhaari awaaz!", "Giant voice!"), "echo": ("Echo!", "Echo!"), "hall": ("Hall!", "Hall!"),
       "radio": ("Radio wali awaaz!", "Radio voice!"), "alien": ("Alien mode!", "Alien mode!"),
       "slowmo": ("Slow motion!", "Slow motion!"), "fast": ("Fast forward!", "Fast forward!"),
       "plain": ("Normal awaaz!", "Plain voice!")}


def parrot_loop(ctx, state):
    """Listen, repeat with the effect, until "bas", two silences or PARROT_ROUNDS. The clips stay in memory."""
    voice = ctx.voice
    misses = rounds = 0
    last = None
    while rounds < PARROT_ROUNDS:
        pcm = voice.record_user()
        if not pcm:
            misses += 1
            if misses >= 2:
                break
            continue
        misses = 0
        command = None
        if len(pcm) / 32000 <= COMMAND_SECONDS:  # short: maybe "bas" or "ulta bol" (long clips are just repeated)
            heard = (voice.transcribe(pcm) or "").strip().lower()
            command = parrot_command(heard) if heard else None
        if command and command[0] == "stop":
            break
        if command:
            _apply(state, command)
            if last is not None:
                _play(voice, last, state)
            else:
                ctx.say(hl(*ACK.get(state["effect"], ("Theek hai!", "Okay!"))))
            continue
        last = pcm
        _play(voice, pcm, state)
        rounds += 1
        if getattr(voice, "interrupted", False) is True:
            break
    if last is not None:
        ctx.state["parrot_last"] = {"pcm": last, "at": time.monotonic(), "state": dict(state)}
    return rounds


def _no_mic(ctx):
    voice = ctx.voice
    return (getattr(voice, "text_mode", False) or getattr(voice, "mic", None) is None
            or not callable(getattr(voice, "record_user", None)))


@skill("parrot mode", *_PARROT, category="fun",
       help=["meri nakal kar", "repeat after me", "parrot mode", "robot wali awaaz mein meri nakal kar"],
       keywords=("nakal kar", "repeat after me", "parrot mode"))
def parrot(ctx, command, match):
    if from_file(command):
        return hl(*FILE_REFUSAL)
    if _no_mic(ctx):
        return hl("Parrot mode ke liye mic chahiye: 'Hey Jarvis, meri nakal kar' bolo, phir jo bologe main nakal "
                  "karunga.", "Parrot mode needs the microphone: say 'Hey Jarvis, repeat after me' out loud.")
    named = match.groupdict().get("effect") if match.re.groupindex.get("effect") else None
    effect = (parrot_command(named) or (None, None))[1] if named else None
    state = {"effect": effect if effect in mimicry_effects() else "chipmunk", "shift": 0, "reverse": False}
    ctx.say(hl("Chalo, bolo kuch, main nakal karunga! Rokne ke liye 'bas' bolna.",
               "Go on, say something and I'll copy you! Say 'stop' when you're done."))
    rounds = parrot_loop(ctx, state)
    return hl("Parrot mode band. Mazaa aaya!" if rounds else "Kuch suna nahi, parrot mode band.",
              "Parrot mode off. That was fun!" if rounds else "I didn't hear anything, so parrot mode is off.")


def mimicry_effects():
    from jarvis import voice_fx

    return voice_fx.EFFECTS


def _fresh_parrot(ctx):
    found = ctx.state.get("parrot_last")
    if found and time.monotonic() - found["at"] > PARROT_KEEP:
        ctx.state.pop("parrot_last", None)  # your clip isn't kept around: dropped once it's stale
        return None
    return found


def _drop_stale_clip(event, ctx, value):
    """Each turn: a parrot clip older than PARROT_KEEP is let go of, even if nothing asks for it."""
    if event == "begin" and getattr(ctx, "state", None):
        _fresh_parrot(ctx)


router.TURN_HOOKS.append(_drop_stale_clip)


@skill("parrot again", REVERSE.pattern, HIGHER.pattern, LOWER.pattern, _EFFECT.pattern, category="fun",
       help=["ulta bol", "aur patli", "robot wali awaaz mein"])
def parrot_again(ctx, command, match):
    """Right after parrot mode: the last clip again with a change ("ulta bol", "aur patli", "robot wali awaaz")."""
    found = _fresh_parrot(ctx)
    action = parrot_command(command)
    if found is None or action is None or action[0] == "stop" or _no_mic(ctx):
        return None
    state = found["state"]
    _apply(state, action)
    _play(ctx.voice, found["pcm"], state)
    found["at"] = time.monotonic()
    return ""


# ---------------------------------------------------------------- characters, "talk like me", refusals
_MIMIC = [
    r"\b(?:ki|ke|ka|kee)\s+(?:tarah|tareh|tarha|tareeke\s+se|tarike\s+se|nakal|naqal|mimicry|impression)\b",
    r"\b(?:jaisa|jaisi|jaise|jesa|jesi|jese)\s+(?:hi\s+)?(?:(?:awaaz|awaz|voice)\s+(?:mein|me)\s+)?(?:bol|baat|sun|"
    r"bata|samjha|kar|gaa)\w*",
    r"\b(?:awaaz|awaz|aawaz|aawaaz|avaaz|avaz|aavaaz|aawaj|awaj)\s+(?:mein|me|main|mai|nikal\w*|ban\w*|use)\b",
    r"\b(?:style|andaaz|andaz|stail)\s+(?:mein|me|main)\b",
    r"\b(?:tarah|tareh)\s+(?:bol|bata|samjha|baat|sun|gaa)\w*",
    r"\bban\s*(?:ke|kar|ja|kr)\s+(?:bol|bata|samjha|baat|sun|gaa)\w*",
    r"\b(?:sound|talk|speak|act|reply|answer)\s+(?:like|as)\b",
    r"\b(?:imitate|impersonate|mimic|impression\s+of|impersonation|pretend\s+(?:to\s+be|you'?re|you\s+are))\b",
    r"\b(?:impression|voice)$",
    r"\bin\s+(?:the\s+)?(?:voice\s+of|[\w' ]+'s\s+voice|my\s+(?:own\s+)?voice|an?\s+[\w ]+\s+(?:style|voice|accent))",
    r"\b(?:like|as)\s+(?:a|an|the)\s+[\w ]+$",
    r"(?:आवाज़|आवाज|तरह|जैसा|जैसी|जैसे|नकल|नक़ल|मिमिक्री|स्टाइल|अंदाज़|अंदाज|बनके|बन\s*के)",
]
_WRITING = re.compile(r"\b(?:reply|jawab|message|msg|whatsapp|email|e-mail|mail|draft|likh\w*|write)\b")


def _intro(request):
    c = request.character
    if c is not None:
        return hl(c.hi, c.en)
    if request.kind == "effect":
        return hl("Theek hai, ab is awaaz mein bolunga!", "Okay, I'll talk in this voice now!")
    if request.kind == "me":
        return hl("Accha, ab tumhare style mein bolunga!", "Okay, I'll talk the way you do!")
    return hl(f"Theek hai, ab main ek {request.role} ki tarah bolunga!", f"Okay, I'll talk like a {request.role} now!")


ASK_MORE = ("Bolo, kya sunna hai?", "What shall I say?")


@skill("mimic", *_MIMIC, category="fun",
       help=["cricket commentator ki tarah aaj ka weather bata", "dadi ki tarah samjha recursion kya hai",
             "pirate ki tarah bol", "meri tarah bol", "normal ho ja"],
       keywords=("ki tarah bol", "ki awaaz mein", "talk like", "style mein bata"))
def mimic(ctx, command, match):
    if from_file(command):
        return hl(*FILE_REFUSAL)
    request = mimicry.understand(command)
    if request.kind is None:
        return None
    if request.kind == "refuse":
        log.info("[mimic] refused: a real person (%s)", request.who)
        ctx.state["offer"] = mimicry.OFFER
        return mimicry.refusal()
    if request.kind == "my_voice":
        return my_voice_on(ctx, request.rest)
    if request.kind == "me" and _WRITING.search(mimicry._roman(command)):
        return None  # "Riya ko mere style mein reply likh": drafting a message (jarvis.skills.learn)
    mimicry.set_mode(ctx, request)
    if request.rest:
        ctx.say(_intro(request), wait=False)
        from jarvis import router

        router.handle(ctx, request.rest)
        return ""
    return _intro(request) + " " + hl(*ASK_MORE)


@skill("normal voice",
       r"^(?:(?:ab|ok|okay|accha|achha|chalo|jarvis|please|bas)\s+)*normal\s+(?:ho\s+ja\w*|ban\s+ja\w*|mode|ho\s+jao|"
       r"(?:awaaz|awaz)\s+(?:mein|me)\s+bol\w*|bol\w*|ho\s+jaa?|ho)(?:\s+(?:na|please|yaar|jarvis|ab))*$",
       r"^(?:(?:ok|okay|please|jarvis)\s+)*(?:back\s+to\s+normal|be\s+normal(?:\s+again)?|normal\s+voice|"
       r"stop\s+(?:the\s+)?(?:character|acting|accent|voice|impression|role\s*play)|drop\s+the\s+(?:act|character)|"
       r"talk\s+normally(?:\s+again)?)(?:\s+(?:please|now|jarvis))*$",
       r"^(?:(?:ab|ok|okay|jarvis)\s+)*(?:character|acting|drama|mimicry|style)\s+(?:band|khatam|off|stop)"
       r"(?:\s+(?:karo|kar|do|de|please))*$",
       r"^(?:(?:ab|ok|okay|jarvis)\s+)*apni\s+(?:normal\s+|asli\s+)?(?:awaaz|awaz)\s+(?:mein|me)\s+(?:bol\w*|aa\s+ja\w*)"
       r"(?:\s+(?:na|please))*$",
       category="fun", help=["normal ho ja", "back to normal"])
def normal_voice(ctx, command, match):
    if not mimicry.clear(ctx):
        return None if not ctx.state.get("parrot_last") else hl("Main normal hi hoon!", "I'm already normal!")
    ctx.state.pop("parrot_last", None)
    extra = ""
    if getattr(config, "MY_VOICE", False):
        extra = hl(" (Settings mein 'My voice' on hai, chhoti lines ab bhi tumhari awaaz mein aayengi.)",
                   " (My voice is on in Settings, so short lines still use your voice.)")
    return hl("Theek hai, wapas normal!", "Okay, back to normal!") + extra


# ---------------------------------------------------------------- your own voice (jarvis.my_voice)
def _setup_hint(status):
    from jarvis import my_voice

    if status == "no_engine":
        return hl(f"Tumhari awaaz abhi set up nahi hai. Bolo 'meri awaaz set up karo': pehle ek chhota engine "
                  f"download hoga (lagbhag {my_voice.engine_mb()} MB), phir tum ek consent line padhogi aur thodi "
                  "lines record karogi.",
                  f"Your voice isn't set up yet. Say 'set up my voice': first a small engine downloads (about "
                  f"{my_voice.engine_mb()} MB), then you read a consent line and record a few sentences.")
    return hl("Tumhari awaaz abhi set up nahi hui. Bolo 'meri awaaz set up karo'.",
              "Your voice isn't set up yet. Say 'set up my voice'.")


def my_voice_on(ctx, rest=""):
    from jarvis import my_voice

    status = my_voice.status()
    if status not in ("ready", "on"):
        return _setup_hint(status)
    mimicry.set_mode(ctx, mimicry.Request("my_voice"))
    slow = (my_voice.speed().get("rtf") or 99) > my_voice.LIVE_RTF
    line = hl("Theek hai, ab tumhari awaaz mein bolunga." + (" Ye PC thoda slow hai, toh sirf chhoti lines jo pehle se "
              "bani hain, baaki normal awaaz mein." if slow else ""),
              "Okay, I'll use your voice now." + (" This PC is slow at it, so only short lines made ahead of time; "
              "the rest in my normal voice." if slow else ""))
    if rest:
        ctx.say(line, wait=False)
        from jarvis import router

        router.handle(ctx, rest)
        return ""
    return line


@skill("my voice off",
       r"^(?:(?:ab|ok|okay|jarvis|please)\s+)*(?:meri|mera)\s+(?:awaaz|awaz|voice)\s+(?:band|off|mat\s+use)\s*"
       r"(?:kar\w*|do|de)?(?:\s+(?:na|please))*$",
       r"^(?:(?:ok|okay|jarvis|please)\s+)*(?:turn\s+off|stop\s+using|disable)\s+my\s+(?:own\s+)?voice(?:\s+please)?$",
       r"^(?:(?:ok|okay|jarvis|please)\s+)*my\s+voice\s+off$",
       category="fun", help=["meri awaaz band karo", "turn off my voice"])
def my_voice_off(ctx, command, match):
    from jarvis import settings_store

    mode_ = mimicry.mode(ctx)
    if mode_ is not None and mode_.kind == "my_voice":
        mimicry.clear(ctx)
    if getattr(config, "MY_VOICE", False):
        config.MY_VOICE = False
        settings_store.update({"MY_VOICE": False})
    return hl("Theek hai, ab meri apni awaaz. Tumhari recordings rakhi hain; mitaane ke liye 'delete my voice' bolo.",
              "Okay, back to my own voice. Your recordings are kept; say 'delete my voice' to remove them.")


@skill("delete my voice",
       r"^(?:(?:ok|okay|jarvis|please)\s+)*(?:delete|remove|erase|forget|wipe)\s+my\s+(?:own\s+)?voice(?:\s+"
       r"(?:clone|model|samples|recordings|data))?(?:\s+(?:please|now|completely))*$",
       r"^(?:(?:ab|ok|okay|jarvis|please)\s+)*(?:meri|mera)\s+(?:awaaz|awaz|voice)(?:\s+(?:ka|ki|ke)\s+"
       r"(?:clone|model|data|recording\w*|sample\w*))?\s+(?:delete|mita|hata|remove|bhool)\w*(?:\s+(?:do|de|dena|"
       r"karo|kar|na|please|ja))*$",
       category="fun", help=["delete my voice", "meri awaaz delete karo"], confirms=True)
def delete_my_voice(ctx, command, match):
    from jarvis import my_voice

    if my_voice.status() == "no_engine" and not my_voice.base_dir().exists():
        return hl("Tumhari awaaz ka kuch bhi save nahi hai.", "Nothing of your voice is saved.")
    if not ctx.confirm(hl("Tumhari awaaz ke saare samples, model aur consent mita doon? Ye wapas nahi aayega.",
                          "Delete all your voice samples, the model and the consent? This can't be undone.")):
        return persona.line("not_done")
    mode_ = mimicry.mode(ctx)
    if mode_ is not None and mode_.kind == "my_voice":
        mimicry.clear(ctx)
    gone = my_voice.delete_all()
    return hl("Ho gaya, tumhari awaaz ka sab kuch mita diya." if gone else "Mita diya.",
              "Done, everything of your voice is deleted." if gone else "Deleted.")


@skill("clone refusal", *FROM_FILE, category="fun")
def clone_refusal(ctx, command, match):
    return hl(*FILE_REFUSAL)


@skill("set up my voice",
       r"^(?:(?:ok|okay|jarvis|please)\s+)*(?:set\s*up|setup|create|make|clone)\s+my\s+(?:own\s+)?voice"
       r"(?:\s+(?:clone|model))?(?:\s+(?:please|now))*$",
       r"^(?:(?:ab|ok|okay|jarvis|please|chalo)\s+)*(?:meri|mera)\s+(?:awaaz|awaz|voice)\s+(?:ka\s+clone\s+)?"
       r"(?:set\s*up|setup|clone|bana)\w*(?:\s+(?:karo|kar|lo|le|do|de|na|please))*$",
       category="fun", help=["meri awaaz set up karo", "set up my voice"])
def set_up_my_voice(ctx, command, match):
    from jarvis import my_voice, speaker

    if _no_mic(ctx):
        return hl("Ye mic se hi hota hai: Settings > My voice mein set up karo, ya 'Hey Jarvis, meri awaaz set up "
                  "karo' bolo.", "This needs the microphone: use Settings > My voice, or say 'Hey Jarvis, set up my "
                  "voice'.")
    if not my_voice.engine_installed():
        if not ctx.confirm(hl(f"Iske liye ek engine download hoga, lagbhag {my_voice.engine_mb()} MB, sirf is PC pe "
                              "rahega. Download karun?", f"This needs an engine download, about {my_voice.engine_mb()}"
                              " MB, kept on this PC only. Download it?")):
            return persona.line("not_done")
        ctx.say(hl("Download shuru, thoda time lagega.", "Downloading, this takes a little while."))
        try:
            my_voice.download_engine()
        except Exception as exc:
            log.warning("[my voice] download failed: %s", exc)
            return hl("Download nahi ho paya. Internet check karke dobara bolo.", "The download failed. Check the "
                      "internet and try again.")
    try:
        enrolled = speaker.enrolled()
    except Exception as exc:
        log.warning("[my voice] couldn't read the training clips: %s", exc)
        enrolled = None
    if enrolled is None:
        return hl("Pehle 'train my voice' se Hey Jarvis wali voice training karo, taaki main pehchaan sakun ki "
                  "consent tum hi de rahi ho.", "First do the Hey Jarvis voice training ('train my voice'), so I can "
                  "check that the consent really comes from you.")
    sentence = my_voice.consent_sentence()
    log.info("[my voice] consent sentence: %s", sentence)
    result = None
    for attempt in range(2):
        ctx.say(hl(f"Ye line apni awaaz mein padho: {sentence}", f"Read this line out loud: {sentence}"))
        pcm = ctx.voice.record_user(seconds_limit=15, timeout=8)
        if not pcm:
            continue
        stt = getattr(getattr(ctx.voice, "stt", None), "transcribe", None)
        heard = my_voice.hear(pcm, stt) if stt else [ctx.voice.transcribe(pcm) or ""]  # Hindi and English
        import numpy as np

        result = my_voice.verify_consent(np.frombuffer(pcm, dtype=np.int16), heard, sentence, reference=enrolled)
        log.info("[my voice] consent: words %s%s, voice %s (%.2f)", result.text_ok,
                 " (name by sound)" if result.fuzzy_name else "", result.speaker_ok, result.score)
        if result.ok:
            break
        ctx.say(hl("Ye line poori match nahi hui." if not result.text_ok else "Ye awaaz enrolled awaaz se match nahi "
                   "hui.", "That didn't match the line." if not result.text_ok else "That voice didn't match the "
                   "enrolled voice."))
    if result is None or not result.ok:
        return hl("Consent verify nahi hua, toh kuch save nahi kiya.", "The consent couldn't be verified, so nothing "
                  "was saved.")
    my_voice.save_consent(sentence, result.heard, result)
    ctx.say(hl("Shukriya! Ab kuch lines padho, ek ek karke.", "Thank you! Now read a few lines, one at a time."))
    import numpy as np

    for line in my_voice.SAMPLE_LINES:
        if my_voice.sample_seconds() >= 75:
            break
        ctx.say(line)
        pcm = ctx.voice.record_user(seconds_limit=15, timeout=8)
        if not pcm:
            continue
        found = my_voice.add_sample(np.frombuffer(pcm, dtype=np.int16), "mic", reference=enrolled)
        if not found.same:
            ctx.say(hl("Ye tumhari awaaz nahi lagi, isko chhod diya.", "That didn't sound like you, so it was skipped."))
    if not my_voice.finish_setup():
        return hl("Thodi aur recording chahiye thi. Baad mein 'meri awaaz set up karo' bolke poora karo.",
                  "I need a bit more recording. Say 'set up my voice' later to finish.")
    if ctx.confirm(hl("Ho gaya! Settings mein 'My voice' on kar doon?", "Done! Turn on 'My voice' now?")):
        from jarvis import settings_store

        config.MY_VOICE = True
        settings_store.update({"MY_VOICE": True})
        neural = getattr(ctx.voice, "_neural", None)
        if neural is not None:
            my_voice.pregenerate(neural, busy=getattr(ctx.voice, "_busy", lambda: False))
        return hl("On kar diya. Chhoti lines pehle se tumhari awaaz mein ban rahi hain, thoda time lagega.",
                  "Turned on. Short lines are being made in your voice in the background; it takes a while.")
    return hl("Theek hai, jab chaho 'meri awaaz mein bolo' bolna.", "Okay, say 'speak in my voice' whenever you like.")


# "train my voice" / "meri awaaz seekh lo" are the Hey Jarvis training (jarvis.skills.general): not caught above.


# ---------------------------------------------------------------- at startup
@on_startup
def _attach(ctx):
    """The voice asks the mimicry module how to sound (characters, your own voice if Settings > My voice is on)."""
    mimicry.attach_voice(ctx)
    if not getattr(config, "MY_VOICE", False):
        return

    def later():
        from jarvis import my_voice

        for _ in range(60):  # the neural voice loads in the background
            neural = getattr(ctx.voice, "_neural", None)
            if neural is not None:
                if my_voice.enabled():
                    my_voice.pregenerate(neural, busy=getattr(ctx.voice, "_busy", lambda: False))
                return
            time.sleep(1)

    threading.Thread(target=later, name="my-voice-start", daemon=True).start()
