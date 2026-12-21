"""Jarvis.exe: the entry point of the installed app (PyInstaller builds this file).

    Jarvis.exe                 the tray app (the setup wizard first, the first time)
    Jarvis.exe --chat          the tray app, and the chat window (or just the window, if Jarvis is running)
    Jarvis.exe --settings      the Settings window
    Jarvis.exe --setup         the setup wizard
    Jarvis.exe --selftest OUT  check the bundle works (no Python needed) and write a JSON report to OUT
    Jarvis.exe --reset-data    delete all settings, data and saved keys (the uninstaller, when asked to)
    Jarvis.exe --alarm ID      ring alarm ID (Task Scheduler starts this; see jarvis.alarm_runner)
    Jarvis.exe --remove-alarms delete every "Jarvis Alarm" task (the uninstaller)
"""
import json
import os
import sys
import time
from pathlib import Path


def _here():
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


if not getattr(sys, "frozen", False):  # running the source file directly: make "import config" work
    sys.path.insert(0, str(_here()))


def seed_data():
    """First run: copy the bundled voice cache (common short replies) into the data folder."""
    import shutil

    import config

    bundled = config.BASE_DIR / "tts_cache"
    target = config.TTS_CACHE_DIR
    if bundled.is_dir() and not (target.exists() and any(target.iterdir())):
        target.mkdir(parents=True, exist_ok=True)
        for item in bundled.iterdir():
            if not (target / item.name).exists():
                shutil.copyfile(item, target / item.name)


def wake_models():
    """The bundled "hey jarvis" ONNX models (found without importing openwakeword, which pulls in its trainer)."""
    import importlib.util

    folder = Path(importlib.util.find_spec("openwakeword").origin).parent / "resources" / "models"
    names = sorted(p.name for p in folder.glob("*.onnx"))
    missing = {"hey_jarvis_v0.1.onnx", "embedding_model.onnx", "melspectrogram.onnx"} - set(names)
    if missing:
        raise FileNotFoundError(f"missing wake word models: {', '.join(sorted(missing))}")
    return names


def index_process():
    """The file index's own process starts, watches, and ends when asked."""
    import tempfile

    from jarvis import index_worker

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        worker = index_worker.Worker([folder])
        worker.start()
        try:
            end = time.monotonic() + 60
            while not worker.shared["watching"]:
                if worker.process.poll() is not None or time.monotonic() > end:
                    raise RuntimeError(f"it isn't watching (exit code {worker.process.poll()})")
                time.sleep(0.2)
        finally:
            worker.stop()
        if worker.process.poll() != 0:
            raise RuntimeError(f"it ended with {worker.process.poll()}")
    return "ok"


def selftest(out):
    """Import everything the app needs, run a few commands with no keys, and report (exit code 0 = all good)."""
    started = time.monotonic()
    report = {"checks": {}, "commands": {}}

    def check(name, fn):
        try:
            value = fn()
            report["checks"][name] = {"ok": True, "value": value if isinstance(value, (str, int, float, bool))
                                      else str(value)[:200]}
        except Exception as exc:
            report["checks"][name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}

    import config

    report.update(version=config.VERSION, frozen=config.FROZEN, dev=config.DEV, data_dir=str(config.DATA_DIR),
                  local_dir=str(config.LOCAL_DIR),
                  base_dir=str(config.BASE_DIR), python=sys.version.split()[0], executable=sys.executable)
    check("skills", lambda: __import__("jarvis.skills") and len(__import__("jarvis.router").router.SKILLS))
    check("commands_md", lambda: (config.BASE_DIR / "COMMANDS.md").exists())
    check("routines_example", lambda: (config.BASE_DIR / "routines.example.json").exists())
    check("icon", lambda: (config.BASE_DIR / "packaging" / "jarvis.ico").exists())
    check("wake_models", lambda: wake_models())
    check("wake_word", lambda: type(__import__("jarvis.audio", fromlist=["x"]).WakeWord().model).__name__)
    check("onnxruntime", lambda: __import__("onnxruntime").get_device())
    check("pyaudio", lambda: __import__("pyaudio").get_portaudio_version_text())
    check("microphones", lambda: len(__import__("jarvis.audio", fromlist=["x"]).input_devices()))
    check("edge_tts", lambda: __import__("edge_tts").__name__)
    check("pygame", lambda: __import__("pygame").version.ver)
    check("pyttsx3", lambda: len(__import__("pyttsx3").init().getProperty("voices")))
    check("customtkinter", lambda: __import__("customtkinter").__version__)
    check("keyring", lambda: str(__import__("keyring").get_keyring()))
    check("winrt_media", lambda: __import__("winrt.windows.media.control", fromlist=["x"]).__name__)
    check("winrt_radios", lambda: __import__("winrt.windows.devices.radios", fromlist=["x"]).__name__)
    check("pycaw", lambda: __import__("pycaw.pycaw", fromlist=["x"]).AudioUtilities.__name__)
    check("speakers", lambda: __import__("pycaw.pycaw", fromlist=["x"]).AudioUtilities.GetSpeakers().FriendlyName)
    check("pywinauto", lambda: __import__("pywinauto").__version__)
    check("telegram", lambda: __import__("telegram").__version__)
    check("google_api", lambda: __import__("googleapiclient.discovery", fromlist=["x"]).__name__)
    check("gmail_discovery", lambda: __import__("googleapiclient.discovery_cache", fromlist=["x"]).get_static_doc(
        "gmail", "v1") is not None)
    check("calendar_discovery", lambda: __import__("googleapiclient.discovery_cache", fromlist=["x"]).get_static_doc(
        "calendar", "v3") is not None)
    check("people_discovery", lambda: __import__("googleapiclient.discovery_cache", fromlist=["x"]).get_static_doc(
        "people", "v1") is not None)
    check("alarm_sound", lambda: (config.BASE_DIR / "jarvis" / "assets" / "alarm.wav").stat().st_size)
    check("alarm_runner", lambda: __import__("jarvis.alarm_runner", fromlist=["x"]).parse_args(["--alarm", "3"])[0])
    check("speech_recognition", lambda: __import__("speech_recognition").__version__)
    check("flac", lambda: __import__("speech_recognition").get_flac_converter())
    check("send2trash", lambda: __import__("send2trash").__name__)
    check("win11toast", lambda: __import__("win11toast").__name__)
    check("pystray", lambda: __import__("pystray").__name__)
    # the chat window: its page, and reading documents and pictures
    check("chat_page", lambda: (config.BASE_DIR / "jarvis" / "frontend" / "static" / "index.html").stat().st_size)
    check("chat_font", lambda: (config.BASE_DIR / "jarvis" / "frontend" / "static" / "fonts" /
                                "PlusJakartaSans.ttf").stat().st_size)
    check("pypdf", lambda: __import__("pypdf").__version__)
    check("pypdfium2", lambda: __import__("pypdfium2").PdfDocument.__name__)
    check("docx", lambda: __import__("docx").Document(None).core_properties is not None)  # needs its template
    check("pptx", lambda: len(__import__("pptx").Presentation().slide_layouts))            # ...and its template
    check("openpyxl", lambda: __import__("openpyxl").__version__)
    check("ocr", lambda: __import__("jarvis.frontend.ocr", fromlist=["x"]).available())
    check("faster_whisper_absent", lambda: __import__("importlib.util").util.find_spec("faster_whisper") is None)
    check("index_process", index_process)
    check("tts_cache_seeded", lambda: (seed_data(), len(list(config.TTS_CACHE_DIR.glob("*.mp3"))))[1])

    from jarvis.router import Context, handle

    class Voice:
        text_mode = True

        def __init__(self):
            self.said = []

        def speak(self, text, wait=True):
            self.said.append(text)

        def listen(self, *args, **kwargs):
            return "no"

    for command in ("what time is it", "what is 25 times 4", "take a note selftest note", "set a timer for 1 minute",
                    "list my routines", "tell me a joke", "help"):
        ctx = Context(Voice())
        try:
            skill = handle(ctx, command)
            report["commands"][command] = {"skill": skill, "said": ctx.voice.said[-1][:120] if ctx.voice.said else ""}
        except Exception as exc:
            report["commands"][command] = {"error": f"{type(exc).__name__}: {exc}"}
    from jarvis.skills import notes

    notes.cancel_all_timers()
    report["seconds"] = round(time.monotonic() - started, 1)
    hardware = {"speakers"}  # needs sound hardware (a build server has none): reported, not a broken bundle
    failed = [k for k, v in report["checks"].items() if not v["ok"] and k not in hardware] + \
             [k for k, v in report["commands"].items() if "error" in v or not v.get("skill")]
    report["failed"] = failed
    Path(out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if not failed else 1


def uninstall_step(argv):
    """--remove-alarms / --reset-data, run by the uninstaller (silently, and it waits): whatever goes wrong, never a
    crash dialog that nobody sees and the uninstaller waits on forever. Exit code 1 if it failed."""
    try:
        if "--remove-alarms" in argv:
            from jarvis import alarms

            alarms.remove_all()
        else:  # the user chose to delete their data too
            from jarvis import setup_logic

            setup_logic.reset_everything()
        return 0
    except Exception:
        try:
            import logging

            logging.getLogger("jarvis").exception("uninstall step %s failed", argv)
        except Exception:
            pass
        return 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        index = argv.index("--selftest")
        out = argv[index + 1] if len(argv) > index + 1 else str(Path.cwd() / "jarvis-selftest.json")
        return selftest(out)
    if "--index-worker" in argv:  # the running Jarvis starts this one: the file index, at a low priority
        from jarvis import index_worker

        os._exit(index_worker.main())
    if "--alarm" in argv:  # Task Scheduler: ring one alarm, then exit
        from jarvis import alarm_runner

        return alarm_runner.main(argv)
    if "--remove-alarms" in argv or "--reset-data" in argv:  # the uninstaller
        return uninstall_step(argv)
    from jarvis import crash

    crash.install()
    seed_data()
    if "--settings" in argv or "--setup" in argv:
        from jarvis.gui.setup_window import run_settings, run_wizard
        from jarvis.logs import setup_logging

        setup_logging(console=False)
        return run_wizard() if "--setup" in argv else run_settings()
    from jarvis.tray import main as tray_main

    return tray_main()


if __name__ == "__main__":
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    sys.exit(main())
