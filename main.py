"""Jarvis in a console window.

    python main.py            voice mode with wake word (Ctrl+Alt+J also wakes it)
    python main.py --no-wake  voice mode, every phrase is a command
    python main.py --text     type instead of talking (wake word off)
    python main.py --mute     print replies instead of speaking them
    python main.py --timing   print how long each step of every turn took
    python main.py --setup    the setup wizard (it also opens by itself the first time)
    python main.py --settings the Settings window
    python main.py --chat     also open the chat window (typing, photos, documents); just the window if running
    python main.py --dev      developer mode: keep data in the repo's data/ folder

To run in the background with a tray icon instead, use run_jarvis.pyw.
"""
import argparse
import logging

import config
import jarvis.skills  # noqa: F401  (registers all skills)
from jarvis import hotkey
from jarvis.assistant import Assistant, strip_wake_word  # noqa: F401  (strip_wake_word re-exported for tests)
from jarvis.instance import SingleInstance
from jarvis.logs import setup_logging

log = logging.getLogger("jarvis.main")


def run(text_mode=False, wake_enabled=True, mute=False, voice=None, use_hotkey=False):
    """Run the listening loop in this thread until goodbye. Returns the Context."""
    if voice is None:
        from jarvis.voice import Voice

        voice = Voice(text_mode=text_mode, mute=mute)
    from jarvis.assistant import Supervisor

    # the loop runs under a supervisor: restarted if it ever dies or gets stuck in one command
    supervisor = Supervisor(lambda: Assistant(voice, wake_enabled=wake_enabled))
    listener = (hotkey.start(lambda: supervisor.assistant.wake() if supervisor.assistant else None)
                if use_hotkey and not getattr(voice, "text_mode", False) else None)
    try:
        return supervisor.run_forever()
    finally:
        if listener:
            listener.stop()
        close = getattr(voice, "close", None)
        if close:
            close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=f"{config.ASSISTANT_NAME} personal voice assistant")
    parser.add_argument("--text", action="store_true", help="type commands instead of speaking")
    parser.add_argument("--no-wake", action="store_true", help="don't require the wake word")
    parser.add_argument("--mute", action="store_true", help="print replies instead of speaking them")
    parser.add_argument("--timing", action="store_true", help="print per-turn latency (wake, STT, skill, TTS)")
    parser.add_argument("--setup", action="store_true", help="open the setup wizard")
    parser.add_argument("--settings", action="store_true", help="open the Settings window")
    parser.add_argument("--dev", action="store_true", help="developer mode: data in the repo's data/ folder")
    parser.add_argument("--chat", action="store_true", help="open the chat window (typing, photos, documents)")
    args = parser.parse_args(argv)
    setup_logging(console=True)
    from jarvis import crash

    crash.install()  # errors anywhere are written to a crash log, background threads included
    from jarvis import profile, sysinfo

    sysinfo.make_dpi_aware()  # real pixels at 125-200% scaling: UI Automation boxes, clicks and overlays agree

    profile.migrate_env()  # the name used to live in .env: settings.json (the Profile) holds it now
    if args.setup or args.settings:
        from jarvis.gui.setup_window import run_settings, run_wizard

        return run_wizard() if args.setup else run_settings()
    from jarvis import setup_logic

    if setup_logic.needs_setup() and not (args.text or args.mute):
        import subprocess
        import sys

        from jarvis.gui.setup_window import SAVED, run_wizard

        if run_wizard() == SAVED:  # start again, so the new settings are read
            return subprocess.call([sys.executable, *sys.argv])
    if args.timing:
        from jarvis import timing

        timing.ENABLED = True

    from jarvis.frontend import server as chat_window

    instance = SingleInstance()
    if not instance.acquire():
        if args.chat and chat_window.open_window(chat_window.saved_url()):
            return 0  # Jarvis is already running: just its chat window
        instance.signal_existing()
        log.info(f"{config.ASSISTANT_NAME} is already running (look for the tray icon). Not starting a second copy.")
        return 1
    if args.chat:
        chat_window.open_on_start()
    try:
        run(text_mode=args.text, wake_enabled=config.WAKE_WORD_ENABLED and not args.no_wake, mute=args.mute,
            use_hotkey=True)
    finally:
        instance.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
