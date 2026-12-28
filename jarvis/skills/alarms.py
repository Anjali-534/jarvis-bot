"""Alarms that really ring: "alarm laga 6:30 baje", "kal subah 7 baje uthana", "set an alarm for 5 pm called gym",
"har weekday 7 baje alarm", "list my alarms", "cancel the 7 am alarm", "snooze" / "5 minute aur", "band kar".

Each alarm is a Windows Task Scheduler task (jarvis.alarms), so it rings even when Jarvis is closed. "Remind me"
stays the quieter reminder (a toast and a spoken line while Jarvis runs).
This module is first in the skill order: "stop" / "bas" / "snooze" go to a RINGING alarm before anything else
(and fall through to the usual skills when nothing is ringing).
"""
import re

from jarvis import alarms, persona, timeparse, turns
from jarvis.router import join_and, skill, speak_list


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def _cap(text):
    return text[:1].upper() + text[1:]


QUERY = re.compile(r"\b(?:cancel|delete|remove|hata\w*|mita\w*|list|show|dikha\w*|kitne|kaun\s?se|which|what|clear|"
                   r"turn off|switch off|off|band|bata\w*|snooze)\b")


# ---------------------------------------------------------------- while an alarm rings
@skill("stop alarm",
       r"^(?:please\s+)?(?:stop|stop it|stop the alarm|alarm (?:band|stop|off)(?:\s+kar\w*)?|band\s+kar\w*(?:\s+(?:do|de))?|"
       r"band\s+ho\s+ja|bas|bas\s+kar\w*|ruk|ruko|chup|shut up|enough|turn it off|i'?m up|i am up|"
       r"uth\s+(?:gaya|gayi|gaye|gya|gyi)|ok(?:ay)?\s+stop)(?:\s+(?:na|yaar|please|jarvis))*[.!]?$",
       category="notes", help=["band kar (while an alarm rings)"])
def stop_alarm(ctx, command, match):
    if not alarms.ringing():
        return None
    alarms.request("stop")
    return hl("Alarm band kar diya. Good morning!", "Alarm stopped. Good morning!")


@skill("snooze alarm",
       r"^(?:please\s+)?snooze(?:\s+(?:it|the alarm|karo|kar\w*|do))?[.!]?$",
       r"^(?:(?:bas|sirf|just)\s+)?(?:\d+|paanch|panch|five|ek|one)\s+(?:minute|min|mins|minutes)\s+(?:aur|more)\b.*$",
       r"^(?:thodi|thoda)\s+(?:der|aur)\s+(?:aur|sone\s+do)?.*$",
       category="notes", help=["snooze / 5 minute aur (while an alarm rings)"])
def snooze_alarm(ctx, command, match):
    if not alarms.ringing():
        return None if not command.startswith("snooze") else hl("Abhi koi alarm baj nahi raha.",
                                                                "No alarm is ringing right now.")
    alarms.request("snooze")
    return hl(f"Theek hai, {alarms.SNOOZE_MINUTES} minute aur. Phir bajega.",
              f"Snoozed. It'll ring again in {alarms.SNOOZE_MINUTES} minutes.")


# ---------------------------------------------------------------- setting, listing, cancelling
@skill("list alarms",
       r"\b(?:list|show|what are|read|tell me|any|dikha\w*|bata\w*|kaun\s?se|kitne)\b.*\balarms?\b",
       r"\balarms?\b.*\b(?:dikha\w*|bata\w*|list|kaun\s?se|kitne|hain|laga\s+hai|lage\s+hain)\b",
       r"^(?:my\s+)?alarms\??$",
       category="notes", help=["list my alarms", "kaun se alarm lage hain"], params={}, command="list my alarms",
       keywords=("alarm list", "alarms dikha", "kaun alarm", "kitne alarm", "my alarms"))
def list_alarms(ctx, command, match):
    if re.search(r"\b(?:cancel|delete|remove|hata\w*|mita\w*|set|laga\b|lagao)\b", command):
        return None
    upcoming = alarms.upcoming()
    if not upcoming:
        return hl("Koi alarm nahi laga hai.", "You have no alarms set.")
    items = [alarms.describe(a) for a in upcoming]
    intro = hl(f"{len(items)} alarm laga{'e' if len(items) != 1 else ''} hain:" if len(items) != 1 else "Ek alarm laga hai:",
               f"You have {len(items)} alarm{'s' if len(items) != 1 else ''}:")
    return speak_list(ctx, intro, items)


def _matches(alarm, text):
    """Does 'the 7 am alarm' / 'gym wala alarm' / 'kal ka alarm' describe this alarm?"""
    english = alarms.to_english(text)
    parts = timeparse.clock_parts(english)
    if parts:
        hour, minute, exact = parts[:3]
        clock = alarms.clock_of(alarm)
        if clock.minute != minute or (clock.hour != hour if exact else clock.hour % 12 != hour % 12):
            return False
        return True
    label = alarm.get("label") or ""
    return bool(label) and bool(re.search(rf"\b{re.escape(label.lower())}\b", text))


@skill("cancel alarm",
       r"\b(?:cancel|delete|remove|clear|turn off|switch off|disable)\b.*\balarms?\b",
       r"\balarms?\b.*\b(?:cancel|delete|hata\w*|remove|mita\w*|nikal\w*|band\s+kar\w*|off\s+kar\w*|cancel\s+kar\w*)\b",
       r"\b(?:hata\w*|mita\w*)\b.*\balarms?\b",
       category="notes", help=["cancel the 7 am alarm", "gym wala alarm hata do", "cancel all alarms"],
       params={"which?": "time or name of the alarm, or 'all'"}, command="cancel the[ {which}] alarm", confirms=True,
       keywords=("alarm cancel", "alarm hata", "alarm delete", "alarm band"))
def cancel_alarm(ctx, command, match):
    if alarms.ringing() and not timeparse.clock_parts(alarms.to_english(command)):
        alarms.request("stop")  # "alarm band kar" while it rings
        return hl("Alarm band kar diya.", "Alarm stopped.")
    upcoming = alarms.upcoming()
    if not upcoming:
        return hl("Koi alarm laga hi nahi hai.", "You have no alarms to cancel.")
    if re.search(r"\b(?:all|saare|sare|sab|sabhi|every)\b", command):
        count = len(upcoming)
        if not ctx.confirm(hl(f"Saare {count} alarm hata dun?", f"Cancel all {count} alarms?")):
            return hl("Theek hai, sab lage rahenge.", "Okay, I kept them.")
        with turns.finish("Saare alarm hata diye the", "All the alarms had already been cancelled"):
            for alarm in upcoming:
                alarms.cancel(alarm)
        return hl(f"{count} alarm hata diye.", f"Cancelled {count} alarm{'s' if count != 1 else ''}.")
    chosen = [a for a in upcoming if _matches(a, command)]
    if not chosen and len(upcoming) == 1 and not timeparse.clock_parts(alarms.to_english(command)):
        chosen = upcoming
        if not ctx.confirm(hl(f"{_cap(alarms.describe(chosen[0]))} wala alarm hata dun?",
                              f"Cancel your alarm for {alarms.describe(chosen[0])}?")):
            return hl("Theek hai, laga rahega.", "Okay, I kept it.")
    if not chosen:
        options = join_and([alarms.describe(a) for a in upcoming[:3]])
        answer = ctx.ask(hl(f"Kaunsa alarm? {options}.", f"Which alarm? {options}."))
        chosen = [a for a in upcoming if answer and _matches(a, answer)]
        if not chosen:
            return hl("Samajh nahi aaya kaunsa, kuch nahi hataya.", "I didn't catch which one, so I left them all.")
    said = join_and([alarms.describe(a) for a in chosen])
    with turns.finish(f"{_cap(said)} wala alarm hata diya tha", f"The alarm for {said} had already been cancelled"):
        for alarm in chosen:
            alarms.cancel(alarm)
    return hl(f"{_cap(said)} wala alarm hata diya.", f"Cancelled the alarm for {said}.")


@skill("set alarm",
       r"\b(?:set|add|create|put|schedule|make|laga\w*|lga\w*|rakh\w*)\b.*\balarms?\b",
       r"\balarms?\b.*\b(?:laga\w*|lga\w*|set|rakh\w*|for|at|baje|bje|subah|shaam|raat|kal|\d)\b",
       r"\b(?:baje|bje|am|pm|a\.m\.|p\.m\.|\d{1,2}[:.]\d{2})\b.*\balarms?\b",
       r"\bwake me(?:\s+up)?\b",
       r"\b(?:utha|uthana|uthaana|uthao|utha\s+de(?:na)?|utha\s+do|jaga|jagana|jagao|jaga\s+de(?:na)?|jaga\s+do)\b",
       category="notes", help=["alarm laga 6:30 baje", "kal subah 7 baje uthana", "set an alarm for 5 pm called gym",
                               "har weekday 7 baje alarm"],
       params={"time": "alarm time and day, e.g. '6:30 am', 'tomorrow at 7 am'",
               "repeat?": "e.g. 'every weekday', 'every day', 'every monday'", "label?": "short name, e.g. gym"},
       command="set an alarm for {time}[ {repeat}][ called {label}]", confirms=True,
       keywords=("alarm laga", "alarm lagao", "alarm set", "uthana", "utha dena", "jagana", "wake me", "alarm rakh"))
def set_alarm(ctx, command, match):
    if QUERY.search(command) and not re.search(r"\b(?:set|laga\w*|lga\w*|rakh\w*|uth\w*|jaga\w*|wake)\b", command):
        return None
    if re.search(r"\bremind\b", command):
        return None  # "remind me" is the quieter reminder
    parsed = alarms.parse(command)
    if parsed is None:
        from jarvis import learning
        from jarvis.router import is_yes

        usual = learning.usual_alarm_time()  # the time you set most often (habits)
        answer = ctx.ask(hl(f"Roz wala {usual} ka lagaun? Ya kitne baje?" if usual else "Kitne baje ka alarm lagaun?",
                            f"Your usual {usual}? Or what time?" if usual else "What time should I set the alarm for?"))
        if usual and answer and is_yes(answer):
            answer = usual
        parsed = alarms.parse(f"{command} {answer}") if answer else None
        if parsed is None:
            return hl("Time samajh nahi aaya. Aise bolo: alarm laga 6:30 baje.",
                      "Sorry, I didn't get the time. Try: set an alarm for 6:30 am.")
    if parsed["past"]:
        return hl("Ye time aaj nikal chuka hai. Kal ke liye bolo: kal subah 7 baje.",
                  "That time has already passed today. Say tomorrow, for example: tomorrow at 7 am.")
    said = alarms.describe(parsed)
    if not ctx.confirm(hl(f"{_cap(said)} ka alarm lagaun?", f"Set an alarm for {said}?")):
        return hl("Theek hai, nahi lagaya.", "Okay, I didn't set it.")
    try:
        with turns.finish(f"{_cap(said)} ka alarm lag gaya tha", f"The alarm for {said} had already been set"):
            alarms.add(parsed["time"], parsed["day"], parsed["days"], parsed["label"])
    except alarms.SchedulerError as exc:
        return str(exc)
    return hl(f"Done! {_cap(said)} ka alarm laga diya. Jarvis band ho tab bhi bajega.",
              f"Done. Your alarm is set for {said}. It rings even if Jarvis is closed.")
