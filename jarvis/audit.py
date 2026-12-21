"""Capability audit: say real voice commands to Jarvis on this laptop and check that each one really worked.

    python -m jarvis.audit                        # tests/live_matrix.yaml: safe commands live, the rest routed only
    python -m jarvis.audit --category apps,windows
    python -m jarvis.audit --route-only           # run nothing: which skill would take each command
    python -m jarvis.audit --settings-sweep       # also open every Settings page (~150) and check it showed
    python -m jarvis.audit --list                 # the cases, without running them

Each case in the matrix has a command (plus other phrasings, each run as its own case), the skill expected to take
it, whether it's safe to run live, and how to check it worked (a window, a setting's value, a file, a UI element,
what Jarvis said). Live cases never send, delete, buy or power off; everything they change is put back afterwards:
volume, mute, brightness, theme, radios, the clipboard, Jarvis's own data files, and any window they opened. Unsafe
cases (sends, deletes, shutdown) are only routed: the decision is recorded and nothing runs.

The report (pass / fail per category and overall) is written to <data>/audit/ as Markdown and JSON.
"""
import argparse
import contextlib
import datetime as dt
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import config

log = logging.getLogger(__name__)

MATRIX = config.REPO_DIR / "tests" / "live_matrix.yaml" if hasattr(config, "REPO_DIR") else Path("tests/live_matrix.yaml")
SETTLE = 1.2           # seconds between running a command and checking it
CHECK_TIMEOUT = 6.0    # how long a check waits for a window / value to appear
# windows a live case may close afterwards when it opened them (never a window that was open before the case)
CLOSABLE = {"notepad.exe", "calculatorapp.exe", "applicationframehost.exe", "systemsettings.exe", "explorer.exe",
            "mspaint.exe", "snippingtool.exe", "windowscamera.exe", "chrome.exe", "msedge.exe", "taskmgr.exe",
            "whatsapp.exe", "whatsapp.root.exe", "photos.exe", "microsoft.photos.exe", "control.exe",
            "mmc.exe", "wordpad.exe", "write.exe", "clock.exe", "time.exe", "windowsterminal.exe", "cmd.exe"}


# ---------------------------------------------------------------- the matrix
@dataclass
class Case:
    id: str
    category: str
    say: str
    expect: list = field(default_factory=list)     # skill names; "chat" = an AI answer; [] = any skill
    safe: bool = True                              # run live (else routed only)
    verify: list = field(default_factory=list)     # checks, see CHECKS
    setup: list = field(default_factory=list)      # steps before (commands, or {fixture: ...})
    cleanup: list = field(default_factory=list)    # steps after (before the automatic restore)
    answers: list = field(default_factory=list)    # what the scripted voice answers when Jarvis asks
    touches: list = field(default_factory=list)    # extra state to snapshot: brightness, theme, wifi, bluetooth, ...
    needs: list = field(default_factory=list)      # google, whatsapp, spotify, network, ai: else "blocked"
    settle: float = SETTLE
    cant_ok: bool = False                          # "can't" is the right answer (no fail for saying it)
    private: bool = False                          # what Jarvis said stays out of the report (messages, numbers)
    note: str = ""


def _list(value):
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def load_matrix(path=None):
    """Cases from the YAML matrix; each `alt` phrasing becomes its own case (id#2, id#3...)."""
    import yaml

    data = yaml.safe_load(Path(path or MATRIX).read_text(encoding="utf-8"))
    defaults = data.get("defaults", {}) or {}
    cases = []
    for entry in data["commands"]:
        merged = {**defaults, **entry}
        phrasings = [merged["say"]] + _list(merged.get("alt"))
        for number, say in enumerate(phrasings, 1):
            cases.append(Case(
                id=merged["id"] + (f"#{number}" if number > 1 else ""), category=merged["category"], say=say,
                expect=_list(merged.get("expect")), safe=bool(merged.get("safe", True)),
                verify=_list(merged.get("verify")), setup=_list(merged.get("setup")),
                cleanup=_list(merged.get("cleanup")), answers=_list(merged.get("answers")),
                touches=_list(merged.get("touches")), needs=_list(merged.get("needs")),
                settle=float(merged.get("settle", SETTLE)), cant_ok=bool(merged.get("cant_ok", False)),
                private=bool(merged.get("private", False)), note=merged.get("note", "")))
    return cases


def audit_contact():
    """The contact the WhatsApp / contacts cases use: JARVIS_AUDIT_CONTACT, else the first saved contact."""
    name = os.getenv("JARVIS_AUDIT_CONTACT", "").strip()
    if name:
        return name
    path = config.DATA_DIR / "contacts.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    names = list(data) if isinstance(data, dict) else [c.get("name", "") for c in data if isinstance(c, dict)]
    return next((n for n in names if n), "")


def fill(text, fixtures=None):
    """{contact} and {n} in a command."""
    values = {"contact": audit_contact(), **{k: str(v) for k, v in (fixtures or {}).items() if k == "n"}}
    return re.sub(r"\{(contact|n)\}", lambda m: values.get(m.group(1), m.group(0)), text)


def prepare(said):
    """What the assistant hands the router for these words: the wake word ("Jarvis ...") stripped the same way."""
    from jarvis.assistant import strip_wake_word

    woke, command = strip_wake_word(said)
    return command or said


# ---------------------------------------------------------------- a voice that answers from a script
class ScriptedVoice:
    """Speaks into a list and answers questions from `answers` (then "no": a question nobody scripted is declined)."""
    text_mode = False

    def __init__(self, answers=()):
        self.said, self.asked = [], 0
        self.answers = list(answers)

    def speak(self, text, wait=True):
        self.said.append(text)

    def listen(self, timeout=8, phrase_time_limit=12):
        self.asked += 1
        return self.answers.pop(0) if self.answers else "no"

    def wait_idle(self):
        pass


def make_context(answers=()):
    from jarvis.router import Context

    ctx = Context(ScriptedVoice(answers))
    ctx.state["audit"] = True
    return ctx


@contextlib.contextmanager
def quiet_learning():
    """The audit's commands mustn't teach Jarvis habits or trigger the correction flow."""
    from jarvis import learning

    saved = learning.observe, learning.handle_correction
    learning.observe = lambda ctx, command, skill: None
    learning.handle_correction = lambda ctx, command: None
    try:
        yield
    finally:
        learning.observe, learning.handle_correction = saved


# ---------------------------------------------------------------- route only: what would happen, nothing runs
class WouldAct(BaseException):
    """A skill in a dry run reached a real side effect (a key, a launch, a write, a question): it took the command.
    A BaseException, so a handler's `except Exception` can't swallow it and carry on."""


def _would_act(what):
    def stop(*args, **kwargs):
        raise WouldAct(what)
    return stop


def _write_roots():
    import tempfile

    return [_norm(p) for p in (config.DATA_DIR, getattr(config, "LOG_DIR", config.DATA_DIR), tempfile.gettempdir())]


def _norm(path):
    """A comparable absolute path ('\\\\?\\C:\\x' and 'c:/X' are the same place)."""
    text = os.fspath(path)
    if text.startswith("\\\\?\\"):
        text = text[4:]
    return os.path.normcase(os.path.abspath(text))


def _inside(path, roots):
    try:
        target = _norm(path)
    except (TypeError, ValueError, OSError):
        return False
    return any(target == root or target.startswith(root.rstrip("\\/") + os.sep) for root in roots)


_DRY = threading.local()
IS_WIN = os.name == "nt"


def _sandbox_modules():
    """Everything the sandbox patches, imported before any patch (importing can itself run a subprocess)."""
    import builtins
    import ctypes
    import shutil
    import subprocess
    import webbrowser

    modules = {"builtins": builtins, "os": os, "shutil": shutil, "subprocess": subprocess, "webbrowser": webbrowser,
               "threading": threading}
    for name in ("winreg", "win32api", "win32gui", "pyautogui", "send2trash", "screen_brightness_control",
                 "jarvis.actions", "jarvis.desktop", "jarvis.http", "jarvis.uia", "jarvis.wa_desktop",
                 "jarvis.google_auth", "jarvis.overlay", "jarvis.skills.settings_control", "jarvis.skills.system",
                 "jarvis.skills.app_agent", "jarvis.skills.vscode", "jarvis.skills.files",
                 "jarvis.skills.click_anything", "jarvis.skills.keyboard_control"):
        modules[name] = _safe(lambda: __import__(name, fromlist=["x"]))
    if IS_WIN:
        modules["user32"], modules["shell32"] = ctypes.windll.user32, ctypes.windll.shell32
    return modules


@contextlib.contextmanager
def dry_run(ctx=None):
    """Run a skill's handler for real, but stop it at its first side effect (WouldAct). Reads (files, windows, the
    web, settings values) work; everything that changes something raises: keys, mouse, launches and subprocesses,
    window focus/close, settings and registry writes, file changes outside Jarvis's data and temp folders, web posts,
    Google / WhatsApp / app-agent sessions, timers and threads, and asking the user a question. So a handler that
    declines (returns None) is seen to decline, as it would live, and nothing happens either way."""
    if getattr(_DRY, "depth", 0):  # nested (a routine running commands): already sandboxed
        _DRY.depth += 1
        try:
            yield
        finally:
            _DRY.depth -= 1
        return
    m = _sandbox_modules()
    roots = _write_roots()
    patches = []

    def patch(owner, name, value):
        if owner is not None and hasattr(owner, name):
            patches.append((owner, name, getattr(owner, name)))
            setattr(owner, name, value)

    def stop_all(owner, names, label):
        for name in names:
            if owner is not None and callable(getattr(owner, name, None)):
                patch(owner, name, _would_act(f"{label}.{name}"))

    def guarded(original, label, *positions):
        def check(*args, **kwargs):
            paths = [args[i] for i in positions if i < len(args)]
            if not all(_inside(p, roots) for p in paths):
                raise WouldAct(f"{label} {paths[-1] if paths else ''}")
            return original(*args, **kwargs)
        return check

    real_open = m["builtins"].open

    def open_guard(file, mode="r", *args, **kwargs):
        if any(c in str(mode) for c in "wax+") and not isinstance(file, int) and not _inside(file, roots):
            raise WouldAct(f"open {file} for writing")
        return real_open(file, mode, *args, **kwargs)

    try:
        patch(m["builtins"], "open", open_guard)
        for name in ("write_text", "write_bytes", "unlink", "mkdir", "rmdir", "touch"):
            patch(Path, name, guarded(getattr(Path, name), f"Path.{name}", 0))
        for name in ("rename", "replace"):
            patch(Path, name, guarded(getattr(Path, name), f"Path.{name}", 0, 1))
        for name in ("remove", "unlink", "rmdir", "makedirs", "mkdir"):
            patch(os, name, guarded(getattr(os, name), f"os.{name}", 0))
        for name in ("rename", "replace"):
            patch(os, name, guarded(getattr(os, name), f"os.{name}", 0, 1))
        shutil = m["shutil"]
        patch(shutil, "move", guarded(shutil.move, "shutil.move", 0, 1))
        for name in ("copy", "copy2", "copyfile", "copytree"):
            patch(shutil, name, guarded(getattr(shutil, name), f"shutil.{name}", 1))
        patch(shutil, "rmtree", guarded(shutil.rmtree, "shutil.rmtree", 0))
        stop_all(os, ("startfile", "system"), "os")
        patch(m["subprocess"], "Popen", _would_act("subprocess"))
        stop_all(m["webbrowser"], ("open", "open_new", "open_new_tab"), "webbrowser")
        stop_all(m["winreg"], ("SetValueEx", "SetValue", "DeleteValue", "DeleteKey", "CreateKey", "CreateKeyEx"),
                 "winreg")
        stop_all(threading.Thread, ("start",), "Thread")
        stop_all(m.get("user32"), ("SendInput", "keybd_event", "mouse_event", "SetCursorPos", "SetForegroundWindow",
                                   "ShowWindow", "PostMessageW", "SystemParametersInfoW", "LockWorkStation",
                                   "ExitWindowsEx"), "user32")
        stop_all(m.get("shell32"), ("ShellExecuteW", "SHEmptyRecycleBinW"), "shell32")
        stop_all(m["win32api"], ("SetCursorPos", "keybd_event", "mouse_event", "ShellExecute"), "win32api")
        stop_all(m["win32gui"], ("PostMessage", "SetForegroundWindow", "ShowWindow", "SetWindowPos", "MoveWindow",
                                 "BringWindowToTop"), "win32gui")
        stop_all(m["pyautogui"], ("press", "hotkey", "write", "typewrite", "click", "doubleClick", "rightClick",
                                  "scroll", "hscroll", "moveTo", "moveRel", "dragTo", "keyDown", "keyUp", "mouseDown",
                                  "mouseUp"), "pyautogui")
        stop_all(m["send2trash"], ("send2trash",), "send2trash")
        stop_all(m["screen_brightness_control"], ("set_brightness", "fade_brightness"), "brightness")
        stop_all(m["jarvis.http"], ("post_json", "post_stream"), "http")
        stop_all(m["jarvis.uia"], ("click", "click_real", "type_text", "set_text", "press", "focus",
                                   "bring_to_front"), "uia")
        stop_all(m["jarvis.desktop"], ("focus", "show", "close", "type_text", "set_clipboard", "start",
                                       "start_app_id"), "desktop")
        stop_all(m["jarvis.skills.system"], ("hotkey", "press", "run", "launch"), "system")
        settings = m["jarvis.skills.settings_control"]
        stop_all(settings, [n for n in dir(settings) if re.match(
            r"^(?:set_|connect|disconnect|empty_bin|clear_temp|open_settings_page|toggle|turn_)", n)], "settings")
        stop_all(m["jarvis.actions"], ("record",), "actions")
        stop_all(m["jarvis.wa_desktop"], ("open_session", "_start_app"), "whatsapp")
        stop_all(m["jarvis.google_auth"], ("service",), "google")
        stop_all(m["jarvis.skills.app_agent"], ("ask_ai",), "app agent")
        stop_all(m["jarvis.skills.vscode"], ("shell", "git"), "vscode")
        stop_all(m["jarvis.skills.files"], ("open_path", "reveal", "trash", "restore_from_bin"), "files")
        stop_all(m["jarvis.skills.click_anything"], ("click_at", "drag", "move_cursor", "_key"), "click")
        stop_all(m["jarvis.overlay"], ("show_numbers", "show_grid", "renumber"), "overlay")
        overlay = m.get("jarvis.overlay")
        if overlay is not None:  # "click 7" hides the numbers before clicking: the dry run mustn't take them away
            patch(overlay, "hide", lambda: overlay.STATE.mode)
        stop_all(m["jarvis.skills.keyboard_control"], ("scroll_by", "insert_text"), "keyboard")
        voice = getattr(ctx, "voice", None)
        if voice is not None:
            patch(voice, "listen", _would_act("asked the user"))
        _DRY.depth = 1
        yield
    finally:
        _DRY.depth = 0
        for owner, name, original in reversed(patches):
            setattr(owner, name, original)


@contextlib.contextmanager
def recording(calls):
    """Route without acting: each skill the router tries runs in a dry run (see dry_run). A skill that declines
    (returns None) passes the command on, as it would live; the first one that takes it is recorded. The AI's chat
    answers are recorded instead of spoken."""
    from jarvis import intent, router

    saved = router._run, intent._answer
    handler = router._run_handler

    def run(ctx, sk, command, match):
        if sk is router.FALLBACK:
            calls.append(("ai", command))
            return ""
        try:
            with dry_run(ctx):
                result = handler(ctx, sk, command, match)
        except WouldAct as stop:
            log.debug("[audit] dry run: %s took %r (%s)", sk.name, command, stop)
            result = ""
        if result is None:
            return None  # declined: the router tries the next skill
        calls.append((sk.name, command))
        return ""

    def answer(ctx, command, text):
        calls.append(("chat", text))
        return router.FALLBACK.name if router.FALLBACK else "ai"

    router._run, intent._answer = run, answer
    try:
        with quiet_learning():
            yield calls
    finally:
        router._run, intent._answer = saved


def route(command, ctx=None):
    """[(skill, command it would get)] for a command, without running anything."""
    import jarvis.skills  # noqa: F401  registers the skills
    from jarvis import router

    calls = []
    ctx = ctx or make_context()
    with recording(calls):
        handled = router.handle(ctx, prepare(command))
    if not calls and handled:
        calls.append((handled, command))
    return calls


def route_only(command):
    """'skill <- command' (or 'chat: ...') for the log replay."""
    calls = route(command)
    if not calls:
        return "nothing"
    name, what = calls[-1]
    return f"chat: {what[:70]}" if name == "chat" else f"{name} <- {what[:70]}"


# ---------------------------------------------------------------- reading the laptop's state
def _safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:
        log.debug("[audit] couldn't read %s: %s", getattr(fn, "__name__", fn), exc)
        return default


def read_volume():
    from jarvis.skills import settings_control

    return settings_control.get_master()


def read_mute():
    from jarvis.skills import settings_control

    return bool(settings_control.master_volume().GetMute())


def read_brightness():
    from jarvis.skills import system

    return system.get_brightness()


def read_theme():
    from jarvis.skills import settings_control

    return settings_control.get_theme()


def read_radios():
    from jarvis.skills import settings_control

    return settings_control.radio_states()


def read_clipboard():
    from jarvis import desktop

    return desktop.get_clipboard()


def windows():
    from jarvis import desktop

    return desktop.list_windows()


def foreground():
    from jarvis import desktop

    return desktop.active_window()


DATA_FILES = ("memory.json", "notes.txt", "alarms.json", "routines.json", "contacts.json", "learning.json",
              "profile.json", "settings.json", "reminders.json")


class Snapshot:
    """What a live case may change, read before it runs and put back afterwards."""

    def __init__(self, touches=()):
        from jarvis import desktop

        self.touches = set(touches)
        self.volume = _safe(read_volume)
        self.mute = _safe(read_mute)
        self.clipboard = _safe(desktop.save_clipboard)
        self.windows = {w.hwnd for w in _safe(windows, [])}
        self.front = _safe(foreground)
        self.files = {}
        for name in DATA_FILES:
            path = config.DATA_DIR / name
            self.files[name] = path.read_bytes() if path.exists() else None
        self.brightness = _safe(read_brightness) if "brightness" in self.touches else None
        self.theme = _safe(read_theme) if "theme" in self.touches else None
        self.radios = _safe(read_radios) if self.touches & {"wifi", "bluetooth"} else None
        self.extra = {}
        if "dnd" in self.touches:
            self.extra["dnd"] = _safe(_read_dnd)
        if "nightlight" in self.touches:
            self.extra["nightlight"] = _safe(_read_night_light)
        if "mouse_speed" in self.touches:
            self.extra["mouse_speed"] = _safe(_read_mouse_speed)
        if "taskbar" in self.touches:
            from jarvis.skills import settings_agent

            self.extra["taskbar"] = _safe(settings_agent.taskbar_alignment)
        if "power_mode" in self.touches:
            self.extra["power_mode"] = _safe(_read_power_mode)
        if "battery_saver" in self.touches:
            from jarvis.skills import settings_control

            self.extra["battery_saver"] = _safe(settings_control.battery_saver_threshold)
        if "screen_timeout" in self.touches:
            from jarvis.skills import settings_agent

            self.extra["screen_timeout"] = _safe(lambda: settings_agent.current_timeout("monitor"))

    def new_windows(self):
        return [w for w in _safe(windows, []) if w.hwnd not in self.windows]

    def restore(self):
        from jarvis import desktop

        problems = []
        for window in self.new_windows():
            if window.exe in CLOSABLE:
                _safe(lambda: desktop.close(window.hwnd))
            else:
                problems.append(f"left open: {window.title} ({window.exe})")
        # a Store app (Calculator) can ignore the first close while it's still starting: check, ask again, report
        for attempt in range(3):
            still = [w for w in self.new_windows() if w.exe in CLOSABLE]
            if not still:
                break
            time.sleep(1.0)
            for window in still:
                _safe(lambda: desktop.close(window.hwnd))
        else:
            problems += [f"left open: {w.title} ({w.exe})" for w in self.new_windows() if w.exe in CLOSABLE]
        if self.volume is not None and _safe(read_volume) != self.volume:
            _safe(lambda: __import__("jarvis.skills.settings_control", fromlist=["x"]).set_master(self.volume))
        if self.mute is not None and _safe(read_mute) != self.mute:
            _safe(lambda: __import__("jarvis.skills.settings_control", fromlist=["x"]).master_volume()
                  .SetMute(int(self.mute), None))
        if self.clipboard is not None:
            _safe(lambda: desktop.restore_clipboard(self.clipboard))
        for name, content in self.files.items():
            path = config.DATA_DIR / name
            current = path.read_bytes() if path.exists() else None
            if current != content:
                if content is None:
                    _safe(path.unlink)
                else:
                    path.write_bytes(content)
        if self.brightness is not None and _safe(read_brightness) != self.brightness:
            from jarvis.skills import system

            _safe(lambda: system.set_brightness(self.brightness))
            # the panel applies it a moment later: wait, or the next case's change is overwritten by this one
            _poll(lambda: (_safe(read_brightness) == self.brightness, ""), 4, every=0.4)
        if self.theme is not None and _safe(read_theme) != self.theme:
            from jarvis.skills import settings_control

            _safe(lambda: settings_control.set_theme(self.theme))
        if self.radios:
            now = _safe(read_radios) or {}
            from jarvis.skills import settings_control

            for kind in ("wifi", "bluetooth"):
                if kind in self.touches and kind in self.radios and now.get(kind) != self.radios[kind]:
                    _safe(lambda: settings_control.set_radio(kind, self.radios[kind]))
            if "wifi" in self.touches and self.radios.get("wifi"):
                wait_for_network(20)
        if self.extra.get("dnd") is not None and _safe(_read_dnd) != self.extra["dnd"]:
            from jarvis.skills import settings_control

            _safe(lambda: settings_control.set_dnd(self.extra["dnd"]))
        if self.extra.get("taskbar") and _safe(__import__("jarvis.skills.settings_agent", fromlist=["x"])
                                               .taskbar_alignment) != self.extra["taskbar"]:
            from jarvis.skills import settings_agent

            _safe(lambda: settings_agent.set_taskbar_alignment(self.extra["taskbar"]))
        if self.extra.get("nightlight") is not None and _safe(_read_night_light) != self.extra["nightlight"]:
            _safe(lambda: _write_night_light(self.extra["nightlight"]))
        if self.extra.get("mouse_speed") and _safe(_read_mouse_speed) != self.extra["mouse_speed"]:
            _safe(lambda: _write_mouse_speed(self.extra["mouse_speed"]))
        if self.extra.get("power_mode") and _safe(_read_power_mode) != self.extra["power_mode"]:
            _safe(lambda: _set_power_mode(self.extra["power_mode"]))
        if self.extra.get("battery_saver") is not None:
            from jarvis.skills import settings_control

            if _safe(settings_control.battery_saver_threshold) != self.extra["battery_saver"]:
                _safe(lambda: settings_control.set_battery_saver_threshold(self.extra["battery_saver"]))
        if self.extra.get("screen_timeout"):
            from jarvis.skills import settings_agent

            ac, dc = self.extra["screen_timeout"]
            if _safe(lambda: settings_agent.current_timeout("monitor")) != (ac, dc):
                _safe(lambda: settings_agent.set_timeout("monitor", ac, dc))
        if self.front is not None and _safe(foreground) and _safe(foreground).hwnd != self.front.hwnd:
            _safe(lambda: desktop.focus(self.front.hwnd))
        return problems


def _read_dnd():
    from jarvis.skills import settings_control

    reader = getattr(settings_control, "get_dnd", None)
    return reader() if reader else None


NIGHT_LIGHT_KEY = (r"Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current"
                   r"\default$windows.data.bluelightreduction.bluelightreductionstate"
                   r"\windows.data.bluelightreduction.bluelightreductionstate")


def _read_night_light():
    """The raw state blob Windows keeps for Night light (written back as-is to restore it)."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, NIGHT_LIGHT_KEY) as key:
        return bytes(winreg.QueryValueEx(key, "Data")[0])


def _write_night_light(blob):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, NIGHT_LIGHT_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Data", 0, winreg.REG_BINARY, blob)


SPI_GETMOUSESPEED, SPI_SETMOUSESPEED = 0x0070, 0x0071


def _read_mouse_speed():
    import ctypes

    speed = ctypes.c_int()
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETMOUSESPEED, 0, ctypes.byref(speed), 0)
    return speed.value


def _write_mouse_speed(speed):
    import ctypes

    ctypes.windll.user32.SystemParametersInfoW(SPI_SETMOUSESPEED, 0, ctypes.c_void_p(int(speed)), 3)


def _read_power_mode():
    import subprocess

    out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, timeout=10)
    found = re.search(r"([0-9a-f-]{36})", out.stdout or "")
    return found.group(1) if found else None


def _set_power_mode(guid):
    import subprocess

    subprocess.run(["powercfg", "/setactive", guid], capture_output=True, timeout=10)


def wait_for_network(seconds):
    import socket

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("1.1.1.1", 53), timeout=2).close()
            return True
        except OSError:
            time.sleep(1)
    return False


# ---------------------------------------------------------------- a scratch window to type into
class ScratchPad:
    """A small always-on-top text window owned by the audit: typing and editing commands go here, and its text is
    read back directly (nothing saved anywhere). It is a native RichEdit box (the control WordPad used), so it behaves
    like the text boxes people really use: Ctrl+Backspace deletes a word, Shift+Home selects to the line start, Ctrl+Z
    undoes, and UI Automation can read it (TextPattern), as in Notepad or Word."""
    TITLE = "Jarvis audit scratchpad"
    _count = 0

    def __init__(self, text=""):
        self._ready = threading.Event()
        self.hwnd = self.edit = None
        ScratchPad._count += 1
        self._class = f"JarvisAuditScratch{os.getpid()}_{ScratchPad._count}"
        threading.Thread(target=self._run, args=(text,), name="audit-scratchpad", daemon=True).start()
        self._ready.wait(5)
        self.focus()

    def _run(self, text):
        import ctypes

        import win32api
        import win32con
        import win32gui

        ctypes.windll.kernel32.LoadLibraryW("Msftedit.dll")
        instance = win32api.GetModuleHandle(None)

        def on_size(hwnd, msg, wparam, lparam):
            if self.edit:
                win32gui.MoveWindow(self.edit, 0, 0, lparam & 0xFFFF, (lparam >> 16) & 0xFFFF, True)
            return 0

        def on_focus(hwnd, msg, wparam, lparam):
            if self.edit:
                win32gui.SetFocus(self.edit)
            return 0

        def on_destroy(hwnd, msg, wparam, lparam):
            win32gui.PostQuitMessage(0)
            return 0

        window_class = win32gui.WNDCLASS()
        window_class.lpszClassName = self._class
        window_class.hInstance = instance
        window_class.hbrBackground = win32con.COLOR_WINDOW + 1
        window_class.lpfnWndProc = {win32con.WM_SIZE: on_size, win32con.WM_SETFOCUS: on_focus,
                                    win32con.WM_DESTROY: on_destroy}
        atom = win32gui.RegisterClass(window_class)
        try:
            self.hwnd = win32gui.CreateWindowEx(
                win32con.WS_EX_TOPMOST, atom, self.TITLE, win32con.WS_OVERLAPPEDWINDOW | win32con.WS_VISIBLE,
                160, 160, 560, 240, 0, 0, instance, None)
            width, height = win32gui.GetClientRect(self.hwnd)[2:]
            self.edit = win32gui.CreateWindowEx(
                0, "RICHEDIT50W", text.replace("\n", "\r\n"),
                win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.WS_VSCROLL | win32con.ES_MULTILINE
                | win32con.ES_AUTOVSCROLL | win32con.ES_WANTRETURN, 0, 0, width, height, self.hwnd, 0, instance, None)
            win32gui.SendMessage(self.edit, win32con.EM_SETSEL, -1, -1)  # caret at the end, like after typing
            win32gui.SetFocus(self.edit)
            self._ready.set()
            win32gui.PumpMessages()
        finally:
            self._ready.set()
            _safe(lambda: win32gui.UnregisterClass(atom, instance))

    def focus(self):
        from jarvis import desktop

        if self.hwnd:
            _safe(lambda: desktop.focus(self.hwnd))
        time.sleep(0.25)

    def text(self):
        import win32gui

        if not self.edit:
            return ""
        text = _safe(lambda: win32gui.GetWindowText(self.edit), "") or ""
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def close(self):
        import win32con
        import win32gui

        if self.hwnd:
            _safe(lambda: win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0))
            time.sleep(0.2)


# ---------------------------------------------------------------- checks
class Run:
    """Everything a check may look at: the case, what Jarvis said and did, and the state before it ran."""

    def __init__(self, case, ctx, handled, calls, before, fixtures):
        self.case, self.ctx, self.handled, self.calls, self.before, self.fixtures = (
            case, ctx, handled, calls, before, fixtures)

    @property
    def said(self):
        return " ".join(self.ctx.voice.said)


def _poll(fn, timeout=CHECK_TIMEOUT, every=0.3):
    deadline = time.monotonic() + timeout
    while True:
        result = _safe(fn)
        if result and (result[0] if isinstance(result, tuple) else result):
            return result
        if time.monotonic() >= deadline:
            return result
        time.sleep(every)


def _match_window(window, spec):
    exe = spec.get("exe")
    if exe and window.exe not in {e.lower() for e in _list(exe)}:
        return False
    title = spec.get("title")
    return not title or re.search(title, window.title or "", re.IGNORECASE)


def check_window(run, spec):
    """window: {exe: notepad.exe, title: regex, state: exists|foreground|absent|minimized|new}"""
    state = spec.get("state", "exists")

    def look():
        found = [w for w in windows() if _match_window(w, spec)]
        front = foreground()
        if state == "absent":
            return (not found, f"still open: {[w.title for w in found][:2]}")
        if state == "foreground":
            ok = front is not None and _match_window(front, spec)
            return (ok, f"in front: {front.title if front else None!r}")
        if state == "minimized":
            return (any(w.minimized for w in found), f"windows: {[(w.title, w.minimized) for w in found][:3]}")
        if state == "maximized":
            import ctypes

            zoomed = ctypes.windll.user32.IsZoomed
            return (any(zoomed(w.hwnd) for w in found), f"not maximized: {[w.title for w in found][:2]}")
        if state == "new":
            return (any(w.hwnd not in run.before.windows for w in found), "no new window")
        return (bool(found), f"no window like {spec}")

    return _poll(look, spec.get("timeout", CHECK_TIMEOUT))


def check_volume(run, spec):
    """volume: {equals: 40, tol: 2} | {lower: true} | {higher: true} | {muted: true}"""
    def look():
        now, before = read_volume(), run.fixtures.get("after_setup", {}).get("volume", run.before.volume)
        if "equals" in spec:
            return (abs(now - spec["equals"]) <= spec.get("tol", 2), f"volume {now}")
        if spec.get("lower"):
            return (before is not None and now < before, f"volume {before} -> {now}")
        if spec.get("higher"):
            return (before is not None and (now > before or now == 100), f"volume {before} -> {now}")
        if "muted" in spec:
            return (read_mute() == bool(spec["muted"]), f"muted {read_mute()}")
        return (True, "")

    return _poll(look, spec.get("timeout", 3))


def check_brightness(run, spec):
    def look():
        now, before = read_brightness(), run.fixtures.get("after_setup", {}).get("brightness", run.before.brightness)
        if now is None:
            return (False, "brightness can't be read here")
        if "equals" in spec:
            return (abs(now - spec["equals"]) <= spec.get("tol", 3), f"brightness {now}")
        if spec.get("lower"):
            return (before is not None and now < before, f"brightness {before} -> {now}")
        if spec.get("higher"):
            return (before is not None and (now > before or now == 100), f"brightness {before} -> {now}")
        return (True, f"brightness {now}")

    return _poll(look, spec.get("timeout", 4))


def check_theme(run, spec):
    want = 0 if spec == "dark" else 1
    return _poll(lambda: (read_theme().get("AppsUseLightTheme") == want, f"theme {read_theme()}"), 3)


def check_radio(run, spec):
    """radio: {wifi: true}"""
    def look():
        states = read_radios() or {}
        bad = {k: states.get(k) for k, v in spec.items() if states.get(k) != bool(v)}
        return (not bad, f"radios {states}")

    return _poll(look, 6)


def check_clipboard(run, spec):
    return _poll(lambda: (bool(re.search(spec, read_clipboard() or "", re.IGNORECASE | re.DOTALL)),
                          f"clipboard {(read_clipboard() or '')[:60]!r}"), 3)


def expand_path(text):
    from jarvis import sysinfo

    places = {**sysinfo.known_folders(), "data": config.DATA_DIR}
    text = re.sub(r"\{(\w+)\}", lambda m: str(places.get(m.group(1).lower(), m.group(0))), text)
    return Path(os.path.expandvars(os.path.expanduser(text)))


def check_file(run, spec):
    """file: {exists: "{desktop}/Audit Test"} | {absent: path} | {contains: [path, regex]}"""
    if "exists" in spec:
        path = expand_path(spec["exists"])
        return _poll(lambda: (path.exists(), f"{path} missing"), spec.get("timeout", 4))
    if "absent" in spec:
        path = expand_path(spec["absent"])
        return _poll(lambda: (not path.exists(), f"{path} still there"), spec.get("timeout", 4))
    if "contains" in spec:
        path, pattern = expand_path(spec["contains"][0]), spec["contains"][1]

        def look():
            text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
            return (bool(re.search(pattern, text, re.IGNORECASE)), f"{path.name}: {text[-80:]!r}")

        return _poll(look, 4)
    return (False, f"unknown file check {spec}")


def check_uia(run, spec):
    """uia: {exe: chrome.exe, title: regex, name: regex, type: Edit} an element exists in that window."""
    from jarvis import uia

    def look():
        window = uia.find_window(exe=spec.get("exe"), title_re=spec.get("title_re")) if (spec.get("exe") or
                                                                                         spec.get("title_re")) else None
        if window is None:
            front = foreground()
            window = uia.window_for_handle(front.hwnd) if front else None
        if window is None:
            return (False, "no window")
        found = uia.find(window, kind=spec.get("type"), name=spec.get("name"))
        return (bool(found), f"{len(found)} element(s) like {spec.get('name')!r}")

    return _poll(look, spec.get("timeout", CHECK_TIMEOUT), every=0.8)


def check_scratch(run, spec):
    """scratch: regex the scratchpad's text must match (full text)."""
    pad = run.fixtures.get("scratch")
    if pad is None:
        return (False, "no scratchpad")
    return _poll(lambda: (bool(re.search(spec, pad.text(), re.DOTALL)), f"scratchpad: {pad.text()[:80]!r}"), 3)


def check_said(run, spec):
    return (bool(re.search(spec, run.said, re.IGNORECASE | re.DOTALL)), f"said: {run.said[:120]!r}")


def check_not_said(run, spec):
    return (not re.search(spec, run.said, re.IGNORECASE | re.DOTALL), f"said: {run.said[:120]!r}")


def check_asked(run, spec):
    """asked: true -> Jarvis asked a question (a confirmation) before acting."""
    return (bool(run.ctx.voice.asked) == bool(spec), f"asked {run.ctx.voice.asked} question(s)")


def check_settings_page(run, spec):
    """settings_page: the page title (regex) is shown in the Settings window."""
    return settings_page_shown(spec)


SETTINGS_TIMEOUT = 15.0  # Settings is slow to start on a low-end laptop (seen: 8-10 s on a Pentium)


def settings_page_shown(title, timeout=SETTINGS_TIMEOUT):
    from jarvis import uia
    from jarvis.skills import settings_agent

    def look():
        window = settings_agent.settings_window(timeout=0.5)
        if window is None:
            return (False, "Settings didn't open")
        texts = [w.element_info.name or "" for w in uia.find(window, kind="Text", limit=400)[:400]]
        pattern = re.compile(title, re.IGNORECASE) if isinstance(title, str) else title
        return (any(pattern.search(t) for t in texts), f"headers: {[t for t in texts if t][:4]}")

    return _poll(look, timeout, every=0.8)


def check_overlay(run, spec):
    """overlay: numbers|grid|none — the click-anything overlay's state."""
    from jarvis import overlay

    return _poll(lambda: (overlay.mode() == (None if spec == "none" else spec), f"overlay {overlay.mode()}"), 3)


def check_media(run, spec):
    """media: playing | paused — the system's current media session (YouTube in Chrome, Spotify...)."""
    from jarvis.skills import media_session

    def look():
        found = media_session.sessions() or []
        if not found:
            return (False, "no media session")
        playing = any(s["playing"] for s in found)
        return (playing == (spec == "playing"), f"playing={playing} ({found[0]['app']}: {found[0]['title'][:30]!r})")

    return _poll(look, 5, every=0.6)


def check_mouse(run, spec):
    """mouse: {moved: left|right|up|down} since the case started."""
    import win32api

    x, y = win32api.GetCursorPos()
    bx, by = run.fixtures.get("mouse_before", (x, y))
    moved = spec.get("moved")
    ok = {"left": x < bx, "right": x > bx, "up": y < by, "down": y > by}.get(moved, (x, y) != (bx, by))
    return (ok, f"mouse {bx},{by} -> {x},{y}")


def focused_is_address_bar(run):
    """The keyboard focus is in the browser's address bar (any display language)."""
    from jarvis import sysinfo

    def look():
        import comtypes.client  # noqa: F401
        from pywinauto.uia_defines import IUIA

        element = IUIA().iuia.GetFocusedElement()
        name = element.CurrentName or ""
        return (bool(sysinfo.ui_name_pattern("address bar").search(name)) or
                element.CurrentAutomationId in ("view_1012", "urlbar-input"), f"focus on {name!r}")

    return _poll(look, 3)


def check_python(run, spec):
    """python: "module:function" -> fn(run) returns (ok, detail)."""
    module, _, name = spec.partition(":")
    fn = getattr(__import__(module, fromlist=[name]), name)
    return fn(run)


CHECKS = {"window": check_window, "volume": check_volume, "brightness": check_brightness, "theme": check_theme,
          "radio": check_radio, "clipboard": check_clipboard, "file": check_file, "uia": check_uia,
          "scratch": check_scratch, "said": check_said, "not_said": check_not_said, "asked": check_asked,
          "settings_page": check_settings_page, "overlay": check_overlay, "media": check_media, "mouse": check_mouse,
          "python": check_python}

CANT = re.compile(r"\b(?:can'?t|cannot|unable to|not able to|nahi?n? kar (?:sakta|sakti|paunga)|koi (?:aisa )?tool "
                  r"nahi|isn'?t something i can)\b", re.IGNORECASE)


def check_skill(run):
    """The command reached one of the expected skills ("chat" = the AI answered)."""
    expect = run.case.expect
    if not expect:
        return (bool(run.handled), f"handled by {run.handled}")
    names = {"chat" if n in ("ai", "chat", "chat direct", "chat follow-up") else n for n, _ in run.calls}
    names.add("chat" if run.handled in ("ai", "chat direct", "chat follow-up", "offer") else run.handled)
    return (bool(names & set(expect)), f"went to {run.handled!r}" + (f" ({run.calls[-1][1][:50]!r})" if run.calls
                                                                     else ""))


# ---------------------------------------------------------------- running a case
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _scrub(text):
    """No email addresses in a report (live: the Settings window header shows the Windows account's)."""
    return _EMAIL.sub("<email>", text or "")


class _NotRun(Exception):
    """The dry run showed the command would reach an unexpected skill: the case fails without running live."""


def preflight(case, fixtures=None):
    """Route the command dry first: a live case runs for real only if it would reach one of its expected skills.
    (Live, in the baseline run: "open background settings" reached the wallpaper skill and changed the wallpaper.)
    Returns (ok, detail)."""
    if not case.expect:
        return True, ""
    try:
        calls = route(fill(case.say, fixtures or {}), make_context(case.answers))
    except Exception as exc:
        return False, f"dry run crashed ({exc})"
    handled = calls[-1][0] if calls else ""
    ok, detail = check_skill(Run(case, None, handled, calls, None, fixtures or {}))
    return ok, detail


@dataclass
class Result:
    case: Case
    status: str                      # pass | fail | blocked | error
    mode: str                        # live | route
    handled: str = ""
    said: str = ""
    seconds: float = 0.0
    failures: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def as_dict(self):
        said = "[private]" if self.case.private else _scrub(self.said[:300])
        failures = [re.sub(r"said: .*", "said: [private]", f) for f in self.failures] if self.case.private \
            else [_scrub(f) for f in self.failures]
        return {"id": self.case.id, "category": self.case.category, "say": self.case.say, "status": self.status,
                "mode": self.mode, "expect": self.case.expect, "handled": self.handled, "said": said,
                "seconds": round(self.seconds, 2), "failures": failures, "notes": self.notes}


def unmet_needs(case):
    missing = []
    for need in case.needs:
        kind, _, arg = need.partition(":")
        if kind == "closed":  # the case closes every window of this app: never when the user has one open
            ok = lambda: not any(w.exe == arg.lower() for w in windows())  # noqa: E731
        elif kind == "notitle":
            ok = lambda: not any(re.search(arg, w.title, re.IGNORECASE) for w in windows())  # noqa: E731
        elif kind == "path":
            ok = lambda: expand_path(arg).exists()  # noqa: E731
        elif kind == "contact":
            ok = lambda: bool(audit_contact())  # noqa: E731
        elif kind == "app":
            ok = lambda: _app_installed(arg)  # noqa: E731
        elif kind == "drive":
            ok = lambda: Path(f"{arg}:/").exists()  # noqa: E731
        else:
            ok = NEEDS.get(need, lambda: True)
        if not _safe(ok, False):
            missing.append(need)
    return missing


def _google_ok():
    from jarvis import google_auth

    if not google_auth.is_connected():
        return False
    creds = google_auth.load_credentials()
    return bool(creds and creds.valid)


def _app_installed(name):
    from jarvis.skills import app_index

    return bool(app_index.match(name))


NEEDS = {
    "google": _google_ok,
    "network": lambda: wait_for_network(3),
    "ai": lambda: bool(config.AI_API_KEY),
    "whatsapp": lambda: _app_installed("whatsapp"),
    "spotify": lambda: bool(getattr(config, "SPOTIFY_CLIENT_ID", "")),
    "battery": lambda: __import__("psutil").sensors_battery() is not None,
    "brightness": lambda: read_brightness() is not None,
    # play / pause / resume act on the current media session: never on a video or song the user has playing
    "media_quiet": lambda: not any(s["playing"] for s in (__import__("jarvis.skills.media_session", fromlist=["x"])
                                                           .sessions() or [])),
}


def run_step(ctx, step, fixtures):
    """A setup / cleanup step: a command for Jarvis, or {fixture: scratch, text: ...}, {keys: ...}, {sleep: s},
    {delete: path} (only paths the case created), {python: module:fn}."""
    from jarvis import router

    if isinstance(step, str):
        router.handle(ctx, prepare(fill(step, fixtures)))
        return
    if "volume" in step:
        from jarvis.skills import settings_control

        settings_control.set_master(int(step["volume"]))
    elif "unmute" in step:
        from jarvis.skills import settings_control

        settings_control.master_volume().SetMute(0, None)
    elif "brightness" in step:
        from jarvis.skills import system

        system.set_brightness(int(step["brightness"]))
    elif "type" in step:
        from jarvis import uia

        uia.type_text(step["type"])
    elif "hotkey" in step:
        from jarvis.skills import system

        system.hotkey(*step["hotkey"].split("+"))
    elif "number_for" in step:  # the overlay's badge number on the element with this name
        from jarvis import overlay

        fixtures["n"] = overlay.number_for(step["number_for"])
    if "fixture" in step and step["fixture"] == "scratch":
        fixtures["scratch"] = ScratchPad(step.get("text", ""))
    elif "focus" in step and step["focus"] == "scratch" and fixtures.get("scratch"):
        fixtures["scratch"].focus()
    elif "keys" in step:
        from jarvis import uia

        closing = re.search(r"ctrl\+(?:w|f4|q)|alt\+f4|ctrl\+shift\+w|delete", str(step["keys"]), re.IGNORECASE)
        if closing and not (step.get("if_foreground") and step.get("if_title")):  # never close what the user has
            raise ValueError(f"audit step {step['keys']!r} closes something: it needs if_foreground and if_title")
        front = {"exe": step["if_foreground"], "title": step.get("if_title")} if step.get("if_foreground") else None
        if front and not _match_window(foreground(), front):  # e.g. only the YouTube tab the case opened
            return
        uia.press(step["keys"])
    elif "sleep" in step:
        time.sleep(float(step["sleep"]))
    elif "clipboard" in step:
        from jarvis import desktop

        desktop.set_clipboard(step["clipboard"])
    elif "write" in step:  # {write: "{desktop}/audit-findme.txt", text: "..."}: a file the case owns
        path = expand_path(step["write"])
        if not path.exists():
            path.write_text(step.get("text", "Jarvis audit file"), encoding="utf-8")
            fixtures.setdefault("created", set()).add(path)
    elif "mouse_at" in step:  # remember the cursor, or put it somewhere first: {mouse_at: center}
        import win32api

        if step["mouse_at"] == "center":
            win32api.SetCursorPos((win32api.GetSystemMetrics(0) // 2, win32api.GetSystemMetrics(1) // 2))
        fixtures["mouse_before"] = win32api.GetCursorPos()
    elif "delete" in step:
        import shutil

        path = expand_path(step["delete"])
        if path.exists() and path not in fixtures.get("existed", set()) and \
                path.resolve().is_relative_to(expand_path("{desktop}").resolve()) and "audit" in path.name.lower():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    elif "python" in step:
        module, _, name = step["python"].partition(":")
        getattr(__import__(module, fromlist=[name]), name)(ctx, fixtures)


def remember_existing(case, fixtures):
    """Paths a file check expects: if one already exists, the case must never delete it."""
    existed = set()
    for spec in case.verify:
        if isinstance(spec, dict) and isinstance(spec.get("file"), dict):
            for key in ("exists", "absent"):
                if key in spec["file"]:
                    path = expand_path(spec["file"][key])
                    if path.exists():
                        existed.add(path)
    fixtures["existed"] = existed


def run_case(case, live=True):
    """Run one case (live, or routed only) and check it."""
    from jarvis import router

    started = time.perf_counter()
    mode = "live" if (live and case.safe) else "route"
    missing = unmet_needs(case) if mode == "live" else [n for n in case.needs if n == "ai" and not config.AI_API_KEY]
    if missing:
        return Result(case, "blocked", mode, notes=[f"needs {', '.join(missing)}"])
    wait_for_budget()
    ctx = make_context(case.answers)
    fixtures = {}
    if mode == "route":
        calls = []
        with recording(calls):
            handled = router.handle(ctx, prepare(fill(case.say)))
        if not calls and handled:
            calls.append((handled, case.say))
        run = Run(case, ctx, handled or "", calls, None, fixtures)
        ok, detail = check_skill(run)
        result = Result(case, "pass" if ok else "fail", mode, handled or "", run.said,
                        time.perf_counter() - started, [] if ok else [f"skill: {detail}"])
        return result
    snapshot = Snapshot(case.touches)
    remember_existing(case, fixtures)
    failures, notes, handled = [], [], ""
    try:
        with quiet_learning():
            for step in case.setup:
                run_step(ctx, step, fixtures)
            if case.setup:  # "higher" / "lower" compare with the level the setup left (volume 50 -> up -> 60)
                fixtures["after_setup"] = {"volume": _safe(read_volume), "brightness": _safe(read_brightness)}
            safe_route, detail = preflight(case, fixtures)
            if not safe_route:  # it would reach some other skill: never run that one for real
                raise _NotRun(f"skill: {detail} (dry run, so it wasn't run live)")
            ctx.voice.said.clear()
            ctx.voice.asked = 0
            if fixtures.get("scratch"):
                fixtures["scratch"].focus()
            if "mouse_before" not in fixtures:
                fixtures["mouse_before"] = _safe(lambda: __import__("win32api").GetCursorPos())
            began = time.perf_counter()
            handled = router.handle(ctx, prepare(fill(case.say, fixtures))) or ""
            took = time.perf_counter() - began
            time.sleep(case.settle)
            run = Run(case, ctx, handled, [(handled, case.say)], snapshot, fixtures)
            ok, detail = check_skill(run)
            if not ok:
                failures.append(f"skill: {detail}")
            if not case.cant_ok and "chat" not in case.expect and CANT.search(run.said):
                failures.append(f"said it can't: {run.said[:100]!r}")
            for spec in case.verify:
                (kind, value), = spec.items() if isinstance(spec, dict) else (("said", spec),)
                check = CHECKS.get(kind)
                if check is None:
                    failures.append(f"unknown check {kind}")
                    continue
                passed = _safe(lambda: check(run, value), (False, "check crashed"))
                ok, detail = passed if isinstance(passed, tuple) else (bool(passed), "")
                if not ok:
                    failures.append(f"{kind}: {detail}")
            said = run.said
            for step in case.cleanup:
                _safe(lambda: run_step(ctx, step, fixtures))
    except _NotRun as exc:
        failures, said, took = [str(exc)], "", time.perf_counter() - started
        for step in case.cleanup:
            _safe(lambda: run_step(ctx, step, fixtures))
    except Exception as exc:
        log.exception("[audit] %s crashed", case.id)
        return Result(case, "error", mode, handled, " ".join(ctx.voice.said), time.perf_counter() - started,
                      [f"crashed: {exc}"])
    finally:
        pad = fixtures.get("scratch")
        if pad:
            pad.close()
        for path in fixtures.get("created", ()):
            _safe(path.unlink)
        notes += snapshot.restore()
    return Result(case, "fail" if failures else "pass", mode, handled, said, took, failures, notes)


def wait_for_budget():
    """Groq's free minute is nearly used up: wait for it to refill so routing isn't degraded by the audit itself."""
    from jarvis import budget

    if budget.low():
        left = max(0.0, budget._state["until"] - time.monotonic())
        log.info("[audit] waiting %.0f s for Groq's token minute to refill", left)
        time.sleep(min(left + 0.5, 65))


# ---------------------------------------------------------------- the Settings sweep
def settings_sweep():
    """Open every page in the Settings table by voice and check the page showed. [Result]"""
    from jarvis import router, settings_pages, sysinfo

    english = sysinfo.ui_language().startswith("en")
    results = []
    for page in settings_pages.PAGES:
        case = Case(f"settings-page:{page.uri or 'home'}", "settings pages", f"open {page.title.lower()} settings",
                    ["open settings page"])
        snapshot = Snapshot()
        ctx = make_context()
        started = time.perf_counter()
        before = _safe(settings_header, [])
        status = "pass"
        safe_route, detail = preflight(case)
        if not safe_route:  # never run another skill for real (it could change a setting)
            handled, failures = "", [f"skill: {detail} (dry run, so it wasn't run live)"]
        else:
            with quiet_learning():
                handled = router.handle(ctx, case.say) or ""
            failures = [] if handled == "open settings page" else [f"skill: went to {handled!r}"]
        notes = []
        if not failures:
            ok, detail = _poll(lambda: page_matches(page, settings_header(), english), SETTINGS_TIMEOUT, every=0.8)
            if not ok:
                header = _safe(settings_header, [])
                if page.uri and header and (header[:2] == before[:2] or header[0] == "Home"):
                    status, notes = "blocked", [f"not on this Windows version (Settings stayed on {' > '.join(header)})"]
                else:
                    failures.append(f"settings_page: {detail}")
        snapshot.restore()
        if failures:
            status = "fail"
        results.append(Result(case, status, "live", handled, " ".join(ctx.voice.said),
                              time.perf_counter() - started, failures, notes))
        log.info("[audit] %s %s", status.upper(), case.say)
    _close_settings()
    return results


def settings_header():
    """The Settings window's breadcrumb, e.g. ['Privacy & security', 'Microphone'] (the texts after the account
    name, up to three), or [] if Settings isn't open."""
    from jarvis import uia
    from jarvis.skills import settings_agent

    window = settings_agent.settings_window(timeout=0.5)
    if window is None:
        return []
    items = uia.find(window, kind="Text", limit=20)[:20]
    names = [(e.element_info.name or "").strip() for e in items]
    ids = [e.element_info.automation_id or "" for e in items]
    start = max((i + 1 for i, a in enumerate(ids) if a in ("UserAccount", "UserName", "SettingsLabel")), default=0)
    return [n for n in names[start:start + 3] if n and len(n) <= 60]


_STOP = {"settings", "setting", "options", "access", "permissions", "the", "and", "for", "new", "is", "where", "app",
         "apps", "advanced", "default", "windows", "your"}


def _words(text):
    return {w.rstrip("s") for w in re.findall(r"[a-z]+", (text or "").lower()) if len(w) > 2} - _STOP


def page_matches(page, header, english=True):
    """Did Settings land on this page? The breadcrumb shares a real word with the page's title or keywords."""
    if not header:
        return (False, "Settings didn't open")
    if not page.uri:
        return (header[0] in ("Home", "System"), f"header: {header}")
    if not english:
        return (True, "")
    wanted = _words(page.title) | set().union(*(_words(k) for k in page.keywords)) if page.keywords else _words(page.title)
    got = set().union(*(_words(h) for h in header))
    return (bool(wanted & got), f"header: {' > '.join(header)}")


def _close_settings():
    from jarvis import desktop

    for window in _safe(windows, []):
        if window.title == "Settings" and window.exe in ("applicationframehost.exe", "systemsettings.exe"):
            _safe(lambda: desktop.close(window.hwnd))


# ---------------------------------------------------------------- the report
def score(results):
    """{category: (passed, total)} over results that count (blocked ones don't), plus the overall."""
    table = {}
    for result in results:
        if result.status == "blocked":
            continue
        passed, total = table.get(result.case.category, (0, 0))
        table[result.case.category] = (passed + (result.status == "pass"), total + 1)
    passed = sum(p for p, _ in table.values())
    total = sum(t for _, t in table.values())
    return table, (passed, total)


def _pct(passed, total):
    return f"{passed * 100 / total:.0f}%" if total else "n/a"


def render(results, title, machine=None):
    live = [r for r in results if r.mode == "live"]
    routed = [r for r in results if r.mode == "route"]
    lines = [f"# {title}", ""]
    if machine:
        lines += ["Machine: " + ", ".join(f"{k} {v}" for k, v in machine.items()), ""]
    for label, group in (("Live (safe, run on this laptop)", live), ("Routed only (unsafe: nothing run)", routed)):
        if not group:
            continue
        table, (passed, total) = score(group)
        blocked = sum(r.status == "blocked" for r in group)
        lines += [f"## {label}: {passed}/{total} = {_pct(passed, total)}" + (f" ({blocked} blocked)" if blocked else ""),
                  "", "| Category | Pass | Total | Score |", "|---|---|---|---|"]
        for category, (p, t) in sorted(table.items()):
            lines.append(f"| {category} | {p} | {t} | {_pct(p, t)} |")
        lines.append("")
    table, (passed, total) = score(results)
    lines += [f"**Overall: {passed}/{total} = {_pct(passed, total)}**", ""]
    failed = [r for r in results if r.status in ("fail", "error")]
    if failed:
        lines += ["## Failures", ""]
        for r in failed:
            lines.append(f"- `{r.case.id}` [{r.mode}] \"{r.case.say}\" -> {r.handled or 'nothing'}: "
                         + "; ".join(r.as_dict()["failures"]))
        lines.append("")
    blocked = [r for r in results if r.status == "blocked"]
    if blocked:
        lines += ["## Blocked (prerequisite missing on this machine)", ""]
        lines += [f"- `{r.case.id}` \"{r.case.say}\": {'; '.join(r.notes)}" for r in blocked]
        lines.append("")
    leftovers = [(r.case.id, n) for r in results for n in r.notes if n.startswith("left open")]
    if leftovers:
        lines += ["## Not cleaned up automatically", ""] + [f"- `{i}`: {n}" for i, n in leftovers] + [""]
    return "\n".join(lines)


def save(results, label, machine=None):
    folder = config.DATA_DIR / "audit"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{stamp}-{label}" if label else stamp
    title = f"Jarvis capability audit {dt.datetime.now():%Y-%m-%d %H:%M}" + (f" ({label})" if label else "")
    md = folder / f"{name}.md"
    md.write_text(render(results, title, machine), encoding="utf-8")
    table, overall = score(results)
    (folder / f"{name}.json").write_text(json.dumps({
        "label": label, "machine": machine, "overall": overall,
        "categories": {k: list(v) for k, v in table.items()},
        "results": [r.as_dict() for r in results]}, indent=2, ensure_ascii=False), encoding="utf-8")
    return md


# ---------------------------------------------------------------- command line
def select(cases, categories=None, ids=None):
    if categories:
        wanted = {c.strip() for c in categories.split(",")}
        cases = [c for c in cases if c.category in wanted]
    if ids:
        patterns = [re.compile(p) for p in ids.split(",")]
        cases = [c for c in cases if any(p.search(c.id) for p in patterns)]
    return cases


def main(argv=None):
    from jarvis import logs

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--matrix", default=str(MATRIX))
    parser.add_argument("--category", help="comma-separated categories")
    parser.add_argument("--id", help="comma-separated regexes on case ids")
    parser.add_argument("--route-only", action="store_true", help="run nothing; check routing only")
    parser.add_argument("--settings-sweep", action="store_true", help="also open every Settings page")
    parser.add_argument("--label", default="", help="a name for the report (e.g. before, after)")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)

    logs.setup_logging(console=False)
    import jarvis.skills  # noqa: F401  registers the skills

    for stream in (sys.stdout, sys.stderr):
        try:  # a window title with a symbol must never stop a two-hour run
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    cases = select(load_matrix(args.matrix), args.category, args.id)
    if args.list:
        for case in cases:
            print(f"{case.id:<34} {'live ' if case.safe else 'route'} {case.category:<14} {case.say}")
        print(f"{len(cases)} cases")
        return 0
    from jarvis import sysinfo

    machine = _safe(sysinfo.summary, {})
    results = []
    for number, case in enumerate(cases, 1):
        result = run_case(case, live=not args.route_only)
        results.append(result)
        mark = {"pass": "PASS", "fail": "FAIL", "blocked": "SKIP", "error": "ERR "}[result.status]
        print(f"[{number:>3}/{len(cases)}] {mark} {result.mode:<5} {case.id:<30} {case.say!r}"
              + (f"  <- {'; '.join(result.failures)[:150]}" if result.failures else "")
              + (f"  ({'; '.join(result.notes)})" if result.status == "blocked" else ""), flush=True)
    if args.settings_sweep and not args.route_only:
        print("Settings sweep...", flush=True)
        results += settings_sweep()
    path = save(results, args.label, machine)
    table, (passed, total) = score(results)
    live = [r for r in results if r.mode == "live"]
    _, (lp, lt) = score(live)
    print(f"\nLive (safe): {lp}/{lt} = {_pct(lp, lt)}   Overall: {passed}/{total} = {_pct(passed, total)}")
    for category, (p, t) in sorted(table.items()):
        print(f"  {category:<16} {p:>3}/{t:<3} {_pct(p, t)}")
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
