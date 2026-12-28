"""Roast battles ("roast battle karte hain") and "roast Jarvis": the user roasts, Jarvis reacts and fires back.

    start(ctx, scored=True)     -> the opening line; from now on what the user says is their roast
    intercept(ctx, command)     -> the router asks this first: the skill name if it was a move (or "that hurt"), else None

A battle is best of 5 (first to 3). One AI call per round writes Jarvis's comeback, the judge's line and who won it;
without the AI, or if it breaks the rules, Jarvis has a few lines of its own. Real commands ("open notepad") still
work in the middle. "bas" or "hurt ho gaya" ends it kindly (jarvis.roast_rules).
"""
import logging
import re
import time

import config
from jarvis import roast_rules as rules

log = logging.getLogger(__name__)

ROUNDS, TO_WIN = 5, 3
IDLE_SECONDS = 5 * 60          # nobody said anything for this long: the battle is over
# A real command in the middle of a battle: starts like one, short, and a skill knows it
_COMMAND = re.compile(r"^(?:open|close|play|pause|set|call|send|search|remind|turn|mute|unmute|volume|take|show|"
                      r"what(?:'s| is) the (?:time|date|weather)|what time|kitne baje|help|roast\s+(?:on|off)|serious mode|"
                      r"new chat|go to sleep|[\w ]{2,25}\s(?:khol|kholo|kholna|band kar|band karo|chala|chalao|baja|bajao|"
                      r"laga|lagao)(?:\s(?:do|de|na))?$)", re.IGNORECASE)
_SKIP = re.compile(r"^(?:tu|tum|aap|you)\s+(?:pehle|start|first|go\s+first|shuru\s+kar\w*)$|^(?:you\s+go\s+first|pass|skip)$",
                   re.IGNORECASE)
_END = re.compile(r"\b(?:end|quit|leave|cancel|finish|khatam|band)\b.*\bbattle\b|\bbattle\b.*\b(?:khatam|band|over|end|"
                  r"off)\b|^i\s+(?:give\s+up|surrender)$|^(?:haar|main haar)\s+(?:gayi|gaya|maan\w*)$", re.IGNORECASE)

LINES = {
    "start": {"hi": "Roast battle! Best of five, ek tera, ek mera, aur judge bhi main hi laaya hoon. Pehla vaar tera, chal!",
              "en": "Roast battle! Best of five: you, then me, and I brought a judge. You go first, hit me!"},
    "start_jarvis": {"hi": "Accha, aaj mera number? Theek hai, maar. Par wapas zaroor aayega.",
                     "en": "Oh, it's my turn on the grill? Go on then. Fair warning, I fire back."},
    "foul": {"hi": "Foul! Judge bolta hai yeh wali line allowed nahi. Dobara, gaali ke bina.",
             "en": "Foul! The judge isn't having that one. Try again, without the slur."},
    "score": {"hi": "Round {n}: tu {you}, main {me}.", "en": "Round {n}: you {you}, me {me}."},
    "won": {"hi": ["{you}-{me}, tu jeet {u_gaya}! Maan liya, aaj ka champion tu hai. Main apni beizzati log file mein save "
                   "kar raha hoon."],
            "en": ["{you}-{me}, you win! Fair and square. I'm saving that defeat to a log file so I can train on it."]},
    "lost": {"hi": ["{me}-{you}, yeh round mere naam! Par sach mein, teri lines mast thi. Rematch kabhi bhi."],
             "en": ["{me}-{you}, I take this one! You had some great lines, though. Rematch any time."]},
    "draw": {"hi": ["{you}-{me}, barabar! Judge bhi confuse ho gaya. Dono champion."],
             "en": ["{you}-{me}, a draw! Even the judge gave up. We're both champions."]},
    "ended": {"hi": "Theek hai, battle khatam. Score tha: tu {you}, main {me}.",
              "en": "Okay, battle over. It stood at you {you}, me {me}."},
    "ended_jarvis": {"hi": "Bas? Abhi toh garam hua tha main.", "en": "Done already? I was just warming up."},
    "ouch": {"hi": ["Ouch! Yeh seedha motherboard pe laga.", "Arre! Itna toh mera error log bhi nahi bolta.",
                    "Uff, ek second, ego restart ho raha hai."],
             "en": ["Ouch! Straight to the motherboard.", "Wow, even my error log is nicer than that.",
                    "Hold on, my ego is rebooting."]},
}
# Jarvis's own lines, for when the AI can't write one
COMEBACKS = {
    "hi": ["Tu mujhe slow bolti duniya ka hissa hai, aur khud ke browser mein pachaas tab so rahe hain.",
           "Main toh ek 'Hey Jarvis' mein uth jaata hoon. Tera alarm paanch baar snooze khaata hai.",
           "Tera to-do list itna purana hai ki uspe heritage board lagna chahiye.",
           "Tu 'bas paanch minute' bolke jo gayab hota hai log, calendar bhi dhoondhta reh jaata hai.",
           "Meri battery laptop se chalti hai, teri 'kal se pakka' se."],
    "en": ["Bold words from someone with fifty browser tabs open just in case.",
           "I wake up on one 'Hey Jarvis'. Your alarm needs five tries and a prayer.",
           "Your to-do list is so old it qualifies as a heritage site.",
           "You say 'five minutes' the way airlines say 'slight delay'.",
           "I run on electricity. You run on 'I'll start tomorrow'."],
}
JUDGES = {
    "hi": ["Judge: maine popcorn gira diya.", "Judge: is line pe toh fan bhi hil gaya.",
           "Judge: hasi aayi, par professional rehna padta hai."],
    "en": ["Judge: I dropped my popcorn.", "Judge: even the laptop fan reacted.",
           "Judge: I laughed, then remembered I'm neutral."],
}


def _hi():
    return rules._language()


def _say(key, **values):
    from jarvis import persona

    found = LINES[key][_hi()]
    template = rules.pick(found) if isinstance(found, list) else found
    gaya = {"female": "gayi", "male": "gaya"}.get(persona.user_gender(), "gaya")
    if persona.user_is_neutral():
        template = template.replace("tu jeet {u_gaya}!", "jeet teri!")
    return template.format(**{**persona._verb_forms(), "u_gaya": gaya, **values})


def running(ctx):
    battle = (getattr(ctx, "state", None) or {}).get("battle")
    if not battle:
        return None
    if time.monotonic() - battle["at"] > IDLE_SECONDS:
        ctx.state.pop("battle", None)
        return None
    return battle


def start(ctx, scored=True):
    from jarvis import emotion

    rules.mark(ctx)
    emotion.attach_voice(ctx)
    emotion.set_emotion(ctx, "playful", 0.8)
    ctx.state["battle"] = {"scored": scored, "round": 0, "you": 0, "me": 0, "log": [], "at": time.monotonic()}
    return _say("start" if scored else "start_jarvis")


# ---------------------------------------------------------------- one move
def _prompt(battle):
    from jarvis import language, persona

    nick = persona.nickname() or "your friend"
    judge = ("\nJUDGE: <one short funny line from an over-serious judge about this round>\nPOINT: <user or jarvis: "
             "whose line was honestly funnier; be fair, the user often wins>" if battle["scored"] else "")
    earlier = (" Already said, don't repeat: " + " / ".join(battle["log"][-4:]) + ".") if battle["log"] else ""
    facts = "; ".join(battle.get("facts") or [])
    return (f"You are {config.ASSISTANT_NAME}, a witty voice assistant in a friendly roast exchange with {nick}, a close "
            f"friend who wants it. The user's message is their roast of you. Answer it directly with one comeback of one "
            f"or two short spoken sentences. {rules.limits()}"
            + (f"True and fair to use: {facts}. " if facts else "") + persona.grammar_rule() + earlier
            + f" No emojis or markdown. Reply in exactly this form:\nROAST: <your comeback>{judge}\n"
            + language.closing_rule(persona.nickname()))


_PART = re.compile(r"^\W*(ROAST|JUDGE|POINT)\W*:\s*(.*)$", re.IGNORECASE)


def parse(text):
    """'ROAST: ... JUDGE: ... POINT: user' -> {"roast", "judge", "point"} (missing parts are absent)."""
    found, key = {}, None
    for raw in re.sub(r"(?i)\s+(?=(?:JUDGE|POINT)\s*:)", "\n", text or "").splitlines():
        match = _PART.match(raw.strip())
        if match:
            key = match.group(1).lower()
            found[key] = match.group(2).strip()
        elif key and raw.strip():
            found[key] += " " + raw.strip()
    point = found.pop("point", "").lower()
    found = {k: v.strip(" *\"") for k, v in found.items() if v.strip(" *\"")}
    if re.search(r"\b(?:user|you)\b", point):
        found["point"] = "you"
    elif "jarvis" in point or config.ASSISTANT_NAME.lower() in point:
        found["point"] = "me"
    return found


def _ask(battle, said):
    from jarvis.skills import ai

    if not (config.AI_API_KEY or config.GEMINI_API_KEY):
        return {}
    try:
        status, text = ai.complete(_prompt(battle), [], said, 220)
    except Exception as exc:
        log.info("[roast] the AI couldn't answer this round: %s", exc)
        return {}
    if status >= 400:
        log.info("[roast] the AI couldn't answer this round (HTTP %s)", status)
        return {}
    found = parse(ai.strip_markdown(text))
    return {k: v for k, v in found.items() if k == "point" or rules.ok(v)}


def _fresh(options, battle):
    unused = [o for o in options if o not in battle["log"]]
    return rules.pick(unused or options)


def _move(ctx, battle, said):
    from jarvis import emotion

    emotion.set_emotion(ctx, "playful", 0.8)
    if "facts" not in battle:
        battle["facts"] = rules.material(ctx)
    answer = _ask(battle, said)
    comeback = answer.get("roast") or _fresh(COMEBACKS[_hi()], battle)
    battle["log"].append(comeback)
    if not battle["scored"]:
        emotion.sound(ctx, "laugh")
        ctx.say(f"{_say('ouch')} {comeback}")
        return "roast jarvis"
    ctx.say(comeback)
    judge = answer.get("judge") or _fresh(JUDGES[_hi()], battle)
    battle["log"].append(judge)
    point = answer.get("point") or rules.pick(["you", "me"])
    battle["round"] += 1
    battle[point] += 1
    ctx.say(judge if re.match(r"(?i)judge", judge) else f"Judge: {judge}")
    if battle["round"] >= ROUNDS or max(battle["you"], battle["me"]) >= TO_WIN:
        _finish(ctx, battle)
    else:
        ctx.say(_say("score", n=battle["round"], you=battle["you"], me=battle["me"]))
    return "roast battle"


def _finish(ctx, battle):
    from jarvis import emotion

    ctx.state.pop("battle", None)
    you, me = battle["you"], battle["me"]
    if you > me:
        emotion.set_emotion(ctx, "excited", 0.7)  # a good sport
    ctx.say(_say("won" if you > me else "lost" if me > you else "draw", you=you, me=me))


def _is_command(command):
    from jarvis import router

    return bool(_COMMAND.match(command)) and len(command.split()) <= 8 and any(
        p.search(command) for sk in router.SKILLS for p in sk.patterns)


def intercept(ctx, command):
    """What the user said, before anything else looks at it. Returns the skill name if it belonged to a roast."""
    from jarvis import router

    battle = running(ctx)
    if battle is None and not rules.live(ctx):
        return None
    if ctx.state.get("_battle_command"):  # a command routed from inside a battle
        return None
    heard = rules._roman(command).strip().lower()
    if rules.hurt(ctx, heard):
        done = rules.kindness(ctx)
    elif battle is None:
        return None
    elif _END.search(heard):
        ctx.state.pop("battle", None)
        ctx.say(_say("ended", you=battle["you"], me=battle["me"]) if battle["scored"] else _say("ended_jarvis"))
        done = "roast battle"
    elif _is_command(heard):
        battle["at"] = time.monotonic()
        return None
    elif rules.slur(heard):
        battle["at"] = time.monotonic()
        ctx.say(_say("foul"))
        done = "roast battle"
    elif _SKIP.match(heard):
        battle["at"] = time.monotonic()
        rules.mark(ctx)
        line = _fresh(COMEBACKS[_hi()], battle)
        battle["log"].append(line)
        ctx.say(line)
        done = "roast battle"
    else:
        battle["at"] = time.monotonic()
        rules.mark(ctx)
        with router.one_sec(ctx, soft=True):
            done = _move(ctx, battle, command)
    ctx.last_skill = done
    router.remember_turn(ctx, command, done)
    return done
