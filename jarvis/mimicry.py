"""Mimicry, the fun kind: character voices, talking like you, your own (consented) voice, and the hard rule against
imitating real people.

    understand(text)         -> Request(kind, ...) for "X ki tarah bol", "X ki awaaz mein", "sound like X", ...
                                kind: "character" | "effect" | "me" (talk like me) | "my_voice" | "refuse" | None
    set_mode(ctx, ...) / mode(ctx) / clear(ctx)
    prompt_for(ctx)          -> the chat prompt's character / your-style note ("" when none)
    restyle(ctx, text)       -> a fixed skill's reply rewritten in the character's style (same facts), via the AI
    voice_style(ctx)         -> VoiceStyle(prosody, effect, own_voice) for jarvis.voice, or None

Characters are generic archetypes only (CHARACTERS): a cricket commentator, a news anchor, a filmy villain, a dadi,
a pirate, a robot, a dramatic narrator, an excited YouTuber, a filmy hero, a little kid. Each one is the AI rewriting
the reply in that style (every line written fresh: no quotes from films or shows), plus prosody (rate / pitch / volume)
and sometimes an audio effect (jarvis.voice_fx), in the current voice. "normal ho ja" ends it.

Real people are never imitated: a celebrity, politician, actor, singer, or a friend or family member ("Modi ki awaaz",
"Shah Rukh jaisa bol", "mummy ki awaaz mein") gets a friendly no and a generic character instead. Anything that names
someone who isn't a known archetype counts as a real person.
"""
import difflib
import logging
import re
import time
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

MODE_SECONDS = 20 * 60      # a character / style mode ends after this long without being used


@dataclass(frozen=True)
class Character:
    key: str
    names: tuple            # what people call it (Roman; Devanagari arrives romanised)
    style: str              # for the AI: who is talking and how (generic, written fresh)
    rate: int = 0           # prosody: percent
    pitch: int = 0          # Hz
    volume: int = 0         # percent
    effect: str | None = None
    hi: str = ""            # what Jarvis says when it starts (Hinglish)
    en: str = ""


CHARACTERS = {c.key: c for c in (
    Character("commentator", ("cricket commentator", "commentator", "cricket commentary", "commentary", "commentry",
                              "kriket kamentetar", "kamentetar", "kamentri"),
              "an excited cricket commentator: fast, breathless, cricket words (boundary, wicket, what a shot!), "
              "building to a big finish", 18, 6, 5, "radio",
              "Aur ye raha commentary box se live!", "And we are live from the commentary box!"),
    Character("anchor", ("news anchor", "newsreader", "news reader", "anchor", "news wala", "news wale",
                         "samachar", "news presenter", "nyuj enkar", "enkar"),
              "a crisp TV news anchor: formal, headline first, calm authority, 'breaking news' energy", -3, -2, 3,
              None, "Namaskar, ab sunte hain aaj ki badi khabar.", "Good evening, here is the big story."),
    Character("villain", ("filmy villain", "villain", "vilan", "bad guy", "khalnayak", "khalnayak wala", "vilen"),
              "an over-the-top filmy villain: menacing, dramatic pauses, an evil 'hahaha', grand threats about "
              "harmless things", -10, -12, 5, "hall",
              "Hahaha... ab main bolunga!", "Hahaha... now I shall speak!"),
    Character("dadi", ("dadi", "dadi maa", "dadi amma", "nani", "nani maa", "granny", "grandma", "grandmother",
                       "old lady", "budhiya"),
              "a loving dadi (grandmother): warm, slow, calls the listener 'beta', homely examples from the kitchen "
              "and village, a gentle moral at the end", -15, -4, -3, "tremble",
              "Aao beta, baitho, dadi samjhati hai.", "Come sit, dear, granny will explain."),
    Character("pirate", ("pirate", "samudri daaku", "samudri lutera", "jahazi", "pirate captain", "pairate"),
              "a jolly pirate captain: 'arr', 'matey', sea and treasure words, loud and cheerful", -2, -6, 5, None,
              "Arr matey, captain bol raha hai!", "Arr matey, the captain speaks!"),
    Character("robot", ("robot", "robo", "machine", "android", "cyborg", "rowbot"),
              "a friendly robot: short precise sentences, 'beep boop', 'processing', numbers and percentages",
              -5, -8, 0, "robot", "Beep boop. Robot mode chalu.", "Beep boop. Robot mode activated."),
    Character("narrator", ("dramatic narrator", "narrator", "story narrator", "movie trailer", "trailer voice",
                           "trailer", "kathavachak", "sutradhar"),
              "an epic movie-trailer narrator: deep, slow, dramatic, 'in a world where...' style build-ups about "
              "everyday things", -12, -10, 5, "hall",
              "Ek aisi duniya mein... jahan har sawaal ka jawab hai...", "In a world... where every question has an answer..."),
    Character("youtuber", ("excited youtuber", "youtuber", "you tuber", "vlogger", "influencer", "yutuber",
                           "youtube wala", "youtube wali"),
              "an excited YouTuber: hyped, 'what's up guys', asks the listener to hit like and subscribe, lots of "
              "energy", 15, 8, 5, None,
              "Hello doston, kya haal hai, aaj ka topic ekdum mast hai!", "What's up guys, today's topic is insane!"),
    Character("hero", ("filmy hero", "dramatic hero", "hero", "superhero", "bollywood hero", "action hero",
                       "heero"),
              "a dramatic filmy hero: confident, heroic one-liners written fresh, slow-motion swagger", -5, -3, 6,
              None, "Darr mat, hero aa gaya hai!", "Fear not, the hero is here!"),
    Character("kid", ("bachcha", "bachche", "bacche", "baccha", "chhota bachcha", "kid", "little kid", "child",
                      "chota bachcha", "cartoon"),
              "an excited little kid: simple words, lots of 'wow!' and questions, giggly", 8, 10, 0, "chipmunk",
              "Yaaay! Ab main chhota bachcha hoon!", "Yay! I'm a little kid now!"),
)}

# Voice-only styles: "patli awaaz mein bol", "echo wali awaaz mein" (no rewrite, just the effect)
EFFECT_WORDS = {
    "patli": "chipmunk", "patla": "chipmunk", "pateli": "chipmunk", "chipmunk": "chipmunk", "squeaky": "chipmunk",
    "moti": "giant", "mota": "giant", "bhaari": "giant", "bhari": "giant", "gehri": "giant", "deep": "giant",
    "giant": "giant", "rakshas": "giant", "monster": "giant",
    "echo": "echo", "goonj": "echo", "hall": "hall", "radio": "radio", "phone": "radio", "telephone": "radio",
    "alien": "alien", "elian": "alien", "slow motion": "slowmo", "slowmo": "slowmo", "slow mo": "slowmo",
    "fast forward": "fast", "kaanpti": "tremble",
}
# Generic roles the AI can play (no special voice): fine, they aren't anyone in particular
GENERIC_ROLES = set("""teacher professor doctor coach poet shayar shayari king raja maharaja queen rani detective
cowboy scientist chef astronaut ghost bhoot monk sage baba yogi wizard jaadugar magician soldier fauji policeman police
lawyer judge tourist guide salesman salesperson shopkeeper dukandar waiter pilot farmer kisan gamer rapper rockstar
mentor philosopher genie jinn alien sportscaster announcer reporter journalist tutor principal""".split())
SELF_WORDS = {"meri", "mere", "mera", "my", "khud", "apni khud", "humari", "hamari", "mujh", "myself", "me"}
# Words in the "who" slot that aren't anyone (so it isn't mimicry at all): languages, "like before", pronouns
NOT_ANYONE = set("""is us iss uss aise waise jaise kaise pehle pahle phir normal normally hindi english angrezi
hinglish punjabi bengali tamil telugu marathi gujarati urdu kannada malayalam insaan human person aadmi dost yaar
uski unki iski inki usi isi tumhari tumhare tera teri tere apni apna apne jarvis tum tu aap you your yours its this that kis jis kaun kya kaisa kaisi
the a an ki ke ka same pichli last baar time din kal aaj accha achha theek sahi aur ek kisi kisi koi kuch sab
log logon dusre doosre other others normal wali wala dheemi dheeme dheere dheema tez zor zyada unchi oonchi
halki halke soft loud low high slow fast pyari pyaari meethi mithi sweet badi bada chhoti chhota kam saaf clear
ladki ladka aurat mard female male woman man girl boy""".split())
# Family: always a particular person ("mummy ki awaaz mein"). People around you: only with "my" ("mere dost jaisa").
RELATIONS = set("""mummy mumma mummi mom mommy mother maa mama papa pappa dad daddy father pitaji pita bhai bhaiya
bro brother didi behen bahen sister wife biwi patni husband pati boyfriend girlfriend bf gf uncle aunty aunt chacha
chachi mausi mausa bua fufa taya tayi sasur saas beta beti son daughter cousin""".split())
SOCIAL = set("""boss friend dost saheli neighbour padosi colleague manager sir madam teacherji crush""".split())
POSSESSIVE = {"meri", "mere", "mera", "my", "hamari", "humari", "hamare", "uski", "uska", "uske", "unki", "unka",
              "unke", "iski", "iska", "her", "his", "their", "our"}
# Some well-known real people, so a bare "talk like X" is caught even without "ki awaaz" (the slot catches the rest)
KNOWN_PEOPLE = ("modi", "narendra modi", "rahul gandhi", "kejriwal", "yogi adityanath", "amit shah", "amitabh",
                "bachchan", "shahrukh", "shah rukh", "shaharukh", "srk", "salman", "salaman", "aamir", "akshay",
                "ranveer", "ranbir", "hrithik", "alia", "deepika", "priyanka", "katrina", "kangana", "kapil sharma",
                "arijit", "lata", "kishore", "sonu nigam", "badshah", "honey singh", "sachin", "virat", "kohli",
                "kohali", "dhoni", "rohit sharma", "trump", "obama", "biden", "elon musk", "musk", "taylor swift",
                "putin", "gabbar", "mogambo", "rajinikanth", "rajnikant", "prabhas", "allu arjun", "sidhu",
                "ravish kumar", "arnab", "carryminati", "bhuvan bam", "mr beast", "mrbeast")

REFUSE_LINE = {
    "hi": "Asli logon ki awaaz ya andaaz copy nahi karta yaar, par ek dramatic hero wali style try karun?",
    "en": "I don't copy real people's voices or styles, but shall I try a dramatic hero style instead?",
}
OFFER = "filmy hero ki tarah bol"


@dataclass
class Request:
    kind: str | None                  # character | effect | me | my_voice | refuse | None
    character: Character | None = None
    effect: str | None = None
    role: str = ""                    # a generic role ("teacher") for the AI
    who: str = ""                     # who was named (for the log)
    rest: str = ""                    # the task in the same sentence ("aaj ka weather bata")


# ---------------------------------------------------------------- reading the request
_VERB = (r"(?:bol\w*|bata\w*|samjha\w*|baat\s+kar\w*|baat|sun\w*|suna\w*|gaa\w*|padh\w*|kar\w*|speech|ban\w*|nikal\w*|"
         r"likh\w*|explain|say|tell|talk|speak|read|sing)")
_AWAAZ = r"(?:awaaz|awaz|aawaz|aawaaz|avaaz|avaz|aavaaz|aavaz|aawaj|awaj|voice)"
_IN = r"(?:mein|me|main|mai|mei|men)"
_SPLITS = [  # (regex with the "who" on the left, what it means)
    rf"\s+(?:ki|ke|ka|kee)\s+{_AWAAZ}\s+(?:{_IN}|nikal\w*|ban\w*)\b",       # "X ki awaaz mein", "X ki awaaz nikal"
    rf"\s+(?:jaisa|jaisi|jaise|jesa|jesi|jese)\s+(?:hi\s+)?(?:{_AWAAZ}\s+(?:{_IN}\s+)?)?(?={_VERB}|$)",
    rf"\s+(?:ki|ke|kee)\s+(?:tarah|tareh|tarha|tareeke\s+se|tarike\s+se|andaaz\s+{_IN}|andaz\s+{_IN}|style\s+{_IN})",
    rf"\s+(?:wali|wala|vali|vala)?\s*(?:style|andaaz|andaz|stail)\s+{_IN}",
    rf"\s+(?:tarah|tareh|tarha)\s+(?={_VERB})",                             # "meri tarah bol"
    rf"\s+(?:wali|wala|vali|vala)\s+{_AWAAZ}\s+{_IN}",
    rf"\s+{_AWAAZ}\s+{_IN}",                                                 # "patli awaaz mein bol"
    r"\s+(?:ki|ke|ka)\s+(?:nakal|naqal|nakkal|mimicry|mimikri|impression)\b",
    r"\s+ban\s*(?:ke|kar|ja|jao|kr)\b",
]
_ENGLISH = [
    r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:talk|speak|sound|act|reply|answer)\s+(?:like|as)\s+(?P<who>.+?)"
    r"(?:\s+(?:please|now|for\s+me|from\s+now\s+on))*$",
    r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?(?:imitate|impersonate|mimic|copy\s+the\s+voice\s+of)\s+"
    r"(?P<who>.+?)(?:'s\s+voice)?(?:\s+(?:please|now|for\s+me))*$",
    r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?do\s+(?:an?\s+)?(?:impression|impersonation|voice)\s+of\s+(?P<who>.+?)$",
    r"^(?:(?:can|could|will)\s+you\s+)?(?:please\s+)?do\s+(?:an?\s+|your\s+(?:best\s+)?)?(?P<who>.+?)\s+"
    r"(?:impression|impersonation|voice)$",
    r"^(?P<rest>.*?)\s*\bin\s+(?:the\s+)?(?:voice\s+of\s+(?P<who2>.+?)|(?P<who>[\w' ]+?)(?:'s|s')?\s+voice)"
    r"(?:\s+(?:please|now))*$",
    r"^(?:please\s+)?pretend\s+(?:to\s+be|you(?:'re|\s+are))\s+(?P<who>.+?)(?:\s+and\s+(?P<rest>.+))?$",
    r"^(?P<rest>(?:please\s+)?(?:tell|say|explain|read|describe|give|narrate|announce|teach|sing)\b.*?)\s+"
    r"(?:like|as)\s+(?P<who>(?:a|an|the)\s+[\w' ]+?)(?:\s+would)?$",
    r"^(?P<rest>(?:please\s+)?(?:tell|say|explain|read|describe|give|narrate|announce|teach|sing)\b.*?)\s+"
    r"(?:like|as)\s+(?P<who>[\w' ]+?)(?:\s+would)?$",
    r"^(?P<rest>.*?)\s*\bin\s+(?:a|an)\s+(?P<who>[\w' ]+?)\s+(?:style|voice|accent)(?:\s+please)?$",
]
_LEAD = re.compile(r"^(?:(?:please|jarvis|zara|jara|ab|abhi|ek\s+baar|yaar|toh|to|hey|ok|okay|chalo|accha|achha)\s+)+")
_TAIL_VERB = re.compile(rf"^\s*(?:{_VERB})(?:\s+(?:do|de|dena|na|please|yaar|zara|ke|kar|ab|mujhe|hume|humein|sab))*\s*",
                        re.IGNORECASE)


def _roman(text):
    from jarvis import devanagari

    roman = devanagari.to_roman(text or "").lower()
    roman = re.sub(r"[^\w\s']", " ", roman)
    return re.sub(r"\s+", " ", roman).strip()


def _alike(a, b):
    return a == b or (len(a) > 3 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def find_character(words):
    """The archetype named by the END of `words` (a token list): (Character, how many words), or (None, 0)."""
    best = (None, 0)
    for character in CHARACTERS.values():
        for name in character.names:
            parts = name.split()
            if len(parts) > len(words) or len(parts) <= best[1]:
                continue
            tail = words[-len(parts):]
            if all(_alike(w, p) for w, p in zip(tail, parts)):
                best = (character, len(parts))
    return best


def _known_person(text):
    return any(re.search(rf"\b{re.escape(name)}\b", text) for name in KNOWN_PEOPLE)


def classify(who, right=""):
    """Who was named -> a Request (the slot is the words before "ki tarah", after "sound like", ...). right: what
    followed ("aaj ka weather bata"); words before the name are part of the task too ("aaj ka weather X ki tarah
    bata")."""
    words = _LEAD.sub("", who.strip()).split()
    while words and words[0] in ("a", "an", "the", "like", "kisi", "ek", "koi"):
        words = words[1:]
    while words and words[-1] in ("wali", "wala", "vali", "vala", "jaisa", "jaisi", "style", "type", "waali", "waala",
                                  "would", "do", "does") and find_character(words)[0] is None:
        words = words[:-1]
    if not words:
        return Request(None)
    text = " ".join(words)

    def task(size):
        lead = " ".join(words[:-size]) if size < len(words) else ""
        return (lead + " " + right.strip()).strip() if lead else _clean_rest(right)

    if _known_person(text):  # before the archetypes: "Amitabh Bachchan" isn't a "bachcha"
        return Request("refuse", who=text)
    character, size = find_character(words)
    if character is not None:
        before = words[-size - 1] if size < len(words) else ""
        if before in POSSESSIVE or before in RELATIONS:  # "meri dadi ki awaaz": a particular, real person
            return Request("refuse", who=text)
        return Request("character", character, character.effect, who=text, rest=task(size))
    last = words[-1]
    two = " ".join(words[-2:])
    if two in EFFECT_WORDS or last in EFFECT_WORDS:
        size = 2 if two in EFFECT_WORDS and len(words) >= 2 else 1
        return Request("effect", effect=EFFECT_WORDS.get(two) if size == 2 else EFFECT_WORDS[last], who=text,
                       rest=task(size))
    social = any(w in SOCIAL and i and words[i - 1] in POSSESSIVE for i, w in enumerate(words))
    if _known_person(text) or any(w in RELATIONS for w in words) or social:
        return Request("refuse", who=text)
    if text in SELF_WORDS or last in SELF_WORDS:
        return Request("me", who=text, rest=task(1))
    if last in GENERIC_ROLES:
        return Request("character", role=last, who=text, rest=task(1))
    if all(w in NOT_ANYONE | SOCIAL for w in words) or last in NOT_ANYONE | SOCIAL:
        return Request(None)
    return Request("refuse", who=text)  # a name that isn't an archetype: a real person (or a film's)


def _clean_rest(rest):
    rest = _TAIL_VERB.sub("", rest.strip())
    rest = re.sub(r"^(?:aur|and|phir|then)\s+", "", rest)
    return rest.strip(" ,.")


def understand(text):
    """What a mimicry request asks for, or Request(None) if it isn't one."""
    t = _roman(text)
    if not t:
        return Request(None)
    if re.search(rf"\b(?:meri|mere|my|apni\s+khud\s+ki)\s+(?:own\s+)?{_AWAAZ}\s+(?:{_IN}|use)\b|\b(?:in|with)\s+my\s+"
                 rf"(?:own\s+)?voice\b|\bmy\s+own\s+voice\b", t):
        return Request("my_voice", rest=_clean_rest(re.split(rf"{_AWAAZ}\s+(?:{_IN}|use)|my\s+(?:own\s+)?voice", t,
                                                            maxsplit=1)[-1]))
    for pattern in _ENGLISH:
        found = re.match(pattern, t)
        if found:
            groups = found.groupdict()
            who = groups.get("who") or groups.get("who2") or ""
            result = classify(who)
            if result.kind:
                if result.kind != "refuse":  # "explain recursion like a granny": the verb is part of the task
                    result.rest = re.sub(r"^please\s+", "", (groups.get("rest") or "").strip())
                return result
    for split in _SPLITS:
        found = re.search(split, t)
        if not found:
            continue
        left, right = t[:found.start()], t[found.end():]
        result = classify(left, right)
        if result.kind:
            return result
    if _known_person(t) and re.search(rf"\b(?:{_AWAAZ}|nakal|naqal|mimicry|impression|imitate|impersonate|"
                                      r"sound\s+like|jaisa|jaisi|ki\s+tarah)\b", t):
        return Request("refuse", who=t)
    return Request(None)


# ---------------------------------------------------------------- the mode (per conversation)
@dataclass
class Mode:
    kind: str                       # character | effect | me | my_voice
    character: Character | None = None
    effect: str | None = None
    role: str = ""
    at: float = field(default_factory=time.monotonic)


def set_mode(ctx, request):
    mode_ = Mode(request.kind, request.character, request.effect, request.role)
    ctx.state["mimic"] = mode_
    attach_voice(ctx)
    log.info("[mimic] %s%s", request.kind, f": {request.character.key}" if request.character else
             f": {request.effect}" if request.effect else f": {request.role}" if request.role else "")
    return mode_


def mode(ctx):
    """The mode in force (refreshed by use), or None once it has expired."""
    state = getattr(ctx, "state", None) or {}
    found = state.get("mimic")
    if not isinstance(found, Mode):
        return None
    if time.monotonic() - found.at > MODE_SECONDS:
        state.pop("mimic", None)
        return None
    found.at = time.monotonic()
    return found


def clear(ctx):
    found = ctx.state.pop("mimic", None)
    return isinstance(found, Mode)


def describe(found):
    if found.character is not None:
        return found.character.style
    if found.role:
        return f"a generic {found.role} (not any real person)"
    return ""


# ---------------------------------------------------------------- the words (AI)
NO_REAL_PEOPLE = ("Write every line fresh: never quote films, shows, songs or real people, never use a real "
                  "person's catchphrases, and never claim to be or imitate any real person.")


def prompt_for(ctx):
    """The chat prompt's note for the mode in force ("" when none)."""
    found = mode(ctx)
    if found is None:
        return ""
    if found.kind == "character" and describe(found):
        return (f" Right now you play a character: {describe(found)}. Answer fully in that style with the same "
                f"facts, in the user's usual language. {NO_REAL_PEOPLE}")
    if found.kind == "me":
        note = my_style_note(ctx)
        return f" {note}" if note else ""
    return ""


def my_style_note(ctx):
    """'Talk like me': the learned style (Hinglish mix, length, the writing-style summary) and the user's own recent
    wording, as TEXT style only."""
    from jarvis import learning

    facts = []
    try:
        style = learning.style_text()
        if style:
            facts.append(style.replace("The user prefers: ", "").rstrip("."))
        writing = learning.writing_style()
        if writing:
            facts.append(writing.rstrip("."))
    except Exception:
        log.debug("[mimic] couldn't read the learned style", exc_info=True)
    recent = [m["content"] for m in (ctx.state.get("ai_history") or []) if m.get("role") == "user"][-4:]
    recent += [t.get("you", "") for t in (ctx.state.get("turns") or [])][-3:]
    seen, mine = set(), []
    for line in recent:
        line = " ".join(str(line).split())[:80]
        if line and line not in seen and not line.startswith("["):
            seen.add(line)
            mine.append(line)
    words = f" Their own recent words: {' | '.join(mine[-4:])}." if mine else ""
    about = f" How they talk: {'; '.join(facts)}." if facts else ""
    return ("Reply the way the user talks, as text only: mirror their Hinglish/English mix, their fillers and their "
            f"usual length, naturally, without exaggerating or mocking.{about}{words}")


REWRITE = ("Rewrite the assistant's reply below in this style: {style}. Keep every fact, number, name and time exactly, "
           "the same language and script, and about the same length (at most two sentences more). " + NO_REAL_PEOPLE
           + " Reply with the rewritten text only.")


def restyle(ctx, text):
    """A fixed skill's reply in the character's style (or the user's), by the AI. The original if anything's off."""
    import config

    found = mode(ctx)
    if found is None or not text or not config.AI_API_KEY or len(text) > 600:
        return text
    style = describe(found) if found.kind == "character" else my_style_note(ctx) if found.kind == "me" else ""
    if not style:
        return text
    try:
        from jarvis.skills import ai

        status, new = ai.complete(REWRITE.format(style=style), [], text, max_tokens=160)
    except Exception as exc:
        log.info("[mimic] couldn't restyle: %s", exc)
        return text
    if status >= 400:
        return text
    new = ai.strip_markdown(str(new or "")).strip().strip('"')
    if not new or any(number not in new for number in re.findall(r"\d+(?:[.:]\d+)?", text)):
        return text  # a fact got lost: the plain reply is better than a wrong funny one
    return new


# ---------------------------------------------------------------- the voice
@dataclass
class VoiceStyle:
    prosody: object = None          # emotion.Prosody: replaces the emotion's while a character speaks
    effect: str | None = None       # a jarvis.voice_fx effect on every sentence
    own_voice: bool = False         # your consented voice clone (jarvis.my_voice), short lines


def voice_style(ctx):
    """How the voice should sound now (jarvis.voice asks before each reply), or None for the normal voice."""
    from jarvis import emotion

    found = mode(ctx)
    if found is not None and found.kind == "character" and found.character is not None:
        c = found.character
        return VoiceStyle(emotion.Prosody(c.rate, c.pitch, c.volume), c.effect)
    if found is not None and found.kind == "effect" and found.effect:
        return VoiceStyle(None, found.effect)
    own = found is not None and found.kind == "my_voice"
    try:
        from jarvis import my_voice

        own = (own and my_voice.ready()) or my_voice.enabled()
    except Exception:
        own = False
    return VoiceStyle(own_voice=True) if own else None


def attach_voice(ctx):
    """Let the voice ask for the style before each reply (it follows the mode as it changes or expires)."""
    voice = getattr(ctx, "voice", None)
    if voice is not None and not callable(getattr(voice, "style", None)):
        try:
            voice.style = lambda: voice_style(ctx)
        except AttributeError:
            pass


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


def refusal():
    return hl(REFUSE_LINE["hi"], REFUSE_LINE["en"])
