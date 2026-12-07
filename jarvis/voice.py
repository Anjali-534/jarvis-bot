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
        self._spoke = True            # Jarvis said something since the last listen: drop that audio first
        self.rate_delta = 0           # speaking-rate change for the mood (jarvis.mood sets a callable)
        self.last_tone = None         # the voice-tone guess for the last thing heard (jarvis.prosody), or None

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
            text, done = item
            audio = self._pending.pop(done, None)
            try:
                if self._stop_speech.is_set() or not text:  # "" is wait_idle()'s marker
                    continue
                if audio is not None and self._play_neural(audio):
                    continue
                if sapi is not None:
                    self._speak_sapi(sapi, text)
                elif engine is not None:  # not Windows SAPI: can't be interrupted mid-sentence
                    engine.say(text)
                    engine.runAndWait()
            except Exception as exc:
                log.warning(f"[voice] TTS error: {exc}")
            finally:
                done.set()

    def _play_neural(self, audio):
        """Play a sentence synthesised in the background. False if it failed (then the offline voice says it)."""
        try:
            mp3 = audio.result(timeout=config.TTS_TIMEOUT + 1)
        except Exception as exc:
            if self._neural is not None:
                self._neural.mark_down(str(exc)[:80] or exc.__class__.__name__)
            return False
        if self._stop_speech.is_set():
            return True
        started = time.perf_counter()
        self._player.play(mp3, self._stop_speech)
        log.debug("[voice] played %.1f s of neural speech", time.perf_counter() - started)
        return True

    def _rate_delta(self):
        delta = getattr(self, "rate_delta", 0)
        try:
            return int(delta() if callable(delta) else delta or 0)
        except Exception:
            return 0

    def _synthesise(self, text):
        """Start downloading this sentence's audio now, so it's ready when its turn comes (None: offline voice)."""
        neural = getattr(self, "_neural", None)
        if neural is None or not neural.available:
            return None
        try:
            delta = self._rate_delta()
            if delta:
                return self._synth_pool.submit(neural.synth, text, None, delta)
            return self._synth_pool.submit(neural.synth, text)
        except RuntimeError:  # pool shut down
            return None

    @property
    def _hindi_voice(self):
        neural = getattr(self, "_neural", None)
        return neural is not None and neural.available and neural.voice.lower().startswith("hi-")

    def _speak_sapi(self, sapi, text):
        try:  # the mood's speaking rate: SAPI's Rate is -10..10, roughly 10 % per step
            base = getattr(self, "_sapi_rate", None)
            if base is None:
                base = self._sapi_rate = int(sapi.Rate)
            sapi.Rate = max(-10, min(10, base + round(self._rate_delta() / 10)))
        except Exception:
            pass
        sapi.Speak(text, 1)  # SVSFlagsAsync
        while not sapi.WaitUntilDone(30):
            if self._stop_speech.is_set():
                sapi.Speak("", 3)  # SVSFPurgeBeforeSpeak | async: stop right now
                break

    @staticmethod
    def _select_voice(engine):
        voices = engine.getProperty("voices") or []
        if not voices:
            return
        wanted = config.VOICE_NAME.lower()
        chosen = next((v for v in voices if wanted and wanted in (v.name or "").lower()), None)
        if chosen is None:
            chosen = voices[1] if len(voices) > 1 else voices[0]
        engine.setProperty("voice", chosen.id)

    def speak(self, text, wait=True):
        log.info(f"{config.ASSISTANT_NAME}: {text}")
        self._spoke = True
        if not self._tts_ok or self._hushed:
            return
        self._stop_speech.clear()
        done = threading.Event()
        spoken = speakable(text, self._hindi_voice)
        audio = self._synthesise(spoken)
        if audio is not None:
            self._pending[done] = audio
        self._queue.put((spoken, done))
        if wait:
            started = time.perf_counter()
            done.wait(timeout=120)
            timing.add("tts", time.perf_counter() - started)

    def wait_idle(self):
        """Wait until everything queued with speak(wait=False) has been spoken."""
        if not self._tts_ok or self._hushed:
            return
        done = threading.Event()
        started = time.perf_counter()
        self._queue.put(("", done))
        done.wait(timeout=120)
        timing.add("tts", time.perf_counter() - started)

    def stop_speaking(self):
        """Barge-in: stop talking now and skip whatever else this reply was going to say."""
        self._hushed = True
        self._stop_speech.set()
        while True:
            try:
                _, done = self._queue.get_nowait()
            except queue.Empty:
                break
            self._pending.pop(done, None)
            done.set()

    def cancel_wait(self):
        """Stop waiting for the wake word (hotkey pressed): the next listen() records straight away."""
        self._cancel_wait.set()

    # ---------------------------------------------------------------- microphone setup
    def _init_audio(self):
        from jarvis import audio, stt

        try:
            self.mic = audio.MicStream(on_state=self._on_mic_state)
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
        self.stt = stt.make(language=self._language)

    def _on_mic_state(self, state):
        self.mic_state = state

    def _load_wake(self):
        from jarvis import audio

        try:
            self.wake = audio.WakeWord()
            log.info("[wake] Offline wake word ready: say \"Hey Jarvis\".")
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

    def calibrate(self):
        """Measure the room's background level (about half a second). Returns the new threshold."""
        if self.detector is not None and self.mic is not None:
            self.mic.flush()
            frames = [self.mic.read() for _ in range(int(CALIBRATE_SECONDS * 1000 / 20))]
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
    def listen(self, timeout=None, phrase_time_limit=None, wake=False):
        self.last_wake = False
        if self.text_mode:
            try:
                text = input("You: ").strip().lower()
            except EOFError:
                return "exit"
            timing.begin()
            return text
        self._hushed = False
        if self.mic is None:
            return self._listen_legacy(timeout, phrase_time_limit)

        from jarvis import audio

        if not wake or self._spoke:
            # don't transcribe our own reply. Between wake polls nothing was said, so nothing is thrown away: live, a
            # flush every second dropped whatever audio was waiting (49 -> 38 frames/s), "Hey Jarvis" included
            self.mic.flush()
        self._spoke = False
        if wake and self._wait_for_wake():
            self.last_wake = True
            if self._second_chance_text:  # a near-miss that turned out to be "Hey Jarvis ...": already transcribed
                text, self._second_chance_text = self._second_chance_text, None
                return text
        elif wake and not self._cancel_wait.is_set() and not self._wake_failed:
            return ""  # no wake word yet: let the main loop check its flags
        self._cancel_wait.clear()
        if not self.last_wake:
            timing.begin()
        pcm = audio.record_phrase(self.mic.read, self.detector, timeout=timeout, phrase_limit=phrase_time_limit,
                                  should_stop=self._cancel_wait.is_set)
        if not pcm:
            return ""
        self.last_tone = self._tone(pcm)
        started = time.perf_counter()
        text = self.stt.transcribe(pcm, self.language) if self.stt else ""
        timing.add("stt", time.perf_counter() - started)
        if text:
            log.info(f"You said: {text}")
        return text.strip().lower()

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
            if fired == "confirm":  # the personal model heard it, the base model barely did: plain "Jarvis"?
                self._near["peak"] = 0.0
                text = self._second_chance("your voice model heard it; checking the words")
                if text:
                    self._second_chance_text = text
                    timing.begin()
                    timing.mark("wake")
                    beep()
                    return True
                continue
            if fired:
                self._near["peak"] = 0.0
                timing.begin()
                timing.mark("wake")
                beep()
                self.mic.flush()  # drop the beep itself
                return True
            if self._near_miss_over():
                text = self._second_chance("near miss")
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
        """True once a score close to the threshold (WAKE_NEAR_MISS) has come and gone; it's logged."""
        score = getattr(self.wake, "last_score", 0.0)
        if config.WAKE_NEAR_MISS <= 0:
            return False  # second chances switched off (WAKE_NEAR_MISS=0): nothing is ever transcribed
        if score >= config.WAKE_NEAR_MISS:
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

    def _second_chance(self, why="near miss"):
        """A near-miss (or a plain "Jarvis" only the personal model caught) might still be the wake word: transcribe
        the last 1.5 s plus what follows, and accept it only if it starts with "Jarvis" or "Hey Jarvis". Returns the
        transcript, or None. Only these moments are ever transcribed."""
        if self.stt is None:
            return None
        from jarvis import audio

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
            return text.lower()
        log.info("[wake] the near miss wasn't the wake word")
        return None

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
                if self._second_chance("counting: checking the words"):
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

    def close(self):
        if self._thread and self._tts_ok:
            self._queue.put(None)
            self._thread.join(timeout=5)
        if self.mic is not None:
            try:
                self.mic.close()
            except Exception:
                pass
