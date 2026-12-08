"""Windows laptop controls: volume, media, brightness, screenshots, battery, lock, power."""
import logging
import os
import re
import subprocess
import sys
import time
from datetime import datetime

import config
from jarvis import persona
from jarvis.router import skill
from jarvis.timeparse import find_duration, say_duration

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
NOT_WINDOWS = "Sorry, that only works on Windows."
DEVICE = r"(?:\s+(?:the|my))?(?:\s+(?:laptop|pc|computer|system|windows|machine))?"


# Side effects live in these helpers so tests can replace them.
def press(key, presses=1):
    import pyautogui

    pyautogui.press(key, presses=presses, interval=0.03)


NAV_KEYS = {"home": 0x24, "end": 0x23, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "pageup": 0x21,
            "pagedown": 0x22, "insert": 0x2D, "delete": 0x2E, "del": 0x2E}
MODIFIERS = {"shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "win": 0x5B}


def hotkey(*keys):
    names = [str(k).lower() for k in keys]
    if IS_WINDOWS and any(n in NAV_KEYS for n in names) and all(n in NAV_KEYS or n in MODIFIERS for n in names):
        return _hotkey_extended(names)
    import pyautogui

    pyautogui.hotkey(*keys)


def _hotkey_extended(names):
    """Shift+Home, Ctrl+Shift+Left...: the arrows and Home/End are sent as EXTENDED keys. pyautogui sends them like
    the number pad, and with Num Lock on Windows then lets go of Shift (live: "delete this line" selected nothing)."""
    import ctypes

    user32 = ctypes.windll.user32
    extended, keyup = 0x0001, 0x0002
    codes = [(MODIFIERS.get(n) or NAV_KEYS[n], n in NAV_KEYS or n == "win") for n in names]
    for vk, ext in codes:
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), extended if ext else 0, 0)
        time.sleep(0.01)
    for vk, ext in reversed(codes):
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), (extended if ext else 0) | keyup, 0)
        time.sleep(0.01)


def run(args, timeout=20):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def powershell(script, timeout=20):
    return run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)


def windows_only(fn):
    def wrapper(ctx, command, match):
        return fn(ctx, command, match) if IS_WINDOWS else NOT_WINDOWS

    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------- volume and media
def _volume_command(args):
    """The AI's volume tool -> a command: up/down (by N), mute, set N, or one app's volume / mute."""
    direction, amount, app = args.get("direction", "up"), args.get("amount"), args.get("app")
    if app:
        return f"mute {app}" if direction == "mute" else f"{app} volume {amount if amount is not None else 50}"
    if direction == "mute":
        return "mute"
    if direction == "set":
        return f"volume {amount if amount is not None else 50}"
    return f"volume {direction}" + (f" by {amount}" if amount else "")


def _steps(command, default=5):
    found = re.search(r"\bby\s+(\d{1,3})", command)
    return max(1, min(50, int(found.group(1)) // 2)) if found else default


_HI_LEAD = r"^(?:(?:yaar|zara|please|bhai|jarvis)\s+)*"
_HI_DO = r"(?:\s+(?:karo|kar\s+do|kar\s+de|kardo|karde|kar|do|de|dijiye))?(?:\s+(?:na|please|yaar))*$"
_SOUND = r"(?:volume|awaaz|awaz|aawaz|sound)"


@skill("volume up", r"\bvolume up\b", r"\b(?:increase|raise|turn up)\s+(?:the\s+)?volume\b", r"\bturn (?:it|the volume) up\b",
       r"\blouder\b", r"\bvolume (?:higher|increase)\b",
       rf"{_HI_LEAD}(?:thoda\s+)?{_SOUND}\s+(?:thoda\s+|aur\s+|zara\s+)?(?:badha\w*|tez|zyada|jyada|upar|up|full)\s*{_HI_DO}",
       category='laptop', help=['volume up', 'volume up by 20', 'awaaz badha do'], tool="volume",
       also=("volume down", "mute", "set volume", "app volume"),
       params={"direction": ["up", "down", "mute", "set"], "amount?": ("integer", "percent to change by, or the level for set"),
               "app?": "only this app's volume, e.g. spotify, chrome"},
       command=lambda a: _volume_command(a), keywords=('awaaz badha', 'awaaz kam', 'volume badha', 'volume kam'))
@windows_only
def volume_up(ctx, command, match):
    press("volumeup", _steps(command))
    return ""


@skill("volume down", r"\bvolume down\b", r"\b(?:decrease|lower|reduce|turn down)\s+(?:the\s+)?volume\b",
       r"\bturn (?:it|the volume) down\b", r"\b(?:quieter|softer)\b", r"\bvolume (?:lower|decrease)\b",
       rf"{_HI_LEAD}(?:thoda\s+)?{_SOUND}\s+(?:thoda\s+|aur\s+|zara\s+)?(?:kam|ghata\w*|halki|halka|dheere|dheemi|dhimi|"
       rf"neeche|niche|down)\s*{_HI_DO}",
       category='laptop', help=['turn down the volume', 'awaaz kam karo'])
@windows_only
def volume_down(ctx, command, match):
    press("volumedown", _steps(command))
    return ""


@skill("mute", r"^(?:please\s+)?(?:un)?mute(?:\s+(?:the\s+)?(?:volume|sound|audio|laptop|speakers?))?$",
       r"\b(?:un)?mute the (?:volume|sound|audio)\b",
       rf"{_HI_LEAD}(?:(?:laptop|{_SOUND})\s+(?:ko\s+)?)?(?:un)?mute{_HI_DO}",           # "mute karo", "awaaz mute kar do"
       rf"{_HI_LEAD}{_SOUND}\s+(?:band|bandh|bnd){_HI_DO}",                               # "awaaz band karo"
       category='laptop', help=['mute', 'mute karo'])
@windows_only
def mute(ctx, command, match):
    press("volumemute")
    return ""


def media(action, key):
    """Send it to the playing app's media session (Spotify, YouTube in Chrome, VLC...), else press the media key."""
    from jarvis.skills import media_session

    if not media_session.control(action):
        press(key)


@skill("play pause", r"^(?:please\s+)?(?:pause|resume|unpause)(?:\s+(?:the\s+)?(?:music|song|video|media|playback|it))?$",
       r"^(?:please\s+)?play(?:\s+it)?$", r"\bplay\s*pause\b", r"^(?:stop|pause) the (?:music|song|video)$",
       r"^(?:yaar\s+)?(?:gaana|gana|music|video)\s+(?:roko|rok do|band karo|band kar|band kar do|pause karo|pause kar)$",
       r"^(?:yaar\s+)?(?:gaana|gana|music|video)\s+(?:chalao|chala do|play karo|resume karo)$",
       # "Chrome per YouTube chal raha hai use resume karo" (live): the playing/paused video, not a search
       r"^(?=(?:\S+\s+){0,11}\S+$).*\b(?:youtube|video|gaana|gana|song|music)\b.*\b(?:resume|pause|rok)\s+"
       r"(?:karo|kar\s+do|kar|do)$",
       # "resume youtube" is the video that's paused, not a song called "resume" (seen live)
       r"^(?:please\s+)?(?:pause|resume|unpause|continue)\s+(?:the\s+)?(?:youtube|spotify|netflix|prime|hotstar|vlc|"
       r"chrome|browser)(?:\s+(?:video|song|music))?$",
       r"^(?:yaar\s+|zara\s+)?(?:(?:chrome|browser|edge)\s+(?:pe|par|per|mein|me)\s+)?(?:(?:youtube|spotify|vlc|netflix)\s+)?"
       r"(?:(?:pe|par|per|ka|ki|wala|wali)\s+)?(?:(?:video|gaana|gana|music|song)\s+)?(?:ko\s+)?"
       r"(?:resume|pause|unpause|continue)\s+(?:karo|kar\s+do|kar\s+de|kar)$",
       category='laptop', help=['pause the music', 'resume', 'gaana rok do'], tool="media", also=("next track", "previous track"), params={"action": ["pause", "resume", "next", "previous"]}, command=lambda a: {"pause": "pause the music", "resume": "resume", "next": "next song", "previous": "previous song"}.get(a.get("action")), keywords=('gaana rok', 'music rok', 'pause kar', 'resume kar'))
@windows_only
def play_pause(ctx, command, match):
    if re.search(r"\b(?:pause|stop|roko|rok|band)\b", command) and "play pause" not in command:
        media("pause", "playpause")
    elif re.search(r"\b(?:resume|unpause|play|chalao|chala)\b", command) and "play pause" not in command:
        media("play", "playpause")
    else:
        media("toggle", "playpause")
    return ""


@skill("next track", r"^(?:next|skip)$", r"\b(?:next|skip)(?:\s+(?:the|this))?\s+(?:song|track|video)\b", r"\bplay (?:the )?next\b",
       r"^(?:yaar\s+)?(?:agla|next)\s+(?:gaana|gana|song)(?:\s+(?:chalao|lagao|laga do|chala do))?$",
       category='laptop', help=['next song'])
@windows_only
def next_track(ctx, command, match):
    media("next", "nexttrack")
    return ""


@skill("previous track", r"^previous$", r"\bprevious\s+(?:song|track|video)\b", r"\b(?:last|go back to the)\s+(?:song|track)\b",
       r"^(?:yaar\s+)?(?:pichla|previous)\s+(?:gaana|gana|song)(?:\s+(?:chalao|lagao|laga do|chala do))?$",
       category='laptop', help=['previous song'])
@windows_only
def previous_track(ctx, command, match):
    media("previous", "prevtrack")
    return ""


# ---------------------------------------------------------------- brightness
def get_brightness():
    out = powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")
    found = re.search(r"\d+", out.stdout or "")
    return int(found.group()) if out.returncode == 0 and found else None


def set_brightness(level):
    level = max(0, min(100, int(level)))
    out = powershell(
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
        f"Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={level}}} | Out-Null"
    )
    return out.returncode == 0 and not (out.stderr or "").strip()


@skill("brightness", r"\bbrightness\b", r"\b(?:brighter|dimmer)\b", r"\bdim the screen\b", category='laptop', help=['brightness 70', 'brightness up'])
@windows_only
def brightness(ctx, command, match):
    step_match = re.search(r"\bby\s+(\d{1,3})", command)
    exact = None if step_match else re.search(r"(\d{1,3})\s*(?:%|percent)?", command)
    if exact:
        target = int(exact.group(1))
    else:
        step = int(step_match.group(1)) if step_match else 20
        current = get_brightness()
        if current is None:
            return "I couldn't read the brightness. It only works on a laptop's built-in screen."
        if re.search(r"\b(?:up|increase|raise|brighter|more|higher|badha\w*|badhao|zyada|jyada|tez)\b", command):
            target = current + step
        elif re.search(r"\b(?:down|decrease|lower|reduce|dim|dimmer|less|kam|ghata\w*|ghatao)\b", command):
            target = current - step
        else:
            return f"Brightness is at {current} percent."
    target = max(0, min(100, target))
    if not set_brightness(target):
        return "I couldn't change the brightness. It only works on a laptop's built-in screen."
    return f"Brightness set to {target} percent."


# ---------------------------------------------------------------- screenshot, battery, status
@skill("screenshot", r"\bscreen\s?shot\b", r"\bcapture (?:the |my )?screen\b", r"\bsnap the screen\b", category='laptop', help=['take a screenshot'])
def screenshot(ctx, command, match):
    import pyautogui

    folder = config.SCREENSHOT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Screenshot {datetime.now():%Y-%m-%d %H-%M-%S}.png"
    pyautogui.screenshot(str(path))
    log.info(f"[screenshot] saved to {path}")
    return f"Screenshot saved in your {folder.name} folder."


@skill("battery", r"\bbattery\b", r"\bcharg(?:e|ing)\s+(?:level|status|left|percentage)\b", r"\bhow much charge\b", category='laptop', help=['battery status'])
def battery(ctx, command, match):
    import psutil

    info = psutil.sensors_battery()
    if info is None:
        return "I can't find a battery on this computer."
    percent = round(info.percent)
    if info.power_plugged:
        return f"Battery is at {percent} percent and charging."
    reply = f"Battery is at {percent} percent"
    if info.secsleft not in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) and info.secsleft > 0:
        reply += f", about {say_duration(info.secsleft // 60 * 60)} left"
    reply += "."
    if percent < 20:
        reply += " That's low, please plug in the charger."
    return reply


@skill("system status", r"\bsystem (?:status|info|health|usage|stats)\b", r"\bcpu\b", r"\b(?:ram|memory) usage\b",
       r"\bdisk (?:space|usage)\b", r"\bhow is my (?:laptop|pc|computer|system)(?: doing)?\b", category='laptop', help=['system status'])
def system_status(ctx, command, match):
    import psutil

    cpu = psutil.cpu_percent(interval=0.5)
    ram = psutil.virtual_memory()
    drive = (os.environ.get("SystemDrive", "C:") + "\\") if IS_WINDOWS else "/"
    disk = psutil.disk_usage(drive)
    return (f"CPU is at {cpu:.0f} percent. Memory is {ram.percent:.0f} percent used. "
            f"Your main drive has {disk.free / 1024**3:.0f} gigabytes free out of {disk.total / 1024**3:.0f}.")


# ---------------------------------------------------------------- lock, power, sleep
@skill("lock", r"\block\s+(?:the\s+|my\s+)?(?:screen|laptop|pc|computer|system|windows)\b", r"^lock(?: it)?$",
       rf"{_HI_LEAD}(?:laptop|pc|computer|screen|system)\s+(?:ko\s+)?lock{_HI_DO}",    # "laptop lock karo"
       category='laptop', help=['lock the laptop', 'laptop lock karo'])
@windows_only
def lock(ctx, command, match):
    ctx.say("Locking your laptop.")
    run(["rundll32.exe", "user32.dll,LockWorkStation"])
    return ""


@skill("cancel shutdown", r"\b(?:cancel|abort|stop)\b.*\b(?:shut\s?down|restart|reboot)\b", category='laptop', help=['cancel shutdown'])
@windows_only
def cancel_shutdown(ctx, command, match):
    result = run(["shutdown", "/a"])
    if result.returncode == 0:
        return "Okay, I've cancelled the scheduled shutdown."
    return "There was no shutdown or restart scheduled."


@skill("power", rf"^(?:please\s+)?(?:shut\s?down|restart|reboot){DEVICE}(?:\s+(?:in|after)\s+.+)?$",
       r"\b(?:turn|power|switch)\s+off\b(?:\s+(?:the|my))?\s+(?:laptop|pc|computer|system|machine)\b",
       r"\bshut\s?down\b(?:\s+(?:the|my))?\s+(?:laptop|pc|computer|system|machine)\b",
       r"\b(?:restart|reboot)\b(?:\s+(?:the|my))?\s+(?:laptop|pc|computer|system|machine)\b",
       r"^(?:(?:yaar|zara|please|bhai)\s+)*(?:laptop|pc|computer|system)\s+(?:band|bandh|shut\s?down|restart|reboot)"
       r"(?:\s+(?:kar|karo|kar do|kar de|kar dena|de|do))?(?:\s+(?:na|please|yaar))*$", category='laptop', help=['shut down the laptop', 'restart in 10 minutes', 'laptop band kar do'], params={"action": ["shutdown", "restart"], "delay?": "e.g. 10 minutes"}, command=lambda a: ("shut down" if a.get("action") == "shutdown" else "restart") + " the laptop" + (f" in {a['delay']}" if a.get("delay") else ""), risky=True, confirms=True, keywords=('laptop band', 'shutdown kar', 'restart kar', 'laptop restart'))
@windows_only
def power(ctx, command, match):
    restart = bool(re.search(r"\b(?:restart|reboot)\b", command))
    action, flag = ("restart", "/r") if restart else ("shut down", "/s")
    found = find_duration(command)
    delay = min(found[0], 315360000) if found else 15
    if not ctx.confirm(persona.line("confirm_power", action=action, delay=say_duration(delay))):
        return f"Okay, I won't {action} the laptop."
    result = run(["shutdown", flag, "/t", str(delay)])
    if result.returncode != 0:
        return f"Windows wouldn't let me {action}. Maybe one is already scheduled; say cancel shutdown first."
    return f"Okay. The laptop will {action} in {say_duration(delay)}. Say cancel shutdown if you change your mind."


@skill("sleep pc", r"\b(?:sleep|hibernate)\b.*\b(?:laptop|pc|computer|system|machine)\b",
       r"\b(?:laptop|pc|computer|system|machine)\b.*\b(?:to\s+)?sleep\b",
       # "laptop ko sula do" is sleep, never shut down (seen: the AI turned it into "shut down the laptop")
       rf"{_HI_LEAD}(?:laptop|pc|computer|system)\s+(?:ko\s+)?(?:sula|sulao|sula\s+do|sula\s+de|so\s+jane\s+do|"
       rf"sleep\s+(?:mode\s+)?(?:mein|me|pe|par)?\s*(?:daal|dal|daalo|dalo|kar|karo|bhej)\w*){_HI_DO}",
       category='laptop', help=['put the laptop to sleep', 'laptop ko sula do'])
@windows_only
def sleep_pc(ctx, command, match):
    if not ctx.confirm("Put the laptop to sleep now?"):
        return "Okay, staying awake."
    ctx.say("Good night. Putting the laptop to sleep.")
    powershell("Add-Type -AssemblyName System.Windows.Forms; "
               "[System.Windows.Forms.Application]::SetSuspendState('Suspend', $false, $false) | Out-Null")
    return ""


# ---------------------------------------------------------------- start with Windows
_BOOT = r"(?:windows|startup|start up|login|log in|boot|my laptop|the laptop|my computer)"


@skill("stop autostart", rf"\b(?:don't|dont|do not|never|stop)\s+(?:auto\s?)?(?:start|launch|run|open)(?:ing)?\b.*\b{_BOOT}\b",
       r"\b(?:disable|remove|turn off|switch off)\s+(?:the\s+)?(?:auto\s?start|autostart|startup|start with windows)\b",
       category="laptop", help=["don't start with Windows"])
@windows_only
def stop_autostart(ctx, command, match):
    from jarvis import startup

    if not startup.is_installed():
        return f"{config.ASSISTANT_NAME} isn't set to start with Windows."
    if not ctx.confirm(f"Stop {config.ASSISTANT_NAME} from starting when you log in?"):
        return "Okay, I'll keep starting with Windows."
    startup.uninstall()
    return f"Done. {config.ASSISTANT_NAME} won't start with Windows any more."


@skill("autostart", rf"\b(?:auto\s?)?(?:start|launch|run|open)\s+(?:(?:jarvis|yourself|automatically)\s+){{0,2}}(?:with|on|at|when)\s+(?:i\s+)?{_BOOT}\b",
       r"\b(?:enable|turn on|switch on)\s+(?:the\s+)?(?:auto\s?start|autostart|start with windows)\b",
       category="laptop", help=["start with Windows"])
@windows_only
def autostart(ctx, command, match):
    from jarvis import startup

    if startup.is_installed():
        return f"{config.ASSISTANT_NAME} already starts with Windows."
    if not ctx.confirm(f"Start {config.ASSISTANT_NAME} in the tray every time you log in?"):
        return "Okay, I won't."
    startup.install()
    return f"Done. {config.ASSISTANT_NAME} will start in the tray when you log in."


# ---------------------------------------------------------------- microphone
@skill("recalibrate mic", r"\b(?:re-?calibrate|calibrate)\s+(?:the\s+|my\s+)?(?:mic|microphone)\b",
       r"\b(?:mic|microphone)\s+(?:re-?calibrat\w*|calibrat\w*)\b", category="laptop", help=["recalibrate mic"])
def recalibrate_mic(ctx, command, match):
    calibrate = getattr(ctx.voice, "calibrate", None)
    if getattr(ctx.voice, "text_mode", False) or calibrate is None:
        return "The microphone isn't in use in text mode."
    ctx.say("Stay quiet for a moment.")
    threshold = calibrate()
    if threshold is None:
        return "I couldn't reach the microphone."
    return "Done. I've re-measured the background noise."


SAMPLE_PHRASES = [
    "what's the weather",
    "open notepad",
    "set a timer for five minutes",
    "what's the AQI in Rohini",
    "check my email",
]


def save_wav(path, pcm, rate=16000):
    import wave

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)


@skill("record samples", r"\brecord\s+(?:voice\s+|speech\s+|audio\s+)?samples?\b", category="laptop",
       help=["record samples"])
def record_samples(ctx, command, match):
    record = getattr(ctx.voice, "record_sample", None)
    if getattr(ctx.voice, "text_mode", False) or record is None:
        return "Recording samples needs the microphone. Start me without --text."
    folder = config.SAMPLES_DIR
    saved = 0
    for number, phrase in enumerate(SAMPLE_PHRASES, 1):
        ctx.say(f"Sample {number}. After the beep, say: {phrase}.")
        from jarvis.voice import beep

        beep()
        pcm = record()
        if not pcm:
            ctx.say("I didn't hear anything, skipping that one.")
            continue
        save_wav(folder / f"sample{number}.wav", pcm)
        (folder / f"sample{number}.txt").write_text(phrase, encoding="utf-8")
        saved += 1
    if not saved:
        return "I didn't record any samples."
    return (f"Saved {saved} samples in data, samples. Run python -m jarvis.benchmark to compare the "
            "speech engines.")
