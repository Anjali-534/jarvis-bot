"""Global hotkeys (Ctrl+Alt+J wakes Jarvis, Ctrl+Alt+Space opens the chat window), no admin rights needed.

Windows' own RegisterHotKey does the work: no keyboard hook, any keyboard layout, and the app pressed for may bring
its window to the front. (pynput's GlobalHotKeys never matched these on Windows: with Ctrl held, J arrives as a
control character, and "<space>" parses to a key code that never equals the Space key it reports.) If Windows
refuses a combo (another app registered it first), a pynput keyboard hook is the fallback.
"""
import logging
import os
import threading

import config

log = logging.getLogger(__name__)

_SPECIAL = {"ctrl", "alt", "shift", "cmd", "win", "space", "enter", "tab", "esc", "backspace", "delete", "home",
            "end", "insert", "page_up", "page_down", "up", "down", "left", "right"} | {f"f{i}" for i in range(1, 25)}
_ALIASES = {"control": "ctrl", "windows": "cmd", "win": "cmd", "escape": "esc", "return": "enter"}
_MODIFIERS = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004, "cmd": 0x0008}  # MOD_CONTROL, MOD_ALT...
MOD_NOREPEAT = 0x4000
_VK = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "home": 0x24,
       "end": 0x23, "insert": 0x2D, "page_up": 0x21, "page_down": 0x22, "up": 0x26, "down": 0x28, "left": 0x25,
       "right": 0x27} | {f"f{i}": 0x6F + i for i in range(1, 25)}
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
USE_WINDOWS = os.name == "nt"  # tests turn this off: they never register real system-wide keys


def _keys(spec):
    keys = [_ALIASES.get(k, k) for k in (k.strip().lower() for k in (spec or "").replace(" ", "").split("+")) if k]
    if not keys:
        raise ValueError("empty hotkey")
    for key in keys:
        if key not in _SPECIAL and len(key) != 1:
            raise ValueError(f"unknown key {key!r} in hotkey {spec!r}")
    return keys


def to_pynput(spec):
    """'ctrl+alt+j' -> '<ctrl>+<alt>+j' (pynput's GlobalHotKeys format)."""
    return "+".join(f"<{k}>" if k in _SPECIAL else k for k in _keys(spec))


def to_windows(spec):
    """'ctrl+alt+space' -> (MOD_CONTROL | MOD_ALT, VK_SPACE) for RegisterHotKey."""
    keys = _keys(spec)
    mods = [k for k in keys if k in _MODIFIERS]
    rest = [k for k in keys if k not in _MODIFIERS]
    if len(rest) != 1:
        raise ValueError(f"hotkey {spec!r} needs exactly one key besides Ctrl/Alt/Shift/Win")
    key = rest[0]
    if key in _VK:
        vk = _VK[key]
    elif key.isalnum() and key.isascii():
        vk = ord(key.upper())
    else:  # punctuation: whatever key types it on this layout
        import ctypes

        vk = ctypes.windll.user32.VkKeyScanW(ord(key)) & 0xFF
    flags = 0
    for mod in mods:
        flags |= _MODIFIERS[mod]
    return flags, vk


class WindowsHotKey(threading.Thread):
    """One RegisterHotKey on its own thread (a hotkey belongs to the thread that registered it), with a message
    loop that calls `callback` on each press. stop() ends it."""

    def __init__(self, modifiers, vk, callback):
        super().__init__(name="hotkey", daemon=True)
        self.modifiers, self.vk, self.callback = modifiers, vk, callback
        self.ok = False
        self._ready = threading.Event()
        self._thread_id = None

    def run(self):
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        self.ok = bool(user32.RegisterHotKey(None, 1, self.modifiers | MOD_NOREPEAT, self.vk))
        self._ready.set()
        if not self.ok:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    self.callback()
        finally:
            user32.UnregisterHotKey(None, 1)

    def wait_ready(self, timeout=2.0):
        self._ready.wait(timeout)
        return self.ok

    def stop(self):
        if self._thread_id:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)


def start(callback, spec=None, what=None):
    """Start listening for the hotkey. Returns an object with stop(), or None if disabled or unavailable.
    what: what it does, for the log ("open the chat window"); waking Jarvis by default."""
    spec = config.HOTKEY if spec is None else spec
    if not spec:
        return None
    what = what or f"wake {config.ASSISTANT_NAME}"
    try:
        combo = to_pynput(spec)
        modifiers, vk = to_windows(spec)
    except ValueError as exc:
        log.warning("[hotkey] %s", exc)
        return None

    def fire():
        try:
            callback()
        except Exception:
            log.exception("hotkey callback failed")

    if USE_WINDOWS:
        hotkey = WindowsHotKey(modifiers, vk, fire)
        hotkey.start()
        if hotkey.wait_ready():
            log.info("[hotkey] Press %s to %s.", spec.upper(), what)
            return hotkey
        log.info("[hotkey] Windows wouldn't register %s (another app may use it): using a keyboard hook", spec.upper())
    try:
        from pynput import keyboard
    except ImportError:
        log.warning("[hotkey] pynput is not installed; run pip install -r requirements.txt")
        return None
    listener = keyboard.GlobalHotKeys({combo: fire})
    listener.daemon = True
    listener.start()
    log.info("[hotkey] Press %s to %s.", spec.upper(), what)
    return listener
