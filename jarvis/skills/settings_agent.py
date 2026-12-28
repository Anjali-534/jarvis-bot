"""The settings agent: Jarvis DOES Windows settings, it doesn't explain them.

* Known controls are driven directly through UI Automation on the right Settings page: open it, find the control,
  set it, read it back. Night light, notifications, startup apps, mouse speed, "Set default" for the default
  browser, "Check for updates", connecting a Bluetooth device.
* A small allow-list is changed directly (documented, per-user, undoable): taskbar alignment (registry), wallpaper
  (SystemParametersInfo), screen / sleep timeouts (powercfg), startup entries (the StartupApproved registry key that
  Task Manager uses). Dark mode is in settings_control.
* Anything else: the page is opened and the app agent does the task in it ("language Hindi add kar").
* System-level changes ask first (default browser, startup apps, timeouts, adding a language).
* If Windows won't let it happen, the exact page is left open with what to press: never just steps.
"""
import ctypes
import logging
import re
import shutil
import subprocess
import threading
import time

from jarvis import actions, hinglish as hi, settings_pages, turns
from jarvis.router import skill
from jarvis.skills import system

log = logging.getLogger(__name__)

SETTINGS_EXE = ("systemsettings.exe",)
PAGE_SECONDS = 8.0
ON = r"(?:on|chalu|chaalu|enable|start|shuru)"
OFF = r"(?:off|band|bandh|disable|stop|hata\w*)"


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


# ---------------------------------------------------------------- the Settings window (UI Automation)
def open_page(uri_page):
    from jarvis import desktop

    desktop.start(f"ms-settings:{uri_page}")


SETTINGS_HOSTS = {"applicationframehost.exe", "systemsettings.exe"}  # live: the window is ApplicationFrameHost's


def settings_window(timeout=PAGE_SECONDS):
    """The Settings app's window: titled "Settings", owned by ApplicationFrameHost (which also hosts Calculator,
    Photos... so the title has to match too). None if it doesn't appear in time."""
    from jarvis import uia

    deadline = time.monotonic() + timeout
    while True:
        for title, exe, wrapper in uia.windows():
            if exe in SETTINGS_HOSTS and title.strip().lower() == "settings":
                return wrapper
        if time.monotonic() >= deadline:
            return None
        turns.sleep(0.4)


def wait_for(window, name, kind=None, timeout=PAGE_SECONDS):
    """The first control on the page whose name matches (a regex), once the page has drawn it; or None."""
    from jarvis import uia

    deadline = time.monotonic() + timeout
    while True:
        try:
            found = uia.find(window, kind=kind, name=name)
        except Exception:
            found = []
        if found:
            return found[0]
        if time.monotonic() >= deadline:
            return None
        turns.sleep(0.4)


def toggle_state(control):
    """True / False for a toggle switch, None if it isn't one."""
    try:
        return bool(control.get_toggle_state())
    except Exception:
        try:
            return bool(control.iface_toggle.CurrentToggleState)
        except Exception:
            return None


def press(control):
    from jarvis import uia

    uia.click(control)


def page_control(uri_page, name, kind=None):
    """Open the page and return (window, control) or (window or None, None)."""
    open_page(uri_page)
    window = settings_window()
    if window is None:
        return None, None
    from jarvis import uia

    uia.bring_to_front(window)  # Windows keeps a new window behind the one in use unless asked
    return window, wait_for(window, name, kind)


def opened_for_you(page_title, what):
    """Windows wouldn't let it happen: the page is open; say exactly what to press."""
    return hl(f"{page_title} khol diya. Bas '{what}' daba de.", f"I've opened {page_title}. Just press '{what}'.")


def set_toggle(ctx, uri_page, title, name, on, what=None):
    """Set a toggle switch on a Settings page, verified by reading it back."""
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    window, control = page_control(uri_page, name)
    if control is None or toggle_state(control) is None:
        return opened_for_you(title, what or title)
    before = toggle_state(control)
    if before == on:
        return hl(f"{what or title} pehle se {'on' if on else 'off'} hai.", f"{what or title} is already {'on' if on else 'off'}.")
    press(control)
    time.sleep(0.5)
    after = toggle_state(control)
    if after != on:
        return opened_for_you(title, what or title)
    actions.record(f"Turned {what or title} {'on' if on else 'off'}",
                   undo=lambda: set_toggle(ctx, uri_page, title, name, before, what), undo_text=f"turn it back")
    return hl(f"{what or title} {'on' if on else 'off'} kar diya ✓", f"{what or title} is {'on' if on else 'off'} ✓")


# ---------------------------------------------------------------- default browser
BROWSERS = {  # spoken -> (name in Default apps, ProgId prefix in UserChoice)
    "chrome": ("Google Chrome", "ChromeHTML"), "google chrome": ("Google Chrome", "ChromeHTML"),
    "edge": ("Microsoft Edge", "MSEdgeHTM"), "microsoft edge": ("Microsoft Edge", "MSEdgeHTM"),
    "firefox": ("Firefox", "FirefoxURL"), "brave": ("Brave", "BraveHTML"), "opera": ("Opera", "Opera"),
}
USER_CHOICE = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{}\UserChoice"
# live (Win11): the button is named "Make Google Chrome your default browser, Set default"
SET_DEFAULT = re.compile(r"(?:^|,\s*)set default$", re.IGNORECASE)


def default_browser_progid(scheme="https"):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_CHOICE.format(scheme)) as key:
            return winreg.QueryValueEx(key, "ProgId")[0]
    except OSError:
        return ""


def is_default_browser(progid_prefix):
    return all(default_browser_progid(s).startswith(progid_prefix) for s in ("http", "https"))


def set_default_browser(ctx, browser, check_only=False):
    """Default apps -> <browser> -> "Set default" (Windows only allows it through its own button, so it's clicked
    via UI Automation), then the http/https choice is read back."""
    name, progid = BROWSERS[browser]
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    if is_default_browser(progid) and not check_only:
        return hl(f"{name} pehle se default browser hai.", f"{name} is already your default browser.")
    if not check_only and not ctx.confirm(hl(f"{name} ko default browser bana doon?",
                                             f"Make {name} your default browser?")):
        return hl("Theek hai, nahi badla.", "Okay, I left it.")
    from urllib.parse import quote

    # browsers usually install for the whole machine (live: only registeredAppMachine opened Chrome's page)
    window, button = page_control(f"defaultapps?registeredAppMachine={quote(name)}", SET_DEFAULT, kind="Button")
    if button is None:
        window, button = page_control(f"defaultapps?registeredAppUser={quote(name)}", SET_DEFAULT, kind="Button")
    if button is None:
        if is_default_browser(progid):
            return hl(f"{name} pehle se default browser hai ✓", f"{name} is already your default browser ✓")
        return opened_for_you("Default apps", f"{name} > Set default")
    if check_only:
        return hl(f"Default apps mein {name} ka 'Set default' button mil gaya; abhi default: "
                  f"{'haan' if is_default_browser(progid) else 'nahi'}.",
                  f"Found {name}'s 'Set default' button; default now: {'yes' if is_default_browser(progid) else 'no'}.")
    press(button)
    deadline = time.monotonic() + 4
    while not is_default_browser(progid) and time.monotonic() < deadline:
        time.sleep(0.4)
    if not is_default_browser(progid):
        return opened_for_you("Default apps", "Set default")
    actions.record(f"Made {name} the default browser")
    return hl(f"{name} ab default browser hai ✓", f"{name} is now your default browser ✓")


@skill("default browser",
       r"^(?:please\s+)?(?:make|set)\s+(chrome|google chrome|edge|microsoft edge|firefox|brave|opera)\s+(?:as\s+)?(?:my\s+|the\s+)?"
       r"default(?:\s+browser)?$",
       r"^(?:please\s+)?(?:set|change)\s+(?:my\s+|the\s+)?default\s+browser\s+(?:to\s+)?(chrome|google chrome|edge|microsoft edge|"
       r"firefox|brave|opera)$",
       rf"{hi.LEAD}(chrome|google chrome|edge|firefox|brave|opera)\s+(?:ko\s+)?(?:default|defalt)(?:\s+browser)?\s+(?:bana|banao|"
       rf"set|kar)\w*(?:\s+(?:do|de|dena|dijiye|kar\w*))*$",
       rf"{hi.LEAD}default\s+browser\s+(?:set|change|bana)\w*\s+(?:kar\w*\s+)?(?:do\s+|de\s+)?(chrome|google chrome|edge|firefox|"
       rf"brave|opera)$",
       rf"{hi.LEAD}default\s+browser\s+(chrome|google chrome|edge|firefox|brave|opera)\s+(?:kar|bana|set)\w*(?:\s+(?:do|de))?$",
       category="settings", help=["make chrome my default browser", "chrome ko default browser bana do"],
       tool="default_browser", params={"browser": list(BROWSERS)}, command="make {browser} my default browser",
       risky=True, confirms=True, keywords=("default browser",))
def default_browser(ctx, command, match):
    return set_default_browser(ctx, match.group(1).lower())


# ---------------------------------------------------------------- allow-list: direct, documented, undoable
ADVANCED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"


def _broadcast(area):
    def send():
        result = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, area, 0x0002, 300, ctypes.byref(result))

    threading.Thread(target=send, name="settings-broadcast", daemon=True).start()


def taskbar_alignment():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ADVANCED) as key:
            return "left" if winreg.QueryValueEx(key, "TaskbarAl")[0] == 0 else "center"
    except OSError:
        return "center"  # Windows 11's default


def set_taskbar_alignment(where):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ADVANCED, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "TaskbarAl", 0, winreg.REG_DWORD, 0 if where == "left" else 1)
    _broadcast("TraySettings")


@skill("taskbar alignment",
       r"^(?:please\s+)?(?:move|put|align|set)\s+(?:the\s+)?taskbar(?:\s+icons)?\s+(?:to\s+(?:the\s+)?)?(left|center|centre|middle)$",
       rf"{hi.LEAD}taskbar(?:\s+icons)?\s+(?:ko\s+)?(left|center|centre|middle|beech|bich|baayein|baaye|left\s+side)\s*(?:mein|me|pe|par)?"
       rf"{hi.KAR}$",
       category="settings", help=["move the taskbar to the left", "taskbar left mein kar"],
       tool="taskbar", params={"side": ["left", "center"]}, command="move the taskbar to the {side}",
       keywords=("taskbar left", "taskbar center"))
def taskbar(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    where = "left" if re.match(r"left|baay", match.group(1)) else "center"
    before = taskbar_alignment()
    if before == where:
        return hl(f"Taskbar pehle se {where} mein hai.", f"The taskbar is already {where}.")
    set_taskbar_alignment(where)
    actions.record(f"Moved the taskbar to the {where}", undo=lambda: set_taskbar_alignment(before),
                   undo_text=f"move it back to the {before}")
    return hl(f"Taskbar {where} kar diya ✓", f"Moved the taskbar to the {where} ✓")


SPI_GETDESKWALLPAPER, SPI_SETDESKWALLPAPER = 0x0073, 0x0014
IMAGES = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".jfif"}


def wallpaper():
    buffer = ctypes.create_unicode_buffer(512)
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 512, buffer, 0)
    return buffer.value


def set_wallpaper(path):
    return bool(ctypes.windll.user32.SystemParametersInfoW(SPI_SETDESKWALLPAPER, 0, str(path), 3))


@skill("wallpaper",
       r"^(?:please\s+)?(?:set|change|make)\s+(?:my\s+|the\s+)?(?:wallpaper|desktop background|background)\s+(?:to\s+)?(.+)$",
       r"^(?:please\s+)?(?:set|make)\s+(.+?)\s+(?:as\s+)?(?:my\s+|the\s+)?(?:wallpaper|desktop background)$",
       rf"{hi.LEAD}(?:wallpaper|background)\s+(?:badal|change|set(?!ting))\w*(?:\s+(?:do|de|kar\w*))?\s+(.+)$",
       rf"{hi.LEAD}(.+?)\s+(?:ko\s+)?(?:wallpaper|background)\s+(?:bana|laga|set(?!ting))\w*(?:\s+(?:do|de|kar\w*))?$",
       category="settings", help=["set my wallpaper to beach.jpg", "wallpaper badal do sunset"],
       tool="wallpaper", params={"image": "the picture file's name"}, command="set my wallpaper to {image}",
       keywords=("wallpaper badal", "wallpaper laga", "wallpaper change"))
def wallpaper_skill(ctx, command, match):
    from pathlib import Path

    from jarvis.skills import files

    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    name = match.group(1).strip(" .")
    entry = files.resolve(ctx, name if Path(name).suffix else f"{name} image", "use")
    path = Path(entry.path)
    if path.suffix.lower() not in IMAGES:
        return hl(f"{path.name} photo nahi lagti.", f"{path.name} doesn't look like a picture.")
    before = wallpaper()
    if not set_wallpaper(path) or wallpaper().lower() != str(path).lower():
        open_page("personalization-background")
        return opened_for_you("Background", "Browse photos")
    actions.record(f"Set the wallpaper to {path.name}", undo=lambda: set_wallpaper(before),
                   undo_text="put the old wallpaper back")
    return hl(f"Wallpaper {path.name} kar diya ✓", f"Wallpaper set to {path.name} ✓")


TIMEOUTS = {"screen": ("SUB_VIDEO", "VIDEOIDLE", "monitor-timeout"), "sleep": ("SUB_SLEEP", "STANDBYIDLE",
                                                                              "standby-timeout")}


def current_timeout(kind):
    """(ac_minutes, dc_minutes) from powercfg, or (None, None)."""
    sub, setting, _ = TIMEOUTS[kind]
    try:
        out = system.run(["powercfg", "/query", "SCHEME_CURRENT", sub, setting]).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return None, None
    values = re.findall(r"(?:Current AC|Current DC) Power Setting Index:\s*0x([0-9a-f]+)", out, re.IGNORECASE)
    return tuple(int(v, 16) // 60 for v in values[:2]) if len(values) >= 2 else (None, None)


def set_timeout(kind, ac, dc=None):
    _, _, flag = TIMEOUTS[kind]
    system.run(["powercfg", "/change", f"{flag}-ac", str(ac)])
    system.run(["powercfg", "/change", f"{flag}-dc", str(ac if dc is None else dc)])


@skill("screen timeout",
       r"^(?:please\s+)?(?:set|change|make)\s+(?:the\s+)?(screen|display|sleep)\s+(?:timeout|time\s?out|off time)\s+(?:to\s+)?(\d{1,3}|never)"
       r"(?:\s+min(?:ute)?s?)?$",
       r"^(?:please\s+)?(?:turn off the screen|sleep)\s+after\s+(\d{1,3})\s+min(?:ute)?s?()$",
       rf"{hi.LEAD}(screen|display|sleep)\s+(?:timeout|time\s?out)\s+(\d{{1,3}}|never)\s*(?:min(?:ute)?s?|minat)?{hi.KAR}$",
       category="settings", help=["set the screen timeout to 10 minutes", "screen timeout 10 minute kar"],
       tool="screen_timeout", params={"which": ["screen", "sleep"], "minutes": ("integer", "0 = never")},
       command="set the {which} timeout to {minutes} minutes", risky=True, confirms=True,
       keywords=("screen timeout", "sleep timeout"))
def screen_timeout(ctx, command, match):
    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    groups = [g for g in match.groups() if g]
    kind = "sleep" if "sleep" in command and "screen" not in command else "screen"
    number = next((g for g in groups if g.isdigit() or g == "never"), None)
    minutes = 0 if number in (None, "never") else max(0, min(600, int(number)))
    label = hl("Screen band hone ka time" if kind == "screen" else "Sleep ka time",
               "the screen timeout" if kind == "screen" else "the sleep timeout")
    said = hl("kabhi nahi" if not minutes else f"{minutes} minute", "never" if not minutes else f"{minutes} minutes")
    if not ctx.confirm(hl(f"{label} {said} kar doon?", f"Set {label} to {said}?")):
        return hl("Theek hai, nahi badla.", "Okay, I left it.")
    before = current_timeout(kind)
    set_timeout(kind, minutes)
    after = current_timeout(kind)
    if after[0] is not None and after[0] != minutes:
        open_page("powersleep")
        return opened_for_you("Power & battery", "Screen and sleep")
    if before[0] is not None:
        actions.record(f"Set {label} to {said}", undo=lambda: set_timeout(kind, before[0], before[1]),
                       undo_text="put the old timeout back")
    return hl(f"{label} {said} kar diya ✓", f"Set {label} to {said} ✓")


# ---------------------------------------------------------------- startup apps
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\{}"


def startup_entries():
    """[(name, approved-key kind, value name)] for this user's startup apps: the Run key and the Startup folder."""
    import os
    import winreg
    from pathlib import Path

    entries = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                name = winreg.EnumValue(key, index)[0]
                entries.append((name, "Run", name))
    except OSError:
        pass
    folder = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup"
    if folder.is_dir():
        entries += [(p.stem, "StartupFolder", p.name) for p in folder.iterdir() if p.suffix.lower() == ".lnk"]
    return entries


def approved_state(kind, value):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED.format(kind)) as key:
            return bytes(winreg.QueryValueEx(key, value)[0])
    except OSError:
        return None


def set_approved(kind, value, data):
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPROVED.format(kind)) as key:
        if data is None:
            try:
                winreg.DeleteValue(key, value)
            except OSError:
                pass
        else:
            winreg.SetValueEx(key, value, 0, winreg.REG_BINARY, data)


ENABLED_FLAGS = (2, 6)  # first byte of the StartupApproved value: 2 / 6 = on, 3 / 7 = off (Task Manager's format)


@skill("startup app",
       r"^(?:please\s+)?(?:remove|disable|stop)\s+(.+?)\s+from\s+(?:the\s+)?startup$",
       r"^(?:please\s+)?(?:don'?t|do not)\s+(?:start|open|launch)\s+(.+?)\s+(?:at|on)\s+(?:startup|login|boot)$",
       r"^(?:please\s+)?(?:add|enable)\s+(.+?)\s+(?:to|in|on)\s+(?:the\s+)?startup$",
       rf"{hi.LEAD}startup\s+(?:se|mein\s+se|me\s+se)\s+(.+?)\s+(?:hata|hatao|nikal|nikalo|band|remove)\w*(?:\s+(?:do|de|kar\w*))?$",
       rf"{hi.LEAD}(.+?)\s+(?:ko\s+)?startup\s+(?:se|mein\s+se)\s+(?:hata|hatao|nikal|nikalo|band|remove)\w*(?:\s+(?:do|de|kar\w*))?$",
       category="settings", help=["remove spotify from startup", "startup se spotify hata do"],
       tool="startup_app", params={"app": "the app's name", "on?": ["on", "off"]},
       command=lambda a: (f"add {a.get('app', '')} to startup" if a.get("on") == "on" else
                          f"remove {a.get('app', '')} from startup"), risky=True, confirms=True,
       keywords=("startup se", "from startup"))
def startup_app(ctx, command, match):
    from jarvis.skills import app_index

    if not system.IS_WINDOWS:
        return "Sorry, that only works on Windows."
    wanted = match.group(1).strip(" .").lower()
    on = bool(re.match(r"^(?:please\s+)?(?:add|enable)\b", command))
    scored = sorted(((app_index.score(wanted, name), name, kind, value) for name, kind, value in startup_entries()),
                    reverse=True)
    if scored and scored[0][0] >= 0.7:
        _, name, kind, value = scored[0]
        before = approved_state(kind, value)
        enabled = before is None or before[0] in ENABLED_FLAGS
        if enabled == on:
            return hl(f"{name} pehle se startup mein {'on' if on else 'off'} hai.",
                      f"{name} is already {'on' if on else 'off'} at startup.")
        if not ctx.confirm(hl(f"{name} ko startup {'mein daal' if on else 'se hata'} doon?",
                              f"{'Start' if on else 'Stop starting'} {name} at startup?")):
            return hl("Theek hai, nahi badla.", "Okay, I left it.")
        set_approved(kind, value, bytes([2 if on else 3]) + bytes(11))
        actions.record(f"{'Enabled' if on else 'Disabled'} {name} at startup", undo=lambda: set_approved(kind, value, before),
                       undo_text="put it back")
        return hl(f"{name} startup {'mein daal diya' if on else 'se hata diya'} ✓",
                  f"{name} will {'' if on else 'no longer '}start with Windows ✓")
    # Store apps (and machine-wide ones) live elsewhere: the Startup apps page has a switch for each
    if not ctx.confirm(hl(f"Startup apps mein {wanted} ka switch {'on' if on else 'off'} kar doon?",
                          f"Turn {wanted}'s startup switch {'on' if on else 'off'}?")):
        return hl("Theek hai, nahi badla.", "Okay, I left it.")
    return set_toggle(ctx, "startupapps", "Startup apps", re.compile(re.escape(wanted), re.IGNORECASE), on,
                      what=wanted.title())


# ---------------------------------------------------------------- toggles and buttons on a page
@skill("night light toggle", rf"^(?:please\s+)?(?:turn|switch)\s+({ON}|{OFF})\s+(?:the\s+)?night\s?light$",
       rf"^(?:please\s+)?night\s?light\s+({ON}|{OFF})$",
       rf"{hi.LEAD}night\s?light\s+({ON}|{OFF})\s*{hi.KAR}$",
       category="settings", help=["turn on night light", "night light on kar"], keywords=("night light",))
def night_light_toggle(ctx, command, match):
    on = bool(re.match(ON, match.group(1)))
    return set_toggle(ctx, "display", "Night light", re.compile(r"^night light$", re.IGNORECASE), on)


@skill("notifications toggle",
       rf"^(?:please\s+)?(?:turn|switch)\s+({ON}|{OFF})\s+(?:all\s+)?notifications$",
       rf"^(?:please\s+)?(?:disable|enable|mute|unmute)\s+(?:all\s+)?notifications$",
       rf"{hi.LEAD}(?:saari\s+|sab\s+)?notifications?\s+({ON}|{OFF}){hi.KAR}$",
       category="settings", help=["turn off notifications", "notifications band kar"],
       keywords=("notifications band", "notification band", "notifications off"))
def notifications_toggle(ctx, command, match):
    word = (match.group(1) if match.re.groups else "") or command
    on = bool(re.search(rf"\b{ON}\b|\benable\b|\bunmute\b", word)) and not re.search(rf"\b{OFF}\b|disable|\bmute\b", word)
    return set_toggle(ctx, "notifications", "Notifications", re.compile(r"^notifications$", re.IGNORECASE), on)


SPEED = re.compile(r"mouse pointer speed|pointer speed|mouse speed", re.IGNORECASE)


@skill("mouse speed",
       r"^(?:please\s+)?(increase|decrease|raise|lower|speed up|slow down)\s+(?:the\s+)?(?:mouse|pointer|cursor)(?:\s+(?:pointer\s+)?speed)?$",
       r"^(?:please\s+)?make\s+(?:the\s+)?(?:mouse|pointer|cursor)\s+(faster|slower)$",
       rf"{hi.LEAD}(?:mouse|cursor|pointer)\s+(?:ki\s+)?(?:speed|raftaar|spid)\s+(badha|badhao|tez|kam|ghata|ghatao)\w*{hi.KAR}$",
       category="settings", help=["increase mouse speed", "mouse speed badha"], keywords=("mouse speed",))
def mouse_speed(ctx, command, match):
    faster = bool(re.match(r"increase|raise|speed up|faster|badha|tez", match.group(1)))
    window, slider = page_control("mousetouchpad", SPEED, kind="Slider")
    if slider is None:
        return opened_for_you("Mouse", "Mouse pointer speed")
    try:
        value = slider.iface_range_value
        before = value.CurrentValue
        new = max(value.CurrentMinimum, min(value.CurrentMaximum, before + (3 if faster else -3)))
        value.SetValue(new)
        after = slider.iface_range_value.CurrentValue
    except Exception:
        return opened_for_you("Mouse", "Mouse pointer speed")
    if after == before:
        return hl("Mouse speed pehle se " + ("sabse tez" if faster else "sabse kam") + " hai.",
                  f"The mouse is already at its {'fastest' if faster else 'slowest'}.")
    actions.record(f"Changed the mouse speed from {before:g} to {after:g}",
                   undo=lambda: slider.iface_range_value.SetValue(before), undo_text="put the old speed back")
    return hl(f"Mouse speed {before:g} se {after:g} kar di ✓", f"Mouse speed {before:g} -> {after:g} ✓")


@skill("check for updates", r"^(?:please\s+)?check\s+(?:for\s+)?(?:windows\s+)?updates?$",
       rf"{hi.LEAD}(?:windows\s+)?updates?\s+check\s*{hi.KAR}$",
       category="settings", help=["check for updates", "windows update check kar"], keywords=("update check",))
def check_updates(ctx, command, match):
    window, button = page_control("windowsupdate", re.compile(r"^check for updates$|^retry$", re.IGNORECASE), "Button")
    if button is None:
        return opened_for_you("Windows Update", "Check for updates")
    press(button)
    actions.record("Started a Windows Update check")
    return hl("Windows Update check shuru kar diya ✓ Kuch mila to wahin dikhega.",
              "Started checking for Windows updates ✓ Anything found shows on that page.")


@skill("bluetooth connect", r"^(?:please\s+)?connect\s+(?:to\s+)?(?:my\s+)?(.+?)\s+(?:on|via|over)\s+bluetooth$",
       r"^(?:please\s+)?connect\s+(?:my\s+)?bluetooth\s+(?:device\s+)?(.+)$",
       rf"{hi.LEAD}bluetooth\s+(?:device\s+)?(.+?)\s+(?:connect|jod|jodo)\w*{hi.KAR}$",
       rf"{hi.LEAD}(.+?)\s+(?:ko\s+)?bluetooth\s+(?:se|pe)\s+(?:connect|jod|jodo)\w*{hi.KAR}$",
       category="settings", help=["connect my headphones on bluetooth", "bluetooth device boat connect kar"],
       tool="bluetooth_connect", params={"device": "the device's name"}, command="connect {device} on bluetooth",
       keywords=("bluetooth connect", "bluetooth se connect"))
def bluetooth_connect(ctx, command, match):
    device = match.group(1).strip(" .")
    window, row = page_control("bluetooth", re.compile(re.escape(device), re.IGNORECASE))
    if row is None:
        return hl(f"Bluetooth mein {device} nahi dikha. Device on karke pair mode mein rakh, phir bolo.",
                  f"I can't see {device} in Bluetooth. Turn it on and try again.")
    connect = wait_for(window, re.compile(r"^connect$", re.IGNORECASE), "Button", timeout=2)
    if connect is None:
        press(row)
        connect = wait_for(window, re.compile(r"^connect$", re.IGNORECASE), "Button", timeout=3)
    if connect is None:
        return opened_for_you("Bluetooth & devices", f"{device} > Connect")
    press(connect)
    done = wait_for(window, re.compile(r"connected", re.IGNORECASE), timeout=10)
    if done is None:
        return hl(f"{device} ko connect kar raha hoon; ho nahi paya to wahin dikhega.",
                  f"Connecting {device}; if it fails, Bluetooth settings will say why.")
    actions.record(f"Connected {device} over Bluetooth")
    return hl(f"{device} connect ho gaya ✓", f"{device} is connected ✓")


@skill("bluetooth disconnect", r"^(?:please\s+)?disconnect\s+(?:the\s+|my\s+)?bluetooth(?:\s+devices?)?$",
       r"^(?:please\s+)?disconnect\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:from|on|via)\s+bluetooth)$",
       r"^(?:please\s+)?disconnect\s+(?:my\s+)?bluetooth\s+(?:device\s+)?(.+)$",
       rf"{hi.LEAD}bluetooth\s+(?:se\s+)?(?:(.+?)\s+)?disconnect{hi.KAR}$",
       rf"{hi.LEAD}(.+?)\s+(?:ko\s+)?bluetooth\s+se\s+(?:disconnect|hata\w*){hi.KAR}$",
       category="settings", help=["disconnect bluetooth", "disconnect my headphones from bluetooth"],
       keywords=("bluetooth disconnect",))
def bluetooth_disconnect(ctx, command, match):
    device = (match.group(1) or "").strip(" .") if match.re.groups else ""
    if not device or re.fullmatch(r"(?:all|everything|devices?|sab)", device):
        from jarvis.skills import settings_control

        if not ctx.confirm(hl("Device ka naam bolo to sirf wo disconnect karun; ya Bluetooth hi band kar doon? Sab "
                              "disconnect ho jayenge.",
                              "Turning Bluetooth off disconnects every device. Turn it off? (Or say the device's "
                              "name to disconnect just that one.)")):
            return hl("Theek hai, kuch nahi chheda.", "Okay, I left Bluetooth as it is.")
        return settings_control._radio_toggle(ctx, "bluetooth", False, "Bluetooth")
    window, row = page_control("bluetooth", re.compile(re.escape(device), re.IGNORECASE))
    if row is None:
        return hl(f"Bluetooth mein {device} nahi dikha.", f"I can't see {device} in Bluetooth.")
    button = wait_for(window, re.compile(r"^disconnect$", re.IGNORECASE), "Button", timeout=2)
    if button is None:
        press(row)
        button = wait_for(window, re.compile(r"^disconnect$", re.IGNORECASE), "Button", timeout=3)
    if button is None:
        return opened_for_you("Bluetooth & devices", f"{device} > Disconnect")
    press(button)
    actions.record(f"Disconnected {device} from Bluetooth")
    return hl(f"{device} disconnect kar diya ✓", f"Disconnected {device} ✓")


@skill("storage left", r"\bhow much (?:storage|space|disk space)\b(?:\s+(?:is\s+)?(?:left|free|available))?",
       r"\b(?:storage|disk|space)\s+(?:kitna|kitni)\s+(?:bacha|bachi|khali|free)\b",
       r"\b(?:kitna|kitni)\s+(?:storage|space|jagah)\s+(?:bacha|bachi|khali|free)\b",
       category="settings", help=["how much storage is left", "storage kitna bacha hai"],
       keywords=("storage kitna", "storage left"))
def storage_left(ctx, command, match):
    import string

    parts = []
    for letter in string.ascii_uppercase:
        root = f"{letter}:\\"
        if ctypes.windll.kernel32.GetDriveTypeW(root) != 3:  # fixed disks only
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        parts.append((letter, usage.free / 1024 ** 3, usage.total / 1024 ** 3))
    if not parts:
        return hl("Disk ki jaankari nahi mili.", "I couldn't read the disks.")
    said = ", ".join(f"{letter} drive {free:.0f} GB free of {total:.0f}" for letter, free, total in parts)
    return hl(f"{said}.", f"{said}.")


# ---------------------------------------------------------------- anything else: page + app agent
SYSTEM_LEVEL = re.compile(r"\b(?:install|uninstall|remove|reset|delete|default|add|update|restart|sign out|format|"
                          r"turn off (?:firewall|defender|antivirus))\b", re.IGNORECASE)


def settings_task(ctx, page_query, task):
    """Open the right Settings page and let the app agent do the task there."""
    from jarvis.skills import app_agent

    page = settings_pages.find(page_query) or settings_pages.find(task)
    if page is None:
        return None
    if SYSTEM_LEVEL.search(task) and not ctx.confirm(hl(f"Settings mein ye karun: {task}?", f"In Settings: {task}?")):
        return hl("Theek hai, kuch nahi badla.", "Okay, I left it.")
    open_page(page.uri)
    if settings_window() is None:
        return hl(f"{page.title} settings nahi khul payi.", f"{page.title} settings didn't open.")
    time.sleep(1.0)
    return app_agent.run(ctx, "settings", f"On the {page.title} page: {task}")


def task_args(ctx, args):
    return settings_task(ctx, str(args.get("page", "")), str(args.get("task", "")).strip())


@skill("language add", r"^(?:please\s+)?(?:add|install)\s+(?:the\s+)?(\w+)\s+(?:language|keyboard)$",
       rf"{hi.LEAD}(?:language|bhasha)\s+(\w+)\s+(?:add|daal|install)\w*{hi.KAR}$",
       rf"{hi.LEAD}(\w+)\s+(?:language|bhasha)\s+(?:add|daal|install)\w*{hi.KAR}$",
       category="settings", help=["add the Hindi language", "language Hindi add kar"], keywords=("language add",))
def language_add(ctx, command, match):
    language = match.group(1).title()
    return settings_task(ctx, "language", f"add the {language} language (Add a language, search {language}, select "
                                          "it, Next, Install)")


@skill("settings task", r"(?!)", category="settings", tool="settings_task", run_args=task_args, also=("app agent",),
       help=["change the mouse pointer size", "screen resolution badal do"],
       params={"page": "which Settings page (e.g. display, mouse, language, privacy)",
               "task": "what to do there, in plain English"},
       command=lambda a: f"in {a.get('page', '')} settings: {a.get('task', '')}",
       keywords=("settings mein", "setting badal", "setting change"))
def settings_task_skill(ctx, command, match):
    return None
