"""The alarm runner: Task Scheduler starts it at the alarm time; it rings that one alarm and exits.

    python -m jarvis.alarm_runner <id> [--data <folder>] [--snooze]
    Jarvis.exe --alarm <id> [--data <folder>] [--snooze]

Ringing = a loud looping alarm sound (system volume raised to at least 60%, put back afterwards), a small
always-on-top window with Stop / Snooze 5 min, "Uth ja! 7 baj gaye" spoken every minute, and a Telegram message
when the phone remote is paired. It stops by itself after 5 minutes and logs a missed alarm. "Snooze" / "band kar"
said to Jarvis reach it through alarms.request().
"""
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("jarvis.alarm_runner")

SPEAK_EVERY = 60          # seconds between spoken wake-up lines
MIN_VOLUME = 60           # percent
TICK_MS = 300


def parse_args(argv):
    args = list(argv)
    alarm_id, data, snooze = None, None, False
    while args:
        arg = args.pop(0)
        if arg == "--data" and args:
            data = args.pop(0)
        elif arg == "--snooze":
            snooze = True
        elif arg == "--alarm" and args:
            alarm_id = int(args.pop(0))
        elif arg.isdigit() and alarm_id is None:
            alarm_id = int(arg)
    return alarm_id, data, snooze


def use_data_folder(data):
    """Point config at the data folder the alarm was set from (before config is imported)."""
    if not data:
        return
    repo_data = Path(__file__).resolve().parents[1] / "data"
    if not getattr(sys, "frozen", False) and Path(data).resolve() == repo_data.resolve():
        os.environ.setdefault("JARVIS_DEV", "1")   # a source checkout: config finds data/ itself
    else:
        os.environ.setdefault("JARVIS_HOME", data)


# ---------------------------------------------------------------- the pieces (replaced in tests)
def sound_file():
    import config

    return config.BASE_DIR / "jarvis" / "assets" / "alarm.wav"


class Sound:
    """The bundled alarm.wav, looping (winsound: no extra library, works without Jarvis running)."""

    def __init__(self, path=None):
        self.path = str(path or sound_file())
        self.playing = False

    def start(self):
        import winsound

        flags = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP
        try:
            winsound.PlaySound(self.path, flags)
        except RuntimeError:
            winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_LOOP)
        self.playing = True

    def stop(self):
        import winsound

        winsound.PlaySound(None, 0)
        self.playing = False


class Volume:
    """Raise the speakers to at least MIN_VOLUME% (and unmute); restore() puts them back."""

    def __init__(self):
        self.saved = None

    def _endpoint(self):
        from pycaw.pycaw import AudioUtilities

        return AudioUtilities.GetSpeakers().EndpointVolume

    def raise_to(self, percent=MIN_VOLUME):
        try:
            endpoint = self._endpoint()
            self.saved = (endpoint.GetMasterVolumeLevelScalar(), endpoint.GetMute())
            if self.saved[1]:
                endpoint.SetMute(0, None)
            if self.saved[0] * 100 < percent:
                endpoint.SetMasterVolumeLevelScalar(percent / 100, None)
        except Exception as exc:
            log.warning("[alarm] couldn't raise the volume: %s", exc)

    def restore(self):
        if self.saved is None:
            return
        try:
            endpoint = self._endpoint()
            endpoint.SetMasterVolumeLevelScalar(self.saved[0], None)
            endpoint.SetMute(self.saved[1], None)
        except Exception as exc:
            log.warning("[alarm] couldn't restore the volume: %s", exc)


def speak(text):
    """Windows' own voice (SAPI): offline and fast to start."""
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        win32com.client.Dispatch("SAPI.SpVoice").Speak(text)
    except Exception as exc:
        log.warning("[alarm] couldn't speak: %s", exc)


def send_phone(text):
    """A Telegram message to the paired chat, if the phone remote is set up."""
    import config
    from jarvis import http

    token = config.TELEGRAM_BOT_TOKEN
    if not token:  # the runner starts without the Credential Manager (seconds faster); read just this one key now
        os.environ.pop("JARVIS_NO_VAULT", None)
        from jarvis import vault

        token = vault.get("TELEGRAM_BOT_TOKEN") or ""
    if not token:
        return False
    try:
        chat = json.loads(config.TELEGRAM_FILE.read_text(encoding="utf-8")).get("chat_id")
    except (OSError, ValueError):
        chat = None
    if chat is None:
        return False
    try:
        http.post_json(f"https://api.telegram.org/bot{token}/sendMessage",
                       {"chat_id": chat, "text": text}, timeout=8)
        return True
    except Exception as exc:
        log.warning("[alarm] couldn't send to the phone: %s", exc)
        return False


class Window:
    """A small always-on-top window: the time, the label, Stop and Snooze 5 min."""

    def __init__(self, title, subtitle, snooze_minutes):
        self.title, self.subtitle, self.snooze_minutes = title, subtitle, snooze_minutes

    def run(self, ringer):
        import tkinter as tk

        root = tk.Tk()
        root.title("Jarvis alarm")
        root.attributes("-topmost", True)
        root.configure(bg="#111827")
        root.resizable(False, False)
        tk.Label(root, text="⏰ " + self.title, font=("Segoe UI", 28, "bold"), fg="white", bg="#111827").pack(
            padx=40, pady=(24, 4))
        if self.subtitle:
            tk.Label(root, text=self.subtitle, font=("Segoe UI", 14), fg="#d1d5db", bg="#111827").pack(pady=(0, 8))
        buttons = tk.Frame(root, bg="#111827")
        buttons.pack(pady=(8, 24))

        def press(choice):
            ringer.button = choice

        tk.Button(buttons, text="Stop", font=("Segoe UI", 14, "bold"), width=10, bg="#dc2626", fg="white",
                  command=lambda: press("stop")).pack(side="left", padx=8)
        tk.Button(buttons, text=f"Snooze {self.snooze_minutes} min", font=("Segoe UI", 14), width=12,
                  command=lambda: press("snooze")).pack(side="left", padx=8)
        root.protocol("WM_DELETE_WINDOW", lambda: press("stop"))
        root.bind("<Escape>", lambda event: press("stop"))
        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
        y = (root.winfo_screenheight() - root.winfo_reqheight()) // 3
        root.geometry(f"+{x}+{y}")
        root.lift()
        root.focus_force()
        outcome = {}

        def tick():
            result = ringer.tick()
            if result:
                outcome["value"] = result
                root.destroy()
            else:
                root.after(TICK_MS, tick)

        root.after(TICK_MS, tick)
        root.mainloop()
        return outcome.get("value", "stop")


# ---------------------------------------------------------------- ringing
class Ringer:
    """Decides when ringing ends: a button, a "stop"/"snooze" request from Jarvis, or the 5-minute limit."""

    def __init__(self, alarm, line, clock=time.monotonic, ring_seconds=None):
        from jarvis import alarms

        self.alarm, self.line, self.clock = alarm, line, clock
        self.ring_seconds = alarms.RING_SECONDS if ring_seconds is None else ring_seconds
        self.started = clock()
        self.last_beat = self.last_spoken = None
        self.button = None
        self.sound = None

    def say(self):
        """Pause the alarm sound, speak, carry on ringing (on a thread: the window stays responsive)."""
        def run():
            playing = self.sound is not None and self.sound.playing
            if playing:
                self.sound.stop()
            speak(self.line)
            if playing and self.button is None:
                self.sound.start()

        threading.Thread(target=run, name="alarm-speak", daemon=True).start()

    def tick(self):
        from jarvis import alarms

        now = self.clock()
        if self.last_beat is None or now - self.last_beat >= 2:
            alarms.mark_ringing(self.alarm["id"])
            self.last_beat = now
        request = alarms.take_request()
        if request in ("stop", "snooze"):
            return request
        if self.button:
            return self.button
        if now - self.started >= self.ring_seconds:
            return "missed"
        if self.last_spoken is None or now - self.last_spoken >= SPEAK_EVERY:
            self.last_spoken = now
            self.say()
        return None


def ring(alarm, snoozed_run=False, window=None, sound=None, volume=None, clock=time.monotonic):
    """Ring until stopped, snoozed or timed out. Returns "stop", "snooze" or "missed"."""
    from jarvis import alarms

    title = alarms.english_clock(alarms.clock_of(alarm))
    ringer = Ringer(alarm, alarms.spoken_wake_up(alarm), clock=clock)
    sound = sound or Sound()
    volume = volume or Volume()
    window = window or Window(title, (alarm.get("label") or "").title(), alarms.SNOOZE_MINUTES)
    ringer.sound = sound
    alarms.mark_ringing(alarm["id"])
    volume.raise_to(MIN_VOLUME)
    outcome = "stop"
    try:
        sound.start()
        send_phone(f"⏰ Alarm: {title}" + (f" ({alarm['label']})" if alarm.get("label") else ""))
        outcome = window.run(ringer)
    finally:
        sound.stop()
        volume.restore()
        alarms.clear_ringing()
    log.info("[alarm] %s %s", alarm["id"], outcome)
    if outcome == "snooze":
        alarms.snooze(alarm)
        if snoozed_run:
            pass  # the new snooze task replaced this one
    else:
        if outcome == "missed":
            alarms.log_missed(alarm)
            send_phone(f"Missed alarm: {title}" + (f" ({alarm['label']})" if alarm.get("label") else ""))
        alarms.finished(alarm, snoozed_run=snoozed_run)
    return outcome


def intended_time(alarm, now):
    """When this run was meant to ring (today's or yesterday's time for a recurring alarm)."""
    from jarvis import alarms

    clock = alarms.clock_of(alarm)
    if alarm.get("date"):
        return datetime.combine(datetime.fromisoformat(alarm["date"]).date(), clock)
    moment = datetime.combine(now.date(), clock)
    return moment if moment <= now + timedelta(minutes=1) else moment - timedelta(days=1)


def run(alarm_id, snoozed_run=False, now=None, **pieces):
    from jarvis import alarms

    alarm = alarms.get(alarm_id)
    if alarm is None:  # cancelled after the task was made: clean up the leftover task
        alarms.unregister(alarms.task_name(alarm_id, snooze=snoozed_run))
        return "gone"
    if alarms.ringing():
        return "busy"
    now = now or datetime.now()
    if not snoozed_run and (now - intended_time(alarm, now)).total_seconds() > alarms.LATE_LIMIT:
        alarms.log_missed(alarm, now)  # the laptop was off or asleep and couldn't wake
        send_phone(f"Missed alarm: {alarms.english_clock(alarms.clock_of(alarm))} (the laptop was asleep or off)")
        alarms.finished(alarm)
        return "missed"
    return ring(alarm, snoozed_run=snoozed_run, **pieces)


def main(argv=None):
    alarm_id, data, snoozed = parse_args(sys.argv[1:] if argv is None else argv)
    if alarm_id is None:
        print("usage: python -m jarvis.alarm_runner <id> [--data <folder>] [--snooze]")
        return 2
    use_data_folder(data)
    # Ring first: loading every saved key from the Credential Manager takes seconds; send_phone() reads its one key
    os.environ.setdefault("JARVIS_NO_VAULT", "1")
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from jarvis.logs import setup_logging

    setup_logging(console=False)
    try:
        run(alarm_id, snoozed_run=snoozed)
    except Exception:
        log.exception("[alarm] the alarm runner failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
