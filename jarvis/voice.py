"""Text-to-speech (on its own worker thread, interruptible) and listening.

Listening uses one microphone stream kept open for the whole session (jarvis.audio):
* listen(wake=True) waits for the offline "hey jarvis" wake word (openWakeWord). Nothing leaves the
  laptop until it fires. Then it beeps and records the command.
* Commands end after END_SILENCE_MS of silence (webrtcvad + a calibrated energy threshold).
* The recorded command goes to the STT engine (Google, or local Whisper with STT_ENGINE=whisper).
If openWakeWord can't load, Jarvis falls back to the old text wake word ("jarvis ..." in the transcript).
If the 16 kHz stream can't be opened at all, it falls back to SpeechRecognition's microphone, opened once.
"""
import collections
import logging
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import config
from jarvis import timing

log = logging.getLogger(__name__)

CALIBRATE_SECONDS = 0.5
RECALIBRATE_SECONDS = 1.0       # the room re-measured after UNCLEAR_STREAK phrases in a row came back without words
UNCLEAR_STREAK = 3
MIC_CHANGE_RECENT = 300.0       # "the mic changed" is said if it changed this recently (else a plain "say again")
UNCLEAR_LINES = {   # said once per run of unclear phrases, around a fresh room measurement
    "changed": {"hi": ("Mic badla hai, ek second…", "ab bol."), "en": ("The mic changed, one second…", "go ahead.")},
    "same": {"hi": ("Theek se sunai nahi diya, ek second…", "ab bol."),
             "en": ("I couldn't hear that clearly, one second…", "go ahead.")},
}
WAKE_POLL_SECONDS = 1.0  # listen(wake=True) returns "" this often so the main loop can check its flags
NEAR_MISS_PREROLL_FRAMES = 75   # 1.5 s of 20 ms frames: "hey jarvis" itself, for the second chance
NEAR_MISS_SETTLE = 0.3          # a near-miss is over once the score has stayed low this long
WAKE_START = re.compile(r"^\W*(?:(?:hey|hi|hay|he|ok|okay|a|ae|ai|oye)\s+)?(?:jarvis|jarvi|jarwis|जार्विस)\b",
                        re.IGNORECASE)


def speakable(text, hindi_voice=False):
    """Windows and English voices can't read Devanagari, so speak it in Roman letters ("मैं लेट हूँ" -> "main let
    hun"). A Hindi neural voice (hi-IN-...) reads Devanagari itself."""
    from jarvis import translit

    text = re.sub(r"\s*[✓✔]", "", text)  # "Bhej diya ✓": the tick is for the screen, not the voice
    if hindi_voice:
        return text
    return translit.to_roman(text) if translit.has_devanagari(text) else text


def _num(value):
    return "?" if value is None else f"{value:.0f}"


def beep():
    """A short 'I'm listening' chime (a beep, not speech, so the mic doesn't hear words)."""
    import sys

    if sys.platform == "win32":
        try:
            import winsound

            winsound.Beep(880, 120)
        except Exception:
            pass


class Voice:
    def __init__(self, text_mode=False, mute=False):
        self.text_mode = text_mode
        self.mute = mute
        self._language = config.SPEECH_LANGUAGE  # "switch to hindi" changes this for the session
        self._queue = queue.Queue()
        self._pending = {}            # done event -> Future with that sentence's neural audio (mp3 bytes)
        self._neural = self._player = None
        self._tts_ok = False
        self._thread = None
        self._stop_speech = threading.Event()
        self._hushed = False          # after barge-in: drop the rest of this reply
        self._cancel_wait = threading.Event()
        self.last_wake = False        # True if the last listen() was started by the offline wake word
        self.mic = None               # audio.MicStream
        self.detector = None          # audio.SpeechDetector
        self.wake = None              # audio.WakeWord once loaded
        self._wake_ready = threading.Event()
        self._wake_failed = False
        self.stt = None
        self.recognizer = None        # legacy SpeechRecognition fallback
        self._legacy_source = None
        self.mic_state = "ok"         # "problem" while the microphone can't be opened (tray: "Mic problem")
        self._recent = collections.deque(maxlen=NEAR_MISS_PREROLL_FRAMES)  # the last 1.5 s, for a near-miss
        self._near = {"peak": 0.0, "at": 0.0}
        self._second_chance_text = None
        self.clip_checks = {"day": "", "count": 0}  # wake-word checks sent to speech recognition today
        from jarvis import wake_checks

        self.wake_checks = wake_checks.Checks()  # which near-misses get a check: band, speech, cap, back-off
        self._wake_cal = None         # wake_mic.MicCalibration: the personal model's threshold per mic
        self._wake_chunk = 0
        self._spoke = True            # Jarvis said something since the last listen: drop that audio first
        self.rate_delta = 0           # speaking-rate change for the mood (jarvis.mood sets a callable)
        self.prosody = None           # Jarvis's own emotion: rate / pitch / volume (jarvis.emotion sets a callable)
        self.style = None             # a character's voice / an effect / your own voice (jarvis.mimicry sets a callable)
        self._styles = {}             # done event -> the mimicry.VoiceStyle that sentence was made with
        self._style_now = None        # ... the one playing now (the offline voice applies its effect too)
        self.last_tone = None         # the voice-tone guess for the last thing heard (jarvis.prosody), or None
        self.last_shout = False       # the last thing heard was shouted (jarvis.prosody)
        self._clips = {}              # done event -> (samples, rate, level): a sound or a sung line to play in turn
        # full duplex (jarvis.duplex): the mic stays open while speaking, so the user can interrupt by voice
        self.duplex = None            # duplex.Processor on the mic (echo cancellation), when barge-in is on
        self.voice_level = None       # duplex.VoiceLevel: how loud the user usually is (others in the room are quieter)
        self._control = None          # tts.Control: pause/resume + what's being played (the echo reference)
        self._watcher = None          # duplex.Watcher while speaking
        self._watched = False         # a watcher read the mic since the last listen (so no flush is needed)
        self._in_reply = False        # a command is being handled (between begin_reply and end_reply)
        self._playing = threading.Event()
        self.pending_command = None   # what was said over the reply: the next listen() returns it
        self.interrupted = False      # the reply being spoken was cut off by the user
        self.last_interruption = None # duplex.Interruption (timings, for the log and the tests)
        self._played = []             # sentences spoken in full since the last listen
        self._current = ""            # the sentence playing now
        self._unclear = 0             # phrases in a row heard as speech but with no words (a mic or level problem)
        self._unclear_said = False    # the "mic changed, one second" line was said in this run of them
        self._mic_changed_at = None   # time.monotonic() of the last mic switch (not the first open)
        # the chat window (jarvis.frontend.bridge)
        self.live = None              # publish(event) for the words and the level while you talk
        self.live_wanted = lambda: False
        self._hold_until = 0.0        # hold to talk is down until then (it ends by itself after a minute)
        self._abort = threading.Event()  # "X" in the window: drop the phrase being recorded, back to the wake word
        self.recording = False        # a phrase is being recorded (not: waiting for the wake word)
        self.on_interrupt = None      # the user talked over the reply (or the thinking): stop that turn (jarvis.turns)
        self.stop_is_command = None   # is a bare "bas" over the reply more than "be quiet" (a roast)?

        tts_ready = threading.Event()
        if not mute:
            self._thread = threading.Thread(target=self._tts_worker, args=(tts_ready,), name="tts", daemon=True)
            self._thread.start()
        if not text_mode:
            self._init_audio()
        if not mute:
            tts_ready.wait(timeout=15)

    # ---------------------------------------------------------------- language
    @property
    def language(self):
        return self._language

    @language.setter
    def language(self, code):
        self._language = code
        prepare = getattr(self.stt, "prepare", None)
        if prepare:
            prepare(code)  # Whisper: start loading the Hindi model now, not on the first Hindi command

    # ---------------------------------------------------------------- text to speech
    def _start_neural(self):
        """edge-tts + pygame (background thread: importing edge-tts takes several seconds on a slow laptop, so the
        Windows voice speaks until it's ready). Sets self._neural / self._player."""
        from jarvis import tts

        try:
            player = tts.Player()
            self._synth_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tts-synth")
            neural = tts.EdgeTTS()
            self._player, self._neural = player, neural
            threading.Thread(target=tts.pregenerate, args=(neural,), kwargs={"busy": self._busy}, name="tts-cache",
                             daemon=True).start()
            log.info("[voice] Neural voice ready: %s", neural.voice)
        except Exception as exc:
            self._neural = self._player = None
            log.warning(f"[voice] Neural voice unavailable ({exc}); using the Windows voice. "
                        "pip install edge-tts pygame")

    def _busy(self):
        return bool(self._pending) or not self._queue.empty()

    @staticmethod
    def _start_sapi():
        """pyttsx3 (Windows SAPI): the offline voice. Returns (engine, sapi) or raises."""
        try:
            import comtypes

            comtypes.CoInitialize()
        except Exception:
            pass
        import pyttsx3

        engine = pyttsx3.init()
        Voice._select_voice(engine)
        engine.setProperty("rate", config.VOICE_RATE)
        engine.setProperty("volume", 1.0)
        sapi = getattr(getattr(getattr(engine, "proxy", None), "_driver", None), "_tts", None)
        if sapi is not None:
            sapi.EventInterests = 0  # we poll instead of using pyttsx3's event loop
        return engine, sapi

    def _tts_worker(self, ready):
        engine = sapi = None
        neural = config.TTS_ENGINE == "edge"
        if neural:
            threading.Thread(target=self._start_neural, name="tts-neural-load", daemon=True).start()
        try:
            try:
                engine, sapi = self._start_sapi()
            except Exception as exc:
                if not neural:
                    raise
                log.warning(f"[voice] Offline voice unavailable ({exc}); the neural voice has no fallback.")
            self._tts_ok = True
        except Exception as exc:
            log.warning(f"[voice] Text-to-speech unavailable ({exc}); I'll print replies instead.")
        finally:
            ready.set()
        if not self._tts_ok:
            return
        while True:
            item = self._queue.get()
            if item is None:
                break
            part, done = item
            if isinstance(part, str):  # wait_idle()'s "" marker, or a plain sentence
                from jarvis.devanagari import Part

                part = Part(part, "en") if part else None
            text = part.text if part is not None else ""
            audio = self._pending.pop(done, None)
            self._style_now = getattr(self, "_styles", {}).pop(done, None)
            # the stop that was in force when this was queued: a later reply gets a new one, so it can't un-stop this
            stop = getattr(done, "stop", self._stop_speech)
            try:
                if stop.is_set() or not text:
                    continue
                self._stop_now = stop
                self._current = text
                self._playing.set()
                self._watch()
                if part.lang == "clip":  # a sound or a sung line, already rendered
                    self._play_clip(done, part)
                    continue
                if audio is not None and self._play_neural(audio, part):
                    continue
                self._speak_offline(engine, sapi, part)
            except Exception as exc:
                log.warning(f"[voice] TTS error: {exc}")
            finally:
                self._playing.clear()
                self._clips.pop(done, None)
                if text and not stop.is_set() and part is not None and part.lang != "clip":
                    self._played.append(text)
                done.set()

    def _speak_offline(self, engine, sapi, part):
        """The offline voice: English sentences by the English Windows voice; Hindi ones only by a Windows Hindi voice
        (never in an English accent). Without one, a Hindi sentence is only shown, and the user is told once how to
        install a Hindi voice."""
        if part.lang == "hi":
            hindi = self._offline_hindi()
            if hindi is None:
                self._hint_hindi_voice(engine, sapi)
                log.info("[voice] (shown, not spoken: no Hindi voice right now) %s", part.text)
                return
            if sapi is None:
                return
            if not self._speak_sapi_rendered(sapi, part.text, hindi.token, "offline-hi"):
                previous = sapi.Voice
                sapi.Voice = hindi.token
                try:
                    self._speak_sapi(sapi, part.text)
                finally:
                    sapi.Voice = previous
            return
        if sapi is not None:
            if not self._speak_sapi_rendered(sapi, part.text):
                self._speak_sapi(sapi, part.text)
        elif engine is not None:  # not Windows SAPI: can't be interrupted mid-sentence
            engine.say(part.text)
            engine.runAndWait()

    def _offline_hindi(self):
        """The installed Windows Hindi voice (sapi_voices.Voice), looked up once per session on this thread."""
        if not hasattr(self, "_hindi_sapi"):
            from jarvis import persona, sapi_voices

            try:
                self._hindi_sapi = sapi_voices.find("hi", male=not persona.voice_is_female(),
                                                    wanted=getattr(config, "VOICE_NAME_HINDI", ""))
            except Exception as exc:
                log.debug("[voice] couldn't look for a Hindi voice: %s", exc)
                self._hindi_sapi = None
            log.info("[voice] offline Hindi voice: %s", self._hindi_sapi.name if self._hindi_sapi else "none installed")
        return self._hindi_sapi

    HINT_KEY = "voice:hindi-install-hint"

    def _hint_hindi_voice(self, engine, sapi):
        """Once (ever): how to install a Windows Hindi voice, in the English offline voice."""
        from jarvis import cache, sapi_voices

        if getattr(self, "_hinted", False) or cache.get(self.HINT_KEY, 10 * 365 * 86400):
            return
        self._hinted = True
        cache.put(self.HINT_KEY, True)
        log.info("[voice] %s", sapi_voices.INSTALL_HINT)
        from jarvis.devanagari import Part

        self._speak_offline(engine, sapi, Part(sapi_voices.INSTALL_HINT, "en"))

    def _wait_for(self):
        """How long a sentence may take to come back from the neural voice, retries included."""
        from jarvis import tts

        tries = 1 + max(0, int(getattr(config, "TTS_RETRIES", 2)))
        backoff = sum(tts.BACKOFF * 2 ** i for i in range(tries - 1))
        return tries * (config.TTS_TIMEOUT + 1) + backoff + 1

    def _play_neural(self, audio, part=None):
        """Play a sentence synthesised in the background. False if it failed (then the offline voice says it)."""
        from jarvis import tts

        text = getattr(part, "text", part) or ""
        stop = self._stop_event()
        try:
            mp3 = self._audio_or_stop(audio, stop)
        except tts.Unsayable as exc:  # this text, not the service: the offline voice tries it
            log.info("[voice] %s", exc)
            return False
        except Exception as exc:
            if self._neural is not None:
                self._neural.mark_down(str(exc)[:80] or exc.__class__.__name__)
            return False
        if stop.is_set():
            return True
        started = time.perf_counter()
        if isinstance(mp3, tuple) and mp3 and mp3[0] == "pcm":  # an effect or your own voice: samples, not mp3
            import numpy as np

            _, samples, rate = mp3
            self._player.play_pcm(np.asarray(samples, dtype=np.int16).tobytes(), rate, stop,
                                  self._control, text, source=f"neural-{getattr(part, 'lang', 'en')}")
            return True
        if self._control is not None:
            self._player.play(mp3, stop, self._control, text,
                              source=f"neural-{getattr(part, 'lang', 'en')}")
        else:
            self._player.play(mp3, stop)
        log.debug("[voice] played %.1f s of neural speech", time.perf_counter() - started)
        return True

    def _speak_sapi_rendered(self, sapi, text, voice_token=None, source="offline-en"):
        """The offline voice rendered to memory and played like the neural one, so it can be interrupted by voice and
        its echo cancelled. False if that isn't possible (then SAPI speaks directly, as before).
        voice_token: another installed voice for this sentence (the Hindi one)."""
        if self._control is None or getattr(self, "_player", None) is None:
            return False
        try:
            import comtypes.client

            memory = comtypes.client.CreateObject("SAPI.SpMemoryStream")
            memory.Format.Type = 26  # SAFT24kHz16BitMono
            self._apply_sapi_rate(sapi)
            previous, previous_voice = sapi.AudioOutputStream, sapi.Voice if voice_token is not None else None
            sapi.AudioOutputStream = memory
            if voice_token is not None:
                sapi.Voice = voice_token
            try:
                sapi.Speak(text, 0)
            finally:
                sapi.AudioOutputStream = previous
                if voice_token is not None:
                    sapi.Voice = previous_voice
            pcm = bytes(memory.GetData())
        except Exception as exc:
            log.debug("[voice] couldn't render the offline voice to memory: %s", exc)
            return False
        if not pcm:
            return False
        effect = getattr(getattr(self, "_style_now", None), "effect", None)
        if effect:  # a character's effect on the offline voice too
            try:
                import numpy as np

                from jarvis import voice_fx

                pcm = voice_fx.apply(np.frombuffer(pcm, dtype=np.int16), 24000, effect).tobytes()
            except Exception as exc:
                log.debug("[voice] couldn't apply %s: %s", effect, exc)
        self._player.play_pcm(pcm, 24000, self._stop_event(), self._control, text, source=source)
        return True

    def _style(self):
        """The mimicry style for the next reply (jarvis.mimicry.VoiceStyle), or None for the normal voice."""
        found = getattr(self, "style", None)
        try:
            return found() if callable(found) else found
        except Exception:
            log.debug("[voice] couldn't read the voice style", exc_info=True)
            return None

    def _prosody(self):
        """Jarvis's emotion right now (jarvis.emotion.Prosody), or a character's voice instead; or None."""
        style = self._style()
        if style is not None and getattr(style, "prosody", None) is not None and not style.prosody.plain:
            return style.prosody
        found = getattr(self, "prosody", None)
        try:
            found = found() if callable(found) else found
        except Exception:
            return None
        return None if found is None or getattr(found, "plain", True) else found

    def _rate_delta(self):
        """The mood's rate change plus the emotion's (percent)."""
        delta = getattr(self, "rate_delta", 0)
        try:
            delta = int(delta() if callable(delta) else delta or 0)
        except Exception:
            delta = 0
        feel = self._prosody()
        return delta + (feel.rate if feel is not None else 0)

    def _synthesise(self, part, style=None):
        """Start downloading this sentence's audio now, so it's ready when its turn comes (None: offline voice).
        style: a character's effect is applied to the audio; your own voice is used if that line is ready."""
        from jarvis import tts

        neural = getattr(self, "_neural", None)
        if neural is None or not neural.available:
            return None
        text = getattr(part, "text", part)
        voice = tts.hindi_voice() if getattr(part, "lang", "en") == "hi" else neural.voice
        if style is not None and getattr(style, "own_voice", False):
            mine = self._own_voice_audio(text, voice, neural)
            if mine is not None:
                return mine
        effect = getattr(style, "effect", None) if style is not None else None
        if effect:
            plain = self._synthesise(part)
            if plain is None:
                return None
            return self._synth_pool.submit(self._with_effect, plain, effect)
        try:
            delta = self._rate_delta()
            feel = self._prosody()
            if feel is not None and (feel.pitch or feel.volume):  # the emotion's pitch and loudness (subtle)
                return self._synth_pool.submit(neural.synth, text, None, delta, voice, pitch=feel.pitch,
                                               volume=feel.volume)
            if voice != neural.voice:
                return self._synth_pool.submit(neural.synth, text, None, delta, voice)
            if delta:
                return self._synth_pool.submit(neural.synth, text, None, delta)
            return self._synth_pool.submit(neural.synth, text)
        except RuntimeError:  # pool shut down
            return None

    def _with_effect(self, audio, effect):
        """The sentence's mp3 (a Future) -> ("pcm", samples, 24000) with the character's effect (jarvis.voice_fx)."""
        from jarvis import tts, voice_fx

        mp3 = audio.result(timeout=self._wait_for())
        return "pcm", voice_fx.apply(tts.decode(mp3, 24000), 24000, effect), 24000

    def _own_voice_audio(self, text, voice, neural):
        """Your own voice for this line (jarvis.my_voice): a Future with ("pcm", samples, rate) if it's ready (made
        ahead), else None (the normal voice says it, and a short line is made in the background for next time)."""
        from concurrent.futures import Future

        try:
            from jarvis import my_voice

            found = my_voice.cached(text, voice)
            if found is not None:
                done = Future()
                done.set_result(("pcm", found[0], found[1]))
                return done
            if my_voice.live_ok(text):  # a fast PC: made on the spot
                return self._synth_pool.submit(lambda: ("pcm", *my_voice.render(text, neural, voice, threads=2)))
            my_voice.queue_line(text, neural, busy=self._busy)
        except Exception as exc:
            log.debug("[voice] my voice isn't available for this line: %s", exc)
        return None

    # ---------------------------------------------------------------- sounds and songs
    def sound(self, kind):
        """A small human sound before a reply (jarvis.emotion): a soft sigh (made here), or a short laugh / "arre!"
        in the voice of the reply's language."""
        from jarvis import emotion, language, sounds

        if kind == "sigh":
            log.info(f"{config.ASSISTANT_NAME}: (sigh)")
            return self.play_clip(sounds.sigh(), sounds.RATE, "(sigh)", wait=False)
        texts = emotion.SOUND_TEXT.get(kind)
        if texts:
            self.speak(texts["hi" if language.lean() == "hi" else "en"], wait=False)
            return True
        return False

    def play_clip(self, samples, rate=24000, text="", wait=True, level=False):
        """Play 16-bit mono samples (a sound, a sung line) in turn with the speech, through the same player, so the
        echo canceller knows it and the user can still interrupt ("ruk"). level: bring it to the voices' level.
        False if there's no speaker output (text mode without audio, muted, or interrupted)."""
        if self.mute or not self._tts_ok or self._hushed or getattr(self, "_player", None) is None:
            return False
        from jarvis.devanagari import Part

        self._spoke = True
        done = self._ticket()
        self._clips[done] = (samples, rate, level)
        self._queue.put((Part(text or "(sound)", "clip"), done))
        if wait:
            done.wait(timeout=10 + len(samples) / max(rate, 1) * 2)
        return True

    def _play_clip(self, done, part):
        samples, rate, level = self._clips.pop(done, (None, 0, False))
        stop = self._stop_event()
        if samples is None or stop.is_set():
            return
        import numpy as np

        pcm = np.asarray(samples, dtype=np.int16).tobytes()
        self._player.play_pcm(pcm, rate, stop, self._control, part.text, source="clip", even=level)

    def _apply_sapi_rate(self, sapi):
        try:  # the mood's speaking rate: SAPI's Rate is -10..10, roughly 10 % per step
            base = getattr(self, "_sapi_rate", None)
            if base is None:
                base = self._sapi_rate = int(sapi.Rate)
            sapi.Rate = max(-10, min(10, base + round(self._rate_delta() / 10)))
        except Exception:
            pass

    def _speak_sapi(self, sapi, text):
        self._apply_sapi_rate(sapi)
        sapi.Speak(text, 1)  # SVSFlagsAsync
        while not sapi.WaitUntilDone(30):
            if self._stop_event().is_set():
                sapi.Speak("", 3)  # SVSFPurgeBeforeSpeak | async: stop right now
                break

    @staticmethod
    def _select_voice(engine):
        """VOICE_NAME if installed, else a voice of the assistant's gender (Jarvis is male: David, not Zira)."""
        from jarvis import persona

        voices = engine.getProperty("voices") or []
        if not voices:
            return
        wanted = config.VOICE_NAME.lower()
        chosen = next((v for v in voices if wanted and wanted in (v.name or "").lower()), None)
        if chosen is None:
            female = persona.voice_is_female()

            def is_male(v):
                gender = str(getattr(v, "gender", "") or "").lower()
                if gender in ("male", "female"):
                    return gender == "male"
                return any(name in (v.name or "").lower() for name in persona.MALE_VOICES)

            chosen = next((v for v in voices if is_male(v) != female), voices[0])
        engine.setProperty("voice", chosen.id)

    def speak(self, text, wait=True):
        """Say `text`: each sentence by the voice for its language (mostly Hindi: the Hindi voice, from Devanagari;
        mostly English: the English voice). The screen shows Hindi in Devanagari, or Roman (DISPLAY_SCRIPT)."""
        from jarvis import devanagari, language

        log.info(f"{config.ASSISTANT_NAME}: {devanagari.display(text, language.display_script())}")
        self._spoke = True
        if getattr(self, "_listening", False):  # the mic is open for a phrase right now: its echo isn't a command
            self._said_while_listening = (getattr(self, "_said_while_listening", None) or [])[-8:] + [text]
        if not self._tts_ok or self._hushed:
            return
        last = None
        style = self._style()
        for part in devanagari.plan(text, language.lean()):
            done = self._ticket()
            audio = self._synthesise(part, style) if style is not None else self._synthesise(part)
            if audio is not None:
                self._pending[done] = audio
            if style is not None:
                self.__dict__.setdefault("_styles", {})[done] = style
            self._queue.put((part, done))
            last = done
        if wait and last is not None:
            started = time.perf_counter()
            last.wait(timeout=120)
            timing.add("tts", time.perf_counter() - started)

    def _ticket(self):
        """The "done" event of something about to be queued, with the stop event that applies to it."""
        if self._stop_speech.is_set():  # the last reply was stopped: that stays so, even while its last sentence
            self._stop_speech = threading.Event()  # is still on its way out
        done = threading.Event()
        done.stop = self._stop_speech
        return done

    def _stop_event(self):
        """The stop event of the sentence playing now."""
        return getattr(self, "_stop_now", None) or self._stop_speech

    def _audio_or_stop(self, audio, stop):
        """The sentence's audio, or None as soon as it's stopped (the voice service can take seconds to answer)."""
        end = time.monotonic() + self._wait_for()
        while not stop.is_set():
            left = end - time.monotonic()
            if audio.done() or left <= 0:
                return audio.result(timeout=0)
            try:
                return audio.result(timeout=min(0.05, left))
            except TimeoutError:
                continue
        return None

    def was_played(self, text):
        """Was every sentence of `text` spoken in full (since the last listen)?"""
        from jarvis import devanagari, language

        parts = [p.text for p in devanagari.plan(text, language.lean())]
        return bool(parts) and all(p in self._played for p in parts)

    def tts_stats(self):
        """'12 requests, 1 timed out (8%), ...' for the neural voice this hour, or ''."""
        stats = getattr(getattr(self, "_neural", None), "stats", None)
        return stats.summary() if stats is not None else ""

    def wait_idle(self):
        """Wait until everything queued with speak(wait=False) has been spoken."""
        if not self._tts_ok or self._hushed:
            return
        done = threading.Event()
        started = time.perf_counter()
        done.stop = self._stop_speech
        self._queue.put(("", done))
        done.wait(timeout=120)
        timing.add("tts", time.perf_counter() - started)

    def stop_speaking(self, interrupted=False):
        """Barge-in: stop talking now and skip whatever else this reply was going to say.
        interrupted: the user spoke over it (the chat history notes the reply was cut off)."""
        self._hushed = True
        if interrupted:
            self.interrupted = True
        self._stop_speech.set()
        control = getattr(self, "_control", None)
        if control is not None:
            control.pause.clear()  # a paused sentence ends now instead of resuming
        while True:
            try:
                _, done = self._queue.get_nowait()
            except queue.Empty:
                break
            self._pending.pop(done, None)
            getattr(self, "_styles", {}).pop(done, None)
            done.set()
        tell = getattr(self, "on_interrupt", None)
        if interrupted and tell is not None:
            tell()  # the turn behind this reply stops too: its AI request, its search, its next step

    def cancel_wait(self):
        """Stop waiting for the wake word (hotkey pressed): the next listen() records straight away."""
        self._cancel_wait.set()

    def hold_to_talk(self, down):
        """The mic button is held down / let go."""
        self._hold_until = time.monotonic() + 60 if down else 0.0

    def holding(self):
        return time.monotonic() < getattr(self, "_hold_until", 0.0)

    def abort_listen(self):
        """Drop the phrase being recorded, if any."""
        self._hold_until = 0.0
        if getattr(self, "recording", False):
            self._abort.set()

    def _take_pending(self):
        """What to handle next instead of listening: said over the reply, or picked in the chat window."""
        if not getattr(self, "pending_command", None):
            return None
        text, self.pending_command = self.pending_command, None
        self._cancel_wait.clear()
        self._spoke = False
        log.info(f"You said: {text}")
        timing.begin()
        return text.strip().lower()

    # ---------------------------------------------------------------- full duplex (jarvis.duplex)
    def is_speaking(self):
        return self._playing.is_set() or self._busy()

    def pause_speaking(self):
        """Hold the sentence where it is (a voice was heard: is it an interruption?)."""
        if self._control is not None:
            self._control.pause.set()

    def resume_speaking(self):
        if self._control is not None:
            self._control.pause.clear()

    def _own_voice(self, heard):
        """Is `heard` something Jarvis was asked to say while this listen was already open (a reply to a typed
        message, a reminder)? A voice turn's own reply was queued before the listen: never counted here."""
        said = list(getattr(self, "_said_while_listening", None) or [])
        if not said:
            return False
        from jarvis import duplex

        return duplex.self_voice(heard, said) or duplex.echo_words(heard, said)

    def spoken_texts(self):
        """What this reply has said so far, the current sentence included (the self-voice guard compares with it)."""
        return self._played[-4:] + ([self._current] if self._current else [])

    def reply_cut(self):
        """(the sentences heard in full, the one cut off) for the reply just spoken."""
        return list(self._played), (self._current if self.interrupted else "")

    def transcribe(self, pcm):
        """What was said over Jarvis (the barge-in watcher)."""
        if not self.stt or not pcm:
            return ""
        text = (self.stt.transcribe(pcm, self.language) or "").strip()
        if not text and not str(self.language or "").lower().startswith("hi"):
            # live: a lone "ruk" came back empty from English recognition once in two. Ask again in Hindi, but only a
            # stop word counts: anything else could be its own voice, written in Devanagari the echo guard can't match
            from jarvis import duplex

            again = (self.stt.transcribe(pcm, "hi-IN") or "").strip()
            if duplex.is_stop(again):
                return again
        return text

    def _setup_duplex(self):
        """Barge-in: echo processing on the mic (the canceller loads in the background) and a controllable player."""
        if not getattr(config, "BARGE_IN", True) or self.mic is None or self.mute:
            return
        from jarvis import duplex, tts

        reference = duplex.Reference()
        self.duplex = duplex.Processor(reference)
        self._control = tts.Control(reference, on_switch=self._voice_switched)
        self.mic.processor = self.duplex
        self.voice_level = duplex.VoiceLevel(config.LOCAL_DIR / "voice_level.json")
        self.voice_level.use_device(getattr(self.mic, "device_name", "") or "")

        def load():
            self.duplex.canceller = duplex.make_canceller()

        threading.Thread(target=load, name="aec-load", daemon=True).start()

    def _voice_switched(self, previous, new):
        """The neural voice gave way to the offline one, or came back: how loud its echo is must be measured again
        before a voice counts as the user's (live 2026-12-09: a false barge-in right after the fallback)."""
        if self.duplex is not None and previous.split("-")[0] != new.split("-")[0]:
            log.info("[duplex] %s -> %s: measuring the echo level again", previous, new)
            self.duplex.voice_changed()

    def begin_reply(self):
        """A command was heard: from now until the next listen the user can talk over Jarvis, or while it thinks."""
        self._in_reply = True
        self._watch(hold=True)
        neural = getattr(self, "_neural", None)
        warm = getattr(neural, "warm", None)
        if warm is not None:
            warm()  # the reply's first sentence shouldn't wait for a fresh connection

    def end_reply(self):
        """The command has been handled (what it queued to say may still be playing)."""
        self._in_reply = False

    def reply_pending(self):
        """Is Jarvis still working on, or saying, its reply?"""
        return bool(getattr(self, "_in_reply", False)) or self.is_speaking()

    def _watch(self, hold=False):
        """Start the barge-in watcher (if it isn't running). hold: for the whole turn, not just while speaking."""
        if self.duplex is None or self.detector is None or self.mic is None or self.text_mode:
            return
        from jarvis import duplex, stop_listener

        if stop_listener.ACTIVE.is_set() and not hold:  # a long action's "Hey Jarvis, ruk" listener has the mic
            return
        old = self._watcher
        if old is not None and old.is_alive():
            old.hold = old.hold or hold
            return
        carry = old.stop() if old is not None else []
        self._watcher = duplex.Watcher(self, self.mic, self.detector, self.duplex, hold=hold)
        self._watcher.typeahead = carry
        self._watched = True
        self._watcher.start()

    def _release_watcher(self):
        """Stop watching (we're about to listen): the frames to start the next phrase with, and what an interruption
        said, if there was one."""
        watcher, self._watcher = self._watcher, None
        if watcher is None:
            return []
        carry = watcher.stop()
        hit = watcher.result
        if hit is not None:
            self.last_interruption = hit
            serious = getattr(self, "stop_is_command", None)
            if hit.kind == "command" or (hit.kind == "stop" and hit.text and callable(serious) and serious()):
                self.pending_command = hit.text
            return []
        return carry

    # ---------------------------------------------------------------- microphone setup
    def _init_audio(self):
        from jarvis import audio, stt

        try:
            self.mic = audio.MicStream(on_state=self._on_mic_state, on_change=self._on_mic_change)
        except Exception as exc:
            log.warning(f"[voice] Couldn't open the 16 kHz microphone stream ({exc}); trying the basic one.")
            self._init_legacy_microphone()
            if self.text_mode:
                return
        else:
            # Load the wake model in the background first, so it overlaps calibration, TTS start-up and the greeting
            if config.WAKE_WORD_ENABLED:
                threading.Thread(target=self._load_wake, name="wake-load", daemon=True).start()
            else:
                self._wake_failed = True
            self.detector = audio.SpeechDetector()
            self.calibrate()
            self._setup_duplex()
        self.stt = stt.make(language=self._language)

    def _on_mic_state(self, state):
        self.mic_state = state

    def _on_mic_change(self, info):
        """A mic was opened (at startup, or another one after a plug / unplug) and its first second measured (on the
        mic reader thread). Everything tuned to the old mic is redone for this one: the speech threshold from its own
        room level, the user's voice level from this mic's own profile, the echo canceller and barge-in levels.

        Live (2026-12-24): earphones unplugged -> laptop mic; the speech threshold was still the earphones' (a quiet
        close-talk mic), the laptop mic was opened at 16 kHz and lost audio in gaps, and four phrases in a row came
        back without words."""
        detector = getattr(self, "detector", None)
        before = detector.threshold if detector is not None else None
        after = (detector.set_room(info.median, info.p90) if detector is not None and info.median is not None
                 else before)
        level = getattr(self, "voice_level", None)
        learned = level.use_device(info.name) if level is not None else None
        processor = getattr(self, "duplex", None)
        if processor is not None and not info.first:
            processor.device_changed()
        wake = getattr(self, "wake", None)
        if wake is not None and not info.first:
            try:
                wake.reset()
            except Exception:
                pass
        if not info.first:
            self._mic_changed_at = time.monotonic()
        self._apply_mic_wake(info.name)
        log.info("[audio] %s %s: %d Hz -> 16 kHz, %d ch; room level %s median / %s p90; speech threshold %s -> %s; "
                 "your voice level on this mic: %s", "mic in use:" if info.first else "mic changed to", info.name,
                 info.rate, info.channels, _num(info.median), _num(info.p90), _num(before), _num(after),
                 f"{learned:.1f} dB" if learned is not None else "not learned yet (any voice counts)")

    def _load_wake(self):
        from jarvis import audio

        try:
            self.wake = audio.WakeWord()
            log.info("[wake] Offline wake word ready: say \"Hey Jarvis\".")
            self._apply_mic_wake(getattr(self.mic, "device_name", "") or "")
        except Exception as exc:
            self._wake_failed = True
            log.warning(f"[wake] openWakeWord unavailable ({exc}); using the spoken wake word through speech "
                        "recognition instead.")
        finally:
            self._wake_ready.set()

    def _init_legacy_microphone(self):
        """SpeechRecognition's microphone, opened ONCE, with fast end-of-phrase settings."""
        try:
            import speech_recognition as sr

            self.recognizer = sr.Recognizer()
            from jarvis.audio import input_device_index

            microphone = sr.Microphone(device_index=input_device_index())
            self._legacy_source = microphone.__enter__()  # keep it open for the whole session
            self.recognizer.adjust_for_ambient_noise(self._legacy_source, duration=CALIBRATE_SECONDS)
            self._apply_legacy_settings()
        except Exception as exc:
            log.warning(f"[voice] No microphone available ({exc}). Switching to text mode.")
            self.text_mode = True
            self._legacy_source = None

    def _apply_legacy_settings(self):
        r = self.recognizer
        r.dynamic_energy_threshold = False
        r.energy_threshold = r.energy_threshold * 1.3
        r.pause_threshold = 0.5
        r.non_speaking_duration = 0.3

    def calibrate(self, seconds=CALIBRATE_SECONDS):
        """Measure the room's background level (about half a second). Returns the new threshold."""
        if self.detector is not None and self.mic is not None:
            self.mic.flush()
            frames = [self.mic.read() for _ in range(int(seconds * 1000 / 20))]
            return self.detector.calibrate(frames)
        if self.recognizer is not None and self._legacy_source is not None:
            self.recognizer.adjust_for_ambient_noise(self._legacy_source, duration=CALIBRATE_SECONDS)
            self._apply_legacy_settings()
            return self.recognizer.energy_threshold
        return None

    @property
    def offline_wake(self):
        """True if the offline wake word is (or is about to be) available."""
        return self.mic is not None and not self._wake_failed

    # ---------------------------------------------------------------- listening
    def listen(self, timeout=None, phrase_time_limit=None, wake=False, short_answer=False):
        self.last_wake = False
        if self.text_mode:
            try:
                text = input("You: ").strip().lower()
            except EOFError:
                return "exit"
            timing.begin()
            return text
        self._hushed = False
        carry = self._release_watcher() if getattr(self, "_watcher", None) is not None else []
        watched, self._watched = getattr(self, "_watched", False), False
        self._played, self._current, self.interrupted = [], "", False
        pending = self._take_pending()  # the user talked over the reply: that's what comes next
        if pending:
            return pending
        if self.mic is None:
            return self._listen_legacy(timeout, phrase_time_limit)

        from jarvis import audio

        if self._spoke and not watched:
            # don't transcribe our own reply. When Jarvis hasn't spoken, nothing of its own is waiting, only the user:
            # live, a flush every second dropped whatever audio was waiting (49 -> 38 frames/s), "Hey Jarvis"
            # included, and in a conversation the start of a sentence said while the last one was being transcribed.
            # With barge-in on, the watcher already took the audio played over (cleaned): nothing to throw away, and
            # whatever was said while a skill was busy is still there to be heard.
            self.mic.flush()
        if wake:
            carry = []
        self._spoke = False
        self._said_while_listening, self._listening = [], True  # from here on the mic is open (wake word too)
        if wake and self._wait_for_wake():
            self.last_wake = True
            if self._second_chance_text:  # a near-miss that turned out to be "Hey Jarvis ...": already transcribed
                text, self._second_chance_text = self._second_chance_text, None
                self._listening = False
                return text
        elif wake and not self._cancel_wait.is_set() and not self._wake_failed:
            self._listening = False
            return ""  # no wake word yet: let the main loop check its flags
        pending = self._take_pending()  # picked in the chat window while this was waiting for the wake word
        if pending:
            self._listening = False
            return pending
        forced = self._cancel_wait.is_set() or self.holding()  # the hotkey or the mic button: certainly the user
        self._cancel_wait.clear()
        abort = self.__dict__.setdefault("_abort", threading.Event())
        abort.clear()
        if not self.last_wake:
            timing.begin()
        from jarvis import live_transcript

        live = live_transcript.start(self, sure=self.last_wake or forced)
        extra = {"on_frame": live.frame} if live is not None else {}
        if getattr(self, "live", None) is not None:  # the chat window can hold the mic button down
            extra["hold"] = self.holding
        self.recording = True
        try:
            pcm = audio.record_phrase(self.mic.read, self.detector, timeout=timeout, phrase_limit=phrase_time_limit,
                                      should_stop=lambda: self._cancel_wait.is_set() or abort.is_set(), carry=carry,
                                      short_answer=short_answer, **extra)
        finally:
            self.recording = self._listening = False
            if live is not None:
                live.stop()
        if abort.is_set():
            return ""
        if not pcm:
            log.debug("[listen] nothing heard (%s)", "after the wake word" if self.last_wake else "no speech")
        if not pcm:
            return ""
        level = getattr(self, "voice_level", None)
        if level is not None and not self.last_wake and not forced:
            from jarvis import duplex

            if not level.phrase_near(pcm, self.detector.threshold, duplex.NEAR_MARGIN_DB[duplex.sensitivity()]):
                # follow-up window: someone further away (another person, the TV), not the user. Nothing sent.
                log.info("[listen] a voice much quieter than yours: not taken as a command")
                return ""
        self.last_tone = self._tone(pcm)
        self.last_shout = self._shouted()
        started = time.perf_counter()
        text = self.stt.transcribe(pcm, self.language) if self.stt else ""
        timing.add("stt", time.perf_counter() - started)
        if text and self._own_voice(text):
            # Jarvis spoke while this listen was open (a reply to a typed message, a reminder): what the echo
            # canceller left of it came back through the mic. Not a command.
            log.info("[listen] heard my own voice (%s), not a command", text[:60])
            return ""
        if text:
            log.info(f"You said: {text}")
            self._unclear, self._unclear_said = 0, False
            level = getattr(self, "voice_level", None)
            if level is not None and self.last_wake:  # after "Hey Jarvis" it's certainly the user, at their usual spot
                level.learn(pcm, self.detector.threshold)
        else:  # diagnosis: these used to leave no trace at all
            log.info("[listen] heard %.1f s of speech but couldn't make out words", len(pcm) / 32000)
            self._unclear_phrase()
        return text.strip().lower()

    def _unclear_phrase(self):
        """Another phrase with no words. UNCLEAR_STREAK in a row: something about the mic is off (it changed, the
        room got louder): re-measure the room for a second and tell the user once, then let them speak again."""
        self._unclear = getattr(self, "_unclear", 0) + 1
        if self._unclear < UNCLEAR_STREAK or self.detector is None or self.mic is None:
            return
        self._unclear = 0
        changed = getattr(self, "_mic_changed_at", None)
        recent = changed is not None and time.monotonic() - changed < MIC_CHANGE_RECENT
        say = not getattr(self, "_unclear_said", False) and not self.mute
        log.warning("[listen] %d phrases in a row without words%s: measuring the room again for %.0f s",
                    UNCLEAR_STREAK, " since the mic changed" if recent else "", RECALIBRATE_SECONDS)
        first, then = (None, None)
        if say:
            from jarvis import language

            first, then = UNCLEAR_LINES["changed" if recent else "same"]["hi" if language.lean() == "hi" else "en"]
            self._unclear_said = True
            self.speak(first, wait=True)
        before = self.detector.threshold
        processor = getattr(self, "duplex", None)
        if processor is not None:
            processor.voice_changed()  # the echo level is learned afresh too
        after = self.calibrate(RECALIBRATE_SECONDS)
        mic = getattr(self.mic, "device_name", "") or "the mic"
        log.info("[audio] recalibrated on %s: speech threshold %s -> %s", mic, _num(before), _num(after))
        if then:
            self.speak(then, wait=True)
            self._spoke = True

    @staticmethod
    def _tone(pcm):
        """A guess from the voice tone (tired / sad / stressed / excited) against the user's own baseline, or None.
        Measured here, on this PC, in a few milliseconds; the clip's numbers are never stored."""
        try:
            import numpy as np

            from jarvis import prosody

            return prosody.from_audio(np.frombuffer(pcm, dtype=np.int16), 16000)
        except Exception:
            return None

    @staticmethod
    def _shouted():
        """Was the clip just measured by _tone shouted (jarvis.prosody)?"""
        try:
            from jarvis import prosody

            return bool(prosody.LAST.get("shout"))
        except Exception:
            return False

    def _wait_for_wake(self):
        """Feed the stream to the wake word model for up to WAKE_POLL_SECONDS. True when it fires."""
        if not self._wake_ready.wait(timeout=10) or self.wake is None:
            return False
        deadline = time.monotonic() + WAKE_POLL_SECONDS
        while time.monotonic() < deadline:
            if self._cancel_wait.is_set():
                return False
            frame = self.mic.read()
            self._recent.append(frame)
            self.detector.is_speech(frame)  # tracks quiet levels for idle recalibration
            fired = self.wake.feed(frame)
            self._watch_room(frame, fired)
            if fired == "confirm":  # the personal model heard it, the base model barely did: plain "Jarvis"?
                self._near["peak"] = 0.0
                text = self._second_chance("your voice model heard it; checking the words", kind="confirm")
                if text:
                    self._second_chance_text = text
                    timing.begin()
                    timing.mark("wake")
                    beep()
                    return True
                continue
            if fired:
                self._near["peak"] = 0.0
                self._woke()
                timing.begin()
                timing.mark("wake")
                beep()
                self.mic.flush()  # drop the beep itself
                return True
            if self._near_miss_over():
                text = self._second_chance("near miss", kind="near")
                if text:
                    self._second_chance_text = text
                    timing.begin()
                    timing.mark("wake")
                    beep()
                    return True
        self.detector.maybe_recalibrate()
        reload = getattr(self.wake, "maybe_reload", None)
        if reload:
            reload()  # a model trained in the Settings window takes effect without a restart
        return False

    def _near_miss_over(self):
        """True once a score just under the threshold (in the WAKE_NEAR_BAND below it) has come and gone; it's
        logged. Not while the personal model's detection waits for the base model (that's a detection, not a miss:
        live, a 0.98 was logged as a near miss)."""
        from jarvis import wake_checks

        score = getattr(self.wake, "last_score", 0.0)
        sensitivity = getattr(self.wake, "sensitivity", 1.0)
        floor = wake_checks.near_floor(sensitivity)
        if floor is None:
            return False  # second chances switched off (WAKE_NEAR_MISS=0): nothing is ever transcribed
        if getattr(self.wake, "pending", False):
            self._near["peak"] = 0.0
            return False
        if floor <= score < sensitivity:
            self._near["peak"] = max(self._near["peak"], score)
            self._near["at"] = time.monotonic()
            return False
        if self._near["peak"] and time.monotonic() - self._near["at"] > NEAR_MISS_SETTLE:
            log.info("[wake] near miss: score %.2f (needs %.2f)", self._near["peak"], self.wake.sensitivity)
            self._near["peak"] = 0.0
            return True
        return False

    def _count_clip_check(self, why):
        """How often a clip goes to speech recognition for a wake-word check (logged; shown in the heartbeat)."""
        today = time.strftime("%Y-%m-%d")
        if self.clip_checks.get("day") != today:
            self.clip_checks = {"day": today, "count": 0}
        self.clip_checks["count"] += 1
        log.info("[wake] %s: sending a short clip for transcription (#%d today)", why, self.clip_checks["count"])

    def _second_chance(self, why="near miss", kind="near"):
        """A near-miss (or a plain "Jarvis" only the personal model caught) might still be the wake word: transcribe
        the last 1.5 s plus what follows, and accept it only if it starts with "Jarvis" or "Hey Jarvis". Returns the
        transcript, or None. Only these moments are ever transcribed, and only when they hold real speech (and, for
        near-misses, within the 10-minute cap and not while backing off: jarvis.wake_checks)."""
        if self.stt is None:
            return None
        from jarvis import audio, wake_checks

        checks = self._checks()
        strict = kind == "near" or checks.strict()
        floor = (wake_checks.voice_floor(self.detector, getattr(self, "voice_level", None)) if strict
                 else audio.MIN_ENERGY)
        voiced = wake_checks.voiced_seconds(list(self._recent), self.detector, floor)
        if strict and kind != "near" and voiced < wake_checks.MIN_VOICED_SECONDS:
            voiced = 0.0  # held to the near-miss test for now: not enough clear speech at the user's level
        ok, reason = checks.allow(kind, voiced)
        if not ok:
            log.info("[wake] %s not checked (%s; %.2f s of speech over %.0f)", why, reason, voiced, floor)
            return None
        checks.record(kind)
        self._count_clip_check(why)

        preroll = b"".join(self._recent)
        rest = audio.record_phrase(self.mic.read, self.detector, timeout=1.0, phrase_limit=6)
        try:
            text = (self.stt.transcribe(preroll + rest, self.language) or "").strip()
        except Exception as exc:
            log.info("[wake] couldn't check the near miss: %s", exc)
            return None
        if WAKE_START.match(text):
            log.info("[wake] the near miss was the wake word: %r", text)
            checks.result(kind, True)
            self._woke()
            return text.lower()
        words = len(text.split())
        log.info("[wake] the near miss wasn't the wake word (%s)", f"{words} words" if words else "no words")
        checks.result(kind, False)
        return None

    def _checks(self):
        checks = getattr(self, "wake_checks", None)
        if checks is None:
            from jarvis import wake_checks

            checks = self.wake_checks = wake_checks.Checks()
        return checks

    def _woke(self):
        """The wake word was heard: the near-miss back-off ends, and its windows aren't counted as the room."""
        self._checks().woke()
        cal = getattr(self, "_wake_cal", None)
        if cal is not None:
            cal.collector.woke(getattr(self.mic, "device_name", "") or "")

    # ---------------------------------------------------------------- the personal model's threshold per mic
    def _calibration(self):
        if getattr(self, "_wake_cal", None) is None:
            from jarvis import wake_mic

            self._wake_cal = wake_mic.MicCalibration(self._mic_wake_result)
        return self._wake_cal

    def _apply_mic_wake(self, device):
        """The mic in use changed (or the wake word loaded): its own threshold, when it has been calibrated for the
        current personal model; else the trained one until it is."""
        wake = getattr(self, "wake", None)
        if wake is None:
            return
        use = getattr(wake, "use_mic", None)
        if use is not None:
            try:
                if use(device):
                    log.info("[wake] %s has a personal model of its own: %s", device, wake.model_name)
            except Exception:
                log.debug("couldn't switch the wake model", exc_info=True)
        if getattr(wake, "verifier", None) is None or not hasattr(wake, "set_mic_threshold"):
            return
        try:
            entry = self._calibration().stored(device)
        except Exception:
            log.debug("couldn't read the mic thresholds", exc_info=True)
            entry = None
        wake.set_mic_threshold(entry["threshold"] if entry else None)
        if entry:
            log.info("[wake] threshold for %s: %.2f (calibrated on this mic, margin %.2f over its room)", device,
                     entry["threshold"], entry.get("margin", 0.0))
        else:
            log.info("[wake] threshold for %s: %.2f as trained, until this mic's room has been measured (2 min)",
                     device, wake.sensitivity)

    def _mic_wake_result(self, device, result):
        wake = getattr(self, "wake", None)
        if wake is not None and device == (getattr(self.mic, "device_name", "") or ""):
            wake.set_mic_threshold(result["threshold"])

    def _voice(self, frame):
        vad = getattr(self.detector, "vad", None)
        if vad is None:
            return False
        try:
            from jarvis import audio

            return bool(vad.is_speech(frame, audio.RATE))
        except Exception:
            return False

    def _watch_room(self, frame, fired):
        """While waiting for the wake word: the verifier's score of every 80 ms window and the quiet audio, per mic,
        for that mic's threshold. Nothing is kept on disk but the resulting numbers."""
        wake = self.wake
        if fired or getattr(wake, "verifier", None) is None or self.mic is None:
            return
        chunks = getattr(wake, "chunks", None)
        if chunks is None or chunks == getattr(self, "_wake_chunk", 0):
            return
        self._wake_chunk = chunks
        from jarvis import audio

        device = getattr(self.mic, "device_name", "") or ""
        cal = self._calibration()
        if device in cal.done:
            return
        cal.collector.add_score(device, getattr(wake, "last_score", 0.0))
        if audio.rms(frame) < getattr(self.detector, "plain", self.detector.threshold) and not self._voice(frame):
            cal.collector.add_quiet(device, frame)  # the room itself (no talk, no music): to mix the clips with
        level = getattr(self, "voice_level", None)
        cal.maybe_start(device, level.level_db if level is not None else None)

    def count_wake_hits(self, expected=10, seconds=60.0, on_hit=None):
        """"Test wake word 10 times": count separate detections while the user says it `expected` times. A plain
        "Jarvis" the personal model caught counts once the transcript confirms it. Stops 4 s after the last
        expected hit. Returns {"hits", "confirmed", "near"} (None without the offline wake word)."""
        if not self._wake_ready.wait(timeout=10) or self.wake is None or self.mic is None:
            return None
        self.mic.flush()
        result, started, done_at = {"hits": 0, "confirmed": 0, "near": 0}, time.monotonic(), None
        while time.monotonic() - started < seconds and (done_at is None or time.monotonic() < done_at):
            frame = self.mic.read()
            self._recent.append(frame)
            fired = self.wake.feed(frame)
            if fired == "confirm":
                if self._second_chance("counting: checking the words", kind="confirm"):
                    result["hits"] += 1
                    result["confirmed"] += 1
            elif fired:
                result["hits"] += 1
            elif self._near_miss_over():
                result["near"] += 1
                continue
            else:
                continue
            log.info("[wake count] %d of %d (score %.2f)", result["hits"], expected, self.wake.last_score)
            if on_hit:
                on_hit(result["hits"])
            if result["hits"] >= expected and done_at is None:
                done_at = time.monotonic() + 4
        self.wake.reset()
        return result

    def wake_scores(self, seconds=10.0, on_score=None):
        """"Test wake word": feed the mic to the model for `seconds`, calling on_score(second, peak) every half
        second. Returns the highest score seen (None if the offline wake word isn't available)."""
        if not self._wake_ready.wait(timeout=10) or self.wake is None or self.mic is None:
            return None
        self.mic.flush()
        best, window_peak, started = 0.0, 0.0, time.monotonic()
        next_report = started + 0.5
        while time.monotonic() - started < seconds:
            self.wake.feed(self.mic.read())
            score = getattr(self.wake, "last_score", 0.0)
            window_peak, best = max(window_peak, score), max(best, score)
            if time.monotonic() >= next_report:
                if on_score:
                    on_score(time.monotonic() - started, window_peak)
                window_peak, next_report = 0.0, next_report + 0.5
        self.wake.reset()
        return best

    def _listen_legacy(self, timeout, phrase_time_limit):
        if self._legacy_source is None:
            return ""
        import speech_recognition as sr

        timing.begin()
        try:
            audio = self.recognizer.listen(self._legacy_source, timeout=timeout or config.LISTEN_TIMEOUT,
                                           phrase_time_limit=phrase_time_limit or config.PHRASE_LIMIT)
        except sr.WaitTimeoutError:
            return ""
        except Exception as exc:
            log.warning(f"[voice] Microphone error: {exc}")
            return ""
        timing.mark("end")
        started = time.perf_counter()
        text = self.stt.transcribe(audio.get_raw_data(convert_rate=16000, convert_width=2), self.language) \
            if self.stt else ""
        timing.add("stt", time.perf_counter() - started)
        if text:
            log.info(f"You said: {text}")
        return text.strip().lower()

    def record_sample(self, seconds_limit=7.0):
        """Record one phrase and return 16 kHz PCM bytes (for 'record samples')."""
        if self.mic is None:
            return b""
        from jarvis import audio

        self.mic.flush()
        return audio.record_phrase(self.mic.read, self.detector, timeout=8, phrase_limit=seconds_limit)

    def record_user(self, seconds_limit=8.0, timeout=6.0):
        """One phrase from the user as 16 kHz PCM, for parrot mode: recorded live from the microphone, never
        transcribed here and never saved. b"" without a microphone (text mode, the chat window, the phone)."""
        if self.text_mode or self.mic is None or self.detector is None:
            return b""
        from jarvis import audio

        if getattr(self, "_watcher", None) is not None:
            self._release_watcher()
        self.pending_command = None  # parrot mode wants the audio, not a command said over the playback
        self._hushed = False
        self.mic.flush()  # not the playback that just ended
        self._spoke = False
        self._listening = True
        try:
            return audio.record_phrase(self.mic.read, self.detector, timeout=timeout, phrase_limit=seconds_limit,
                                       should_stop=self._cancel_wait.is_set)
        finally:
            self._listening = False

    def close(self):
        watcher = getattr(self, "_watcher", None)
        if watcher is not None:
            watcher.stop(timeout=0.5)
        if self.mic is not None and getattr(self, "duplex", None) is not None:
            self.duplex.enabled = False  # no echo processing while shutting down (the canceller goes away first)
            self.mic.processor = None
        if self._thread and self._tts_ok:
            self._queue.put(None)
            self._thread.join(timeout=5)
        if self.mic is not None:
            try:
                self.mic.close()
            except Exception:
                pass
