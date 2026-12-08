"""Natural speech: Microsoft's free neural voices (edge-tts), played with pygame's mixer.

* EdgeTTS.synth(text) -> mp3 bytes. Needs internet; raises on failure or after TTS_TIMEOUT seconds, and then
  stays "down" for a minute so every sentence doesn't wait for the timeout again (Voice falls back to pyttsx3).
* Short phrases (up to CACHE_MAX_CHARS) are cached as mp3 in data/tts_cache/, so "Ho gaya!" or "Haan, bolo?"
  play instantly the second time. pregenerate() fills the cache with the common ones in the background.
* Player.play(mp3, stop) plays and returns early if `stop` (a threading.Event) is set: barge-in.
"""
import asyncio
import hashlib
import io
import logging
import os
import threading
import time

import config

log = logging.getLogger(__name__)

CACHE_MAX_CHARS = 60
DOWN_FOR = 60.0  # seconds to skip edge-tts after it failed


def shift_rate(rate, delta):
    """'+5%' shifted by -10 -> '-5%' (edge-tts rates are signed percentages). A bad rate is left alone."""
    if not delta:
        return rate
    try:
        value = int(str(rate).strip().rstrip("%") or 0) + int(delta)
    except ValueError:
        return rate
    return f"{value:+d}%"


def cache_path(text, voice=None, rate=None):
    key = f"{voice or config.TTS_VOICE}|{rate or config.TTS_RATE}|{text}".encode("utf-8")
    return config.TTS_CACHE_DIR / (hashlib.sha1(key).hexdigest()[:20] + ".mp3")


class EdgeTTS:
    def __init__(self, voice=None, rate=None):
        import edge_tts  # ImportError: the caller uses pyttsx3

        self._edge = edge_tts
        self.voice = voice or config.TTS_VOICE
        self.rate = rate or config.TTS_RATE
        self._down_until = 0.0
        self._lock = threading.Lock()

    @property
    def available(self):
        return time.monotonic() >= self._down_until

    def mark_down(self, reason):
        with self._lock:
            if self.available:
                log.warning("[voice] Neural voice unavailable (%s); using the offline voice for a minute.", reason)
            self._down_until = time.monotonic() + DOWN_FOR

    def _download(self, text, timeout, rate=None):
        async def collect():
            audio = bytearray()
            communicate = self._edge.Communicate(text, self.voice, rate=rate or self.rate)
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    audio += chunk["data"]
            return bytes(audio)

        async def bounded():
            return await asyncio.wait_for(collect(), timeout)

        return asyncio.run(bounded())

    def synth(self, text, timeout=None, delta=0):
        """mp3 bytes for `text` (from the cache for short phrases). Raises if edge-tts is down or fails.
        delta: percent added to the speaking rate (the mood: -10 = slower and softer)."""
        rate = shift_rate(self.rate, delta)
        path = cache_path(text, self.voice, rate) if len(text) <= CACHE_MAX_CHARS else None
        if path is not None and path.exists():
            return path.read_bytes()
        if not self.available:
            raise RuntimeError("neural voice is down")
        try:
            wait = timeout or config.TTS_TIMEOUT
            audio = self._download(text, wait, rate) if rate != self.rate else self._download(text, wait)
            if not audio:
                raise RuntimeError("no audio came back")
        except Exception as exc:
            self.mark_down(exc.__class__.__name__ if not str(exc) else str(exc)[:80])
            raise
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(audio)
            except OSError as exc:
                log.debug("[voice] couldn't cache %r: %s", text, exc)
        return audio


class Control:
    """Shared between the voice and the player: pause/resume (a barge-in being checked) and the echo reference."""

    def __init__(self, reference=None):
        self.reference = reference     # duplex.Reference, or None
        self.pause = threading.Event()  # set: hold the sentence where it is
        self.paused_at = None           # when the speaker actually went quiet (monotonic), for the stop latency


class Player:
    """Plays speech through pygame's mixer (no window). Decoded to samples first, so the echo canceller knows exactly
    what's coming out of the speaker and a sentence can pause and resume where it was."""

    def __init__(self):
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame

        pygame.mixer.init(frequency=24000, channels=1)  # edge-tts sends 24 kHz mono mp3
        self._pygame = pygame
        self._music = pygame.mixer.music
        self.rate, _, self.channels = pygame.mixer.get_init()

    def play(self, mp3, stop, control=None, text=""):
        """Play to the end, or until `stop` is set. Returns False if it was stopped."""
        if control is not None:
            try:
                sound = self._pygame.mixer.Sound(io.BytesIO(mp3))
            except Exception as exc:  # an mp3 SDL can't decode as a Sound: the plain music player
                log.debug("[voice] couldn't decode the sentence (%s); playing it without the echo reference", exc)
            else:
                return self.play_sound(sound, stop, control, text)
        return self._play_music(mp3, stop)

    def play_pcm(self, pcm, rate, stop, control=None, text=""):
        """Play 16-bit mono samples at `rate` (the offline voice, rendered to memory)."""
        import numpy as np

        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if rate != self.rate and len(samples):
            count = int(len(samples) * self.rate / rate)
            samples = np.interp(np.linspace(0, len(samples) - 1, count), np.arange(len(samples)), samples)
        samples = samples.astype(np.int16)
        if self.channels > 1:
            samples = np.repeat(samples[:, None], self.channels, axis=1)
        sound = self._pygame.sndarray.make_sound(np.ascontiguousarray(samples))
        return self.play_sound(sound, stop, control, text)

    def reference_samples(self, sound):
        """What the sound will put out, as 16 kHz mono (the echo canceller's reference)."""
        import numpy as np

        samples = self._pygame.sndarray.array(sound).astype(np.float32)
        if samples.ndim > 1:
            samples = samples.mean(axis=1)
        count = int(len(samples) * 16000 / self.rate)
        if count <= 0:
            return np.zeros(0, dtype=np.int16)
        return np.interp(np.linspace(0, len(samples) - 1, count), np.arange(len(samples)), samples).astype(np.int16)

    def play_sound(self, sound, stop, control=None, text=""):
        reference = getattr(control, "reference", None)
        if reference is not None:
            reference.start(self.reference_samples(sound), text)
        channel = sound.play()
        paused = False
        try:
            while channel is not None and channel.get_busy():
                if stop.is_set():
                    channel.stop()
                    if control is not None and control.paused_at is None:
                        control.paused_at = time.monotonic()
                    return False
                want = control is not None and control.pause.is_set()
                if want and not paused:
                    channel.pause()
                    if control is not None:
                        control.paused_at = time.monotonic()
                    if reference is not None:
                        reference.pause()
                    paused = True
                elif paused and not want:
                    channel.unpause()
                    if reference is not None:
                        reference.resume()
                    paused = False
                time.sleep(0.01)
            return True
        finally:
            if reference is not None:
                reference.stop()

    def _play_music(self, mp3, stop):
        self._music.load(io.BytesIO(mp3), "mp3")
        self._music.play()
        try:
            while self._music.get_busy():
                if stop.is_set():
                    self._music.stop()
                    return False
                time.sleep(0.02)
            return True
        finally:
            try:
                self._music.unload()
            except Exception:
                pass


def common_phrases():
    """The short lines worth having ready: every variant of the quick replies, in the current personality."""
    from jarvis import persona

    keys = ("yes", "done", "didnt_catch", "back", "one_sec", "thinking", "never_mind", "not_done", "checking_online", "thanks",
            "hello", "sleep", "goodbye_short")
    phrases = []
    for key in keys:
        for template in persona.variants(key):
            try:
                text = template.format(name=persona.nickname(), assistant=config.ASSISTANT_NAME,
                                       part_of_day=persona.part_of_day(), **persona._verb_forms())
            except (KeyError, IndexError):
                continue
            if len(text) <= CACHE_MAX_CHARS:
                phrases.append(text)
    return phrases


def pregenerate(engine, phrases=None, busy=lambda: False):
    """Download the common phrases that aren't cached yet (background thread at startup). Waits while Jarvis is
    speaking (`busy`), so live sentences don't queue behind it. Returns how many were downloaded."""
    made = 0
    for text in phrases if phrases is not None else common_phrases():
        while busy():
            time.sleep(0.2)
        if not engine.available:
            break
        if cache_path(text, engine.voice, engine.rate).exists():
            continue
        try:
            engine.synth(text)
            made += 1
        except Exception:
            break
    if made:
        log.info("[voice] cached %d common phrases in %s", made, config.TTS_CACHE_DIR)
    return made
