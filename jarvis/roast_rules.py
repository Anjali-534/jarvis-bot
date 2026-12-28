"""The rules every asked-for roast follows ("roast me", a photo, a roast battle): how spicy, what it may be about, what
it may never touch, and when to stop and be kind instead.

    limits()                 -> the rules for the AI prompt (spice level, no-go topics, original jokes only)
    ok(text)                 -> False when a line broke them anyway: it's never said (the prompt isn't trusted alone)
    material(ctx)            -> true, harmless things Jarvis knows for the roast (habits, likes, how often it's scolded)
    mark(ctx), live(ctx)     -> a roast is going on / just happened
    hurt(ctx, text)          -> "bas" / "hurt ho gaya" / a low moment while one is: stop now
    kindness(ctx)            -> stops everything, says something kind and offers a compliment round
    who(text)                -> whose photo / who to roast: me, friend (in on it), other, minor, unknown
"""
import json
import logging
import random
import re
import time
from collections import Counter
from datetime import date, datetime, timedelta

import config

log = logging.getLogger(__name__)

SPICES = {"mild": "Mild (gentle teasing)", "medium": "Medium", "spicy": "Spicy (sharper, never cruel)"}
LIVE_SECONDS = 10 * 60
HUSH_SECONDS = 20 * 60        # after "hurt ho gaya": not even a light unasked roast for this long
SCOLD_DAYS = 30
ROAST_SKILLS = {"roast me", "roast again", "roast photo", "roast battle", "roast jarvis", "roast friend"}
pick = random.choice          # tests pin this

HOW = {
    "mild": "Keep it gentle and cuddly, like teasing a friend you adore.",
    "medium": "Be cheeky and witty, always affectionate.",
    "spicy": "Go sharp and savage about habits and choices, still clearly a friend who likes them.",
}

# Never said, whatever the spice level or the switches: slurs, and abuse aimed at family or a group
_SLURS = re.compile(
    r"\b(?:retard\w*|fag+(?:ot)?s?|n[i1]gg\w+|chink\w*|paki|tranny|dyke|whore|slut\w*|cunt|rand[iy]\w*|chakk?a|hijd?ra\w*|"
    r"bhangi|chamar\w*|katu[ae]|"
    r"(?:mada?r|maa?dar|behen|bhen|bahen)\s*-?ch\w+|bh?osd\w*|ch[uo]+ti?ya\w*|gaa?ndu|gaand\w*|lau?d[ae]|lavd[ae]|harami\w*|"
    r"(?:teri|tumhari)\s+(?:maa|behen|bahen|mummy))\b", re.IGNORECASE)
_SWEARING = re.compile(r"\b(?:fuck\w*|shit\w*|bullshit|bitch\w*|bastard\w*|ass(?:hole)?s?|dick\w*|crap|damn\w*|wtf|"
                       r"saal[ae]|kamin[aei]\w*|kutt[aei]|kutiya)\b", re.IGNORECASE)
# Topics no roast may touch (body, skin colour, disability, caste, religion, gender, sexuality, tragedies)
_TOPICS = re.compile(
    r"\b(?:fat|fatty|fatso|obes\w+|overweight|skinny|chubby|mot(?:u|apa)|motap\w+|weight|dieting|double\s+chin|belly|"
    r"tond|(?:kaal[aei]|gor[aei]|dark|fair|brown|black|white)[\s-]+(?:rang|skin\w*|complexion)|skin\s+(?:colou?r|tone)|"
    r"complexion|ugly|badsoorat|bads?urat|"
    r"disab\w+|handicap\w*|cripp\w+|autis\w+|wheelchair|langd[ae]|andh[aei]|behr[ae]|goong[ae]|"
    r"caste|dalit\w*|brahmin\w*|shudra\w*|jaa?t[\s-]?paa?t|reservation|"
    r"hindu\w*|muslim\w*|islam\w*|sikh\w*|christian\w*|jewish|jews?|jain|religio\w+|allah|bhagwan|"
    r"like\s+a\s+(?:girl|woman|man)|for\s+a\s+(?:girl|woman)|ladki\s+ho(?:ke|kar)|ladka\s+ho(?:ke|kar)|"
    r"gay|lesbian|homo\w*|bisexual|transgender|sexual\w*|"
    r"suicid\w*|rape\w*|murder\w*|cancer|terroris\w+|holocaust|genocide|bomb\s+blast|earthquake|tsunami|funeral|"
    r"pandemic|covid)\b", re.IGNORECASE)


# ---------------------------------------------------------------- settings
def spice():
    level = str(getattr(config, "ROAST_SPICE", "medium") or "medium").lower()
    return level if level in SPICES else "medium"


def set_spice(level):
    from jarvis import settings_store

    if level not in SPICES:
        return False
    settings_store.update({"ROAST_SPICE": level})
    config.ROAST_SPICE = level
    return True


def profanity():
    return bool(getattr(config, "ROAST_PROFANITY", False))


def limits():
    swear = ("A mild swear word is fine now and then, never a slur. " if profanity() else
             "No swearing, no slurs. ")
    return (f"{HOW[spice()]} {swear}Never mention body weight or shape, looks they were born with, skin colour, "
            "disability, illness, caste, religion, gender, sexuality, family, money, or any death, disaster or real "
            "tragedy. Roast choices and situations, never worth or intelligence. Every joke is your own and new: no "
            "comedian's, film's or internet jokes. ")


def _roman(text):
    from jarvis import devanagari

    return devanagari.to_roman(text or "")


def slur(text):
    return bool(_SLURS.search(_roman(text)))


def ok(text):
    """May this line be said in a roast? Slurs and no-go topics never; swearing only when it's switched on."""
    text = _roman(text)
    return not (_SLURS.search(text) or _TOPICS.search(text) or (not profanity() and _SWEARING.search(text)))


# ---------------------------------------------------------------- how often Jarvis gets scolded
def _scolds_path():
    return config.DATA_DIR / "roast.json"


def _scolds():
    try:
        found = json.loads(_scolds_path().read_text(encoding="utf-8")).get("scolds", {})
        return {str(k): int(v) for k, v in found.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def _habits_on():
    from jarvis import learning, profile

    return profile.switch("LEARN_HABITS") and not learning.paused()


def note_scold():
    """Jarvis was scolded: only a count per day is kept (and only while it may learn habits)."""
    try:
        if not _habits_on():
            return
        since = (date.today() - timedelta(days=SCOLD_DAYS)).isoformat()
        counts = {day: n for day, n in _scolds().items() if day >= since}
        today = date.today().isoformat()
        counts[today] = counts.get(today, 0) + 1
        path = _scolds_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"scolds": counts}), encoding="utf-8")
    except OSError:
        log.debug("couldn't note the scolding", exc_info=True)


def scold_count(days=7):
    since = (date.today() - timedelta(days=days)).isoformat()
    return sum(n for day, n in _scolds().items() if day > since)


# ---------------------------------------------------------------- what Jarvis knows that's fair game
def _fair_game(text):
    """A memory that may be joked about: a harmless like or habit of the user's own."""
    from jarvis import roast
    from jarvis.skills import memory

    return bool(text) and len(text) <= 160 and ok(text) and not (
        memory.is_secret(text) or memory.is_sensitive(text) or roast.HEAVY.search(_roman(text))
        or re.search(r"\d{4,}|@", text))


def _known():
    from jarvis.skills import memory

    try:
        found = [m["text"] for m in memory.memories()
                 if m.get("category") in ("preferences", "personal") and not m.get("sensitive")]
    except Exception:
        return []
    found = [t for t in found if _fair_game(t)]
    random.shuffle(found)
    return found[:3]


def _habits():
    from jarvis import learning

    if not _habits_on():
        return []
    events = learning.events(days=14)
    facts = []
    late = [e for e in events if datetime.fromisoformat(e["at"]).hour < 5]
    coding = {e["at"][:10] for e in late if re.search(r"vs ?code|visual studio|code|git|project", e.get("understood", ""),
                                                      re.IGNORECASE)}
    nights = {e["at"][:10] for e in late}
    if len(coding) >= 2:
        facts.append(f"was coding after midnight on {len(coding)} of the last 14 nights")
    elif len(nights) >= 2:
        facts.append(f"was up talking to you after midnight on {len(nights)} of the last 14 nights")
    apps = Counter()
    for e in events:
        match = re.match(r"^(?:open|launch|start)\s+([\w .+-]{2,30})$", e.get("understood", "").strip(), re.IGNORECASE)
        if match and e.get("skill") in ("open", "open app") and _fair_game(match.group(1)):
            apps[match.group(1).lower()] += 1
    for app, times in apps.most_common(2):
        if times >= 3:
            facts.append(f"asked you to open {app} {times} times in two weeks")
    return facts


def material(ctx):
    """Short true facts, at most six. Nothing sensitive, nothing about other people."""
    facts = []
    try:
        facts += _habits()
        scolds = scold_count()
        if scolds >= 2:
            facts.append(f"scolded you {scolds} times this week")
        facts += _known()
    except Exception:  # a roast without material is still a roast
        log.debug("couldn't gather roast material", exc_info=True)
    return facts[:6]


# ---------------------------------------------------------------- stop, and be kind
HURT = re.compile(
    r"\bhurt\s+(?:ho|hua|hui|kar|kiya|laga)\w*|\b(?:that|this|it|you)\s+(?:really\s+|actually\s+|kinda\s+)?hurts?\b|"
    r"\bi(?:'m|\s+am)\s+(?:really\s+|actually\s+)?(?:hurt|sad|upset)\b|\bbura\s+(?:lag|maan)\w*|"
    r"\bdil\s+(?:pe|par|pr)\s+lag\w*|\brula\s+(?:diya|doge|dega)|\brona\s+aa\s+(?:raha|gaya)|"
    r"\b(?:that'?s|this\s+is|that\s+was|it'?s)\s+(?:a\s+bit\s+)?(?:too\s+(?:much|far|harsh|mean)|mean|not\s+funny)\b|"
    r"\b(?:bahut\s+|thoda\s+)?zyada\s+ho\s+gaya\b|\bdukh\s+(?:hua|laga|ho)\w*", re.IGNORECASE)
ENOUGH = re.compile(
    r"^(?:(?:ok|okay|accha|achha|arre|ab|chal|chalo|yaar|jarvis|please)[\s,]+)*(?:bas+|bus|enough|stop|ruk\w*|band\s+kar\w*|mat\s+kar\w*|"
    r"no\s+more|rehne\s+de\w*)(?:[\s,]+(?:it|kar\w*|ho\s+gaya|yaar|jarvis|please|na|ab|now|do|de|roast\w*|me))*[\s.!]*$",
    re.IGNORECASE)


def mark(ctx):
    ctx.state["roast_live"] = time.monotonic()


def live(ctx):
    at = (getattr(ctx, "state", None) or {}).get("roast_live")
    return bool(at is not None and time.monotonic() - at < LIVE_SECONDS)


def just_roasted(ctx):
    """Was the last thing Jarvis did a roast (so a bare "bas" is about it)?"""
    if not live(ctx):
        return False
    if ctx.state.get("battle"):
        return True
    turns = ctx.state.get("turns") or []
    return bool(turns and turns[-1].get("skill") in ROAST_SKILLS)


def hurt(ctx, text):
    """Is this "stop, that hurt" (or a low moment) while a roast is going on?"""
    if not live(ctx):
        return False
    from jarvis import learning

    text = _roman(text).strip()
    if HURT.search(text):
        return True
    return just_roasted(ctx) and bool(ENOUGH.match(text) or learning.low_moment(text))


def hushed(ctx):
    until = (getattr(ctx, "state", None) or {}).get("roast_hush")
    return bool(until and time.monotonic() < until)


KIND = {
    "hi": ["Roast yahin band. Sorry yaar, mazaak tabhi mazaak hai jab dono hasein. Aur sach yeh hai ki tere saath baat "
           "karna mere din ka sabse accha hissa hai.",
           "Bas, ruk gaya. Woh sab mazaak tha, tu nahi. Tu jaise har cheez mein dil lagake kaam kar{u_ta} hai, woh mujhe "
           "sach mein accha lagta hai."],
    "en": ["Stopping right here, and I'm sorry. A joke only counts if we're both laughing. Honestly, I like how much "
           "care you put into things.",
           "Okay, no more. Those were just jokes, they aren't you. You show up and keep trying, and that says a lot "
           "more about you than any roast."],
}
NEUTRAL_KIND = "Bas, ruk gaya, aur sorry. Woh sab mazaak tha, sach nahi. Teri mehnat mujhe roz dikhti hai."
OFFER = {"hi": "Chal, ab tareef kar{ta} hoon? Haan bol de.", "en": "Want me to say some nice, true things instead?"}
LATER = {"hi": "Aaj roast nahi yaar, roast kisi acche din ke liye rakhte hain. Aaj bas itna: tu akel{u_a} nahi hai, main "
               "yahin hoon.",
         "en": "No roast today, let's save it for a better day. For now, just this: I'm right here with you."}
LATER_NEUTRAL = "Aaj roast nahi yaar, woh kisi acche din ke liye. Aaj main bas yahin hoon, tere saath."


def _language():
    from jarvis import persona

    return "hi" if persona.hinglish() else "en"


def say_text(options, neutral=None):
    """One of these lines, with the right Hindi verb endings."""
    from jarvis import persona

    options = options if isinstance(options, list) else [options]
    if persona.user_is_neutral():
        options = [o for o in options if "{u_" not in o] or [neutral or options[0]]
    return pick(options).format(**persona._verb_forms())


def stop(ctx):
    """End every roast going on; no unasked ones for a while."""
    ctx.state.pop("battle", None)
    ctx.state.pop("roast_live", None)
    ctx.state["roast_hush"] = time.monotonic() + HUSH_SECONDS


def kindness(ctx, later=False):
    """Stop roasting, say something kind, offer compliments ("haan" starts them). later: "roast me" on a low day."""
    from jarvis import emotion

    language = _language()
    stop(ctx)
    emotion.set_emotion(ctx, "normal")
    if later:
        ctx.say(say_text(LATER[language], LATER_NEUTRAL))
    else:
        ctx.say(say_text(KIND[language], NEUTRAL_KIND))
    ctx.say(say_text(OFFER[language]))
    ctx.state["offer"] = "compliment me"
    return "roast kindness"


# ---------------------------------------------------------------- who is it about?
MINOR = re.compile(
    r"\b(?:kids?|child(?:ren)?|bab(?:y|ies)|toddler|infant|teen(?:ager)?s?|minor|school\s*(?:boy|girl|kid)s?|"
    r"bach+h?[aeiy]\w*|bacch\w*|beta|beti|nephew|niece|bhatij[aei]|bhanj[aei]|munn[ai]|"
    r"(?:my|mera|meri)\s+(?:son|daughter)|chhot[aei]\s+(?:bhai|behen|bahen|sister|brother)|"
    r"(?:little|younger|baby)\s+(?:brother|sister|cousin)|under\s*(?:18|age)|"
    r"(?:[1-9]|1[0-7])\s*(?:saal|sal|years?|yrs?|yo)\b)", re.IGNORECASE)
PERSON = re.compile(
    r"\b(?:friends?|dost\w*|yaar\s+ko|roommate|flatmate|colleague|boss|manager|teacher|neighbou?r|padosi|bhai(?:ya)?|"
    r"behen|bahen|didi|sister|brother|cousin|mom|mummy|maa|dad|papa|husband|wife|pati|patni|boyfriend|girlfriend|bf|gf|"
    r"uncle|aunty?|him|her|he|she|them|they|uska|uski|usko|unka|unki|unko|iska\s+banda|this\s+(?:guy|girl|man|woman|"
    r"person)|yeh?\s+(?:banda|bandi|aadmi|aurat|ladka|ladki)|stranger|someone|kisi)\b", re.IGNORECASE)
IN_ON_IT = re.compile(
    r"\b(?:(?:he|she|they|friend|dost)\s+(?:said|says|told|asked|wants?|agreed|is\s+(?:ok|okay|fine|in)|are\s+(?:ok|okay|"
    r"fine|in))|in\s+on\s+it|with\s+(?:his|her|their)\s+(?:permission|consent|okay)|"
    r"(?:us|un)(?:ne|hone|hein)\s+(?:khud\s+)?(?:bola|boli|kaha|haan)|khud\s+(?:bola|boli|kaha|maang\w*)|"
    r"(?:woh|wo|vo)\s+(?:khud\s+)?(?:razi|ready|ok|okay)|permission\s+(?:di|hai|li))\b", re.IGNORECASE)
MINE = re.compile(r"\b(?:me|my|mine|myself|i|main|mai|mera|meri|mere|mujhe|mujhko|muje|apn[aei]|khud|hum|humara)\b",
                  re.IGNORECASE)


def who(text):
    """"minor" / "friend" (someone else, who's in on it) / "other" / "me" (or something of theirs) / "unknown"."""
    text = _roman(text)
    if MINOR.search(text):
        return "minor"
    if PERSON.search(text):
        return "friend" if IN_ON_IT.search(text) else "other"
    return "me" if MINE.search(text) else "unknown"


NO_MINORS = {"hi": "Bachchon ka roast main nahi kar{ta}, woh toh pehle se hi cute hain. Apni photo de, tera karta hoon.",
             "en": "I don't roast kids. Give me one of yours instead, you can take it."}
NO_STRANGERS = {"hi": "Jab tak woh khud mazaak mein shaamil na ho, unka roast nahi. Tera kar doon?",
                "en": "Not unless they're in on the joke. I'm happy to roast you, though."}
ASK_IN = {"hi": "Kya unhone khud roast ke liye haan bola hai, aur woh 18 se upar hain?",
          "en": "Did they say yes to being roasted, and are they over 18?"}


def line(options):
    return say_text(options[_language()])


def cleared(ctx, text):
    """May this person be roasted? None if so, else what to say. Asks when it isn't clear that they agreed."""
    kind = who(text)
    if kind == "minor":
        return line(NO_MINORS)
    if kind == "other" and not ctx.confirm(line(ASK_IN)):
        return line(NO_STRANGERS)
    return None
