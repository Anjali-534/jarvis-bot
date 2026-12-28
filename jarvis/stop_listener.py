"""Stop a long action by voice: "Hey Jarvis, ruk" while the app agent, a routine or long typing runs.

The main loop is busy running the action, so a lightweight listener runs beside it on the same microphone:
the offline wake word model ("hey jarvis") watches every 20 ms frame (nothing leaves the PC), and only after it
fires is one short phrase (about 2 seconds) sent for speech-to-text and checked for ruk / stop / bas / cancel /
rehne de. A match sets the shared ABORT flag; long actions check it between steps, while waiting, and every few
characters while typing (check() raises Aborted).

    with stop_listener.listening(ctx):     # starts the listener if this voice has a mic and the wake word
        for step in steps:
            stop_listener.check()          # raises Aborted after "ruk" (or Ctrl+Alt+J)
            ...

The listener pauses while the action itself asks something (Context.ask), so they never share the mic at once.
STT is Google's free recognizer, unless the user chose the offline (Whisper) engine: then that is used, so no
audio leaves the PC against their choice.
"""
import logging
import re
import threading
import time
from contextlib import contextmanager

import config
from jarvis import turns

log = logging.getLogger(__name__)



class _Flag(threading.Event):
    """Set by "Hey Jarvis, ruk" (request()), or while the turn this thread works for is stopped (jarvis.turns). A
    turn's own stop is never cleared, and never touches the turn that comes after it."""

    def is_set(self):
        return super().is_set() or turns.cancelled()


ABORT = _Flag()
ACTIVE = threading.Event()   # a long action is running (inside listening())
STOP_WORDS = re.compile(r"\b(?:ruk|ruko|rukk|ruk\s+ja|ruk\s+jao|stop|bas|bas\s+karo|cancel|abort|rehne\s+de|rehne\s+do|"
                        r"rahne\s+de|rahne\s+do|band\s+kar\w*|रुको|रुक|बस|रहने\s+दो|रहने\s+दे)\b", re.IGNORECASE)
PHRASE_SECONDS = 2.5   # how long the "ruk" after the wake word may be
WAIT_SECONDS = 2.0     # how long to wait for it to start
TYPE_CHUNK = 4         # typing checks the flag every few characters


class Aborted(Exception):
    """The user said "ruk" (or pressed Ctrl+Alt+J): stop the long action now."""


def is_stop(text):
    return bool(STOP_WORDS.search(text or ""))


def request():
    ABORT.set()


def request_if_active():
    """Ctrl+Alt+J: stop the running long action, if there is one. True if one was asked to stop."""
    if ACTIVE.is_set():
        ABORT.set()
        return True
    return False


def requested():
    return ABORT.is_set()


def clear():
    ABORT.clear()


def check():
    if ABORT.is_set():
        raise Aborted()


def chunks(text, size=TYPE_CHUNK):
    """Text in small pieces, checking the stop flag before each one (for typing)."""
    for start in range(0, len(text), size):
        check()
        yield text[start:start + size]


# ---------------------------------------------------------------- the listener
_google = {}


def transcriber(voice):
    """Google STT (a short phrase), or the user's own offline engine if they chose one."""
    own = getattr(voice, "stt", None)
    if own is not None and getattr(own, "name", "") != "google" and config.STT_ENGINE != "google":
        return lambda pcm: own.transcribe(pcm, getattr(voice, "language", config.SPEECH_LANGUAGE))
    if "engine" not in _google:
        try:
            from jarvis import stt

            _google["engine"] = stt.GoogleSTT()
        except Exception as exc:  # SpeechRecognition missing: fall back to whatever the voice uses
            log.warning("[stop] Google STT unavailable: %s", exc)
            _google["engine"] = own
    engine = _google["engine"]
    language = getattr(voice, "language", config.SPEECH_LANGUAGE)
    return (lambda pcm: engine.transcribe(pcm, language)) if engine is not None else (lambda pcm: "")


def can_listen(voice):
    return (not getattr(voice, "text_mode", False) and not getattr(voice, "is_remote", False)
            and getattr(voice, "mic", None) is not None and getattr(voice, "wake", None) is not None
            and getattr(voice, "detector", None) is not None)


class StopListener(threading.Thread):
    """Wake word, then one short STT check; "ruk" -> on_stop()."""

    def __init__(self, voice, on_stop=request, transcribe=None):
        super().__init__(name="stop-listener", daemon=True)
        self.voice, self.on_stop = voice, on_stop
        self.transcribe = transcribe or transcriber(voice)
        self._quit, self._pause, self._idle = threading.Event(), threading.Event(), threading.Event()
        self.heard = []

    def run(self):
        from jarvis import audio

        voice = self.voice
        try:
            voice.mic.flush()
        except Exception:
            pass
        errors = 0
        while not self._quit.is_set():
            if self._pause.is_set():
                self._idle.set()
                time.sleep(0.02)
                continue
            self._idle.clear()
            try:
                frame = voice.mic.read()
                errors = 0
                if not voice.wake.feed(frame):
                    continue
                pcm = audio.record_phrase(voice.mic.read, voice.detector, timeout=WAIT_SECONDS,
                                          phrase_limit=PHRASE_SECONDS, should_stop=self._busy)
                text = self.transcribe(pcm) if pcm else ""
            except Exception as exc:  # a glitch (the mic stream reopens itself): log it and keep listening
                errors += 1
                log.warning("[stop] listener error (%d in a row): %s", errors, exc)
                time.sleep(min(1.0, 0.05 * errors))
                continue
            self.heard.append(text)
            log.info("[stop] heard after the wake word: %r", text)
            if is_stop(text):
                log.info("[stop] stopping the current action")
                self.on_stop()
        self._idle.set()

    def _busy(self):
        return self._quit.is_set() or self._pause.is_set()

    def pause(self):
        """Hand the mic to the action (it's asking a question). Waits for the listener to let go."""
        self._pause.set()
        if self.is_alive():
            self._idle.wait(timeout=1)

    def resume(self):
        self._pause.clear()

    def close(self):
        self._quit.set()
        if self.is_alive():
            self.join(timeout=2)


@contextmanager
def listening(ctx):
    """Run a long action with the stop listener on (one listener, even when actions nest)."""
    outer = "stop_listener" not in ctx.state
    if outer:
        clear()
    listener = None
    if outer and can_listen(ctx.voice):
        listener = StopListener(ctx.voice)
        listener.start()
        log.info("[stop] say 'Hey Jarvis, ruk' to stop")
    if outer:
        ctx.state["stop_listener"] = listener
        ACTIVE.set()
    try:
        yield listener
    finally:
        if outer:
            ACTIVE.clear()
            ctx.state.pop("stop_listener", None)
            if listener is not None:
                listener.close()
            clear()


@contextmanager
def paused(ctx):
    """While the action asks a question (Context.ask), the listener lets go of the mic."""
    listener = ctx.state.get("stop_listener") if ctx is not None else None
    if listener is not None:
        listener.pause()
    try:
        yield
    finally:
        if listener is not None:
            listener.resume()
