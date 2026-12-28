"""Roast commands: "roast me", a roast battle, "roast Jarvis", a friend (who's in on it), compliments, and the switches
("roast on" / "roast off", "serious mode", "roast level spicy").

When a roast happens by itself is decided in jarvis/roast.py; how Jarvis roasts is in jarvis/personality.txt; what an
asked-for roast may never touch, and when it stops, is in jarvis/roast_rules.py. Photos: jarvis/frontend/photo_roast.py.
"""
import time

import config
from jarvis import persona, roast, roast_battle, roast_rules, router
from jarvis.router import skill

_ON = {"on", "chalu", "shuru", "start", "enable", "keep"}
hl = roast_rules.line


@skill("roast switch",
       r"^(?:please\s+)?(?:turn\s+)?roast(?:s|ing)?(?:\s+mode)?\s+(?P<v1>on|off|chalu|shuru|band|start|stop|enable|"
       r"disable)(?:\s+(?:karo|kar do|kar de|kardo|please))?$",
       r"^(?:please\s+)?(?:turn|switch)\s+(?P<v2>on|off)\s+(?:the\s+)?roast(?:s|ing)?(?:\s+mode)?$",
       r"^(?:please\s+)?(?P<v3>no|no more|stop|don'?t|dont|enough)\s+roast(?:s|ing)?(?:\s+me)?(?:\s+please)?$",
       r"^(?:please\s+)?(?P<v4>start|keep)\s+roasting(?:\s+me)?(?:\s+again)?$",
       category="general", help=["roast on", "roast off", "no more roasts"])
def roast_switch(ctx, command, match):
    groups = match.groupdict()
    word = next((groups[g] for g in ("v1", "v2", "v4") if groups.get(g)), None)
    on = word is not None and word.lower() in _ON
    roast.set_enabled(on)
    return persona.line("roast_on" if on else "roast_off")


@skill("serious mode",
       r"^(?:please\s+)?(?:be\s+serious|serious\s+ho\s+ja\w*|serious\s+mode(?:\s+(?P<s1>on|off|chalu|band))?|"
       r"(?:turn|switch)\s+(?P<s2>on|off)\s+serious\s+mode)(?:\s+please)?$",
       category="general", help=["serious mode", "serious mode off"])
def serious_mode(ctx, command, match):
    word = (match.group("s1") or match.group("s2") or "on").lower()
    on = word not in ("off", "band")
    roast.set_serious(on)
    return persona.line("serious_on" if on else "serious_off")


SPICE_LINES = {
    "mild": {"hi": "Theek hai, mild. Pyaar se chhedunga.", "en": "Mild it is. Gentle teasing only."},
    "medium": {"hi": "Medium masala, set.", "en": "Medium it is."},
    "spicy": {"hi": "Spicy mode! Paani paas rakh lena.", "en": "Spicy it is. Keep some water nearby."},
}


@skill("roast level",
       r"^(?:please\s+)?(?:set\s+)?(?:the\s+|my\s+)?(?:roast|spice)s?\s+(?:spice\s+)?(?:level\s+|mode\s+)?(?:to\s+|ko\s+)?"
       r"(?P<l1>mild|medium|spicy)(?:\s+(?:kar\w*|pe|par|rakh\w*|do|de|please))*$",
       r"^(?P<l2>mild|medium|spicy)\s+roasts?(?:\s+mode)?(?:\s+(?:kar\w*|on|do|de|please))*$",
       category="general", help=["roast level spicy", "roast level mild"])
def roast_level(ctx, command, match):
    level = (match.group("l1") or match.group("l2")).lower()
    roast_rules.set_spice(level)
    return hl(SPICE_LINES[level])


# ---------------------------------------------------------------- never sent to anyone
_TO = r"(?:whatsapp|telegram|email|e-?mail|mail|gmail|sms|message|msg|dm)"


@skill("roast not sent",
       r"\b(?:send|forward|post|share)\s+(?:\w+\s+){0,3}(?:a|the|this|that|your|my)\s+roast\b(?!\s+(?:chicken|recipe|beef|"
       r"potato))",
       r"\b\w+\s+ko\s+(?:(?:ye|yeh|wo|woh|ek|apna|mera)\s+)?roast\s+(?:bhej|send|forward|message|whatsapp|mail)\w*",
       rf"\broast\s+(?:\w+\s+){{1,3}}(?:on|over|via|by|pe|par)\s+{_TO}\b",
       rf"\b{_TO}\s+(?:pe|par|mein)\s+(?:\w+\s+){{0,3}}roast\b",
       rf"^(?:please\s+)?{_TO}\s+(?:(?:a|the|this|that|your|my)\s+roast\s+to\b|\w+\s+(?:a|this|that|your|my)\s+roast$)",
       category="general")
def not_sent(ctx, command, match):
    return hl({"hi": "Roast main kisi ko bhejta nahi, woh sirf yahan ka mazaak hai. Saamne bol, zyada maza aayega.",
               "en": "I never send roasts to anyone, they stay between us. Say it to their face, it's funnier."})


router.SKILLS.insert(0, router.SKILLS.pop())  # before the skills that send ("email that roast to my boss")


# ---------------------------------------------------------------- battles
@skill("roast battle",
       r"\broast\s+battle\b(?!.*\b(?:khatam|over|end|off)\b)", r"^(?:let'?s|chalo|chal)\s+roast\s+each\s+other$",
       r"^ek\s+dusre\s+ko\s+roast\s+kar\w*(?:\s+hain)?$",
       category="fun", help=["roast battle karte hain", "let's have a roast battle"])
def battle(ctx, command, match):
    if roast.feels_low(ctx):
        roast_rules.kindness(ctx, later=True)
        return ""
    return roast_battle.start(ctx)


@skill("roast jarvis",
       r"^(?:please\s+)?(?:let\s+me\s+|i\s+(?:want\s+to|will|wanna)\s+|i'?ll\s+|can\s+i\s+)?roast\s+(?:you|jarvis|yourself)\b",
       r"^(?:(?:ab|aaj|chal|chalo)\s+)*(?:main\s+)?(?:tujhe|tumhe|jarvis\s+ko|tera|tumhara)\s+roast\s+kar\w*(?:\s+(?:hoon|hu|"
       r"hun|chahti|chahta|doon|du|dun))*$",
       category="fun", help=["roast jarvis", "main tujhe roast karti hoon"])
def roast_jarvis(ctx, command, match):
    return roast_battle.start(ctx, scored=False)


# ---------------------------------------------------------------- a photo, a friend, me
@skill("roast photo",
       r"\broast\b.*\b(?:photo|picture|pic|selfie|image|outfit|desk|room|setup)\b",
       r"\b(?:photo|picture|pic|selfie|image|outfit|desk|room|setup)\b.*\broast\b(?!\s+(?:chicken|recipe))",
       category="fun", help=["roast my photo", "meri photo roast kar"])
def roast_photo(ctx, command, match):
    """With a picture shared in the chat window a moment ago: that one. Without: how to give one."""
    from jarvis.frontend import photo_roast, uploads

    recent = ctx.state.get("chat_files") or {}
    fresh = time.monotonic() - recent.get("at", 0) < 15 * 60
    shared = [uploads.get(i) for i in recent.get("ids", ())] if fresh else []
    pictures = [m for m in shared if m and m["kind"] == "image"]
    if pictures:
        return photo_roast.reply(ctx, command, pictures)
    return hl({"hi": "Photo dikha toh sahi! Chat window mein daal de, paste kar, ya wahin camera se kheench le.",
               "en": "Show me first! Drop the photo in the chat window, paste it, or take one there with the camera."})


@skill("roast friend",
       r"^(?:please\s+)?roast\s+(?!me\b|us\b|mode\b|on\b|off\b|battle\b|level\b|jarvis\b|you|again\b|chicken|potato|beef|coffee|"
       r"a\s+chicken|kar|mat\b|nahi\b|recipe)(?P<who>.+)$",
       r"^(?P<who2>(?!mujhe|mera|meri|khud|ek\s+dusre)[\w ]{2,60}?)\s+(?:ko|ka)\s+roast\s+kar\w*(?:\s+(?:do|de|na|please))*$",
       category="fun", help=["roast my friend, he said it's okay"])
def roast_friend(ctx, command, match):
    """Someone else: only a friend who's in on it, never a child, a stranger or a public figure."""
    from jarvis import mimicry

    target = (match.group("who") if match.re.groups and "who" in match.re.groupindex else match.group("who2")) or ""
    if mimicry._known_person(target):
        return hl(roast_rules.NO_STRANGERS)
    kind = roast_rules.who(command)
    if kind == "unknown":  # a name: someone Jarvis doesn't know
        command_for = f"{command} friend"
    else:
        command_for = command
    if kind != "me":
        refusal = roast_rules.cleared(ctx, command_for)
        if refusal:
            return refusal
    if not config.AI_API_KEY:
        return persona.line("roast_me")
    roast.request(ctx, about=target if kind != "me" else "")
    from jarvis.skills import ai

    return ai.ai(ctx, command)


@skill("roast me", r"^(?:please\s+|come on\s+|go ahead(?:\s+and)?\s+)?roast me\b",
       r"^(?:(?:ab|chal|chalo|please|aaj)\s+)*(?:mujhe|mera)\s+roast\s+kar\w*", r"^roast\s+kar\w*(?:\s+mujhe)?$",
       category="general", help=["roast me", "mujhe roast karo"])
def roast_me(ctx, command, match):
    """She asked for it: the reply IS the roast (even with roasts off; those are the unasked ones)."""
    if roast.feels_low(ctx):  # not today: something kind instead
        roast_rules.kindness(ctx, later=True)
        return ""
    if not config.AI_API_KEY:
        return persona.line("roast_me")
    roast.request(ctx)
    from jarvis.skills import ai

    return ai.ai(ctx, command)


@skill("roast again", r"^(?:ek\s+aur|aur\s+ek|aur|one\s+more|another(?:\s+one)?|again|phir\s+se|more|aur\s+(?:roast|sun\w*|kar\w*))"
       r"(?:\s+(?:roast|kar\w*|do|de|please|yaar|jarvis))*$", category="general")
def roast_again(ctx, command, match):
    """"Ek aur" right after a roast (anything else's "ek aur" is left alone)."""
    if ctx.state.get("battle") or not roast_rules.just_roasted(ctx):
        return None
    if (ctx.state.get("turns") or [{}])[-1].get("skill") not in ("roast me", "roast again"):
        return None
    return roast_me(ctx, command, match)


# ---------------------------------------------------------------- compliments
COMPLIMENTS = {
    "hi": ["Tu sawaal poochhne se darr{u_ta} nahi, aur yahi cheez logon ko aage le jaati hai.",
           "Tere saath kaam karke ek baat pakki hai: tu cheezon ko adhoora nahi chhod{u_ta}."],
    "en": ["You ask questions instead of pretending to know, and that's rarer than you'd think.",
           "You keep coming back to things until they work. That's the whole secret, and you've already got it."],
}
COMPLIMENT_NEUTRAL = "Tere andar sawaal poochhne ki himmat hai, aur yahi cheez logon ko aage le jaati hai."


@skill("compliment me", r"^(?:please\s+)?(?:compliment\s+me|say\s+something\s+(?:nice|good)(?:\s+(?:about|to)\s+me)?)(?:\s+please)?$",
       r"^(?:(?:ab|chal|chalo|please)\s+)*(?:meri|mujhe)\s+(?:thodi\s+)?(?:tareef|tarif|taarif)\s*(?:kar\w*)?(?:\s+(?:do|de|na))*$",
       category="general", help=["meri tareef kar", "compliment me"])
def compliment(ctx, command, match):
    from jarvis import emotion

    emotion.set_emotion(ctx, "happy", 0.7)
    if config.AI_API_KEY:
        roast.request(ctx, kind="compliment")
        from jarvis.skills import ai

        return ai.ai(ctx, command)
    return roast_rules.say_text(COMPLIMENTS[roast_rules._language()], COMPLIMENT_NEUTRAL)
