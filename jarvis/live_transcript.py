"""What the user is saying, shown in the chat window while they're still talking, and how loud they are (the orb).

Google's free speech recognition has no streaming, so the audio so far is transcribed again every EVERY seconds on a
background thread; the final transcript is made as always and replaces these. Only when:
  * a chat window is open, live transcripts are on (CHAT_LIVE_TRANSCRIPT) and recognition is online (Google): the
    offline engine would need the CPU twice;
  * the user started it (the mic button, the hotkey, "Hey Jarvis") or it's a conversation and the voice is as loud as
    theirs usually is. Audio that wouldn't be sent anyway (someone else in the room) isn't sent for this either.
"""
import logging
import threading
import time

import config

log = logging.getLogger(__name__)

EVERY = 1.4               # seconds of new audio between two guesses
FIRST = 0.8               # ... and before the first one
LEVEL_EVERY = 0.12
MAX_SECONDS = 25          # longer than this: the last guess stays until the final words


class Live:
    """One phrase being recorded. frame(frame, frames) is called for each 20 ms; stop() when it ends."""

    def __init__(self, voice, publish, allowed=True):
        self.voice, self.publish, self.allowed = voice, publish, allowed
        self.sent = 0                # seconds of audio in the last guess
        self.level_at = 0.0
        self.done = threading.Event()
        self.busy = threading.Event()

    def frame(self, frame, frames):
        now = time.monotonic()
        if now - self.level_at >= LEVEL_EVERY:
            self.level_at = now
            self.publish({"type": "level", "value": level(frame)})
        seconds = len(frames) * 0.02
        due = FIRST if not self.sent else self.sent + EVERY
        if not self.allowed or self.busy.is_set() or seconds < due or seconds > MAX_SECONDS:
            return
        pcm = b"".join(frames)
        if callable(self.allowed) and not self.allowed(pcm):
            return
        self.sent = seconds
        self.busy.set()
        threading.Thread(target=self._guess, args=(pcm,), name="live-transcript", daemon=True).start()

    def _guess(self, pcm):
        try:
            text = (self.voice.stt.transcribe(pcm, self.voice.language) or "").strip()
            if text and not self.done.is_set():
                self.publish({"type": "partial", "text": text})
        except Exception:
            log.debug("live transcript failed", exc_info=True)
        finally:
            self.busy.clear()

    def stop(self):
        self.done.set()
        self.publish({"type": "level", "value": 0})


def level(frame):
    """0..1: how loud a 16-bit frame is (for the orb)."""
    import numpy as np

    samples = np.frombuffer(frame, dtype=np.int16)
    if not len(samples):
        return 0.0
    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
    return round(min(1.0, (rms / 6000) ** 0.6), 2)


def start(voice, sure):
    """The Live for the phrase about to be recorded, or None. sure: certainly the user (button, hotkey, wake word)."""
    publish = getattr(voice, "live", None)
    if publish is None or not getattr(voice, "live_wanted", lambda: False)():
        return None
    online = getattr(voice.stt, "name", "") == "google"
    allowed = bool(online and getattr(config, "CHAT_LIVE_TRANSCRIPT", True))
    levels = getattr(voice, "voice_level", None)
    if allowed and not sure:
        if levels is None:
            allowed = False
        else:
            from jarvis import duplex

            def allowed(pcm):
                return levels.phrase_near(pcm, voice.detector.threshold, duplex.NEAR_MARGIN_DB[duplex.sensitivity()])
    return Live(voice, publish, allowed)
