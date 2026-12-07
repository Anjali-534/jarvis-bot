"""First-run system check: can Jarvis hear, speak and control this PC? A green / red list with one-click fixes.

    python -m jarvis.system_check          # prints the list
    checks = run_all()                     # [Check], for the setup wizard and Settings

Checks: microphone (present, allowed, picks up sound), speakers (present, not muted), UI Automation (can read other
apps' windows), Windows Search (the file and app search uses it), winget (installing apps by voice), notifications
(alarms and reminders pop up), internet, the AI key, and what kind of Windows this is.

Fixes never ask for a password: settings pages open for the user, and anything that needs admin rights goes through
the normal Windows UAC prompt (see run_elevated).
"""
import logging
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass, field
from typing import Callable

import config

log = logging.getLogger(__name__)
OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    key: str
    name: str
    status: str                       # ok | warn | fail
    detail: str = ""
    fix_label: str = ""               # the button ("Turn on", "Open settings")
    fix: Callable | None = field(default=None, repr=False)

    @property
    def ok(self):
        return self.status == OK


def _hidden():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def open_uri(uri):
    os.startfile(uri)  # noqa: S606 (a settings page or store link)


def run_elevated(program, arguments=""):
    """Run with admin rights through the normal UAC prompt (the user clicks Yes; no password is ever asked by us).
    Returns True if Windows started it (False if the user said No)."""
    import ctypes

    result = ctypes.windll.shell32.ShellExecuteW(None, "runas", program, arguments, None, 0)
    return result > 32


# ---------------------------------------------------------------- the checks
def check_microphone():
    allowed = _privacy_allowed("microphone")
    if allowed is False:
        return Check("mic", "Microphone", FAIL, "Windows privacy settings block apps from using the microphone.",
                     "Open settings", lambda: open_uri("ms-settings:privacy-microphone"))
    try:
        import pyaudio

        audio = pyaudio.PyAudio()
        try:
            info = audio.get_default_input_device_info()
            name = info.get("name", "microphone")
            level = _mic_level(audio, int(info["index"]))
        finally:
            audio.terminate()
    except Exception as exc:
        return Check("mic", "Microphone", FAIL, f"No microphone found ({exc.__class__.__name__}). Plug one in or "
                     "turn it on in Sound settings.", "Open settings", lambda: open_uri("ms-settings:sound"))
    if level is not None and level <= 0:
        return Check("mic", "Microphone", WARN, f"{name} is silent: it may be muted or switched off.",
                     "Open settings", lambda: open_uri("ms-settings:sound"))
    return Check("mic", "Microphone", OK, name)


def _mic_level(audio, index, seconds=0.4):
    """Peak sample level over a short recording (0 = dead silent), or None if it couldn't record."""
    import array

    try:
        stream = audio.open(format=8, channels=1, rate=16000, input=True, input_device_index=index,
                            frames_per_buffer=1600)  # format 8 = paInt16
        try:
            data = stream.read(int(16000 * seconds), exception_on_overflow=False)
        finally:
            stream.close()
    except Exception:
        return None
    samples = array.array("h", data)
    return max((abs(s) for s in samples), default=0)


def _privacy_allowed(capability):
    """False if Windows' privacy switch for desktop apps is off, True if on, None if unknown."""
    import winreg

    base = rf"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\{capability}"
    for path in (base, base + r"\NonPackaged"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                if winreg.QueryValueEx(key, "Value")[0] == "Deny":
                    return False
        except OSError:
            continue
    return True


def check_speakers():
    try:
        from jarvis.skills import settings_control

        volume = settings_control.master_volume()
        muted = bool(volume.GetMute())
        level = round(volume.GetMasterVolumeLevelScalar() * 100)
    except Exception as exc:
        return Check("speakers", "Speakers", FAIL, f"No speakers or headphones found ({exc.__class__.__name__}).",
                     "Open settings", lambda: open_uri("ms-settings:sound"))
    if muted or level == 0:
        def unmute():
            from jarvis.skills import settings_control

            settings_control.master_volume().SetMute(0, None)
            if settings_control.get_master() < 20:
                settings_control.set_master(50)
        return Check("speakers", "Speakers", WARN, "The sound is muted, so you won't hear Jarvis.", "Unmute", unmute)
    return Check("speakers", "Speakers", OK, f"volume {level}%")


def check_uia():
    """UI Automation: read the taskbar of this desktop (every app control feature needs this)."""
    try:
        import win32gui
        from pywinauto.uia_defines import IUIA

        taskbar = win32gui.FindWindow("Shell_TrayWnd", None)
        element = IUIA().iuia.ElementFromHandle(taskbar)
        element.CurrentClassName  # noqa: B018  reading a property proves access
    except Exception as exc:
        return Check("uia", "App control (UI Automation)", FAIL,
                     f"Jarvis can't read other apps' windows ({exc.__class__.__name__}). Reinstalling Jarvis usually "
                     "fixes this.")
    return Check("uia", "App control (UI Automation)", OK, "can read and click other apps")


def check_windows_search():
    try:
        import psutil

        service = psutil.win_service_get("WSearch").as_dict()
        status, start = service.get("status"), service.get("start_type")
    except Exception:
        return Check("search", "Windows Search", WARN, "Couldn't read the Windows Search service; file search will "
                     "use Jarvis's own index.")
    if status == "running":
        return Check("search", "Windows Search", OK, "running")

    def start_it():
        run_elevated("powershell.exe", "-NoProfile -WindowStyle Hidden -Command "
                     "\"Set-Service WSearch -StartupType Automatic; Start-Service WSearch\"")
    return Check("search", "Windows Search", WARN, f"The Windows Search service is {status} ({start}). Finding files "
                 "by voice is slower without it.", "Start it (asks for admin)", start_it)


def winget_path():
    found = shutil.which("winget")
    if found:
        return found
    local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WindowsApps", "winget.exe")
    return local if os.path.exists(local) else None


def check_winget():
    path = winget_path()
    if path:
        try:
            version = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=15,
                                     creationflags=_hidden()).stdout.strip()
        except Exception:
            version = ""
        return Check("winget", "App installer (winget)", OK, version or "installed")
    return Check("winget", "App installer (winget)", WARN, "winget isn't installed, so 'install VLC' won't work. "
                 "It comes with App Installer from the Microsoft Store.", "Get App Installer",
                 lambda: open_uri("ms-windows-store://pdp/?productid=9NBLGGH4NNS1"))


NOTIFY_KEY = r"Software\Microsoft\Windows\CurrentVersion\PushNotifications"


def check_notifications():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, NOTIFY_KEY) as key:
            enabled = winreg.QueryValueEx(key, "ToastEnabled")[0]
    except OSError:
        enabled = 1
    if enabled:
        return Check("notifications", "Notifications", OK, "alarms and reminders can pop up")

    def turn_on():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, NOTIFY_KEY) as key:
            winreg.SetValueEx(key, "ToastEnabled", 0, winreg.REG_DWORD, 1)
    return Check("notifications", "Notifications", FAIL, "Windows notifications are off: alarms and reminders "
                 "won't pop up.", "Turn on", turn_on)


def check_internet():
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3).close()
        return Check("internet", "Internet", OK, "connected")
    except OSError:
        return Check("internet", "Internet", FAIL, "No internet: web answers, the AI and online speech won't work.",
                     "Open Wi-Fi settings", lambda: open_uri("ms-settings:network-wifi"))


def check_ai():
    if getattr(config, "AI_API_KEY", ""):
        return Check("ai", "AI key", OK, "set")
    return Check("ai", "AI key", WARN, "No AI key: Jarvis understands fixed commands only. Add a free Groq key in "
                 "Settings > AI.")


def check_windows():
    from jarvis import sysinfo

    info = sysinfo.summary()
    detail = (f"Windows {info['windows']}, display language {info['language']}, {info['monitors']} monitor(s) at "
              f"{info['scaling']}, {info['theme']} theme, Desktop on {info['desktop']}")
    if not sysinfo.windows_version():
        return Check("windows", "Windows", FAIL, "Jarvis's laptop control needs Windows 10 or 11.")
    if not sysinfo.is_english_ui():
        return Check("windows", "Windows", WARN, detail + ". Jarvis matches buttons in your display language too, "
                     "but a few app features know English names best.")
    return Check("windows", "Windows", OK, detail)


CHECKS = [check_windows, check_microphone, check_speakers, check_uia, check_windows_search, check_winget,
          check_notifications, check_internet, check_ai]


def run_all(checks=None):
    results = []
    for fn in checks or CHECKS:
        try:
            results.append(fn())
        except Exception as exc:  # one broken check never hides the others
            log.debug("check %s failed", fn.__name__, exc_info=True)
            results.append(Check(fn.__name__.replace("check_", ""), fn.__name__.replace("check_", "").title(), WARN,
                                 f"couldn't check ({exc.__class__.__name__})"))
    return results


def as_text(results):
    marks = {OK: "OK  ", WARN: "WARN", FAIL: "FAIL"}
    lines = [f"[{marks[c.status]}] {c.name}: {c.detail}" + (f"  -> {c.fix_label}" if c.fix_label else "")
             for c in results]
    return "\n".join(lines)


def main():
    print(as_text(run_all()))


if __name__ == "__main__":
    main()
