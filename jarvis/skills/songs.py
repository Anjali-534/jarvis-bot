"""Jarvis sings: "gaana suna", "sing me a song", "ek lori suna", "Monday pe gaana bana", "happy birthday gaa".

Original songs only. Jarvis writes short new lyrics (4 to 8 lines, in the reply language) and sings them over a tune
made on the laptop (jarvis.singing). It never sings an existing song, not even a line: asked for one by name
("Kesariya gaa"), it offers to play it on YouTube instead. The traditional "Happy Birthday to You" (public domain)
is the one exception, with the user's name. "ek aur", "fast wala", "sad wala" sing again; "ruk" stops it.
"""
import logging
import re
import time

import config
from jarvis import persona, turns
from jarvis.router import skill

log = logging.getLogger(__name__)

FOLLOW_UP_SECONDS = 10 * 60

_SING = (r"(?:gaa|gaao|gao|gaana\s+gaa|gaa?\s+(?:ke|kar|do|de|na|dena|sakte|sakta|sakti)|gaake|gaakar|"
         r"gaa?\s+ke\s+suna\w*|suna|sunao|suna\s+(?:do|de|na|dena))")
_SONG = r"(?:gaana|gana|gaanaa|gaane|song|geet|lori|lullaby)"
_SOME = (r"(?:(?:mere|hamare|mujhe|humein|us|me|for\s+me|ek|koi|kuch|a|an|one|little|chhota|chota|pyara|pyaara|"
         r"accha|achha|acha|sundar|nice|short|sa|si|naya|new|please|yaar|jarvis|zara|jara|liye|ke|ko|bhi)\s+)*")
_STYLE_WORDS = (r"(?:(?:happy|sad|fast|slow|soft|tez|dukhi|udaas|udas|khush|khushi\s+wala|emotional|party|dance|"
                r"energetic|birthday|janamdin|janmdin|bday|lori|sone\s+ka|neend\s+ka)\s+(?:wala\s+|vala\s+|wali\s+)?)*")
_TOPIC_MARK = r"(?:pe|par|pr|on|about|ke\s+(?:bare|baare)\s+(?:mein|me|main)|ke\s+upar|ke\s+liye)"
_MAKE = r"(?:bana|banao|bana\s+(?:do|de|na|dena)|likh|likho|likh\s+(?:do|de)|compose|make|write|create)"

PATTERNS = [
    rf"^{_SOME}{_STYLE_WORDS}{_SONG}\s+{_SING}\b",                                   # "ek chhota sa gaana gaa"
    rf"^{_SOME}{_STYLE_WORDS}{_SONG}\s+(?:{_SOME}){_SING}\b",                         # "ek gaana mere liye suna"
    rf"\b{_SONG}\s+(?:{_SOME}){_MAKE}\b",                                             # "mere liye ek song bana ..."
    rf"^(?P<topic>.+?)\s+{_TOPIC_MARK}\s+(?:{_SOME}){_STYLE_WORDS}{_SONG}\b(?:\s+{_MAKE}|\s+{_SING})?",
    rf"^(?:please\s+)?(?:can\s+you\s+)?sing\b",                                       # "sing me a song", "sing X"
    rf"\b(?:happy\s+)?birthday(?:\s+(?:song|wala\s+gaana|ka\s+gaana))?\s+(?:{_SOME}){_SING}\b",
    rf"^{_SOME}(?:lori|lullaby)\b",                                                   # "ek lori suna do na"
    rf"^(?P<title>[\w' ]+?)\s+(?:gaa|gaao|gao|gaa\s+ke\s+suna\w*|gaake\s+suna\w*|gaa\s+(?:do|de|na))"
    rf"(?:\s+(?:na|do|de|please|yaar|mere\s+liye|zara))*$",                           # "Kesariya gaa" (named)
]
# Words that don't name a song ("ek pyara sa gaana gaa mere liye")
_GENERIC = set("""ek koi kuch a an one me us for my mere hamare mujhe humein liye ke ko bhi little chhota chota sa si
pyara pyaara accha achha acha sundar nice short naya new please yaar jarvis zara jara song songs gaana gana gaanaa
gaane geet lori lullaby happy sad fast slow soft tez dukhi udaas udas khush khushi wala vala wali emotional party
dance energetic birthday janamdin janmdin bday sone ka neend the to sing can you could will na do de something
some your apna apni""".split())


# ---------------------------------------------------------------- what was asked
def style_of(text):
    t = text or ""
    if re.search(r"\b(?:birthday|janamdin|janmdin|bday|happy\s+b'?day)\b", t):
        return "birthday"
    if re.search(r"\b(?:lori|lullaby|neend|sula\w*|so\s+ja\w*|sone\s+ka|bedtime|sleep)\b", t):
        return "lullaby"
    if re.search(r"\b(?:sad|dukh\w*|udaas|udas|dard|breakup|emotional|rona|tanha)\b", t):
        return "sad"
    if re.search(r"\b(?:fast|tez|party|dance|energetic|josh|upbeat|faster)\b", t):
        return "fast"
    return "happy"


def topic_of(text):
    """'monday pe gaana bana' -> 'monday'; 'song about rain' -> 'rain'; 'song bana jo mood theek kar de' -> a mood
    lifter; '' when it's up to Jarvis."""
    t = (text or "").strip()
    found = re.search(rf"^(?:{_SOME})?(?P<topic>.+?)\s+{_TOPIC_MARK}\s+(?:{_SOME}){_STYLE_WORDS}{_SONG}\b", t)
    if found and not set(found.group("topic").split()) <= _GENERIC:
        return found.group("topic").strip()
    found = re.search(rf"\b{_SONG}\s+(?:about|on|for|ke\s+(?:bare|baare)\s+(?:mein|me))\s+(?P<topic>.+)$", t)
    if found:
        return found.group("topic").strip()
    if re.search(r"\bmood\s+(?:theek|thik|accha|achha|better|fresh|sahi|set)\b|\bcheer\s+(?:me\s+)?up\b", t):
        return "something to lift my mood"
    found = re.search(rf"\bjo\s+(?P<topic>.+)$", t)
    return found.group("topic").strip() if found else ""


def named_song(text):
    """The title of an existing song the user asked Jarvis to sing ("Kesariya gaa", "sing Tum Hi Ho"), or ''."""
    t = (text or "").strip()
    found = re.match(r"^(?:please\s+)?(?:can\s+you\s+)?sing\s+(?:me\s+|us\s+)?(?P<title>.+?)(?:\s+for\s+me)?$", t)
    if not found:
        found = re.match(PATTERNS[-1], t, re.IGNORECASE)
    if not found:
        return ""
    title = found.group("title")
    if re.search(rf"\b{_TOPIC_MARK}\b", title) or re.search(r"\b(?:song|gaana|lullaby|lori)\s+(?:about|on)\b", title):
        return ""
    words = re.findall(r"[\w']+", title)
    while words and words[0] in _GENERIC:   # "ek gaana", "me a song": no title left
        words.pop(0)
    while words and words[-1] in _GENERIC:
        words.pop()
    return " ".join(words)


# ---------------------------------------------------------------- the lyrics
STYLE_WORDS = {
    "happy": "cheerful and warm", "fast": "upbeat and fun, for dancing", "sad": "gentle and sad, ending hopeful",
    "lullaby": "a soft, soothing lullaby", "birthday": "a happy birthday wish",
}
OFFER = {"happy": "feel good songs", "fast": "dance songs", "sad": "sad songs", "lullaby": "lullaby songs",
         "birthday": "happy birthday song"}  # what "haan" after a song plays on YouTube
FALLBACK = {  # original lines (written for Jarvis), for when there's no AI key
    "happy": {
        "hi": ["Aaj ka din hai pyaara, saath hai tu mere", "Chhoti chhoti khushiyan, aayi hain ghere",
               "Chal yaar gaate hain, bhool ke har baat", "Tu hai toh roshan hai, har ek raat"],
        "en": ["Sunny skies are calling, put your worries down", "Little bits of laughter dancing all around",
               "Sing it loud with me now, let the moment shine", "Every little step we take is going to be fine"],
    },
    "sad": {
        "hi": ["Baarish ki boondon mein, yaadein hain chhupi", "Khaamosh si raatein, baatein hain ruki",
               "Par subah phir aayegi, roshni ke saath", "Main hoon yahin tere, thaame tera haath"],
        "en": ["Quiet rain is falling, softly on the street", "Every empty moment, slower every beat",
               "But the night will lift and the morning will be new", "And I will still be here, singing this for you"],
    },
    "lullaby": {
        "hi": ["So ja ab chupke se, chanda hai jaaga", "Taaron ki chaadar mein, sapna hai aaya",
               "Halki si hawa hai, dheemi si baat", "Kal phir milenge, ab meethi si raat"],
        "en": ["Close your eyes now, the stars are out", "Soft and slow, there is nothing to worry about",
               "The moon will keep you safe tonight", "Sleep now, sleep now, everything is right"],
    },
}
FALLBACK["fast"] = FALLBACK["happy"]


def _language():
    """'hindi' / 'hinglish' / 'english': the reply language for the lyrics."""
    from jarvis import language

    asked = language.mode()
    if asked:
        return asked
    return "hinglish" if persona.hinglish() else "english"


def lyrics_prompt(style, topic, lines=4):
    from jarvis import language

    lang = _language()
    if lang == "hindi":
        tongue = language.NATURAL_HINDI + language.DEVANAGARI
    elif lang == "hinglish":
        tongue = "Hinglish (Hindi mixed with a few English words). " + language.DEVANAGARI
    else:
        tongue = "simple English. "
    return (f"Write an ORIGINAL short song: exactly {lines} lines, each 4 to 7 words, {STYLE_WORDS[style]}, "
            f"about {topic or 'a happy little moment in the listener’s day'}. Language: {tongue}"
            "Simple rhyming words that are easy to sing. It must be completely new: never use, quote or adapt any "
            "line, hook or title of an existing song, film song, poem or jingle. Reply with only the lyric lines, "
            "one per line: no title, numbers, emojis or notes.")


def clean_lyrics(text, most=8):
    out = []
    for line in (text or "").splitlines():
        line = re.sub(r"^\s*(?:\d+[.)]|[-*•♪]+|verse\s*\d*:?|chorus:?)\s*", "", line, flags=re.IGNORECASE).strip(" \"'")
        if line and len(line.split()) <= 12 and not re.match(r"(?i)^(?:here|title|song)\b", line):
            out.append(line)
    return out[:most]


def write_lyrics(style, topic, lines=4):
    """New lyrics from the AI (never an existing song's), else Jarvis's own lines for the style."""
    if config.AI_API_KEY:
        try:
            from jarvis.skills import ai

            status, text = ai.complete(lyrics_prompt(style, topic, lines), [], f"{style} song about {topic}",
                                       max_tokens=60 + 30 * lines)
            # strip_markdown joins lines: clean each line on its own
            found = clean_lyrics("\n".join(ai.strip_markdown(l) for l in text.splitlines())) if status < 400 else []
            if len(found) >= 2:
                return found
        except Exception as exc:
            log.info("[sing] couldn't get lyrics from the AI: %s", exc)
    return list(FALLBACK.get(style, FALLBACK["happy"])["en" if _language() == "english" else "hi"])


# ---------------------------------------------------------------- singing it
def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def _can_sing(voice):
    neural = getattr(voice, "_neural", None)
    return callable(getattr(voice, "play_clip", None)) and neural is not None and neural.available \
        and getattr(voice, "_player", None) is not None


def _singer(voice, hindi):
    from jarvis import singing, tts

    neural = voice._neural
    name = tts.hindi_voice() if hindi else neural.voice

    def synth(word, pitch, rate):
        return tts.decode(neural.synth(word, None, rate, name, pitch=pitch))

    return singing.Singer(synth, gender="female" if persona.voice_is_female() else "male")


def _stopped(voice):
    return bool(getattr(voice, "_hushed", False) or getattr(voice, "interrupted", False) is True)


def perform(ctx, style, topic="", lines=None):
    """Sing a song in `style` about `topic` (lyrics written now unless given). Returns what to say after it."""
    from jarvis import devanagari, language, singing

    name = persona.nickname() or config.USER_NAME
    if style == "birthday":
        lines = lines or singing.birthday_lines(name)
    lines = lines or write_lyrics(style, topic)
    ctx.state["last_song"] = {"style": style, "topic": topic, "at": time.monotonic()}
    log.info("[sing] %s song%s:\n%s", style, f" about {topic}" if topic else "", "\n".join(f"  ♪ {l}" for l in lines))
    voice = ctx.voice
    if not _can_sing(voice):  # no neural voice right now: say the words, honestly
        ctx.say(hl("Abhi gaane wali awaaz nahi hai, toh bol ke suna deta hoon.",
                   "My singing voice isn't available right now, so here are the words."))
        ctx.say(" ".join(l.rstrip(".,!") + "." for l in lines))
        return ""
    ctx.say(hl("Main singer toh nahi hoon, par try kar{ta} hoon!".format(**persona._verb_forms()),
               "I'm no singer, but here goes!"), wait=False)
    st = singing.STYLES[style]
    bar, sung = 0, 0
    for i, text in enumerate(lines):
        turns.check()
        if _stopped(voice):
            break
        parts = devanagari.plan(text, language.lean())
        hindi = sum(len(p.text) for p in parts if p.lang == "hi") > sum(len(p.text) for p in parts if p.lang == "en")
        said = " ".join(p.text for p in parts) if hindi else devanagari.to_roman(text)
        try:
            audio, bar = turns.run(lambda: _singer(voice, hindi).line(said, st, i, bar, intro=(i == 0),
                                                                      last=(i == len(lines) - 1)))
        except Exception as exc:
            log.warning("[sing] couldn't sing line %d: %s", i + 1, exc)
            if not sung:
                return persona.line("network_error")
            break
        if _stopped(voice):
            break
        turns.check()
        voice.play_clip(audio, singing.RATE, text=f"♪ {text}", wait=(i == len(lines) - 1))
        sung += 1
    wait = getattr(voice, "wait_idle", None)
    if wait:
        wait()
    if _stopped(voice):
        return ""  # "ruk": the user's next words are handled as usual
    if style == "birthday":
        return hl(f"Happy birthday, {name}! Bahut saara pyaar!", f"Happy birthday, {name}!")
    ctx.state["offer"] = f"play {topic} songs" if topic else f"play {OFFER[style]}"
    return hl("Kaisa laga? Thoda robotic lage toh bata, YouTube pe asli gaana laga doon?",
              "How was that? If it sounded too robotic, shall I play a real song on YouTube?")


# ---------------------------------------------------------------- the skills
@skill("sing", *PATTERNS, category="general",
       help=["gaana suna", "sing me a song", "ek lori suna", "Monday pe gaana bana", "happy birthday gaa"],
       tool="sing", params={"topic?": "what the song should be about",
                            "style?": ["happy", "sad", "lullaby", "birthday", "fast"]},
       command=lambda a: f"sing a {a.get('style') or ''} song about {a.get('topic') or 'anything'}".replace("  ", " "),
       keywords=("gaana gaa", "gaana suna", "song sing", "lori suna", "gaana bana", "song bana"))
def sing(ctx, command, match):
    if re.search(r"\b(?:chala\w*|baja\w*|play)\b", command) and not re.search(r"\bsing\b", command):
        return None  # "Arijit ka gaana chalao": play it (jarvis.skills.web)
    if re.search(r"\b(?:\w+\s+)?(?:ka|ki|ke)\s+(?:gaana|gaane|song|songs)\s+sunao\b", command):
        return None  # "Arijit ke gaane sunao": an artist's songs, played
    title = named_song(command)
    if title and style_of(command) != "birthday":
        ctx.state["offer"] = f"play {title}"
        log.info("[sing] '%s' is an existing song: offering to play it instead", title)
        return hl(f"'{title.title()}' toh asli singer ka gaana hai, main use copy nahi kar{{ta}}. "
                  "Ye wala gaana YouTube pe baja doon?".format(**persona._verb_forms()),
                  f"'{title.title()}' belongs to its artists, so I won't sing it. Shall I play it on YouTube?")
    return perform(ctx, style_of(command), topic_of(command))


_AGAIN = r"^(?:ek\s+aur|aur\s+ek|one\s+more|another(?:\s+one)?|again|phir\s+se|ek\s+baar\s+aur)(?:\s+(?:gaana|song|suna\w*|gaa\w*|please|yaar))*$"
_FAST = r"^(?:fast|tez|faster|upbeat|dance|party)\s+(?:wala|vala|wali|version|one)(?:\s+(?:gaa\w*|suna\w*))?$"
_SAD = r"^(?:sad|dukhi|udaas|udas|emotional)\s+(?:wala|vala|wali|version|one)(?:\s+(?:gaa\w*|suna\w*))?$"
_SLOW = r"^(?:slow|soft|lori|lullaby|dheere)\s+(?:wala|vala|wali|version|one)(?:\s+(?:gaa\w*|suna\w*))?$"


@skill("song again", _AGAIN, _FAST, _SAD, _SLOW, category="general", help=["ek aur", "fast wala", "sad wala"])
def song_again(ctx, command, match):
    """Right after a song: "ek aur" (another one), "fast wala", "sad wala", "slow wala"."""
    last = ctx.state.get("last_song")
    if not last or time.monotonic() - last["at"] > FOLLOW_UP_SECONDS:
        return None
    style = ("fast" if re.match(_FAST, command) else "sad" if re.match(_SAD, command)
             else "lullaby" if re.match(_SLOW, command) else last["style"])
    return perform(ctx, style, last.get("topic", ""))
