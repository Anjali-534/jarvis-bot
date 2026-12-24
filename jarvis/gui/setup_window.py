"""The first-run setup wizard and the Settings window (customtkinter). Same sections, two layouts:

    python main.py --setup      the wizard (also opens by itself on first run)
    python main.py --settings   the Settings window (the tray menu's "Settings")

Exit code SAVED (10) tells the tray app the settings changed, so it restarts Jarvis to apply them.
"""
import logging
import os
import queue
import threading
from tkinter import filedialog, messagebox

import config
from jarvis import setup_logic as logic

log = logging.getLogger(__name__)

SAVED = 10
PAD = {"padx": 16, "pady": (6, 0)}


def _ctk():
    import customtkinter as ctk

    ctk.set_appearance_mode("system")
    ctk.set_default_color_theme("blue")
    return ctk


# ---------------------------------------------------------------- building blocks
class Section:
    title = ""
    hint = ""

    def __init__(self, app, parent):
        self.app, self.ctk = app, app.ctk
        self.frame = self.ctk.CTkScrollableFrame(parent, fg_color="transparent")
        self.errors = {}
        self.ctk.CTkLabel(self.frame, text=self.title, font=self.ctk.CTkFont(size=20, weight="bold")).pack(
            anchor="w", padx=16, pady=(12, 0))
        if self.hint:
            self.ctk.CTkLabel(self.frame, text=self.hint, wraplength=560, justify="left").pack(anchor="w", **PAD)
        self.build()

    def build(self):
        raise NotImplementedError

    def label(self, text, bold=False):
        font = self.ctk.CTkFont(weight="bold") if bold else None
        self.ctk.CTkLabel(self.frame, text=text, font=font, wraplength=560, justify="left").pack(anchor="w", **PAD)

    def entry(self, key, label, value="", secret=False, placeholder=""):
        self.label(label)
        widget = self.ctk.CTkEntry(self.frame, width=420, show="*" if secret else "", placeholder_text=placeholder)
        if value:
            widget.insert(0, str(value))
        widget.pack(anchor="w", padx=16, pady=(2, 0))
        error = self.ctk.CTkLabel(self.frame, text="", text_color="#d9534f")
        error.pack(anchor="w", padx=16)
        self.errors[key] = error
        return widget

    def choice(self, label, options, value):
        """A dropdown over {key: label}; returns a getter for the chosen key."""
        self.label(label)
        names = list(options.values())
        var = self.ctk.StringVar(value=options.get(value, names[0]))
        self.ctk.CTkOptionMenu(self.frame, values=names, variable=var, width=420).pack(anchor="w", padx=16, pady=2)
        reverse = {v: k for k, v in options.items()}
        return lambda: reverse[var.get()]

    def status(self):
        widget = self.ctk.CTkLabel(self.frame, text="", wraplength=560, justify="left")
        widget.pack(anchor="w", padx=16, pady=(2, 4))
        return widget

    def buttons(self, *pairs):
        row = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        row.pack(anchor="w", padx=16, pady=4)
        for text, command in pairs:
            self.ctk.CTkButton(row, text=text, command=command, width=150).pack(side="left", padx=(0, 8))
        return row

    def show_errors(self, errors):
        for key, widget in self.errors.items():
            widget.configure(text=errors.get(key, ""))
        return not errors

    def background(self, job, done):
        """Run job() off the UI thread, then done(result) on it."""
        def run():
            try:
                result = job()
            except Exception as exc:
                log.warning("[settings] %s: background job failed: %s", self.title, exc, exc_info=True)
                result = exc
            self.app.later(lambda: done(result))  # Tk may only be touched from its own thread

        threading.Thread(target=run, daemon=True).start()

    def collect(self):
        """(settings, errors) for this section."""
        return {}, {}

    def leave(self):
        """Called when the section is hidden (stop the mic meter...)."""


# ---------------------------------------------------------------- 1. you
class ProfileSection(Section):
    title = "Profile"
    hint = ("What Jarvis knows about you and how it should talk to you. Short and to the point works best: it goes "
            "into every AI request (about 150 words at most).")

    def build(self):
        from jarvis import profile

        v = self.app.values
        photo_row = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        photo_row.pack(anchor="w", padx=16, pady=(8, 2))
        self.photo = self.ctk.CTkLabel(photo_row, text="No photo", width=96, height=96)
        self.photo.pack(side="left")
        photo_buttons = self.ctk.CTkFrame(photo_row, fg_color="transparent")
        photo_buttons.pack(side="left", padx=12)
        self.ctk.CTkButton(photo_buttons, text="Choose photo...", command=self.pick_photo, width=150).pack(pady=2)
        self.ctk.CTkButton(photo_buttons, text="Remove", command=self.remove_photo, width=150,
                           fg_color="gray").pack(pady=2)
        self.photo_status = self.status()
        self.photo_status.configure(text="PNG, JPEG or WebP, up to 10 MB. It's cropped to a square.")
        self.show_photo()
        self.name = self.entry("USER_NAME", "Full name", v.get("USER_NAME", ""))
        self.nickname = self.entry("NICKNAME", "What should Jarvis call you?", v.get("NICKNAME", ""))
        self.work = self.choice("What best describes your work?", profile.WORKS, v.get("WORK", ""))
        self.work_detail = self.entry("WORK_DETAIL", "More about your work (optional)", v.get("WORK_DETAIL", ""),
                                      placeholder="e.g. I build a logistics app")
        self.about = self.textbox("ABOUT_ME", "About you (optional): anything Jarvis should know",
                                  v.get("ABOUT_ME", ""))
        self.instructions = self.textbox("CUSTOM_INSTRUCTIONS", "How should Jarvis respond?",
                                         v.get("CUSTOM_INSTRUCTIONS", ""),
                                         placeholder="e.g. Hinglish, short answers, be funny, no emojis")
        self.gender = self.choice("Gender (for Hindi grammar: 'tu kaisi hai' / 'tu kaisa hai')", logic.GENDERS,
                                  v.get("USER_GENDER", "neutral"))
        self.city = self.entry("DEFAULT_LOCATION", "City or pincode", v.get("DEFAULT_LOCATION", ""),
                               placeholder="e.g. Pune, or 411001")
        self.found = self.status()
        self.buttons(("Check on the map", self.check_city))
        self.language = self.choice("Language", logic.LANGUAGES, v.get("LANGUAGE", "english"))
        from jarvis import profile

        self.script = self.choice("Display script", profile.DISPLAY_SCRIPTS, v.get("DISPLAY_SCRIPT", "devanagari"))
        self.label("What Jarvis learns from you (and the switches for it) is in the Learned tab.")
        self.checked = {}

    def textbox(self, key, label, value="", placeholder=""):
        """A multi-line box with a live 'n / 500' count."""
        from jarvis import profile

        self.label(label)
        box = self.ctk.CTkTextbox(self.frame, width=420, height=80, wrap="word")
        box.insert("1.0", value or "")
        box.pack(anchor="w", padx=16, pady=(2, 0))
        count = self.ctk.CTkLabel(self.frame, text="")
        count.pack(anchor="w", padx=16)
        if placeholder and not value:
            count.configure(text=placeholder)

        def update(_=None):
            n = len(box.get("1.0", "end").strip())
            count.configure(text=f"{n} / {profile.MAX_TEXT}", text_color="#d9534f" if n > profile.MAX_TEXT else None)

        box.bind("<KeyRelease>", update)
        self.errors[key] = count
        return box

    def show_photo(self):
        from jarvis import profile

        image = _safe(lambda: profile.circle(96), None)
        if image is None:
            self.photo.configure(image=None, text="No photo")
            return
        self._photo_image = self.ctk.CTkImage(light_image=image, dark_image=image, size=(96, 96))
        self.photo.configure(image=self._photo_image, text="")

    def pick_photo(self):
        from jarvis import profile

        path = filedialog.askopenfilename(title="Choose a profile photo",
                                          filetypes=[("Photos", "*.png *.jpg *.jpeg *.webp")])
        if not path:
            return
        try:
            profile.save_photo(path)
        except profile.ProfileError as exc:
            self.photo_status.configure(text=str(exc))
            return
        self.photo_status.configure(text="Photo saved.")
        self.show_photo()
        self.app.refresh_header()

    def remove_photo(self):
        from jarvis import profile

        profile.remove_photo()
        self.show_photo()
        self.app.refresh_header()

    def raw(self):
        return {"USER_NAME": self.name.get(), "NICKNAME": self.nickname.get(), "USER_GENDER": self.gender(),
                "DEFAULT_LOCATION": self.city.get(), "LANGUAGE": self.language()}

    def profile_fields(self):
        return {"WORK": self.work(), "WORK_DETAIL": self.work_detail.get(),
                "ABOUT_ME": self.about.get("1.0", "end").strip(),
                "CUSTOM_INSTRUCTIONS": self.instructions.get("1.0", "end").strip(), "DISPLAY_SCRIPT": self.script()}

    def check_city(self):
        self.found.configure(text="Checking...")
        self.background(lambda: logic.validate_profile({**self.raw(), "USER_NAME": self.raw()["USER_NAME"] or "x"}),
                        self._checked)

    def _checked(self, result):
        if isinstance(result, Exception):
            self.found.configure(text=f"Couldn't check: {result}")
            return
        clean, errors = result
        if "DEFAULT_LOCATION" in errors:
            self.found.configure(text=errors["DEFAULT_LOCATION"])
        elif clean.get("_place_name"):
            self.checked = clean
            self.found.configure(text=f"Found: {clean['_place_name']} ({clean['HOME_LAT']}, {clean['HOME_LON']})")
        else:
            self.found.configure(text="Saved; I'll look it up when you're online.")

    def collect(self):
        from jarvis import profile

        raw = self.raw()
        if self.checked.get("DEFAULT_LOCATION") == raw["DEFAULT_LOCATION"].strip():  # already checked
            clean, errors = logic.validate_profile(raw, geocode=lambda _: _Place(self.checked))
        else:
            clean, errors = logic.validate_profile(raw)
        more, more_errors = profile.validate(self.profile_fields())
        clean.update({k: v for k, v in more.items() if not k.startswith("LEARN_") and k != "SUGGEST_ROUTINES"})
        errors.update(more_errors)
        self.show_errors(errors)
        return clean, errors


class _Place:
    def __init__(self, checked):
        self.lat, self.lon, self.name = checked["HOME_LAT"], checked["HOME_LON"], checked["_place_name"]


# ---------------------------------------------------------------- 2. the assistant
BARGE_LEVELS = {"auto": "Automatic: Low on laptop speakers, Medium with headphones",
                "low": "Low: only clear speech stops it (fewest accidental stops)", "medium": "Medium",
                "high": "High: stops at the first word", "off": "Off: only Ctrl+Alt+J or the tray stop it"}


class AssistantSection(Section):
    title = "Your assistant"
    hint = "Pick a name, a voice and a personality. Neural voices need internet; offline Windows voices always work."

    def build(self):
        v = self.app.values
        self.name = self.entry("ASSISTANT_NAME", "Assistant name", v.get("ASSISTANT_NAME", "Jarvis"))
        voices = {name: label for name, label, _ in logic.VOICES}
        voices.update(dict(logic.offline_voices()))
        current = (f"offline:{v['VOICE_NAME']}" if v.get("TTS_ENGINE") == "pyttsx3" and v.get("VOICE_NAME")
                   else v.get("TTS_VOICE", "en-IN-PrabhatNeural"))
        self.voice = self.choice("Voice", voices, current)
        self.played = self.status()
        self.buttons(("Play sample", self.play))
        self.personality = self.choice("Personality", logic.PERSONALITIES, v.get("PERSONALITY", "friend"))
        self.wake = self.ctk.CTkSwitch(self.frame, text="Wake word ('Hey Jarvis'): listen hands-free")
        if str(v.get("WAKE_WORD_ENABLED", True)).lower() not in ("false", "0", "no"):
            self.wake.select()
        self.wake.pack(anchor="w", padx=16, pady=8)
        self.label("Without the wake word, press Ctrl+Alt+J to talk.")
        self.conversation = self.ctk.CTkSwitch(
            self.frame, text="Conversation mode: keep listening without 'Hey Jarvis' (until 'bas' or 2 minutes of quiet)")
        if str(v.get("CONVERSATION_MODE", False)).lower() in ("true", "1", "yes"):
            self.conversation.select()
        self.conversation.pack(anchor="w", padx=16, pady=8)
        barge = ("off" if str(v.get("BARGE_IN", True)).lower() in ("false", "0", "no")
                 else str(v.get("BARGE_IN_SENSITIVITY", "auto")).lower())
        self.barge = self.choice("Talking over Jarvis (interrupt it by voice)", BARGE_LEVELS,
                                 barge if barge in BARGE_LEVELS else "auto")

    def play(self):
        self.played.configure(text="Playing...")
        name = self.app.values.get("NICKNAME") or self.app.values.get("USER_NAME") or ""
        self.background(lambda: logic.play_sample(self.voice(), name, self.name.get() or "Jarvis"),
                        lambda r: self.played.configure(
                            text="" if not isinstance(r, Exception) else f"Couldn't play it: {r}. Pick an offline "
                                                                        "voice if you're not online."))

    def collect(self):
        clean, errors = logic.validate_assistant({"ASSISTANT_NAME": self.name.get(), "TTS_VOICE": self.voice(),
                                                  "PERSONALITY": self.personality(),
                                                  "WAKE_WORD_ENABLED": bool(self.wake.get()),
                                                  "CONVERSATION_MODE": bool(self.conversation.get())})
        barge = self.barge()
        clean.update({"BARGE_IN": barge != "off", "BARGE_IN_SENSITIVITY": "auto" if barge == "off" else barge})
        self.show_errors(errors)
        return clean, errors


# ---------------------------------------------------------------- 3. microphone
class MicSection(Section):
    title = "Microphone"
    hint = "Pick your microphone and talk: the bar should move. Then try the speech test."

    def build(self):
        names = ["Windows default"] + _safe(logic.microphones, [])
        current = self.app.values.get("MIC_DEVICE") or "Windows default"
        self.label("Microphone")
        self.device = self.ctk.StringVar(value=current if current in names else "Windows default")
        self.ctk.CTkOptionMenu(self.frame, values=names, variable=self.device, width=420,
                               command=lambda _: self.restart()).pack(anchor="w", padx=16, pady=2)
        self.meter = self.ctk.CTkProgressBar(self.frame, width=420)
        self.meter.set(0)
        self.meter.pack(anchor="w", padx=16, pady=10)
        self.result = self.status()
        self.buttons(("Test: say 'hello'", self.speech_test))
        self.mic, self.running = None, False
        from jarvis import offline_speech

        self.engine = self.choice("Speech recognition", {
            "google": "Online (Google: free, fast; audio after the wake word goes to Google)",
            "whisper": "Offline (on this PC only; needs the offline engine below)"},
            self.app.values.get("STT_ENGINE", "google"))
        self.engine_status = self.status()
        self.engine_status.configure(text="Offline engine: installed." if offline_speech.installed() else
                                     "Offline engine: not downloaded yet (about 55 MB, plus a speech model on first "
                                     "use).")
        self.buttons(("Download offline speech engine", self.download_engine))

    def download_engine(self):
        from jarvis import offline_speech

        self.engine_status.configure(text="Starting the download...")
        self.background(lambda: offline_speech.download(
            progress=lambda text: self.app.later(lambda: self.engine_status.configure(text=text))),
            lambda r: self.engine_status.configure(
                text=f"Couldn't download it: {r}" if isinstance(r, Exception) else
                "Offline engine installed. Pick 'Offline' above and save."))

    def chosen(self):
        return "" if self.device.get() == "Windows default" else self.device.get()

    def restart(self):
        self.leave()
        try:
            self.mic = logic.MicTest(self.chosen()).open()
        except Exception as exc:
            self.result.configure(text=f"Couldn't open that microphone: {exc}")
            return
        self.running = True
        threading.Thread(target=self._meter_loop, daemon=True).start()

    def _meter_loop(self):
        while self.running and self.mic is not None:
            try:
                value = self.mic.read_level()
            except Exception:
                break
            self.app.later(lambda v=value: self.meter.set(v))

    def show(self):
        self.restart()

    def leave(self):
        self.running = False
        if self.mic is not None:
            mic, self.mic = self.mic, None
            threading.Timer(0.2, mic.close).start()

    def speech_test(self):
        if self.mic is None:
            self.restart()
        if self.mic is None:
            return
        self.result.configure(text="Listening for 3 seconds... say 'hello'")
        self.running = False
        mic = self.mic

        def job():
            pcm = mic.record(3.0)
            return logic.transcribe(pcm, config.SPEECH_LANGUAGE)

        def done(text):
            if isinstance(text, Exception):
                self.result.configure(text=f"The test failed: {text}")
            else:
                self.result.configure(text=f"I heard: \"{text}\"" if text else
                                      "I didn't catch anything. Move closer, or pick another microphone.")
            self.running = True
            threading.Thread(target=self._meter_loop, daemon=True).start()

        self.background(job, done)

    def collect(self):
        from jarvis import offline_speech

        engine = self.engine()
        if engine == "whisper" and not offline_speech.installed():
            self.engine_status.configure(text="Download the offline engine first, or pick Online.")
            return {}, {"STT_ENGINE": "not downloaded"}
        return {"MIC_DEVICE": self.chosen(), "STT_ENGINE": engine}, {}


# ---------------------------------------------------------------- 3b. Hey Jarvis (personal wake word)
WAKE_LEVELS = {"low": "Low: fewer accidental wake-ups", "medium": "Medium",
               "high": "High: hears you more easily (more accidental wake-ups)"}


class WakeSection(Section):
    title = "Hey Jarvis"
    hint = ("Teach Jarvis your voice so it hears 'Hey Jarvis' (and plain 'Jarvis') reliably. Optional, about 5 "
            "minutes: you say it 24 times, talk normally for a minute, then stay quiet for a minute. Train once on "
            "each mic you use (the laptop's, your earphones): each training adds to the others, and Jarvis picks "
            "the right one by itself. The recordings stay on this PC.")

    def build(self):
        self.level = self.choice("Sensitivity", WAKE_LEVELS, self.app.values.get("WAKE_LEVEL", "medium"))
        self.state = self.status()
        self.prompt = self.ctk.CTkLabel(self.frame, text="", font=self.ctk.CTkFont(size=18, weight="bold"),
                                        wraplength=560, justify="left")
        self.prompt.pack(anchor="w", padx=16, pady=(8, 2))
        self.progress = self.ctk.CTkProgressBar(self.frame, width=420)
        self.progress.set(0)
        self.progress.pack(anchor="w", padx=16, pady=6)
        self.stop_flag = threading.Event()
        self.running = False
        self.train_button = self.buttons(("Train my voice", self.train), ("Stop", self.stop_flag.set))
        self.show_state()

    def show_state(self):
        from jarvis import wake_training

        loaded = _safe(wake_training.load, None)
        if loaded is None:
            self.state.configure(text="Not trained yet: Jarvis uses the standard 'Hey Jarvis' model.")
            return
        info = loaded[1]
        report = info.get("report") or {}
        text = f"Trained for your voice on {str(info.get('trained', ''))[:10]}."
        mics = [m for m in (info.get("mics") or {}) if m]
        if mics:
            text += " Mics trained: " + ", ".join(mics) + "."
        if report:
            text += " " + wake_training.describe(report, hinglish=False)
        self.state.configure(text=text + " Press Train my voice again to retrain.")

    def train(self):
        if self.running:
            return
        self.running = True
        self.stop_flag.clear()
        self.progress.set(0)
        say = lambda text: self.app.later(lambda: self.prompt.configure(text=text))  # noqa: E731

        def job():
            from jarvis import audio, wake_training

            say("Getting the microphone ready...")
            mic = audio.MicStream()
            try:
                detector = audio.SpeechDetector()
                detector.calibrate([mic.read() for _ in range(25)])

                def beep():
                    try:
                        import winsound

                        winsound.Beep(880, 120)
                    except Exception:
                        pass

                folder = wake_training.record_session(
                    wake_training.Recorder(mic, detector), say,
                    lambda done, total, label: self.app.later(lambda: self.progress.set(done / total)),
                    beep=beep, hinglish=False, stopped=self.stop_flag.is_set)
            finally:
                mic.close()
            if folder is None:
                return None
            say("Recorded. Training on your voice...")
            return wake_training.train_session(folder)

        def done(result):
            from jarvis import wake_training

            self.running = False
            if isinstance(result, Exception):
                self.prompt.configure(text=f"Training didn't work: {result}")
            elif result is None:
                self.prompt.configure(text="Stopped. Nothing was changed.")
            else:
                self.prompt.configure(text="Done! " + wake_training.describe(result, hinglish=False))
            self.show_state()

        self.background(job, done)

    def collect(self):
        return {"WAKE_LEVEL": self.level()}, {}


# ---------------------------------------------------------------- Voice > My voice (Settings only)
class MyVoiceSection(Section):
    title = "My voice"
    hint = ("Optional, off by default: Jarvis can say short lines in YOUR OWN voice. You read a consent sentence "
            "(checked against your 'Hey Jarvis' training, so it must be you), then about a minute of sentences. "
            "Only your live voice from the microphone, never files. It plays on this PC only (never in WhatsApp, "
            "Telegram or calls), and 'Delete my voice' removes everything.")
    settings_only = True

    def build(self):
        from jarvis import my_voice

        self.switch = self.ctk.CTkSwitch(self.frame, text="Speak short lines in my voice")
        if str(self.app.values.get("MY_VOICE", False)).lower() in ("true", "1", "yes"):
            self.switch.select()
        self.switch.pack(anchor="w", padx=16, pady=8)
        self.label(f"Three steps, all from 'Set up my voice': 1. download the engine ({my_voice.engine_mb()} MB, "
                   "once)  2. read the consent sentence  3. read about a minute of sentences.", bold=False)
        self.state = self.status()
        self.prompt = self.ctk.CTkLabel(self.frame, text="", font=self.ctk.CTkFont(size=18, weight="bold"),
                                        wraplength=560, justify="left")
        self.prompt.pack(anchor="w", padx=16, pady=(8, 2))
        self.progress = self.ctk.CTkProgressBar(self.frame, width=420)
        self.progress.set(0)
        self.progress.pack(anchor="w", padx=16, pady=6)
        self.stop_flag = threading.Event()
        self.running = False
        self.buttons(("Set up my voice", self.set_up), (f"Download engine only ({my_voice.engine_mb()} MB)",
                                                        self.download), ("Stop", self.stop_flag.set))
        self.buttons(("Play a test line", self.test_line), ("Delete my voice", self.delete))
        self.label("Engine: " + my_voice.LICENCES, bold=False)
        self.show_state()

    def show_state(self):
        from jarvis import my_voice

        status = _safe(my_voice.status, "no_engine")
        rtf = _safe(lambda: my_voice.speed().get("rtf"), None)
        speed = f" Speed on this PC: {rtf:.1f}x real time" + (", so only short lines made ahead are used."
                                                               if rtf > my_voice.LIVE_RTF else ".") if rtf else ""
        self.state.configure(text={
            "no_engine": "Not set up. Press 'Set up my voice': it downloads the engine first (it isn't part of the "
                         "installer), then asks for the consent sentence.",
            "no_consent": "Engine downloaded. Press 'Set up my voice' and read the consent sentence.",
            "no_samples": "Consent given. Press 'Set up my voice' again to record the sentences.",
            "ready": "Set up. Turn the switch on to use it.",
            "on": "On.",
        }.get(status, "") + speed)
        if status not in ("ready", "on"):
            self.switch.deselect()
            self.switch.configure(state="disabled")
        else:
            self.switch.configure(state="normal")

    def _busy(self):
        """A job is running: say so (a click that does nothing looks broken)."""
        if self.running:
            self.prompt.configure(text="Busy with the step above: wait for it, or press Stop.")
        return self.running

    def _say(self, text):
        self.app.later(lambda: self.prompt.configure(text=text))

    def _download(self):
        """Step 1 (in the background job): the engine, with the progress bar and the MB on screen."""
        from jarvis import my_voice

        self.app.later(lambda: self.progress.set(0))
        self._say(f"Step 1 of 3: downloading the engine ({my_voice.engine_mb()} MB)...")
        my_voice.download_engine(self._say, fraction=lambda share: self.app.later(lambda: self.progress.set(share)),
                                 should_stop=self.stop_flag.is_set)

    def download(self):
        if self._busy():
            return
        self.running = True
        self.stop_flag.clear()
        def job():
            self._download()
            return "Engine downloaded. Next: press 'Set up my voice' and read the consent sentence."

        self.background(job, self._finished)

    def _finished(self, result):
        from jarvis import my_voice

        self.running = False
        if isinstance(result, Exception):
            self.progress.set(0)
            text = my_voice.download_error(result)
            result = text if isinstance(result, my_voice.DownloadStopped) else (
                f"The engine download failed: {text}. Nothing was installed. Details are in the log "
                "(tray > Open logs).")
        self.prompt.configure(text=str(result))
        self.show_state()

    def set_up(self):
        if self._busy():
            return
        self.running = True
        self.stop_flag.clear()
        say = self._say

        def job():
            import numpy as np

            from jarvis import audio, my_voice, speaker, stt

            if not my_voice.engine_installed():
                try:
                    self._download()
                except Exception as exc:
                    if isinstance(exc, my_voice.DownloadStopped):
                        return str(exc)
                    return (f"Step 1 (the engine download) failed: {my_voice.download_error(exc)}. Nothing was "
                            "installed. Details are in the log (tray > Open logs).")
                self.app.later(lambda: self.progress.set(0))
            enrolled = speaker.enrolled()
            if enrolled is None:
                return "First train 'Hey Jarvis' in the Hey Jarvis tab: that's how Jarvis knows the consent is you."
            recognizer = stt.make(language=config.SPEECH_LANGUAGE)
            mic = audio.MicStream()
            try:
                detector = audio.SpeechDetector()
                detector.calibrate([mic.read() for _ in range(25)])

                def record():
                    mic.flush()
                    return audio.record_phrase(mic.read, detector, timeout=8, phrase_limit=15,
                                               should_stop=self.stop_flag.is_set)

                if my_voice.consent() is None:
                    sentence = my_voice.consent_sentence()
                    for attempt in range(2):
                        say(f"Step 2 of 3 (try {attempt + 1} of 2): read this aloud:\n\n{sentence}")
                        pcm = record()
                        if self.stop_flag.is_set():
                            return "Stopped. Nothing was kept."
                        heard = my_voice.hear(pcm, recognizer.transcribe) if pcm else []
                        result = my_voice.verify_consent(np.frombuffer(pcm, dtype=np.int16), heard, sentence,
                                                         reference=enrolled)
                        if result.ok:
                            my_voice.save_consent(sentence, result.heard, result)
                            break
                        say(my_voice.consent_feedback(result))
                        import time

                        time.sleep(4)
                    if my_voice.consent() is None:
                        return "The consent couldn't be verified, so nothing was kept."
                lines = my_voice.SAMPLE_LINES
                for i, line in enumerate(lines):
                    if my_voice.sample_seconds() >= 75:
                        break
                    self.app.later(lambda i=i: self.progress.set(i / len(lines)))
                    say(f"Step 3 of 3: read this ({i + 1} of {len(lines)}):\n\n{line}")
                    pcm = record()
                    if self.stop_flag.is_set():
                        return "Stopped. Press 'Set up my voice' to continue later."
                    if pcm and not my_voice.add_sample(np.frombuffer(pcm, dtype=np.int16), "mic",
                                                       reference=enrolled).same:
                        say("That didn't sound like you, so it was skipped.")
            finally:
                mic.close()
            say("Working out your voice...")
            if not my_voice.finish_setup():
                return "A bit more recording is needed: press 'Set up my voice' again."
            self.app.later(lambda: self.progress.set(1))
            return "Done! Turn the switch on, then Save."

        def done(result):
            self.running = False
            self.prompt.configure(text=str(result) if not isinstance(result, Exception)
                                  else f"Setting up didn't work: {result}")
            self.show_state()

        self.background(job, done)

    def test_line(self):
        if self._busy():
            return
        self.running = True
        self.prompt.configure(text="Making a test line in your voice (slow on this PC, please wait)...")

        def job():
            from jarvis import my_voice, tts

            if not my_voice.ready():
                return "Set up your voice first."
            engine = tts.EdgeTTS()
            samples, rate = my_voice.render("Hello! This is how I sound in your voice.", engine, threads=4)
            tts.Player().play_pcm(samples.tobytes(), rate, threading.Event(), even=True)
            return f"Played. Speed: {my_voice.speed().get('rtf', 0):.1f}x real time."

        self.background(job, lambda r: (setattr(self, "running", False), self.prompt.configure(
            text=str(r) if not isinstance(r, Exception) else f"Couldn't play it: {r}"), self.show_state()))

    def delete(self):
        from tkinter import messagebox

        from jarvis import my_voice

        if not messagebox.askyesno("Delete my voice", "Delete all your voice samples, the model and the consent? "
                                                      "This can't be undone."):
            return
        my_voice.delete_all()
        self.app.values["MY_VOICE"] = False
        self.prompt.configure(text="Deleted: samples, voice model, cache, consent and engine.")
        self.show_state()

    def collect(self):
        from jarvis import my_voice

        on = bool(self.switch.get()) and _safe(my_voice.ready, False)
        return {"MY_VOICE": on}, {}


# ---------------------------------------------------------------- Learned (Settings only)
LEARN_SWITCHES = {
    "LEARN_CONVERSATIONS": "Learn from conversations (people, places, likes, routines you mention)",
    "LEARN_CORRECTIONS": "Learn from corrections and your words ('nahi, mera matlab tha...')",
    "LEARN_HABITS": "Learn my habits (usual times, apps, contacts, files)",
    "SUGGEST_ROUTINES": "Suggest routines (at most once a week)",
    "LEARN_WRITING_STYLE": "Learn my writing style from MY OWN sent messages (Gmail sent, WhatsApp I send via Jarvis). "
                           "Only a short style summary is kept, never the messages. Off unless you turn it on.",
}


class LearnedSection(Section):
    title = "What Jarvis learned"
    hint = ("Everything here stays on this PC (in the data folder). Delete anything, pin what matters, or pause "
            "learning. Things you asked Jarvis to 'yaad rakhna' are kept separately and aren't touched here.")
    settings_only = True  # not a step of the first-run wizard

    def build(self):
        from jarvis import profile

        v = self.app.values
        self.switches = {}
        for key, text in LEARN_SWITCHES.items():
            switch = self.ctk.CTkSwitch(self.frame, text=text)
            value = v.get(key, profile.LEARNING_SWITCHES[key])
            if str(value).lower() in ("true", "1", "yes", "on"):
                switch.select()
            switch.pack(anchor="w", padx=16, pady=4)
            self.switches[key] = switch
        self.state = self.status()
        self.buttons(("Refresh", self.refresh), ("Export to Documents", self.export), ("Pause / resume", self.toggle),
                     ("Reset all", self.reset))
        self.list = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        self.list.pack(fill="x", padx=8, pady=4)
        self.refresh()

    def refresh(self):
        from jarvis import learning

        for child in self.list.winfo_children():
            child.destroy()
        found = _safe(learning.items, [])
        self.state.configure(text=(f"{len(found)} things learned." if found else "Nothing learned yet.")
                             + (" Learning is paused." if _safe(learning.paused, False) else ""))
        for item in sorted(found, key=lambda i: (not i["pinned"], i["type"])):
            row = self.ctk.CTkFrame(self.list)
            row.pack(fill="x", pady=2)
            text = ("📌 " if item["pinned"] else "") + f"[{item['type']}] {item['text']}"
            self.ctk.CTkLabel(row, text=text, wraplength=380, justify="left").pack(side="left", padx=8, pady=4)
            self.ctk.CTkButton(row, text="Delete", width=60, fg_color="gray",
                               command=lambda i=item: self.delete(i)).pack(side="right", padx=2)
            if item["type"] in ("fact", "correction", "alias"):
                self.ctk.CTkButton(row, text="Edit", width=50, command=lambda i=item: self.edit(i)).pack(side="right",
                                                                                                        padx=2)
                self.ctk.CTkButton(row, text="Unpin" if item["pinned"] else "Pin", width=50,
                                   command=lambda i=item: self.pin(i)).pack(side="right", padx=2)

    def delete(self, item):
        from jarvis import learning

        learning.delete_item(item["id"])
        self.refresh()

    def pin(self, item):
        from jarvis import learning

        learning.pin_item(item["id"], not item["pinned"])
        self.refresh()

    def edit(self, item):
        from jarvis import learning

        dialog = self.ctk.CTkInputDialog(text=f"Change: {item['text']}", title="Edit what Jarvis learned")
        text = dialog.get_input()
        if text:
            learning.edit_item(item["id"], text)
            self.refresh()

    def export(self):
        from jarvis import learning

        path = _safe(learning.export, None)
        self.state.configure(text=f"Saved to {path}" if path else "Couldn't export.")

    def toggle(self):
        from jarvis import learning

        learning.set_paused(not learning.paused())
        self.refresh()

    def reset(self):
        from jarvis import learning

        if messagebox.askyesno("Reset", "Erase everything Jarvis learned on its own? What you asked it to remember "
                                        "stays."):
            learning.reset()
            self.refresh()

    def collect(self):
        return {key: bool(switch.get()) for key, switch in self.switches.items()}, {}


# ---------------------------------------------------------------- My words (Settings only)
class MyWordsSection(Section):
    title = "My words"
    hint = ("Words speech recognition gets wrong, or that only you use: what you say, and what it means. In file and "
            "folder search they win over everything else. You can also just say \"galat, acme matlab mera project "
            "folder\".")
    settings_only = True

    def build(self):
        self.label("Add a word", bold=True)
        row = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=4)
        self.said = self.ctk.CTkEntry(row, width=130, placeholder_text="what you say")
        self.said.pack(side="left")
        self.ctk.CTkLabel(row, text="means").pack(side="left", padx=8)
        self.meaning = self.ctk.CTkEntry(row, width=250, placeholder_text="a folder, file, contact, app or word")
        self.meaning.pack(side="left")
        self.buttons(("Choose folder...", self.browse), ("Add", self.add))
        self.state = self.status()
        self.list = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        self.list.pack(fill="x", padx=8, pady=4)
        self.refresh()

    def browse(self):
        chosen = filedialog.askdirectory(parent=self.app.root, title="What does this word mean?")
        if chosen:
            self.meaning.delete(0, "end")
            self.meaning.insert(0, os.path.normpath(chosen))

    def add(self):
        from jarvis import my_words

        said, meaning = self.said.get(), self.meaning.get()
        self.state.configure(text="Adding...")
        self.background(lambda: my_words.add(said, meaning), self.added)  # it may look for the folder

    def added(self, problem):
        if problem:
            self.state.configure(text=f"Couldn't add it: {problem}" if isinstance(problem, Exception) else problem)
            return
        self.said.delete(0, "end")
        self.meaning.delete(0, "end")
        self.refresh()

    def refresh(self):
        from jarvis import my_words

        for child in self.list.winfo_children():
            child.destroy()
        words = _safe(my_words.listed, [])
        self.state.configure(text=f"{len(words)} word{'s' if len(words) != 1 else ''}." if words else "No words yet.")
        for word in words:
            row = self.ctk.CTkFrame(self.list)
            row.pack(fill="x", pady=2)
            text = f"\"{word['said']}\"  \u2192  {word['meaning']}" + ("  (not there any more)" if word["missing"] else "")
            self.ctk.CTkLabel(row, text=text, wraplength=420, justify="left").pack(side="left", padx=8, pady=4)
            self.ctk.CTkButton(row, text="Remove", width=70, fg_color="gray",
                               command=lambda w=word: self.remove(w)).pack(side="right", padx=2)

    def remove(self, word):
        from jarvis import learning

        learning.delete_item(word["id"])
        self.refresh()


# ---------------------------------------------------------------- Wellbeing (Settings only)
WELLBEING_SWITCHES = {
    "MOOD_JOURNAL": ("Mood journal: each day keep the date, one mood word and an optional one-line note, on this PC "
                     "only. Off unless you turn it on.", False),
    "WELLBEING_CHECKINS": ("Gentle check-ins: after a low moment, ask once later how you are (at most once a day, "
                           "never after \"I'm fine\").", True),
    "VOICE_MOOD_HINTS": ("Notice my tone of voice: compares with your own usual voice, on this PC. Only averages are "
                         "kept, never recordings. Jarvis asks, it never assumes.", True),
}


class WellbeingSection(Section):
    title = "Wellbeing"
    hint = ("Jarvis notices how you seem to feel and answers like a caring friend (slower and softer when you're low, "
            "celebrating when you're happy). It's not a therapist. If things feel heavy, Tele-MANAS is free on 14416, "
            "and 112 for an emergency.")
    settings_only = True

    def build(self):
        v = self.app.values
        self.switches = {}
        for key, (text, default) in WELLBEING_SWITCHES.items():
            switch = self.ctk.CTkSwitch(self.frame, text=text)
            if str(v.get(key, default)).lower() in ("true", "1", "yes", "on"):
                switch.select()
            switch.pack(anchor="w", padx=16, pady=4)
            self.switches[key] = switch
        self.state = self.status()
        self.buttons(("Delete mood history", self.delete))

    def delete(self):
        from jarvis import wellbeing

        days = _safe(wellbeing.delete_history, 0)
        self.state.configure(text=f"Deleted {days} day{'s' if days != 1 else ''} of mood history." if days
                             else "There's no mood history.")

    def collect(self):
        return {key: bool(switch.get()) for key, switch in self.switches.items()}, {}


# ---------------------------------------------------------------- File search (Settings only)
class FileSearchSection(Section):
    title = "File search"
    hint = ("Jarvis knows the name of every file and folder on your fixed drives (names only, never what's inside), so "
            "'open the acme folder' works however deep it is. These folders are left out, one per line: a name "
            "(node_modules), a wildcard (*_cache), or a place (D:\\Backups, ?:\\Windows).")
    settings_only = True

    def build(self):
        self.label("Folders to leave out", bold=True)
        self.box = self.ctk.CTkTextbox(self.frame, width=420, height=220, wrap="none")
        self.fill(self.app.values.get("INDEX_EXCLUDE") or config.INDEX_EXCLUDE)
        self.box.pack(anchor="w", padx=16, pady=(2, 0))
        self.error = self.ctk.CTkLabel(self.frame, text="", text_color="#d9534f")
        self.error.pack(anchor="w", padx=16)
        self.errors["INDEX_EXCLUDE"] = self.error
        self.buttons(("Usual list", lambda: self.fill(logic.default_exclusions())), ("Check the index", self.check))
        self.state = self.status()

    def fill(self, patterns):
        self.box.delete("1.0", "end")
        self.box.insert("1.0", "\n".join(p.strip() for p in patterns.split(";") if p.strip()))

    def check(self):
        from jarvis import file_index

        self.state.configure(text="Looking...")
        self.background(lambda: "\n".join(file_index.sources()[:-1]),  # Jarvis itself does the watching, not this window
                        lambda r: self.state.configure(text=f"Couldn't read it: {r}" if isinstance(r, Exception) else r))

    def collect(self):
        clean, errors = logic.validate_exclusions(self.box.get("1.0", "end"))
        self.show_errors(errors)
        return clean, errors


# ---------------------------------------------------------------- 4. AI
class AISection(Section):
    title = "AI brain (optional)"
    hint = ("With a free AI key Jarvis can chat and answer anything. Without one, everything else still works: "
            "apps, files, settings, reminders, timers, routines, maths, weather, air quality and web search.")

    def build(self):
        v = self.app.values
        options = {k: p["label"] for k, p in logic.AI_PROVIDERS.items()}
        options["skip"] = "Skip for now"
        current = next((k for k, p in logic.AI_PROVIDERS.items()
                        if p["settings"]["AI_BASE_URL"] == v.get("AI_BASE_URL")), "groq")
        self.provider = self.choice("Provider", options, current if v.get("_has_AI_API_KEY") else "groq")
        mask = v.get("_mask_AI_API_KEY")
        self.key = self.entry("AI_API_KEY", "API key", secret=True,
                              placeholder=f"saved ({mask}); leave empty to keep it" if mask else "paste your key")
        self.result = self.status()
        self.buttons(("Get a free key", lambda: logic.open_page(logic.AI_PROVIDERS.get(
            self.provider(), logic.AI_PROVIDERS["groq"])["key_url"])), ("Test key", self.test))

    def test(self):
        self.result.configure(text="Testing...")
        self.background(lambda: logic.test_ai_key(self.provider(), self.key.get()),
                        lambda r: self.result.configure(text=r[1] if isinstance(r, tuple) else str(r)))

    def collect(self):
        provider, key = self.provider(), self.key.get().strip()
        if provider == "skip":
            return {}, {}
        if not key and self.app.values.get("_has_AI_API_KEY"):
            return dict(logic.AI_PROVIDERS[provider]["settings"]), {}  # keep the saved key
        try:
            return logic.ai_settings(provider, key), {}
        except logic.Problem as exc:
            self.show_errors({"AI_API_KEY": str(exc)})
            return {}, {"AI_API_KEY": str(exc)}


# ---------------------------------------------------------------- 5. optional connections
class ConnectionsSection(Section):
    title = "Optional connections"
    hint = "Each one is optional; skip any. You can add them later in Settings."

    def build(self):
        v = self.app.values
        self.fields = {}
        self._secret_field("TELEGRAM_BOT_TOKEN", "Telegram phone remote: bot token from @BotFather", "telegram",
                           logic.test_telegram_token, v)
        self._secret_field("WAQI_TOKEN", "Air quality from real monitoring stations: WAQI token", "waqi",
                           logic.test_waqi_token, v)
        self._secret_field("TAVILY_API_KEY", "Better web search: Tavily API key", "tavily", logic.test_tavily_key, v)
        self.label("Advanced (needs a free developer account)", bold=True)
        self.label("Google (Gmail + Calendar): in Google Cloud Console create an OAuth client of type 'Desktop app', "
                   "enable the Gmail and Calendar APIs, download the JSON, then choose it here.")
        self.google = self.status()
        self.buttons(("Open Google Cloud", lambda: logic.open_page(logic.KEY_PAGES["google"])),
                     ("Choose JSON file...", self.pick_google))
        self.label("Spotify: create an app at developer.spotify.com with the redirect URI "
                   f"{config.SPOTIFY_REDIRECT_URI}, then paste its Client ID.")
        self.spotify = self.entry("SPOTIFY_CLIENT_ID", "Spotify Client ID", v.get("SPOTIFY_CLIENT_ID", ""))
        self.spotify_result = self.status()
        self.buttons(("Open Spotify dashboard", lambda: logic.open_page(logic.KEY_PAGES["spotify"])),
                     ("Check", lambda: self.spotify_result.configure(
                         text=logic.validate_spotify_client_id(self.spotify.get())[1])))

    def _secret_field(self, key, label, page, test, values):
        mask = values.get(f"_mask_{key}")
        widget = self.entry(key, label, secret=True,
                            placeholder=f"saved ({mask}); leave empty to keep it" if mask else "optional")
        result = self.status()

        def run_test():
            result.configure(text="Testing...")
            self.background(lambda: test(widget.get()), lambda r: result.configure(
                text=r[1] if isinstance(r, tuple) else str(r)))

        self.buttons(("Get one", lambda: logic.open_page(logic.KEY_PAGES[page])), ("Test", run_test))
        self.fields[key] = widget

    def pick_google(self):
        path = filedialog.askopenfilename(title="Google OAuth client JSON", filetypes=[("JSON", "*.json")])
        if path:
            self.google.configure(text=logic.import_google_credentials(path)[1])

    def collect(self):
        clean = {k: w.get().strip() for k, w in self.fields.items() if w.get().strip()}
        spotify = self.spotify.get().strip()
        if spotify:
            ok, message = logic.validate_spotify_client_id(spotify)
            if not ok:
                self.show_errors({"SPOTIFY_CLIENT_ID": message})
                return {}, {"SPOTIFY_CLIENT_ID": message}
            clean["SPOTIFY_CLIENT_ID"] = spotify
        self.show_errors({})
        return clean, {}


# ---------------------------------------------------------------- 6. start with Windows (+ Settings extras)
class StartupSection(Section):
    title = "Start with Windows"
    hint = "Jarvis can start in the tray (bottom-right, by the clock) every time you log in."

    def build(self):
        from jarvis import startup

        self.switch = self.ctk.CTkSwitch(self.frame, text="Start Jarvis when I log in")
        if _safe(startup.is_installed, False) or (self.app.wizard and self.app.values.get("START_WITH_WINDOWS", True)):
            self.switch.select()
        self.switch.pack(anchor="w", padx=16, pady=10)
        if not self.app.wizard:
            self.label("Your data", bold=True)
            self.label(f"Your settings, memory and chats are in {config.DATA_DIR}. The file index, caches, logs and voice "
                       f"clips are in {config.LOCAL_DIR}. API keys are in the Windows Credential Manager.")
            self.buttons(("Open data folder", logic.open_data_folder), ("Reset everything...", self.reset))

    def reset(self):
        if not messagebox.askyesno("Reset everything?",
                                   "This deletes all your settings, memories, notes, routines, contacts, sign-ins and "
                                   "API keys. It can't be undone.\n\nReset everything?", icon="warning"):
            return
        removed = logic.reset_everything()
        messagebox.showinfo("Done", f"Removed {removed} items. Jarvis will run the setup again next time.")
        self.app.close(SAVED)

    def collect(self):
        return {"START_WITH_WINDOWS": bool(self.switch.get())}, {}


class SystemCheckSection(Section):
    """Can Jarvis hear, speak and control this PC? Green / red, with a one-click fix for each problem."""
    title = "System check"
    hint = ("Jarvis checks your microphone, speakers, app control, Windows Search, the app installer and "
            "notifications. Fixes never ask for a password: anything that needs admin rights shows the normal "
            "Windows prompt.")
    COLORS = {"ok": "#2e9d4f", "warn": "#d08a00", "fail": "#d9534f"}
    MARKS = {"ok": "✔", "warn": "!", "fail": "✖"}

    def build(self):
        self.rows = self.ctk.CTkFrame(self.frame, fg_color="transparent")
        self.rows.pack(fill="x", padx=8)
        self.state = self.status()
        self.buttons(("Check again", self.run))
        self.ran = False

    def show(self):
        if not self.ran:
            self.run()

    def run(self):
        from jarvis import system_check

        self.ran = True
        self.state.configure(text="Checking...")
        self.background(system_check.run_all, self.render)

    def render(self, results):
        for child in self.rows.winfo_children():
            child.destroy()
        if isinstance(results, Exception):
            self.state.configure(text=f"The check failed: {results}")
            return
        for check in results:
            row = self.ctk.CTkFrame(self.rows)
            row.pack(fill="x", pady=3)
            self.ctk.CTkLabel(row, text=self.MARKS[check.status], width=24, text_color=self.COLORS[check.status],
                              font=self.ctk.CTkFont(size=16, weight="bold")).pack(side="left", padx=(8, 4))
            text = self.ctk.CTkFrame(row, fg_color="transparent")
            text.pack(side="left", fill="x", expand=True, pady=4)
            self.ctk.CTkLabel(text, text=check.name, font=self.ctk.CTkFont(weight="bold"), anchor="w").pack(
                anchor="w")
            self.ctk.CTkLabel(text, text=check.detail, wraplength=380, justify="left", anchor="w").pack(anchor="w")
            if check.fix is not None:
                self.ctk.CTkButton(row, text=check.fix_label or "Fix", width=120,
                                   command=lambda c=check: self.fix(c)).pack(side="right", padx=8)
        bad = sum(not c.ok for c in results)
        self.state.configure(text="All good." if not bad else f"{bad} thing(s) to look at. You can also continue "
                                                              "and fix them later in Settings.")

    def fix(self, check):
        def job():
            check.fix()
            import time

            time.sleep(1.5)  # let Windows apply it before checking again

        self.background(job, lambda _: self.run())


SECTIONS = [SystemCheckSection, ProfileSection, AssistantSection, MicSection, WakeSection, MyVoiceSection, LearnedSection,
            MyWordsSection, WellbeingSection, FileSearchSection, AISection, ConnectionsSection, StartupSection]
TAB_NAMES = ["System check", "Profile", "Assistant", "Microphone", "Hey Jarvis", "My voice", "Learned", "My words",
             "Wellbeing", "File search", "AI brain", "Connections", "Startup & data"]


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        log.debug("setup helper failed", exc_info=True)
        return default


# ---------------------------------------------------------------- the two windows
class SetupApp:
    def __init__(self, wizard=True):
        self.ctk = _ctk()
        self.wizard = wizard
        self.values = logic.current_values()
        self.exit_code = 0
        self.root = self.ctk.CTk()
        self.root.title(f"{config.ASSISTANT_NAME} setup" if wizard else f"{config.ASSISTANT_NAME} settings")
        self.root.geometry("640x640")
        icon = config.BASE_DIR / "packaging" / "jarvis.ico"
        if icon.exists():
            _safe(lambda: self.root.iconbitmap(str(icon)), None)
        self.root.protocol("WM_DELETE_WINDOW", lambda: self.close(self.exit_code))
        self.queue = queue.Queue()
        self.root.after(50, self._drain)
        self.sections = []
        if wizard:
            self._build_wizard()
        else:
            self._build_tabs()

    def _build_wizard(self):
        self.body = self.ctk.CTkFrame(self.root, fg_color="transparent")
        self.body.pack(fill="both", expand=True)
        self.sections = [cls(self, self.body) for cls in SECTIONS if not getattr(cls, "settings_only", False)]
        bar = self.ctk.CTkFrame(self.root, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=12)
        self.step_label = self.ctk.CTkLabel(bar, text="")
        self.step_label.pack(side="left")
        self.next_button = self.ctk.CTkButton(bar, text="Next", command=self.next)
        self.next_button.pack(side="right")
        self.back_button = self.ctk.CTkButton(bar, text="Back", command=self.back, fg_color="gray")
        self.back_button.pack(side="right", padx=8)
        self.step = 0
        self.show(0)

    def show(self, index):
        for section in self.sections:
            section.frame.pack_forget()
            section.leave()
        self.step = index
        section = self.sections[index]
        section.frame.pack(fill="both", expand=True)
        getattr(section, "show", lambda: None)()
        self.step_label.configure(text=f"Step {index + 1} of {len(self.sections)}")
        self.back_button.configure(state="normal" if index else "disabled")
        self.next_button.configure(text="Finish" if index == len(self.sections) - 1 else "Next")

    def next(self):
        clean, errors = self.sections[self.step].collect()
        if errors:
            return
        self.values.update(clean)
        if self.step < len(self.sections) - 1:
            self.show(self.step + 1)
            return
        logic.finish({k: v for k, v in self.values.items() if not k.startswith("_") or k == "START_WITH_WINDOWS"})
        messagebox.showinfo("All set!", f"{self.values.get('ASSISTANT_NAME', 'Jarvis')} is ready. Say "
                            "'Hey Jarvis, what can you do?' or press Ctrl+Alt+J.")
        self.close(SAVED)

    def back(self):
        if self.step:
            self.show(self.step - 1)

    def _build_header(self):
        """Your photo and name at the top of Settings."""
        self.header = self.ctk.CTkFrame(self.root, fg_color="transparent")
        self.header.pack(fill="x", padx=16, pady=(10, 0))
        self.header_photo = self.ctk.CTkLabel(self.header, text="", width=48, height=48)
        self.header_photo.pack(side="left")
        self.header_name = self.ctk.CTkLabel(self.header, text="", font=self.ctk.CTkFont(size=16, weight="bold"))
        self.header_name.pack(side="left", padx=10)
        self.refresh_header()

    def refresh_header(self):
        from jarvis import profile

        if not hasattr(self, "header_photo"):
            return
        image = _safe(lambda: profile.circle(48), None)
        if image is not None:
            self._header_image = self.ctk.CTkImage(light_image=image, dark_image=image, size=(48, 48))
            self.header_photo.configure(image=self._header_image, text="")
        else:
            self.header_photo.configure(image=None, text="👤")
        name = self.values.get("NICKNAME") or self.values.get("USER_NAME") or ""
        self.header_name.configure(text=name)

    def _build_tabs(self):
        self._build_header()
        tabs = self.ctk.CTkTabview(self.root)
        tabs.pack(fill="both", expand=True, padx=8, pady=8)
        for name, cls in zip(TAB_NAMES, SECTIONS):
            tab = tabs.add(name)
            section = cls(self, tab)
            section.frame.pack(fill="both", expand=True)
            self.sections.append(section)
        tabs.configure(command=lambda: self._tab_changed(tabs))
        bar = self.ctk.CTkFrame(self.root, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=(0, 12))
        self.ctk.CTkButton(bar, text="Save", command=self.save).pack(side="right")
        self.ctk.CTkButton(bar, text="Cancel", fg_color="gray", command=lambda: self.close(0)).pack(side="right",
                                                                                                     padx=8)

    def _tab_changed(self, tabs):
        for name, section in zip(TAB_NAMES, self.sections):
            if name == tabs.get():
                getattr(section, "show", lambda: None)()
            else:
                section.leave()

    def save(self):
        merged = {}
        for name, section in zip(TAB_NAMES, self.sections):
            clean, errors = section.collect()
            if errors:
                messagebox.showwarning("Check the settings", f"Please fix the {name} tab first.")
                return
            merged.update(clean)
        logic.save(merged)
        messagebox.showinfo("Saved", f"Saved. {config.ASSISTANT_NAME} restarts to use the new settings.")
        self.close(SAVED)

    def later(self, fn):
        """Run fn on the Tk thread (worker threads call this instead of touching widgets)."""
        self.queue.put(fn)

    def _drain(self):
        try:
            while True:
                fn = self.queue.get_nowait()
                try:
                    fn()
                except Exception:
                    log.debug("UI update failed", exc_info=True)
        except queue.Empty:
            pass
        try:
            self.root.after(50, self._drain)
        except Exception:
            pass  # the window is closing

    def close(self, code):
        for section in self.sections:
            section.leave()
        self.exit_code = code
        self.root.after(250, self.root.destroy)

    def run(self):
        self.root.mainloop()
        return self.exit_code


def run_wizard():
    return SetupApp(wizard=True).run()


def run_settings():
    return SetupApp(wizard=False).run()
