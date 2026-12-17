"""Roast commands: "roast on" / "roast off" (saved), "serious mode" (no roasts this session), and "roast me".

When a roast happens by itself is decided in jarvis/roast.py; how Jarvis roasts is in jarvis/personality.txt.
"""
import config
from jarvis import persona, roast
from jarvis.router import skill

_ON = {"on", "chalu", "shuru", "start", "enable", "keep"}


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


@skill("roast me", r"^(?:please\s+|come on\s+|go ahead(?:\s+and)?\s+)?roast me\b",
       r"^(?:mujhe|mera)\s+roast\s+kar\w*", r"^roast\s+kar\w*(?:\s+mujhe)?$",
       category="general", help=["roast me", "mujhe roast karo"])
def roast_me(ctx, command, match):
    """She asked for it: the reply IS the roast (even with roasts off; those are the unasked ones)."""
    if not config.AI_API_KEY:
        return persona.line("roast_me")
    roast.request(ctx)
    from jarvis.skills import ai

    return ai.ai(ctx, command)
