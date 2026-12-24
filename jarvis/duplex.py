"""Full duplex: the microphone stays open while Jarvis talks, so you can interrupt it like a person.

    Playback (tts.Player) --- what's being played, 16 kHz ---> Reference
    Microphone (audio.MicStream reader) -> Processor: echo cancellation against the Reference -> cleaned frames
    Watcher (from the moment a command is heard until the next listen): frames -> speech detector ->
      while it talks, ~200 ms of the user's speech: pause the voice (within 10 ms), listen 300 ms more. Its own
        echo stops the moment it pauses; a person keeps talking. Quiet again: carry on at once and check the words
        meanwhile. Still talking: hear it out. Then
        - Jarvis's own voice / nothing / a cough   -> carry on speaking from where it paused
        - "ruk", "stop", "bas", "chup", "ek sec"    -> stop, say nothing more
        - anything else                            -> stop, and that's the next command
      while it's quiet (thinking, waiting for its voice, between sentences): ~200 ms of speech -> hold what's about
        to play, hear it out, same three choices. Said after the reply ended, it's simply the next command.

Echo cancellation is WebRTC's AEC3 (the `livekit` package's audio processing module, ~7 % of one core on a Pentium
in the evaluation; speexdsp left 3-6x more echo that the speech detector took for the user's voice). For its first
seconds of hearing Jarvis it mutes everything, the user included (measured live: every interruption in the first ~6 s
was lost), so until it has heard CONVERGE_SECONDS of Jarvis the raw mic is checked with echo suppression. Without it,
echo SUPPRESSION is used instead: while Jarvis talks, a frame only counts as the user's speech if it's well above the echo
expected from what's being played (learned while it talks). With headphones there's no echo, so neither runs.

Nothing here records or stores audio beyond the few seconds held in memory for one interruption.
"""
import collections
import difflib
import logging
import re
import threading
import time

import numpy as np

import config

log = logging.getLogger(__name__)

RATE = 16000
FRAME = 320            # 20 ms at 16 kHz (audio.FRAME)
HALF = 160             # AEC3 works on 10 ms
TAIL_SECONDS = 0.6     # echo keeps arriving this long after the speaker stops (room + device buffers)
PREROLL_FRAMES = 50    # 1 s kept from before an interruption was confirmed (live, 500 ms lost "do" of "do aur do")
CONVERGE_SECONDS = 8.0  # the canceller's output is trusted after it has heard this much of Jarvis
PROBE_FRAMES = 15      # after pausing: 300 ms to tell the user (keeps talking) from its own echo (stops at once)
PROBE_SKIP = 6         # ... ignoring the first 120 ms (the room's echo tail)
BACKOFF_QUIET_FRAMES = 20  # ... then ignore that sound until 400 ms of quiet
BACKOFF_SECONDS = 6.0     # ... or at most this long (a TV never stops)
RAW_PREROLL_FRAMES = 30   # raw mic kept from before an interruption was noticed (the 600 ms window)
EARLY_CHECK_FRAMES = 100  # hearing out an interruption: after 2 s, check for words (live, room noise held a reply 7 s)
QUIET_NEED_MS = 200   # speech while Jarvis is quiet (no echo to mistake for it). "ruk" has only 200-280 ms of speech

# how much of the user's speech (ms) inside a 600 ms window counts as an interruption, and how far above the expected echo
# (dB, echo suppression only) it must be. Measured: a spoken "ruk" / "chup" holds 180-320 ms of speech, so the old
# 400 ms caught "ruk" 1 time in 11; a false alarm only pauses the voice (its echo stops, it carries on).
SENSITIVITY = {"low": (240, 12.0), "medium": (200, 9.0), "high": (160, 6.0)}
# ... and every frame must be this many times above the echo floor: the 90th percentile level of the frames heard while
# Jarvis talked and nobody interrupted (last 3 s). On the recorded laptop-speaker echo this took false pauses at 200 ms
# from 16 to 0 in 38 s, still catching 44/44 stop words at the user's level and 6 dB softer.
FLOOR_AFTER = 2.5      # on the canceller's output, once it has adapted
FLOOR_BEFORE = 2.0     # on the raw mic, while it adapts (on top of echo suppression)
FLOOR_MIN_FRAMES = 10  # no interruption until the floor has been measured (the first 200 ms of its voice)

STOP_WORDS = re.compile(
    r"^(?:(?:arre|are|oye|oh|haan|ok|okay|jarvis|hey\s+jarvis)\s+)*"
    r"(?:ruk|ruko|rukk|ruk\s+ja(?:o)?|ruk\s+jaiye|stop(?:\s+it)?|(?:bas|bus)(?:\s+(?:karo|kar|kar\s+do|bas|bus|ho\s+gaya|yaar))?|"  # "bas" comes back as "bus"
    r"chup(?:\s+(?:ho\s+ja(?:o)?|raho|kar))?|ek\s+(?:sec|second|minute|min|minat)|wait(?:\s+a\s+(?:sec|second|minute))?|"
    r"hold\s+on|one\s+sec(?:ond)?|shh+|enough|that'?s\s+enough|rehne\s+do|rehne\s+de|rahne\s+do|"
    r"रुको|रुकिए|रुक|बस|चुप|स्टॉप|एक\s+(?:सेकंड|मिनट)|वेट)"
    r"(?:\s+(?:yaar|na|please|jarvis|ab|abhi|karo|kar|जाओ|जा|जाइए|करो|कर|हो|रहो|ना|यार|बस))*[.!?।]*$", re.IGNORECASE)
WAIT_WORDS = re.compile(r"\b(?:ek\s+(?:sec|second|minute|min)|wait|hold\s+on|one\s+sec(?:ond)?)\b", re.IGNORECASE)


def is_stop(text):
    """'ruk', 'bas karo', 'ek sec', 'stop', 'chup': stop talking, nothing else to do."""
    return bool(STOP_WORDS.match((text or "").strip()))


def _normal(text):
    """Lower-case words, in Roman letters: Jarvis says Hindi from Devanagari, English recognition hears it in Roman."""
    from jarvis import devanagari

    return " ".join(re.findall(r"[a-z0-9ऀ-ॿ']+", devanagari.to_roman(text or "").lower()))


def self_voice(heard, spoken, threshold=0.7):
    """True if `heard` is Jarvis's own voice coming back (the transcript matches part of what it was saying).
    Fuzzy, letter by letter against stretches of the reply: speech recognition never hears it exactly ("pores ko
    kasne mein madad" -> "post ko katne mein madad" scores 0.74; the user's own words score under 0.65)."""
    heard = _normal(heard)
    said = _normal(" ".join(spoken))
    if len(heard.split()) < 3 or not said:
        return False
    n = len(heard)
    best = 0.0
    for start in range(0, max(1, len(said) - n + 1), 3):
        for width in (n - 8, n, n + 8):
            if width > 0:
                best = max(best, difflib.SequenceMatcher(None, heard, said[start:start + width]).ratio())
        if best >= threshold:
            return True
    return False


def echo_words(heard, spoken):
    """A word or two that Jarvis was just saying ("carbon dioxide"): its own echo, too short for self_voice."""
    words = _normal(heard).split()
    said = set(_normal(" ".join(spoken[-2:])).split())
    return 0 < len(words) < 3 and bool(said) and all(
        w in said or difflib.get_close_matches(w, said, n=1, cutoff=0.8) for w in words)


def classify(text, spoken, echo_possible=True):
    """What an interruption was: 'nothing' | 'echo' | 'stop' | 'command'.
    echo_possible: False when it can't be Jarvis's own voice: nothing was playing, or the speech went on after the
    voice paused (its echo stops at once). Live: "chhota bata" was taken for echo because the reply had just said
    "chota" and "bata"."""
    if not text:
        return "nothing"
    if not echo_possible:  # only a long match still counts (in case pausing failed: the voice really went on)
        if self_voice(text, spoken):
            return "echo"
        return "stop" if is_stop(text) else "command"
    if echo_words(text, spoken):  # its own "Ruk, dekhta hoon" coming back is no "ruk"
        return "echo"
    if is_stop(text):
        return "stop"
    rest = _strip_leading_echo(text, spoken)  # "glucose ruk": the end of its own words, then the user's
    if rest and is_stop(rest):
        return "stop"
    if not rest or self_voice(text, spoken) or echo_words(text, spoken):
        return "echo"
    return "command"


def _strip_leading_echo(text, spoken):
    words = _normal(text).split()
    said = set(_normal(" ".join(spoken[-2:])).split())
    while words and said and (words[0] in said or difflib.get_close_matches(words[0], said, n=1, cutoff=0.8)):
        words.pop(0)
    return " ".join(words)


# ---------------------------------------------------------------- the output device
_headphones = {"at": 0.0, "value": False}


def headphones(now=None):
    """True if the default speaker is headphones or a headset (form factor, or the name says so). Cached 10 s."""
    now = time.monotonic() if now is None else now
    if now - _headphones["at"] < 10.0:
        return _headphones["value"]
    value = False
    try:
        from pycaw.pycaw import AudioUtilities

        device = AudioUtilities.GetSpeakers()
        form = None
        for key, val in (getattr(device, "properties", None) or {}).items():
            if key.upper() == "{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0":  # PKEY_AudioEndpoint_FormFactor
                form = int(val)
        name = (getattr(device, "FriendlyName", "") or "").lower()
        value = form in (3, 5, 6) or bool(re.search(r"head(?:phone|set)|earphone|ear\s?buds?|airpods|buds|"
                                                     r"hands-?free|neckband", name))
    except Exception as exc:
        log.debug("[duplex] couldn't read the output device: %s", exc)
    _headphones.update(at=now, value=value)
    return value


def sensitivity():
    """'low' | 'medium' | 'high'. Auto: low on laptop speakers (echo), medium with headphones (none)."""
    chosen = (getattr(config, "BARGE_IN_SENSITIVITY", "auto") or "auto").lower()
    if chosen in SENSITIVITY:
        return chosen
    return "medium" if headphones() else "low"


# ---------------------------------------------------------------- how loud the user is at the mic
# how far below the user's usual level (dB) speech may be and still interrupt: someone across the room or the TV is
# usually 10-20 dB quieter at the laptop than the person sitting at it
NEAR_MARGIN_DB = {"low": 10.0, "medium": 13.0, "high": 16.0}
LEVEL_SAMPLES = 3      # phrases learned before the gate is used


def _db(level):
    return 20.0 * np.log10(max(level, 1.0))


class VoiceLevel:
    """The user's usual speaking level at the mic (dB, median of the voiced frames of phrases they said after "Hey
    Jarvis": certainly them, at their usual distance). Live: people talking in the room interrupted Jarvis and became
    commands; they're much quieter at the mic than the user. Kept in voice_level.json (one number per phrase).

    One profile per mic (use_device): a close-talk headset hears the user far louder than the laptop's own mic, so
    a level learned on one would turn the user away on the other. A mic seen for the first time starts unlearned
    (everything counts as near) until LEVEL_SAMPLES phrases were heard on it."""

    def __init__(self, path=None):
        self.path = path
        self._levels = collections.deque(maxlen=20)
        self._lock = threading.Lock()
        self.device = None                 # the mic these levels belong to (None: before any use_device)
        self._by_device = {}               # mic name -> [dB, ...]
        self._load()

    def _load(self):
        if self.path is None:
            return
        try:
            import json

            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._levels.extend(float(x) for x in data.get("levels", [])[-20:])  # older files: one mic, unnamed
            self._by_device = {str(k): [float(x) for x in v][-20:] for k, v in (data.get("by_device") or {}).items()}
        except Exception:
            pass

    def _save(self):
        if self.path is None:
            return
        try:
            import json

            with self._lock:
                if self.device is not None:
                    self._by_device[self.device] = list(self._levels)
                data = {"by_device": {k: [round(x, 1) for x in v] for k, v in self._by_device.items()}}
                if self.device is None:
                    data["levels"] = [round(x, 1) for x in self._levels]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data), encoding="utf-8")
        except Exception as exc:
            log.debug("[duplex] couldn't save the voice level: %s", exc)

    def use_device(self, name):
        """Switch to this mic's own profile (a new mic: unlearned). Returns its learned level in dB, or None."""
        name = str(name or "")
        with self._lock:
            if name == self.device:
                pass
            else:
                if self.device is not None:
                    self._by_device[self.device] = list(self._levels)
                self.device = name
                self._levels.clear()
                self._levels.extend(self._by_device.get(name, []))
        return self.level_db

    @property
    def level_db(self):
        """None until LEVEL_SAMPLES phrases were learned."""
        with self._lock:
            if len(self._levels) < LEVEL_SAMPLES:
                return None
            return float(np.median(self._levels))

    @staticmethod
    def _voiced(pcm, threshold):
        levels = [rms(np.frombuffer(pcm[i:i + FRAME * 2], dtype=np.int16))
                  for i in range(0, len(pcm) - FRAME * 2 + 1, FRAME * 2)]
        return [x for x in levels if x > threshold]

    def learn(self, pcm, threshold):
        """A phrase the user said (raw 16-bit PCM): remember the median level of its voiced frames."""
        voiced = self._voiced(pcm, threshold)
        if len(voiced) < 10:  # under 200 ms of speech: not enough to go by
            return
        with self._lock:
            self._levels.append(_db(float(np.median(voiced))))
        self._save()

    def phrase_near(self, pcm, threshold, margin_db):
        """Is this whole phrase about as loud as the user usually is? (True until their level is known.)"""
        return self.near(self._voiced(pcm, threshold), margin_db)

    def near(self, levels, margin_db):
        """Are these frame levels (the voiced frames of a would-be interruption) the user's, at their usual distance?
        Always True until their level is known."""
        usual = self.level_db
        if usual is None or not levels:
            return True
        return _db(float(np.median(levels))) >= usual - margin_db


# ---------------------------------------------------------------- what's being played
class Reference:
    """The far end: the 16 kHz samples being played and a playback clock (pause-aware). The player calls
    start / pause / resume / stop; the mic side asks for the samples playing in a given 20 ms."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._pcm = None
        self._started = 0.0        # clock time of sample 0 (moves forward while paused)
        self._paused_at = None
        self.ended_at = 0.0
        self.text = ""             # the sentence being played (for the self-voice guard)

    def start(self, pcm16k, text=""):
        with self._lock:
            self._pcm = np.asarray(pcm16k, dtype=np.int16)
            self._started = self._clock()
            self._paused_at = None
            self.text = text

    def pause(self):
        with self._lock:
            if self._pcm is not None and self._paused_at is None:
                self._paused_at = self._clock()

    def resume(self):
        with self._lock:
            if self._paused_at is not None:
                self._started += self._clock() - self._paused_at
                self._paused_at = None

    def stop(self):
        with self._lock:
            if self._pcm is not None:
                self.ended_at = self._clock()
            self._pcm = None
            self._paused_at = None

    @property
    def playing(self):
        return self._pcm is not None and self._paused_at is None

    def active(self, now=None):
        """Playing, or the echo of it may still be arriving."""
        now = self._clock() if now is None else now
        paused_at = self._paused_at
        if self._pcm is not None and paused_at is not None:  # paused: its last echo is still arriving
            return now - paused_at < TAIL_SECONDS
        return self.playing or now - self.ended_at < TAIL_SECONDS

    def position(self, now=None):
        with self._lock:
            if self._pcm is None:
                return None
            now = self._clock() if now is None else now
            return ((self._paused_at or now) - self._started)

    def chunk(self, n=FRAME, now=None):
        """The n samples that finished playing at `now` (zeros where nothing played)."""
        with self._lock:
            if self._pcm is None or self._paused_at is not None:
                return np.zeros(n, dtype=np.int16)
            now = self._clock() if now is None else now
            end = int((now - self._started) * RATE)
            start = end - n
            out = np.zeros(n, dtype=np.int16)
            lo, hi = max(0, start), min(len(self._pcm), end)
            if hi > lo:
                out[lo - start:hi - start] = self._pcm[lo:hi]
            return out


# ---------------------------------------------------------------- echo cancellation
class EchoCanceller:
    """WebRTC AEC3 through livekit's audio processing module. Raises ImportError if it isn't installed."""
    name = "WebRTC AEC3"

    def __init__(self):
        from livekit import rtc

        self._rtc = rtc
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False,
                                              high_pass_filter=True, auto_gain_control=False)
        self._apm.set_stream_delay_ms(0)  # AEC3 finds the real delay itself

    def process(self, frame, far):
        out = bytearray()
        for i in (0, HALF):
            ref = self._rtc.AudioFrame(far[i:i + HALF].tobytes(), RATE, 1, HALF)
            self._apm.process_reverse_stream(ref)
            near = self._rtc.AudioFrame(frame[i * 2:(i + HALF) * 2], RATE, 1, HALF)
            self._apm.set_stream_delay_ms(0)
            self._apm.process_stream(near)
            out += bytes(near._data)
        return bytes(out)


def rms(samples):
    samples = np.asarray(samples, dtype=np.float64)
    return float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0


class EchoSuppressor:
    """No canceller: learn how loud Jarvis's voice comes back into the mic (the coupling, from frames while it talks)
    and only count a frame as the user's speech if it's `margin_db` above that."""

    def __init__(self):
        self.coupling = None                     # mic level / played level, while only Jarvis talks
        self._ratios = collections.deque(maxlen=150)

    def expected_echo(self, far):
        level = rms(far)
        return 0.0 if self.coupling is None else self.coupling * level

    def learn(self, frame_samples, far):
        level = rms(far)
        if level < 200:
            return
        self._ratios.append(rms(frame_samples) / level)
        if len(self._ratios) >= 10:
            self.coupling = float(np.percentile(self._ratios, 60))

    def is_hers(self, frame_samples, far, margin_db):
        level = rms(frame_samples)
        echo = self.expected_echo(far)
        if rms(far) < 100:   # a pause between words: only room noise and the echo tail
            echo = max(echo, (self.coupling or 0.0) * 300)
        if self.coupling is None:  # not learned yet: be strict
            echo = max(echo, rms(far) * 0.5)
        return level > echo * 10 ** (margin_db / 20)


class EchoFloor:
    """How loud what's left of Jarvis's echo is: the 90th percentile of recent frame levels with nobody interrupting."""

    def __init__(self):
        self._levels = collections.deque(maxlen=150)  # 3 s

    @property
    def value(self):
        return float(np.percentile(self._levels, 90)) if len(self._levels) >= FLOOR_MIN_FRAMES else None

    def learn(self, level):
        self._levels.append(level)

    def above(self, level, factor):
        floor = self.value
        return floor is not None and level > floor * factor


class Frame(bytes):
    """A processed mic frame (the cleaned audio) that remembers the raw mic and what was playing (.raw, .far)."""


class Processor:
    """Runs on the mic reader thread for every 20 ms frame: echo cancellation while Jarvis talks (and for its echo
    tail), a plain pass-through otherwise. Measures its own CPU use."""

    def __init__(self, reference, canceller=None):
        self.reference = reference
        self.canceller = canceller
        self.suppressor = EchoSuppressor()
        self.floor_raw = EchoFloor()    # the echo on the raw mic (while the canceller adapts / without one)
        self.floor_out = EchoFloor()    # what the canceller leaves of it
        self.last_far = np.zeros(FRAME, dtype=np.int16)
        self.busy = 0.0
        self.frames = 0
        self.talked = 0            # frames of Jarvis's voice the canceller has adapted to
        self.enabled = True

    @property
    def converged(self):
        """Has the canceller heard enough of Jarvis to trust its output? (Before that it mutes the user too.)"""
        return self.canceller is not None and self.talked >= CONVERGE_SECONDS * RATE / FRAME

    @property
    def mode(self):
        if not self.enabled or headphones():
            return "off"
        return "cancel" if self.canceller is not None else "suppress"

    def __call__(self, frame):
        if not self.reference.active():
            self.last_far = np.zeros(FRAME, dtype=np.int16)
            return frame
        started = time.perf_counter()
        far = self.reference.chunk(FRAME)
        self.last_far = far
        raw = frame
        if self.mode == "cancel":
            try:
                frame = self.canceller.process(frame, far)
                if rms(far) > 100:
                    self.talked += 1
            except Exception as exc:
                log.warning("[duplex] echo cancellation failed (%s); using echo suppression", exc)
                self.canceller = None
        out = Frame(frame)
        out.raw, out.far = raw, far
        self.busy += time.perf_counter() - started
        self.frames += 1
        return out

    def cpu_percent(self):
        return 100.0 * self.busy / (self.frames * FRAME / RATE) if self.frames else 0.0

    def device_changed(self):
        """Another mic (or speaker) is in use: the echo path is new. The echo levels are learned afresh, the
        canceller starts over (in the background: building one takes a moment) and the headphone check is redone,
        so barge-in thresholds from the earphones never apply to the laptop's speakers and mic."""
        self.voice_changed()
        self.talked = 0
        _headphones["at"] = -1e9
        if self.canceller is not None:
            def rebuild():
                self.canceller = make_canceller()

            threading.Thread(target=rebuild, name="aec-reset", daemon=True).start()

    def voice_changed(self):
        """Another voice is playing (neural <-> offline): its echo level is learned afresh. Until FLOOR_MIN_FRAMES of
        it were heard (200 ms), nothing counts as an interruption over it."""
        self.floor_raw = EchoFloor()
        self.floor_out = EchoFloor()


def make_canceller():
    """The echo canceller if it's wanted and installed, else None (echo suppression)."""
    if (getattr(config, "ECHO_CANCEL", "auto") or "auto").lower() == "off":
        return None
    try:
        canceller = EchoCanceller()
        log.info("[duplex] echo cancellation: %s", canceller.name)
        return canceller
    except Exception as exc:
        log.info("[duplex] no echo canceller (%s); using echo suppression. pip install livekit", exc)
        return None


# ---------------------------------------------------------------- the barge-in watcher
class Interruption:
    """What happened while Jarvis talked: the audio of what was said (for the next listen), or its transcript."""

    def __init__(self, frames, at):
        self.frames = frames
        self.at = at                 # when the user's speech was confirmed (monotonic)
        self.paused_at = None        # when the voice was paused
        self.pre = len(frames)        # frames from before it was noticed
        self.echo_possible = True     # could it be Jarvis's own voice? (see classify)
        self.text = None
        self.kind = None             # "stop" | "command" | "echo" | "nothing"


class Watcher(threading.Thread):
    """Reads the mic while it's Jarvis's turn and decides when the user is talking over it (or while it thinks).

    voice: the Voice (pause_speaking / resume_speaking / stop_speaking / spoken_texts / transcribe / is_speaking /
    reply_pending). hold: watch until stop() (a whole turn: thinking, waiting for the voice, gaps between sentences);
    otherwise only while it talks, letting go once it's quiet."""

    def __init__(self, voice, mic, detector, processor, clock=time.monotonic, hold=False):
        super().__init__(name="barge-in", daemon=True)
        self.voice, self.mic, self.detector, self.processor = voice, mic, detector, processor
        self._clock = clock
        self.hold = hold
        self._quit = threading.Event()
        self._done = threading.Event()
        self.ring = collections.deque(maxlen=PREROLL_FRAMES)
        self.typeahead = []          # what was said before Jarvis started talking (heard during a slow skill)
        self.result = None           # Interruption, once one happened
        self.false_alarms = 0
        self.capturing = False       # recording / transcribing what the user is saying right now
        self._backoff_until = None   # after sound without words: ignore it until it stops (or this time)

    def stop(self, timeout=1.0):
        """Stop watching. Returns the frames heard since the last speech ended (so a sentence started as Jarvis
        finished isn't cut), plus anything said before it started talking. If the user is mid-sentence, waits for
        it (it becomes the next command): two readers on the mic would split the sentence between them."""
        self._quit.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(config.PHRASE_LIMIT + 10 if self.capturing else timeout)
        carry = list(self.typeahead)
        if self.result is None:
            carry += self._trailing_speech()
        return carry

    def _trailing_speech(self):
        frames = list(self.ring)
        voiced = [self.detector.is_speech(f) for f in frames]
        if not any(voiced[-10:]):
            return []
        first = voiced.index(True)
        return frames[max(0, first - 5):]

    def _drain_typeahead(self):
        """Frames already waiting when Jarvis starts talking were spoken during the skill: keep them aside."""
        waiting = self.mic.pending() if hasattr(self.mic, "pending") else 0
        frames = [self.mic.read() for _ in range(waiting)]
        if sum(self.detector.is_speech(f) for f in frames) >= 5:
            self.typeahead = frames

    def run(self):
        try:
            self._drain_typeahead()
            self._watch()
        except Exception:
            log.exception("[duplex] barge-in watcher failed")
        finally:
            self._done.set()

    def _speechy(self, frame):
        """The user's speech in this frame, with Jarvis's echo possibly in it? Once the canceller has adapted, its
        output is clean enough for the speech detector alone. Before that (it mutes everything at first, the user
        too) and without a canceller: the raw mic, and only if it's well above the echo expected from what's playing."""
        proc = self.processor
        if proc is None or proc.mode == "off":
            return self.detector.is_speech(frame)
        if proc.mode == "cancel" and proc.converged:
            level = rms(np.frombuffer(frame, dtype=np.int16))
            hers = self.detector.is_speech(frame) and (not proc.reference.playing
                                                         or proc.floor_out.above(level, FLOOR_AFTER))
            if not hers and proc.reference.playing:
                proc.floor_out.learn(level)
            return hers
        raw = getattr(frame, "raw", None)
        far = getattr(frame, "far", None)
        mic = raw if raw is not None else frame
        far = far if far is not None else proc.last_far
        samples = np.frombuffer(mic, dtype=np.int16)
        level = rms(samples)
        if not self.detector.is_speech(mic):
            proc.suppressor.learn(samples, far)
            if proc.reference.playing:
                proc.floor_raw.learn(level)
            return False
        if not proc.reference.playing:  # paused, or just the echo tail: the voice is held, speech is the user's
            return True
        margin = SENSITIVITY[sensitivity()][1]
        hers = proc.suppressor.is_hers(samples, far, margin) and proc.floor_raw.above(level, FLOOR_BEFORE)
        if not hers:
            proc.suppressor.learn(samples, far)
            proc.floor_raw.learn(level)
        return hers

    def _watch(self):
        from jarvis import stop_listener

        need_ms, _ = SENSITIVITY[sensitivity()]
        need = need_ms // 20
        quiet_need = min(need, QUIET_NEED_MS // 20)
        window = collections.deque(maxlen=max(need + 10, 30))
        loud = collections.deque(maxlen=window.maxlen)  # raw mic level of each frame in the window, if it was speech
        calm = 0
        quiet_since = None
        while not self._quit.is_set():
            if stop_listener.ACTIVE.is_set():  # a long action's "Hey Jarvis, ruk" listener has the mic
                window.clear()
                time.sleep(0.05)
                continue
            echo = self.processor.reference.active()
            if self.voice.is_speaking() or echo:
                quiet_since = None
            elif not self.hold:  # the reply is over: let go, so what's said next waits in the mic buffer for listen()
                quiet_since = quiet_since or self._clock()
                if self._clock() - quiet_since > TAIL_SECONDS and not any(list(window)[-5:]):
                    return
            frame = self.mic.read()
            self.ring.append(frame)
            speech = self._speechy(frame) if echo else self.detector.is_speech(frame)
            if self._backoff_until is not None:  # the same sound without words: wait for it to stop
                calm = calm + 1 if not self.detector.is_speech(frame) else 0
                if calm < BACKOFF_QUIET_FRAMES and self._clock() < self._backoff_until:
                    continue
                self._backoff_until = None
                window.clear()
                loud.clear()
            window.append(speech)
            loud.append(self._level(frame) if speech else None)
            if echo:
                if sum(window) >= need and self.voice.is_speaking() and self._near(loud):
                    if not self._interrupted():
                        return
                    window.clear()  # a false alarm: it carried on talking, keep watching
                    loud.clear()
            else:
                if sum(window) >= quiet_need and (self.hold or self.voice.is_speaking()) and self._near(loud):
                    if not self._heard_while_quiet():
                        return
                    window.clear()
                    loud.clear()

    @staticmethod
    def _level(frame):
        """The frame's level on the raw mic (the canceller also takes some of the user's voice away)."""
        raw = getattr(frame, "raw", None)
        return rms(np.frombuffer(raw if raw is not None else frame, dtype=np.int16))

    def _near(self, loud):
        """Is the speech in the window the user's (about as loud as they usually are), not someone across the room
        or the TV? A distant voice is let go: the window keeps sliding, nothing is paused."""
        level = getattr(self.voice, "voice_level", None)
        if level is None:
            return True
        voiced = [x for x in loud if x is not None]
        if level.near(voiced, NEAR_MARGIN_DB[sensitivity()]):
            return True
        if not getattr(self, "_logged_far", False):
            self._logged_far = True
            log.info("[barge-in] a voice quieter than yours (%.0f dB vs your usual %.0f): ignored",
                     _db(float(np.median(voiced))), level.level_db)
        return False

    def _pcm(self, hit, frames=None):
        """The audio of an interruption for speech recognition. Until the canceller has adapted, its output mutes the
        user too (live: the "ruk" sent was silent, loudest frame 462): then the raw mic, from just before the voice
        that set it off (older frames are mostly Jarvis's own voice)."""
        frames = hit.frames if frames is None else frames
        proc = self.processor
        if proc is not None and proc.mode == "cancel" and not proc.converged:
            frames = frames[max(0, hit.pre - RAW_PREROLL_FRAMES):]
            return b"".join(getattr(f, "raw", None) or f for f in frames)
        return b"".join(frames)

    def _hear_out(self, hit):
        """Record the rest of what's being said (the voice is held, so the mic is clean) and transcribe it all."""
        from jarvis import audio

        self.capturing = True
        heard = list(hit.frames)
        early = {}

        def read():
            frame = self.mic.read()
            heard.append(frame)
            if len(heard) - len(hit.frames) == EARLY_CHECK_FRAMES:  # still going: are there words in it at all?
                pcm = self._pcm(hit, heard)
                threading.Thread(target=lambda: early.setdefault("text", self.voice.transcribe(pcm) or ""),
                                 name="barge-in-early", daemon=True).start()
            return frame

        def no_words():
            return "text" in early and not early["text"].strip()

        try:
            rest = audio.record_phrase(read, self.detector, phrase_limit=config.PHRASE_LIMIT,
                                       already_speaking=True, abandon=no_words)
            if not rest and no_words():  # a TV, chatter across the room: don't hold the reply until it stops
                log.info("[barge-in] %.1f s of sound without words: carrying on",
                         (len(heard) - len(hit.frames)) * FRAME / RATE)
                hit.text, hit.kind = "", "nothing"
                self._backoff_until = self._clock() + BACKOFF_SECONDS
                return
            hit.frames = heard[:len(hit.frames) + len(rest) // audio.FRAME_BYTES]  # (a prefix of what was read)
            hit.text = (self.voice.transcribe(self._pcm(hit)) or "").strip()
            hit.kind = classify(hit.text, self.voice.spoken_texts(), hit.echo_possible)
        finally:
            self.capturing = False

    def _interrupted(self):
        """A voice while Jarvis talks: pause, tell the user from its own echo, decide. True if it was a false alarm
        (the voice carries on)."""
        at = self._clock()
        self.voice.pause_speaking()
        hit = Interruption(list(self.ring), at)
        hit.paused_at = self._clock()
        log.info("[barge-in] a voice while speaking: paused in %.0f ms", (hit.paused_at - at) * 1000)
        # its own echo stops the moment it pauses (after the room's tail); a person keeps talking
        probe = [self.mic.read() for _ in range(PROBE_FRAMES)]
        hit.frames += probe
        still = sum(self.detector.is_speech(f) for f in probe[PROBE_SKIP:]) * 2 >= PROBE_FRAMES - PROBE_SKIP
        hit.echo_possible = not still  # still talking with the voice held: a person, not its echo
        if still:
            self._hear_out(hit)
        else:  # quiet again at once: most likely its echo. Carry on now, and check the words meanwhile ("ruk" is short)
            self.voice.resume_speaking()
            self.capturing = True
            try:
                hit.text = (self.voice.transcribe(self._pcm(hit)) or "").strip()
                hit.kind = classify(hit.text, self.voice.spoken_texts())
            finally:
                self.capturing = False
        log.info("[barge-in] heard %r -> %s%s", hit.text, hit.kind, "" if still else " (it had already carried on)")
        self.ring.clear()
        if hit.kind in ("nothing", "echo"):
            self.false_alarms += 1
            self.voice.resume_speaking()
            return True
        self.result = hit
        self.voice.stop_speaking(interrupted=True)
        return False

    def _heard_while_quiet(self):
        """The user spoke while Jarvis was quiet: thinking, waiting for its voice, between sentences, or done. Hold
        whatever is about to play, hear it out, decide. True to keep watching."""
        at = self._clock()
        replying = self.voice.reply_pending()
        self.voice.pause_speaking()  # a sentence that starts now waits
        hit = Interruption(list(self.ring), at)
        hit.echo_possible = self.processor.reference.active()  # only its echo tail, right after a sentence
        self._hear_out(hit)
        log.info("[barge-in] heard %r while %s -> %s", hit.text, "it was thinking" if replying else "quiet", hit.kind)
        self.ring.clear()
        if hit.kind in ("nothing", "echo"):
            self.voice.resume_speaking()
            return True
        self.result = hit
        if replying or self.voice.reply_pending():
            self.voice.stop_speaking(interrupted=True)
        else:  # the reply was over: it's just the next thing the user says
            self.voice.resume_speaking()
        return False
