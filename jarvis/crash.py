"""Crash safety: unhandled errors are written to a crash log in the data folder and shown in a friendly dialog
with "Open log folder". Nothing is ever sent anywhere.

    crash.install()   at startup (Jarvis.exe does it); covers the main thread and background threads
"""
import logging
import os
import platform
import sys
import threading
import traceback
from datetime import datetime

log = logging.getLogger(__name__)

_installed = False
_shown = threading.Event()  # one dialog per run, however many threads fail


def crash_dir():
    import config

    return config.LOCAL_DIR / "crashes"


def write_report(exc_type, exc, tb, where="main thread"):
    """Write crashes/crash-<time>.txt. Returns its path (or None if even that failed)."""
    try:
        import config

        version = config.VERSION
    except Exception:
        version = "?"
    try:
        folder = crash_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"crash-{datetime.now():%Y%m%d-%H%M%S}.txt"
        text = (f"Jarvis {version} crashed ({where}) at {datetime.now():%Y-%m-%d %H:%M:%S}\n"
                f"Windows {platform.version()}, Python {platform.python_version()}, "
                f"{'installed app' if getattr(sys, 'frozen', False) else 'from source'}\n\n"
                + "".join(traceback.format_exception(exc_type, exc, tb)))
        path.write_text(text, encoding="utf-8")
        return path
    except Exception:
        return None


def show_dialog(path):
    """'Jarvis ran into a problem' with Yes = open the log folder. Windows only; never raises."""
    if _shown.is_set() or os.getenv("JARVIS_TESTING") == "1":
        return False
    _shown.set()
    message = ("Sorry, Jarvis ran into a problem and has to stop.\n\n"
               f"A crash log was saved{' to ' + str(path) if path else ''}. Nothing was sent anywhere.\n\n"
               "Open the log folder?")
    try:
        import ctypes

        MB_YESNO, MB_ICONWARNING, IDYES = 0x4, 0x30, 6
        answer = ctypes.windll.user32.MessageBoxW(None, message, "Jarvis", MB_YESNO | MB_ICONWARNING)
        if answer == IDYES:
            os.startfile(str(path.parent if path else crash_dir()))
        return True
    except Exception:
        return False


def _excepthook(exc_type, exc, tb):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    path = write_report(exc_type, exc, tb)
    log.critical("Unhandled error; crash log: %s", path, exc_info=(exc_type, exc, tb))
    show_dialog(path)


def _thread_hook(args):
    if args.exc_type is SystemExit:
        return
    where = f"thread {args.thread.name if args.thread else '?'}"
    path = write_report(args.exc_type, args.exc_value, args.exc_traceback, where)
    log.error("Unhandled error in %s; crash log: %s", where, path,
              exc_info=(args.exc_type, args.exc_value, args.exc_traceback))  # a background thread: Jarvis keeps going


def install():
    global _installed
    if _installed:
        return
    sys.excepthook = _excepthook
    threading.excepthook = _thread_hook
    _installed = True
