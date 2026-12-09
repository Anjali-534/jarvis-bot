"""Natural speech: Microsoft's free neural voices (edge-tts), played with pygame's mixer.

* EdgeTTS.synth(text, voice=...) -> mp3 bytes. Needs internet. Each attempt may take TTS_TIMEOUT seconds; a timeout
  or a network error is tried again TTS_RETRIES times (0.5 s, then 1 s later). If all fail it stays "down" for a minute
  so every sentence doesn't wait again (Voice then uses the offline voice). Text the voice can't say ("✓", a
  Devanagari sentence sent to an English voice) raises Unsayable and doesn't take the voice down.
* edge-tts runs on one event loop kept for the session, with a connector that keeps DNS answers; warm() opens a
  connection while the user is still talking, so the first sentence of the reply doesn't pay for the handshake.
* Short phrases (up to CACHE_MAX_CHARS) are cached as mp3 in data/tts_cache/, so "Ho gaya!" or "हो गया!" play
  instantly the second time. pregenerate() fills the cache with the common ones in the background.
* Player.play(mp3, stop) plays and returns early if `stop` (a threading.Event) is set: barge-in.
* Stats counts requests and timeouts per hour (logged when the hour ends; in the heartbeat).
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
BACKOFF = 0.5    # seconds before the first retry, doubled for each one after
WARM_AFTER = 20.0  # seconds without talking to the service before warm() opens a connection again
HINDI_VOICES = {"male": "hi-IN-MadhurNeural", "female": "hi-IN-SwaraNeural"}


class Unsayable(RuntimeError):
    """edge-tts sent no audio for this text (only symbols, or a script the voice can't read)."""


def hindi_voice():
    """The neural voice for Hindi sentences: TTS_VOICE_HINDI, TTS_VOICE if it's already Hindi, else the Hindi voice of
    the same gender."""
    chosen = getattr(config, "TTS_VOICE_HINDI", "")
    if chosen:
        return chosen
    if (config.TTS_VOICE or "").lower().startswith("hi-"):
        return config.TTS_VOICE
    from jarvis import persona

    return HINDI_VOICES["female" if persona.voice_is_female() else "male"]


class Stats:
    """Neural-voice requests and timeouts, per clock hour. The finished hour is logged when the next one starts."""

    KINDS = ("requests", "timeouts", "errors", "retried", "fell_back", "no_audio")

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self.hour = None
        self.counts = dict.fromkeys(self.KINDS, 0)

    def note(self, kind):
        with self._lock:
            hour = int(self._clock() // 3600)
            if self.hour is not None and hour != self.hour and self.counts["requests"]:
                log.info("[voice] neural voice, %s: %s", time.strftime("%H:00", time.localtime(self.hour * 3600)),
                         self._text())
                self.counts = dict.fromkeys(self.KINDS, 0)
            self.hour = hour
            self.counts[kind] += 1

    def timeout_rate(self):
        requests = self.counts["requests"]
        return self.counts["timeouts"] / requests if requests else 0.0

    def _text(self):
        c = self.counts
        return (f"{c['requests']} requests, {c['timeouts']} timed out ({100 * self.timeout_rate():.0f}%), "
                f"{c['retried']} saved by a retry, {c['fell_back']} fell back to the offline voice")

    def summary(self):
        with self._lock:
            return self._text() if self.counts["requests"] else ""


class _Loop:
    """One asyncio loop on its own thread for every edge-tts call (asyncio.run per sentence built a new loop, session
    and DNS lookup each time), with a connector that edge-tts can't close."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="tts-loop", daemon=True).start()
        self.connector = self.run(self._connector(), 10)

    @staticmethod
    async def _connector():
        import aiohttp

        class Kept(aiohttp.TCPConnector):
            def close(self, *args, **kwargs):  # edge-tts closes its session's connector after every sentence
                async def nothing():
                    return None

                return nothing()

        return Kept(ttl_dns_cache=600, keepalive_timeout=30)

    def run(self, coro, timeout):
        future = asyncio.run_coroutine_threadsafe(asyncio.wait_for(coro, timeout), self.loop)
        try:
            return future.result(timeout + 1)
        except BaseException:
            future.cancel()
            raise


def shift_rate(rate, delta):
    """'+5%' shifted by -10 -> '-5%' (edge-tts rates are signed percentages). A bad rate is left alone."""
    if not delta:
        return rate
    try:
        value = int(str(rate).strip().rstrip("%") or 0) + int(delta)
    except ValueError:
        return rate
    return f"{value:+d}%"


def cache_path(text, voice=None, rate=None, pitch=0, volume=0):
    key = f"{voice or config.TTS_VOICE}|{rate or config.TTS_RATE}|{text}"
    if pitch or volume:  # an emotion's or a song note's voice (the plain key stays as it was: the cache is kept)
        key += f"|{int(pitch):+d}Hz|{int(volume):+d}%"
    return config.TTS_CACHE_DIR / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".mp3")


def _is_timeout(exc):
    return isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or "timeout" in exc.__class__.__name__.lower()


class EdgeTTS:
    def __init__(self, voice=None, rate=None):
        import edge_tts  # ImportError: the caller uses pyttsx3

        self._edge = edge_tts
        self.voice = voice or config.TTS_VOICE
        self.rate = rate or config.TTS_RATE
        self._down_until = 0.0
        self._lock = threading.Lock()
        self.stats = Stats()
        self._last_contact = 0.0
        try:
            self._loop = _Loop()
        except Exception as exc:  # no aiohttp connector: one asyncio.run per sentence, as before
            log.debug("[voice] no shared event loop for edge-tts: %s", exc)
            self._loop = None

    @property
    def available(self):
        return time.monotonic() >= self._down_until

    def mark_down(self, reason):
        with self._lock:
            if self.available:
                log.warning("[voice] Neural voice unavailable (%s); using the offline voice for a minute.", reason)
            self._down_until = time.monotonic() + DOWN_FOR

    def _note(self, kind):
        stats = getattr(self, "stats", None)
        if stats is not None:
            stats.note(kind)

    def _download(self, text, timeout, rate=None, voice=None, pitch=0, volume=0, marks=None):
        """marks: a list to fill with (start s, length s, word) for each word (edge-tts word boundaries)."""
        loop = getattr(self, "_loop", None)
        shades = {}  # edge-tts escapes the text (no SSML styles): rate, pitch and volume are what it can change
        if pitch:
            shades["pitch"] = f"{int(pitch):+d}Hz"
        if volume:
            shades["volume"] = f"{int(volume):+d}%"
        if marks is not None:
            shades["boundary"] = "WordBoundary"

        async def collect():
            audio = bytearray()
            communicate = self._edge.Communicate(text, voice or self.voice, rate=rate or self.rate,
                                                 connector=loop.connector if loop is not None else None,
                                                 connect_timeout=max(1, int(timeout)), **shades)
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    audio += chunk["data"]
                elif chunk.get("type") == "WordBoundary" and marks is not None:
                    marks.append((chunk["offset"] / 1e7, chunk["duration"] / 1e7, chunk.get("text", "")))
            return bytes(audio)

        if loop is not None:
            return loop.run(collect(), timeout)

        async def bounded():
            return await asyncio.wait_for(collect(), timeout)

        return asyncio.run(bounded())

    def words(self, text, voice=None, delta=0, pitch=0, timeout=None):
        """(mp3, [(start s, length s, word)]): a line said once, with where each word is (for singing). One retry."""
        if not self.available:
            raise RuntimeError("neural voice is down")
        rate = shift_rate(self.rate, delta)
        for attempt in range(2):
            marks = []
            self._note("requests")
            try:
                audio = self._download(text, timeout or config.TTS_TIMEOUT + 4, rate, voice or self.voice, pitch,
                                       marks=marks)
            except Exception as exc:
                self._note("timeouts" if _is_timeout(exc) else "errors")
                if attempt == 0:
                    time.sleep(BACKOFF)
                    continue
                raise
            if not audio:
                raise Unsayable(f"no audio for {text[:40]!r}")
            self._last_contact = time.monotonic()
            return audio, marks
        raise RuntimeError("unreachable")

    def warm(self):
        """Open a connection to the voice service now (background), if it's been quiet: the reply's first sentence
        then skips the DNS lookup and TLS handshake."""
        loop = getattr(self, "_loop", None)
        if loop is None or not self.available or time.monotonic() - self._last_contact < WARM_AFTER:
            return False
        self._last_contact = time.monotonic()

        async def touch():
            import aiohttp

            async with aiohttp.ClientSession(connector=loop.connector) as session:
                async with session.head("https://speech.platform.bing.com/", allow_redirects=False) as response:
                    return response.status

        def run():
            try:
                loop.run(touch(), 5)
            except Exception as exc:
                log.debug("[voice] warm-up failed: %s", exc)

        threading.Thread(target=run, name="tts-warm", daemon=True).start()
        return True

    def synth(self, text, timeout=None, delta=0, voice=None, pitch=0, volume=0):
        """mp3 bytes for `text` (from the cache for short phrases). Raises if edge-tts is down or fails.
        delta: percent added to the speaking rate (the mood: -10 = slower and softer). voice: another neural voice
        (the Hindi one) instead of self.voice. pitch (Hz) / volume (%): Jarvis's emotion, or a sung note."""
        voice = voice or self.voice
        rate = shift_rate(self.rate, delta)
        path = cache_path(text, voice, rate, pitch, volume) if len(text) <= CACHE_MAX_CHARS else None
        if path is not None and path.exists():
            return path.read_bytes()
        if not self.available:
            raise RuntimeError("neural voice is down")
        wait = timeout or config.TTS_TIMEOUT
        extra = {k: v for k, v in (("rate", rate if rate != self.rate else None),
                                    ("voice", voice if voice != self.voice else None),
                                    ("pitch", int(pitch) or None), ("volume", int(volume) or None)) if v}
        attempts = 1 + max(0, int(getattr(config, "TTS_RETRIES", 2)))
        audio = None
        asked_again = False
        for attempt in range(attempts):
            self._note("requests")  # each attempt: the timeout rate is per request sent
            try:
                audio = self._download(text, wait, **extra)
            except Exception as exc:
                if exc.__class__.__name__ == "NoAudioReceived":
                    self._note("no_audio")
                    if not asked_again:  # now and then the service sends nothing for a fine sentence (live,
                        asked_again = True  # 2026-12-09: twice in one run, fine on the next try): ask once more
                        time.sleep(0.2)
                        continue
                    raise Unsayable(f"no audio for {text[:40]!r} ({voice})") from exc
                timed_out = _is_timeout(exc)
                self._note("timeouts" if timed_out else "errors")
                reason = "TimeoutError" if timed_out else (str(exc)[:80] or exc.__class__.__name__)
                if attempt + 1 < attempts and self.available:
                    log.info("[voice] neural voice %s (attempt %d of %d); trying again", reason, attempt + 1,
                             attempts)
                    time.sleep(BACKOFF * 2 ** attempt)
                    continue
                self._note("fell_back")
                self.mark_down(reason)
                raise
            if not audio:
                self._note("no_audio")
                raise Unsayable(f"no audio for {text[:40]!r} ({voice})")
            if attempt:
                self._note("retried")
            break
        if not audio:  # the last attempt was the second "no audio"
            raise Unsayable(f"no audio for {text[:40]!r} ({voice})")
        self._last_contact = time.monotonic()
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(audio)
            except OSError as exc:
                log.debug("[voice] couldn't cache %r: %s", text, exc)
        return audio


class Control:
    """Shared between the voice and the player: pause/resume (a barge-in being checked), the echo reference, and which
    voice is playing (on_switch is called when that changes: the echo floor learned on one voice doesn't fit another)."""

    def __init__(self, reference=None, on_switch=None):
        self.reference = reference     # duplex.Reference, or None
        self.pause = threading.Event()  # set: hold the sentence where it is
        self.paused_at = None           # when the speaker actually went quiet (monotonic), for the stop latency
        self.source = None              # "neural-en", "neural-hi", "offline-en", "offline-hi"
        self.on_switch = on_switch

    def use(self, source):
        if not source or source == self.source:
            return
        previous, self.source = self.source, source
        if previous is not None and self.on_switch is not None:
            try:
                self.on_switch(previous, source)
            except Exception as exc:
                log.debug("[voice] voice-switch hook failed: %s", exc)


PEAK = 20000     # offline voices peak near full scale (David: 31640); the neural ones at 14-20k
LEVEL = 3000     # ... their voiced level, measured on both (offline 2860-3050, neural 2530-3260)


def even_level(samples):
    """The offline voice at the neural voices' level, its peaks kept clear of clipping (laptop speakers distort there,
    and the echo canceller, being linear, can't remove distortion)."""
    import numpy as np

    samples = np.asarray(samples, dtype=np.float32)
    if not len(samples):
        return samples.astype(np.int16)
    frames = samples[: len(samples) // 480 * 480].reshape(-1, 480) if len(samples) >= 480 else samples[None, :]
    rms = np.sqrt((frames ** 2).mean(axis=1))
    voiced = rms[rms > 300]
    gain = LEVEL / float(np.median(voiced)) if len(voiced) else 1.0
    peak = float(np.abs(samples).max()) * gain
    if peak > PEAK:
        gain *= PEAK / peak
    return np.clip(samples * gain, -32768, 32767).astype(np.int16)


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

    def play(self, mp3, stop, control=None, text="", source=None):
        """Play to the end, or until `stop` is set. Returns False if it was stopped."""
        if control is not None:
            control.use(source)
            try:
                sound = self._pygame.mixer.Sound(io.BytesIO(mp3))
            except Exception as exc:  # an mp3 SDL can't decode as a Sound: the plain music player
                log.debug("[voice] couldn't decode the sentence (%s); playing it without the echo reference", exc)
            else:
                return self.play_sound(sound, stop, control, text)
        return self._play_music(mp3, stop)

    def play_pcm(self, pcm, rate, stop, control=None, text="", source=None, even=True):
        """Play 16-bit mono samples at `rate` (the offline voice, rendered to memory), at the neural voices' level.
        even=False: as they are (a soft sigh, a song already mixed)."""
        import numpy as np

        if control is not None:
            control.use(source)
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if rate != self.rate and len(samples):
            count = int(len(samples) * self.rate / rate)
            samples = np.interp(np.linspace(0, len(samples) - 1, count), np.arange(len(samples)), samples)
        samples = even_level(samples) if even else np.clip(samples, -32768, 32767).astype(np.int16)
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
    from jarvis import emotion  # the small human sounds ("Haha!", "Arre!"): ready before they're needed

    phrases += [text for texts in emotion.SOUND_TEXT.values() for text in texts.values() if text not in phrases]
    return phrases


def decode(mp3, rate=24000):
    """mp3 bytes -> 16-bit mono samples at `rate` (numpy), through pygame's decoder (no window)."""
    import numpy as np

    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    import pygame

    if not pygame.mixer.get_init():
        pygame.mixer.init(frequency=rate, channels=1)
    have_rate, _, _ = pygame.mixer.get_init()
    samples = pygame.sndarray.array(pygame.mixer.Sound(io.BytesIO(mp3))).astype(np.float32)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if have_rate != rate and len(samples):
        count = int(len(samples) * rate / have_rate)
        samples = np.interp(np.linspace(0, len(samples) - 1, count), np.arange(len(samples)), samples)
    return np.clip(samples, -32768, 32767).astype(np.int16)


def spoken_parts(phrases, english_voice):
    """(text, voice) for each sentence of the phrases, as Voice will say them: Hindi ones in Devanagari by the Hindi
    voice ("Ho gaya!" -> "हो गया!", hi-IN-MadhurNeural). A sound like "Hmm..." is said by whichever voice the reply
    language picks, so it gets both."""
    from jarvis import devanagari

    out, seen = [], set()
    for phrase in phrases:
        for part in devanagari.plan(phrase):
            if devanagari.only_sounds(part.text):
                voices = (english_voice, hindi_voice())
            else:
                voices = (hindi_voice() if part.lang == "hi" else english_voice,)
            for voice in voices:
                if (part.text, voice) not in seen and len(part.text) <= CACHE_MAX_CHARS:
                    seen.add((part.text, voice))
                    out.append((part.text, voice))
    return out


def pregenerate(engine, phrases=None, busy=lambda: False):
    """Download the common phrases that aren't cached yet (background thread at startup). Waits while Jarvis is
    speaking (`busy`), so live sentences don't queue behind it. Returns how many were downloaded."""
    made = 0
    for text, voice in spoken_parts(phrases if phrases is not None else common_phrases(), engine.voice):
        while busy():
            time.sleep(0.2)
        if not engine.available:
            break
        if cache_path(text, voice, engine.rate).exists():
            continue
        try:
            engine.synth(text) if voice == engine.voice else engine.synth(text, voice=voice)
            made += 1
        except Unsayable:
            continue
        except Exception:
            break
    if made:
        log.info("[voice] cached %d common phrases in %s", made, config.TTS_CACHE_DIR)
    return made
