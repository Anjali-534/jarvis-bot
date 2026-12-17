"""Real alarms that ring even when Jarvis is closed.

Windows Clock can't be set by other apps, so every alarm is a Windows Task Scheduler task named "Jarvis Alarm <id>"
that starts Jarvis's small alarm runner (jarvis.alarm_runner: loud looping sound, a Stop / Snooze window, a spoken
"Uth ja!", a Telegram message). Tasks have WakeToRun set, so they can wake the laptop from sleep where the hardware
supports it, and recurring alarms use the scheduler's weekly trigger.

Alarms are listed in <data>/alarms.json. While one rings, the runner keeps <data>/alarm_ringing.json fresh, so
"snooze" / "band kar" said to Jarvis reach it through <data>/alarm_control.txt.
"""
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time as _time
from datetime import date, datetime, time, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import config
from jarvis import timeparse

log = logging.getLogger(__name__)

TASK_PREFIX = "Jarvis Alarm"
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_XML = dict(zip(DAYS, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]))
WEEKDAYS, WEEKEND = DAYS[:5], DAYS[5:]
SNOOZE_MINUTES = 5
RING_SECONDS = 5 * 60      # stops by itself after 5 minutes, logged as missed
LATE_LIMIT = 30 * 60       # a run this late (the laptop was off) counts as missed instead of ringing
HEARTBEAT = 10             # seconds: a ringing runner refreshes alarm_ringing.json more often than this


class SchedulerError(Exception):
    """Task Scheduler refused; the message is safe to speak."""


# ---------------------------------------------------------------- the list of alarms
def path():
    return config.DATA_DIR / "alarms.json"


def load():
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("next_id", 1)
    data.setdefault("alarms", [])
    data.setdefault("missed", [])
    return data


def save(data):
    path().parent.mkdir(parents=True, exist_ok=True)
    path().write_text(json.dumps(data, indent=2), encoding="utf-8")


def get(alarm_id):
    return next((a for a in load()["alarms"] if a["id"] == int(alarm_id)), None)


def clock_of(alarm):
    return time.fromisoformat(alarm["time"])


def next_ring(alarm, now=None):
    now = now or datetime.now()
    clock = clock_of(alarm)
    if alarm.get("days"):
        for offset in range(8):
            day = now.date() + timedelta(days=offset)
            moment = datetime.combine(day, clock)
            if DAYS[day.weekday()] in alarm["days"] and moment > now:
                return moment
    return datetime.combine(date.fromisoformat(alarm["date"]), clock) if alarm.get("date") else None


def upcoming(now=None):
    """Alarms, soonest first (one-time alarms already past are left out)."""
    now = now or datetime.now()
    alarms = [(next_ring(a, now), a) for a in load()["alarms"]]
    return [a for moment, a in sorted((x for x in alarms if x[0] and (x[0] > now or x[1].get("days"))),
                                      key=lambda x: x[0])]


# ---------------------------------------------------------------- Task Scheduler
CREATE_NO_WINDOW = 0x08000000


def run_schtasks(args):
    """Run schtasks.exe. Returns (exit code, output); never raises (a busy PC can make /Query take 30+ seconds,
    and an uncaught timeout once froze the uninstaller behind a crash dialog). Replaced in tests."""
    timeout = 90 if args[:1] == ["/Query"] else 30  # listing every task is the slow one
    try:
        proc = subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=timeout,
                              creationflags=CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except subprocess.TimeoutExpired:
        log.warning("[alarm] schtasks %s took over %s s: gave up", " ".join(args[:1]), timeout)
        return 1, f"schtasks timed out after {timeout} s"
    except OSError as exc:
        log.warning("[alarm] couldn't run schtasks: %s", exc)
        return 1, str(exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def task_name(alarm_id, snooze=False):
    return f"{TASK_PREFIX} {alarm_id}" + (" snooze" if snooze else "")


def runner_command(alarm_id, snooze=False):
    """(program, arguments, working folder) that rings alarm_id: Jarvis.exe --alarm, or pythonw -m the runner."""
    extra = f' --data "{config.DATA_DIR}"' + (" --snooze" if snooze else "")
    if config.FROZEN:
        return sys.executable, f"--alarm {alarm_id}{extra}", str(Path(sys.executable).parent)
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return str(pythonw if pythonw.exists() else exe), f"-m jarvis.alarm_runner {alarm_id}{extra}", str(config.REPO_DIR)


def _user():
    domain, user = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    return f"{domain}\\{user}" if domain and user else user


def task_xml(alarm, start, once=False, snooze=False):
    """The Task Scheduler definition: a one-time or weekly trigger, WakeToRun, runs as you while you're logged on."""
    stamp = start.strftime("%Y-%m-%dT%H:%M:%S")
    if alarm.get("days") and not once:
        days = "".join(f"<{DAY_XML[d]} />" for d in DAYS if d in alarm["days"])
        trigger = (f"<CalendarTrigger><StartBoundary>{stamp}</StartBoundary><Enabled>true</Enabled>"
                   f"<ScheduleByWeek><DaysOfWeek>{days}</DaysOfWeek><WeeksInterval>1</WeeksInterval>"
                   f"</ScheduleByWeek></CalendarTrigger>")
    else:
        trigger = f"<TimeTrigger><StartBoundary>{stamp}</StartBoundary><Enabled>true</Enabled></TimeTrigger>"
    program, arguments, folder = runner_command(alarm["id"], snooze=snooze)
    user = _user()
    label = alarm.get("label") or ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(f"{config.ASSISTANT_NAME} alarm {label}".strip())}</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author">{f"<UserId>{escape(user)}</UserId>" if user else ""}<LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT20M</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(program)}</Command><Arguments>{escape(arguments)}</Arguments><WorkingDirectory>{escape(folder)}</WorkingDirectory></Exec></Actions>
</Task>
"""


def register(name, xml):
    handle, temp = tempfile.mkstemp(suffix=".xml", prefix="jarvis-alarm-")
    os.close(handle)
    try:
        Path(temp).write_text(xml, encoding="utf-16")
        code, output = run_schtasks(["/Create", "/TN", name, "/XML", temp, "/F"])
    finally:
        try:
            os.remove(temp)
        except OSError:
            pass
    if code != 0:
        log.warning("[alarm] schtasks /Create %s failed (%s): %s", name, code, output.strip())
        raise SchedulerError("Windows Task Scheduler refused the alarm: " + (output.strip().splitlines() or ["?"])[-1])
    log.info("[alarm] scheduled task %r", name)


def unregister(name):
    code, output = run_schtasks(["/Delete", "/TN", name, "/F"])
    if code != 0 and "cannot find" not in output.lower() and "does not exist" not in output.lower():
        log.info("[alarm] schtasks /Delete %s: %s", name, output.strip())
    return code == 0


def jarvis_tasks():
    """Names of every "Jarvis Alarm ..." task in Task Scheduler."""
    code, output = run_schtasks(["/Query", "/FO", "CSV", "/NH"])
    if code != 0:
        return []
    names = []
    for line in output.splitlines():
        name = line.split('","')[0].strip('"').lstrip("\\")
        if name.startswith(TASK_PREFIX) and name not in names:
            names.append(name)
    return names


def remove_all():
    """Delete every alarm and its tasks (cancel all, uninstall, reset). Returns how many tasks were removed."""
    removed = sum(1 for name in jarvis_tasks() if unregister(name))
    data = load()
    data["alarms"] = []
    save(data)
    return removed


# ---------------------------------------------------------------- adding, cancelling, snoozing
def add(clock, day=None, days=(), label="", now=None):
    """Schedule an alarm: a one-time one on `day`, or a recurring one on `days` (["MON", ...])."""
    now = now or datetime.now()
    data = load()
    alarm = {"id": data["next_id"], "time": clock.strftime("%H:%M"), "date": day.isoformat() if day and not days else None,
             "days": [d for d in DAYS if d in days], "label": label.strip(), "created": now.isoformat(timespec="seconds")}
    start = next_ring(alarm, now)
    if start is None or (not alarm["days"] and start <= now):
        raise SchedulerError("That time has already passed.")
    register(task_name(alarm["id"]), task_xml(alarm, start))
    data["alarms"].append(alarm)
    data["next_id"] += 1
    save(data)
    return alarm


def cancel(alarm):
    unregister(task_name(alarm["id"]))
    unregister(task_name(alarm["id"], snooze=True))
    data = load()
    data["alarms"] = [a for a in data["alarms"] if a["id"] != alarm["id"]]
    save(data)


def snooze(alarm, minutes=SNOOZE_MINUTES, now=None):
    """Ring this alarm again in `minutes` (a one-off "Jarvis Alarm <id> snooze" task). Returns when."""
    at = (now or datetime.now()).replace(microsecond=0) + timedelta(minutes=minutes)
    register(task_name(alarm["id"], snooze=True), task_xml(alarm, at, once=True, snooze=True))
    return at


def finished(alarm, snoozed_run=False):
    """After ringing: a one-time alarm is done (its task and entry go); a snooze task is removed."""
    if snoozed_run:
        unregister(task_name(alarm["id"], snooze=True))
    if not alarm.get("days"):
        unregister(task_name(alarm["id"]))
        data = load()
        data["alarms"] = [a for a in data["alarms"] if a["id"] != alarm["id"]]
        save(data)


def log_missed(alarm, now=None):
    data = load()
    data["missed"].append({"id": alarm["id"], "time": alarm["time"], "label": alarm.get("label", ""),
                           "at": (now or datetime.now()).isoformat(timespec="seconds")})
    data["missed"] = data["missed"][-20:]
    save(data)
    from jarvis import actions

    actions.note(f"Missed alarm {alarm['time']} {alarm.get('label', '')}".strip())


# ---------------------------------------------------------------- talking to a ringing alarm
def ring_path():
    return config.DATA_DIR / "alarm_ringing.json"


def control_path():
    return config.DATA_DIR / "alarm_control.txt"


def mark_ringing(alarm_id):
    ring_path().parent.mkdir(parents=True, exist_ok=True)
    ring_path().write_text(json.dumps({"id": alarm_id, "pid": os.getpid(), "beat": _time.time()}), encoding="utf-8")


def clear_ringing():
    for p in (ring_path(), control_path()):
        try:
            p.unlink()
        except OSError:
            pass


def ringing():
    """The alarm ringing right now ({"id", "pid", "beat"}), or None."""
    try:
        state = json.loads(ring_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if _time.time() - float(state.get("beat", 0)) < HEARTBEAT else None


def request(command):
    """Tell the ringing alarm to "stop" or "snooze". False if nothing is ringing."""
    if not ringing():
        return False
    control_path().write_text(command, encoding="utf-8")
    return True


def take_request():
    """The runner's side: a pending "stop" / "snooze", or None."""
    try:
        command = control_path().read_text(encoding="utf-8").strip()
        control_path().unlink()
        return command or None
    except OSError:
        return None


# ---------------------------------------------------------------- understanding "kal subah 7 baje"
HINDI_NUMBERS = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6, "chhah": 6,
                 "che": 6, "saat": 7, "sat": 7, "aath": 8, "aat": 8, "nau": 9, "das": 10, "gyarah": 11, "gyara": 11,
                 "barah": 12, "baara": 12, "bara": 12}
HINDI_DAYS = {"somvar": "monday", "mangalvar": "tuesday", "budhvar": "wednesday", "guruvar": "thursday",
              "veervar": "thursday", "shukravar": "friday", "shanivar": "saturday", "ravivar": "sunday"}
_N = r"(\d{1,2}(?:[:.]\d{2})?)"
_BAJE = r"(?:\s*(?:baje|bje|baj\w*|o'?\s?clock))"
MORNING = r"(?:subah|subha|suba|savere|sawere|morning|in the morning)"
NOON = r"(?:dopahar|dopehar|dupahar|dupehar|afternoon|in the afternoon)"
EVENING = r"(?:shaam|sham|evening|in the evening)"
NIGHT = r"(?:raat|rat|night|at night|tonight)"


def _period(hour_text, period):
    hour, _, minute = hour_text.replace(".", ":").partition(":")
    hour, minute = int(hour), minute or "00"
    if period == "am":
        suffix = "am" if hour != 12 else "pm"   # "subah 12" is noon... rare; keep it sane
    elif period == "noon":
        suffix = "pm"
    elif period == "evening":
        suffix = "pm"
    else:  # night: 7-11 pm, 12-4 am
        suffix = "pm" if 6 <= hour <= 11 else "am"
    return f"{hour}:{minute} {suffix}"


def to_english(text):
    """'kal subah 7 baje uthana' -> 'tomorrow 7:00 am uthana', 'saade 6 baje' -> 'at 6:30'."""
    t = f" {(text or '').lower()} "
    for word, number in HINDI_NUMBERS.items():
        t = re.sub(rf"\b{word}\b(?={_BAJE}|\s+(?:bajkar|bajke))", str(number), t)
    for word, day in HINDI_DAYS.items():
        t = re.sub(rf"\b{word}\b", day, t)
    t = re.sub(r"\bsaa?de\s+(\d{1,2})\b", r"\1:30", t)
    t = re.sub(r"\bsa(?:v|w)a\s+(\d{1,2})\b", r"\1:15", t)
    t = re.sub(r"\bpau?ne\s+(\d{1,2})\b", lambda m: f"{int(m.group(1)) - 1 or 12}:45", t)
    t = re.sub(r"\bdedh\b", "1:30", t)
    t = re.sub(r"\bdh?aa?i\b(?=" + _BAJE + ")", "2:30", t)
    t = re.sub(r"\bparso\b|\bparson\b", " day after tomorrow ", t)
    t = re.sub(r"\bkal\b", " tomorrow ", t)
    t = re.sub(r"\baaj\b", " today ", t)
    for words, period in ((MORNING, "am"), (NOON, "noon"), (EVENING, "evening"), (NIGHT, "night")):
        t = re.sub(rf"\b{words}\s+(?:ke\s+|ko\s+|at\s+)?{_N}{_BAJE}?(?!\s*(?:am|pm|a\.m|p\.m))",
                   lambda m, p=period: " " + _period(m.group(1), p), t)
        t = re.sub(rf"\b{_N}{_BAJE}?\s+{words}\b", lambda m, p=period: " " + _period(m.group(1), p), t)
    t = re.sub(rf"\b{_N}{_BAJE}", r"at \1", t)
    return re.sub(r"\s+", " ", t.replace(" at at ", " at ")).strip()


def repeat_days(text):
    """['MON', ...] for 'every weekday', 'har roz', 'daily', 'every monday and friday'; [] for a one-time alarm."""
    t = text.lower()
    if re.search(r"\b(?:every|har|each)\s+(?:week\s?days?|working days?)\b|\bweekdays\b|\bmon(?:day)?\s*(?:-|to|se)\s*"
                 r"fri(?:day)?\b", t):
        return list(WEEKDAYS)
    if re.search(r"\b(?:every|har|each)\s+weekends?\b|\bweekends\b", t):
        return list(WEEKEND)
    if re.search(r"\b(?:every\s?day|everyday|daily|har\s+(?:roz|rose|din|subah|raat|shaam)|roz(?:ana)?|rozaana)\b", t):
        return list(DAYS)
    found = re.search(r"\b(?:every|har|each)\s+((?:mon|tue|wed|thu|fri|sat|sun)[a-z]*"
                      r"(?:\s*(?:,|and|aur|&)\s*(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*)*)", t)
    if found:
        return [d for d in DAYS if re.search(rf"\b{d.lower()}", found.group(1))]
    return []


def find_label(text):
    t = text.lower()
    found = re.search(r"\b(?:called|named|label(?:l?ed)?|titled|naam)\s+['\"]?([a-z][a-z0-9 ]{0,30}?)['\"]?\s*$", t)
    if not found:
        found = re.search(r"\b([a-z]+(?: [a-z]+)?)\s+ke\s+liye\b", t)
        if found and found.group(1) in ("alarm", "uthne", "jagne", "subah", "kal"):
            found = None
    return found.group(1).strip() if found else ""


def parse(text, now=None):
    """{"time": time, "day": date or None, "days": [...], "label": str, "past": bool} or None if there's no time."""
    now = now or datetime.now()
    label = find_label(text)
    english = to_english(re.sub(r"\b(?:called|named|label(?:l?ed)?|titled|naam)\s+.*$", "", text.lower()))
    days = repeat_days(english)
    parts = timeparse.clock_parts(english)
    if not parts:
        bare = re.search(r"\b(?:for|at|pe|par)\s+(\d{1,2})[:.](\d{2})\b|\b(\d{1,2})[:.](\d{2})\b", english)
        if not bare:
            return None
        hour, minute = int(bare.group(1) or bare.group(3)), int(bare.group(2) or bare.group(4))
        if hour > 23 or minute > 59:
            return None
        parts = (hour, minute, hour > 12 or hour == 0)
    hour, minute, exact = parts[:3]
    am = (lambda h: h % 12 if h != 12 else 12)  # "at 7" for a recurring / other-day alarm means 7 AM
    if days:
        return {"time": time(hour if exact else am(hour), minute), "day": None, "days": days, "label": label,
                "past": False}
    day = timeparse.find_day(english, now)
    if day:
        if exact:
            chosen = hour
        elif day[0] == now.date():
            chosen = next((h for h in (hour % 12, hour % 12 + 12) if datetime.combine(day[0], time(h % 24, minute)) > now),
                          hour % 12)
        else:
            chosen = am(hour)
        moment = datetime.combine(day[0], time(chosen % 24, minute))
    else:
        options = [hour] if exact else ([hour % 12, hour % 12 + 12] if hour != 12 else [12, 0])
        moment = next((datetime.combine(now.date(), time(h, minute)) for h in options
                       if datetime.combine(now.date(), time(h, minute)) > now), None)
        if moment is None:
            moment = datetime.combine(now.date() + timedelta(days=1), time(options[0], minute))
    return {"time": moment.time(), "day": moment.date(), "days": [], "label": label, "past": moment <= now}


# ---------------------------------------------------------------- saying it
def hinglish_clock(clock):
    hour = clock.hour
    part = "subah" if 4 <= hour < 12 else "dopahar" if 12 <= hour < 16 else "shaam" if 16 <= hour < 20 else "raat"
    return f"{part} {hour % 12 or 12}:{clock.minute:02d}"


def english_clock(clock):
    return f"{clock.hour % 12 or 12}:{clock.minute:02d} {'AM' if clock.hour < 12 else 'PM'}"


def _days_phrase(days, hinglish):
    if days == DAYS:
        return "har roz" if hinglish else "every day"
    if days == WEEKDAYS:
        return "har weekday" if hinglish else "every weekday"
    if days == WEEKEND:
        return "har weekend" if hinglish else "every weekend"
    names = [DAY_XML[d] for d in days]
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + (" aur " if hinglish else " and ") + names[-1]
    return f"har {joined}" if hinglish else f"every {joined}"


def describe(alarm_or_parsed, now=None, hinglish=None):
    """'kal subah 7:00' / '7:00 AM tomorrow' / 'har weekday subah 7:00' / '7:00 AM every weekday'."""
    now = now or datetime.now()
    hinglish = config.LANGUAGE == "hinglish" if hinglish is None else hinglish
    item = alarm_or_parsed
    clock = item["time"] if isinstance(item["time"], time) else time.fromisoformat(item["time"])
    days = item.get("days") or []
    day = item.get("day") or (date.fromisoformat(item["date"]) if item.get("date") else None)
    if days:
        text = f"{_days_phrase(days, True)} {hinglish_clock(clock)}" if hinglish else \
            f"{english_clock(clock)} {_days_phrase(days, False)}"
    else:
        ahead = (day - now.date()).days if day else 0
        if hinglish:
            when = {0: "aaj", 1: "kal", 2: "parso"}.get(ahead) or \
                (f"{DAY_XML[DAYS[day.weekday()]]} ko" if ahead < 7 else f"{day.day} {day:%B} ko")
            text = f"{when} {hinglish_clock(clock)}"
        else:
            text = f"{english_clock(clock)} {timeparse.say_day(day, now) if day else 'today'}"
    label = item.get("label")
    return text + (f" ({label})" if label else "")


def spoken_wake_up(alarm, hinglish=None):
    """What the runner says: 'Uth ja! 7 baj gaye.' / 'Wake up! It's 7 o'clock.'"""
    hinglish = config.LANGUAGE == "hinglish" if hinglish is None else hinglish
    clock = clock_of(alarm)
    hour = clock.hour % 12 or 12
    label = alarm.get("label") or ""
    if hinglish:
        text = f"Uth ja! {hour} baj gaye." if clock.minute == 0 else f"Uth ja! {hour}:{clock.minute:02d} ho gaye."
        return text + (f" {label.title()} ka time!" if label else "")
    text = f"Wake up! It's {hour} o'clock." if clock.minute == 0 else f"Wake up! It's {hour}:{clock.minute:02d}."
    return text + (f" Time for {label}!" if label else "")
