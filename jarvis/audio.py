"""Microphone audio: one always-open 16 kHz stream, speech detection (webrtcvad + energy), offline wake word.

Everything works on 20 ms frames of 16-bit mono PCM (320 samples, 640 bytes):
* MicStream      opened once at startup and kept open (no re-opening per listen)
* SpeechDetector webrtcvad, gated by an energy threshold = calibrated ambient level x 1.3
* record_phrase  waits for speech, stops after END_SILENCE_MS of silence (or the phrase limit)
* WakeWord       openWakeWord's pretrained "hey jarvis" model, run locally on the stream
"""
import collections
import logging
import threading
import time

import config
from jarvis import timing

log = logging.getLogger(__name__)

RATE = 16000
FRAME = 320                  # samples per 20 ms frame
FRAME_MS = 20
FRAME_BYTES = FRAME * 2
ENERGY_FACTOR = 1.3          # speech must be this much louder than the calibrated room level
MIN_ENERGY = 120.0           # floor so a very quiet room doesn't make every click "speech"
RECALIBRATE_IDLE_SECONDS = 600
RELAX_SECONDS = 45           # while idle, the room is looked at again this often ...
RELAX_WINDOW = 30.0          # ... over its last 30 s; a quieter room lowers the threshold at once (never under the
                             # floor). Live (2026-12-24): started during loud talk, the threshold was 4608 for 10 min.
RELAX_FACTOR = 0.9           # only a real change (10%) is worth a log line
PEAK_FACTOR = 1.1            # ... and louder than the room's noise peaks (90th percentile of its frames)
PEAK_CAP = 2.0               # a "peak" over 2x the plain threshold is someone talking during the measurement: capped,
PEAK_MAX = 400.0             # ... and never over this (a loud room is handled by its median, as before). Live: a
                             # measurement during talk gave 1205 with a 3x cap: a voice at the mic could be missed.


def rms(frame):
    import numpy as np

    samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0


# ---------------------------------------------------------------- microphone
def input_devices(pa=None):
    """[(index, name)] for every microphone Windows reports (MME devices, no duplicates)."""
    import pyaudio

    own = pa is None
    pa = pa or pyaudio.PyAudio()
    try:
        seen, devices = set(), []
        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            name = str(info.get("name", "")).strip()
            if info.get("maxInputChannels", 0) > 0 and info.get("hostApi", 0) == 0 and name and name not in seen:
                seen.add(name)
                devices.append((i, name))
        return devices
    finally:
        if own:
            pa.terminate()


def input_device_index(pa=None):
    """The device chosen in Settings (MIC_DEVICE: part of its name), or None for the Windows default."""
    import config

    wanted = (getattr(config, "MIC_DEVICE", "") or "").strip().lower()
    if not wanted:
        return None
    try:
        for index, name in input_devices(pa):
            if wanted in name.lower():
                return index
    except Exception:
        log.debug("couldn't list microphones", exc_info=True)
    log.warning("[audio] microphone %r not found; using the Windows default", wanted)
    return None


STALL_SECONDS = 5.0          # no audio for this long: the stream is stuck (device asleep, unplugged): reopen it
DEVICE_CHECK_SECONDS = 3.0   # how often the list of microphones is checked for a plug / unplug
RETRY_SECONDS = 3.0          # a mic that can't be opened is tried again this often
BUFFER_SECONDS = 10          # audio kept while the listening loop is busy (a network call, a slow moment)
SILENCE = b"\x00" * FRAME_BYTES
ROOM_SECONDS = 1.0           # after every (re)open the room is measured on the new mic for this long


class MicInfo:
    """The mic in use: its name, the rate it was opened at (its own rate: resampled to 16 kHz here), channels, and the
    room level measured on it in the first ROOM_SECONDS (median / 90th percentile of the frame RMS)."""

    def __init__(self, name, rate, channels=1, median=None, p90=None, first=False):
        self.name, self.rate, self.channels = name, rate, channels
        self.median, self.p90, self.first = median, p90, first

    def __repr__(self):
        return f"MicInfo({self.name!r}, {self.rate} Hz, {self.channels} ch, room {self.median}/{self.p90})"


def _device_info(pa, device):
    """PortAudio's info for this device (or the default input), {} if it can't be read."""
    try:
        info = pa.get_device_info_by_index(device) if device is not None else pa.get_default_input_device_info()
        return dict(info or {})
    except Exception:
        return {}


class Resampler:
    """Native rate -> 16 kHz for a continuous stream: low-pass first (a windowed-sinc FIR below 8 kHz, so a 44.1 or
    48 kHz mic's high frequencies don't fold back into the speech band), then linear interpolation at fractional
    positions carried from one block to the next (no clicks or drift at block edges). Whole 20 ms frames come out;
    the remainder waits for the next block.

    It replaced per-block np.interp, which restarted at every block and had no anti-aliasing filter."""

    TAPS = 63

    def __init__(self, source_rate, target_rate=RATE):
        import numpy as np

        self.source, self.target = source_rate, target_rate
        self.step = source_rate / target_rate
        cutoff = 0.45 * target_rate / source_rate          # cycles per input sample (0.5 = Nyquist): ~7.2 kHz
        n = np.arange(self.TAPS) - (self.TAPS - 1) / 2
        taps = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(self.TAPS)
        self.taps = (taps / taps.sum()).astype(np.float64)
        self._history = np.zeros(self.TAPS - 1)             # the input the filter still needs
        self._filtered = np.zeros(0)                        # filtered input not yet interpolated
        self._pos = 0.0                                     # next output position in _filtered
        self._out = bytearray()

    def process(self, raw, channels=1):
        """16-bit PCM at the source rate in, a list of whole 640-byte frames out (maybe none)."""
        import numpy as np

        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float64)
        if channels > 1:
            samples = samples[:len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
        data = np.concatenate([self._history, samples])
        self._history = data[-(self.TAPS - 1):]
        filtered = np.concatenate([self._filtered, np.convolve(data, self.taps, mode="valid")])
        last = len(filtered) - 1
        if last >= 1 and self._pos <= last:
            count = int((last - self._pos) // self.step) + 1
            positions = self._pos + self.step * np.arange(count)
            out = np.interp(positions, np.arange(len(filtered)), filtered)
            self._out += np.clip(np.round(out), -32768, 32767).astype(np.int16).tobytes()
            self._pos = positions[-1] + self.step
        keep = max(0, int(self._pos) - 1) if last >= 1 else 0
        self._filtered = filtered[keep:]
        self._pos -= keep
        frames = []
        while len(self._out) >= FRAME_BYTES:
            frames.append(bytes(self._out[:FRAME_BYTES]))
            del self._out[:FRAME_BYTES]
        return frames


def input_device_count():
    """How many audio inputs Windows has right now (changes when a mic is plugged in or out). None off Windows."""
    try:
        import ctypes

        return int(ctypes.windll.winmm.waveInGetNumDevs())
    except Exception:
        return None


class MicStream:
    """The microphone, opened once and kept alive. read() returns one 20 ms frame at 16 kHz, always.

    A reader thread does the blocking reads and queues the frames (up to BUFFER_SECONDS), so a busy moment in the
    listening loop never loses audio. If no frame arrives for STALL_SECONDS, the stream errors (unplugged, resumed
    from sleep), or the list of microphones changes, the stream is replaced ("mic restarted"): a reader stuck in a
    dead device is abandoned and the old stream is closed in the background. While no mic can be opened, read()
    returns silence, tries again every RETRY_SECONDS, and on_state("problem") / on_state("ok") report it.

    Live (2026-12-02), the earlier design (polling get_read_available) stalled after the loop fell behind once."""

    def __init__(self, on_state=None, pyaudio_module=None, clock=time.monotonic, sleep=time.sleep, on_change=None):
        self.on_state = on_state or (lambda state: None)
        self.on_change = on_change    # on_change(MicInfo) after every (re)open, once the room was measured on it
        self._pyaudio = pyaudio_module
        self._clock, self._sleep = clock, sleep
        self._cond = threading.Condition()
        self._queue = collections.deque(maxlen=BUFFER_SECONDS * 1000 // FRAME_MS)
        self._error = None
        self._generation = 0
        self._closed = False
        self._pa = self._stream = None
        self.native_rate = RATE
        self.channels = 1
        self.device_name = ""
        self.info = None              # MicInfo of the mic in use, once its room level is measured
        self._opens = 0
        self.frames = 0               # frames captured, for the heartbeat's frames/sec
        self.restarts = 0
        self.last_restart = None      # (wall-clock time, reason)
        self.broken = False
        self.processor = None         # duplex.Processor: echo cancellation, run on every frame as it arrives
        self._devices = input_device_count()
        self._checked = clock()
        self._retry_at = 0.0
        self._open()                  # raises if there's no microphone at all (Voice falls back)
        self._start_reader()

    # ------------------------------------------------------------ opening, the reader, closing
    def _module(self):
        if self._pyaudio is None:
            import pyaudio

            self._pyaudio = pyaudio
        return self._pyaudio

    def _open(self):
        """Open the chosen mic (or the Windows default) at its OWN rate and resample here. Measured live
        (2026-12-24): the laptop mic opened at 16 kHz lost about 6% of its audio (46.9 frames/s instead of 50, in
        gaps) through the driver's own conversion; at its native 44.1 kHz all 50 arrived. A mic that refuses its
        own rate in mono is tried at 16 kHz, then in stereo (mixed down here)."""
        pyaudio = self._module()
        self._pa = pyaudio.PyAudio()
        device = input_device_index(self._pa)
        info = _device_info(self._pa, device)
        native = int(float(info.get("defaultSampleRate") or RATE))
        tries = [(native, 1)] + ([(RATE, 1)] if native != RATE else [])
        if int(info.get("maxInputChannels") or 1) >= 2:
            tries.append((native, 2))
        error = None
        for rate, channels in tries:
            try:
                self._stream = self._pa.open(format=pyaudio.paInt16, channels=channels, rate=rate, input=True,
                                             frames_per_buffer=int(FRAME * rate / RATE), input_device_index=device)
            except OSError as exc:
                error = exc
                continue
            self.native_rate, self.channels = rate, channels
            self.device_name = str(info.get("name", "") or "").strip() or "default microphone"
            self._opens += 1
            log.info("[audio] microphone: %s at %d Hz, %d channel%s%s", self.device_name, rate, channels,
                     "s" if channels > 1 else "", "" if rate == RATE else " (resampled to 16 kHz)")
            return
        raise error

    def _start_reader(self):
        with self._cond:
            self._generation += 1
            self._error = None
            generation, stream = self._generation, self._stream
            info = MicInfo(self.device_name, self.native_rate, self.channels, first=self._opens <= 1)
        threading.Thread(target=self._reader, args=(generation, stream, info), name="mic-reader", daemon=True).start()

    def _reader(self, generation, stream, info):
        rate, channels = info.rate, info.channels
        need = int(FRAME * rate / RATE)
        converter = None if rate == RATE and channels == 1 else Resampler(rate)
        room, room_frames = [], int(ROOM_SECONDS * 1000 / FRAME_MS)
        while generation == self._generation and not self._closed:
            try:
                raw = stream.read(need, exception_on_overflow=False)
            except Exception as exc:
                with self._cond:
                    if generation == self._generation:
                        self._error = exc
                        self._cond.notify_all()
                return
            for frame in ([raw] if converter is None else converter.process(raw, channels)):
                if room is not None:
                    room.append(rms(frame))
                    if len(room) >= room_frames:
                        self._room_measured(generation, info, room)
                        room = None
                processor = self.processor
                if processor is not None:
                    try:
                        frame = processor(frame)
                    except Exception as exc:  # never lose the mic over the echo canceller
                        log.warning("[audio] frame processing failed (%s); turning it off", exc)
                        self.processor = None
                with self._cond:
                    if generation != self._generation:
                        return
                    self._queue.append(frame)
                    self.frames += 1
                    self._cond.notify_all()

    def _room_measured(self, generation, info, levels):
        """The first second on a newly opened mic: its room level, then on_change (the listener recalibrates)."""
        levels = sorted(levels)
        info.median = round(levels[len(levels) // 2], 1)
        info.p90 = round(levels[min(len(levels) - 1, int(len(levels) * 0.9))], 1)
        if generation != self._generation:
            return
        self.info = info
        if self.on_change is not None:
            try:
                self.on_change(info)
            except Exception:
                log.exception("mic change callback failed")

    @staticmethod
    def _close_quietly(stream, pa):
        for step in (lambda: stream.stop_stream(), lambda: stream.close(), lambda: pa.terminate()):
            try:
                step()
            except Exception:
                pass

    def restart(self, reason):
        """Replace the stream (a new PyAudio, so a newly plugged mic is seen). True if the new one works."""
        from datetime import datetime

        with self._cond:
            self._generation += 1          # the old reader stops (or is abandoned if it's stuck in a dead device)
            old_stream, old_pa = self._stream, self._pa
            self._queue.clear()
            self._error = None
        if old_stream is not None:       # closing can take seconds (seen live): not on the listening loop's time
            threading.Thread(target=self._close_quietly, args=(old_stream, old_pa), name="mic-close",
                             daemon=True).start()
        try:
            self._open()
        except Exception as exc:
            self._stream = self._pa = None
            if not self.broken:
                log.warning("[audio] mic problem (%s): %s; trying again every %d s", reason, exc, RETRY_SECONDS)
                self.broken = True
                self._notify("problem")
            self._retry_at = self._clock() + RETRY_SECONDS
            return False
        self._start_reader()
        self.restarts += 1
        self.last_restart = (datetime.now(), reason)
        self._devices = input_device_count()
        log.warning("[audio] mic restarted (%s): now %s at %d Hz", reason, self.device_name, self.native_rate)
        if self.broken:
            self.broken = False
            self._notify("ok")
        return True

    def _notify(self, state):
        try:
            self.on_state(state)
        except Exception:
            log.exception("mic state callback failed")

    # ------------------------------------------------------------ reading
    def _check_devices(self):
        now = self._clock()
        if now - self._checked < DEVICE_CHECK_SECONDS:
            return
        self._checked = now
        count = input_device_count()
        if count is not None and self._devices is not None and count != self._devices:
            self.restart(f"microphones changed: {self._devices} -> {count}")
        elif count is not None:
            self._devices = count

    def read(self):
        if self.broken:
            if self._clock() >= self._retry_at:
                self.restart("trying the mic again")
            if self.broken:
                self._sleep(FRAME_MS / 1000)
                return SILENCE
        self._check_devices()
        with self._cond:
            deadline = time.monotonic() + STALL_SECONDS
            while not self._queue and self._error is None:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(min(left, 0.25))
            if self._queue:
                return self._queue.popleft()
            error = self._error
        self.restart(f"stream error: {error}" if error is not None else f"no audio for {STALL_SECONDS:.0f} s")
        return SILENCE

    def pending(self):
        """Frames waiting to be read."""
        with self._cond:
            return len(self._queue)

    def flush(self):
        """Throw away audio buffered while Jarvis was busy (e.g. its own voice)."""
        with self._cond:
            self._queue.clear()

    def close(self):
        with self._cond:
            self._closed = True
            self._generation += 1
            self._cond.notify_all()
        if self._stream is not None:
            self._close_quietly(self._stream, self._pa)


def resample(raw, source_rate, target_rate):
    """One-off resampling of a whole clip (no filter state). The live mic uses Resampler."""
    import numpy as np

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    count = int(len(samples) * target_rate / source_rate)
    if count <= 0:
        return b""
    positions = np.linspace(0, len(samples) - 1, count)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.int16).tobytes()


# ---------------------------------------------------------------- speech detection
class SpeechDetector:
    """Is this 20 ms frame speech? webrtcvad if installed, always gated by an energy threshold."""

    def __init__(self, vad_mode=2):
        self.vad = None
        try:
            import webrtcvad

            self.vad = webrtcvad.Vad(vad_mode)
        except Exception as exc:  # ImportError, or a broken build
            log.info("[audio] webrtcvad unavailable (%s); using the energy threshold only", exc)
        self.ambient = MIN_ENERGY / ENERGY_FACTOR
        self.peak = 0.0                # the room's noise peaks (p90 of the frame levels), capped
        self.calibrated_at = 0.0
        self._quiet = collections.deque(maxlen=250)  # recent non-speech frame levels (5 s)
        self._levels = collections.deque(maxlen=int(RELAX_WINDOW * 1000 / FRAME_MS))  # every frame's level (30 s)
        self._relaxed_at = time.monotonic()

    @property
    def threshold(self):
        """Speech must be louder than the room's usual level x 1.3 and its noise peaks. Live (2026-12-24): on the
        laptop mic (fan, typing) the median was ~45 but a tenth of the frames reached 120-220, over the 120 floor:
        a 40 ms blip of noise became a "phrase" with no words, four times in a row."""
        return max(self.plain, self.peak * PEAK_FACTOR)

    @property
    def plain(self):
        """The threshold from the room's usual level alone (no noise peaks): what 'quiet' means here."""
        return max(MIN_ENERGY, self.ambient * ENERGY_FACTOR)

    def set_room(self, ambient, p90=None):
        """A room level measured elsewhere (the first second on a new mic): the speech threshold follows it."""
        self.ambient = float(ambient)
        self.peak = self._capped(p90) if p90 is not None else 0.0
        self.calibrated_at = time.monotonic()
        self._quiet.clear()
        return self.threshold

    def _capped(self, p90):
        return min(float(p90), PEAK_CAP * self.plain, PEAK_MAX)

    def calibrate(self, frames):
        """Set the room level from a list of frames (e.g. 0.5 s of quiet)."""
        levels = sorted(rms(f) for f in frames)
        if levels:
            self.ambient = levels[len(levels) // 2]
            self.peak = self._capped(levels[min(len(levels) - 1, int(len(levels) * 0.9))])
        self.calibrated_at = time.monotonic()
        log.debug("[audio] calibrated: ambient %.0f, threshold %.0f", self.ambient, self.threshold)
        return self.threshold

    def is_speech(self, frame):
        level = rms(frame)
        self._levels.append(level)
        loud = level > self.threshold
        if not loud:
            self._quiet.append(level)
            return False
        if self.vad is None:
            return True
        try:
            return self.vad.is_speech(frame, RATE)
        except Exception:
            return True

    def maybe_relax(self, now=None):
        """Every RELAX_SECONDS while idle: if the last RELAX_WINDOW seconds say the room is quieter than the
        threshold assumes, lower it to match (a loud start-up, people who left, a fan turned off). Never raises it,
        never under MIN_ENERGY. True if it changed."""
        now = time.monotonic() if now is None else now
        if now - self._relaxed_at < RELAX_SECONDS or len(self._levels) < self._levels.maxlen * 0.8:
            return False
        self._relaxed_at = now
        levels = sorted(self._levels)
        median = levels[len(levels) // 2]
        p90 = levels[int(len(levels) * 0.9)]
        plain = max(MIN_ENERGY, median * ENERGY_FACTOR)
        candidate = max(plain, min(p90, PEAK_CAP * plain, PEAK_MAX) * PEAK_FACTOR)
        before = self.threshold
        if candidate >= before * RELAX_FACTOR:
            return False
        self.ambient = median
        self.peak = min(p90, PEAK_CAP * plain, PEAK_MAX)
        log.info("[audio] the room got quieter (median %.0f, p90 %.0f over %.0f s): speech threshold %.0f -> %.0f",
                 median, p90, RELAX_WINDOW, before, self.threshold)
        return True

    def maybe_recalibrate(self):
        """While idle: relax the threshold as soon as the room is quieter (every RELAX_SECONDS), and quietly
        re-measure it from recent quiet frames after 10 idle minutes."""
        if self.maybe_relax():
            return True
        if time.monotonic() - self.calibrated_at < RECALIBRATE_IDLE_SECONDS or len(self._quiet) < 100:
            return False
        levels = sorted(self._quiet)
        self.ambient = levels[len(levels) // 2]
        # quiet frames are the ones under the threshold: their peaks can only lower it (the noise stopped)
        self.peak = min(self.peak, levels[int(len(levels) * 0.9)] * PEAK_FACTOR)
        self.calibrated_at = time.monotonic()
        log.debug("[audio] idle recalibration: threshold %.0f", self.threshold)
        return True


def is_hesitation(frames):
    """Does this voiced stretch sound like "umm" / "hmm" (one steady hum), not words? Words change level and
    sound every few tens of ms; a hum keeps both steady and has few zero crossings."""
    import numpy as np

    if len(frames) < 12:  # under 240 ms: too short to tell
        return False
    levels, crossings = [], []
    for frame in frames:
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        levels.append(float(np.sqrt(np.mean(samples * samples))) + 1.0)
        crossings.append(float(np.mean(np.abs(np.diff(np.signbit(samples).astype(np.int8))))))
    levels = np.array(levels)
    steady = float(np.std(np.log(levels))) < 0.25
    return steady and float(np.mean(crossings)) < 0.06


def end_of_turn_frames(voiced_frames, last_run, silence_ms, short_answer=False):
    """How many quiet frames end the phrase: SHORT_END_SILENCE_MS after a one-word answer to a yes/no question
    ("haan", "nahi"), HESITATION_SILENCE_MS after an "umm", else silence_ms (END_SILENCE_MS)."""
    if short_answer and voiced_frames * FRAME_MS < 700:
        ms = min(silence_ms, getattr(config, "SHORT_END_SILENCE_MS", silence_ms))
    else:
        ms = silence_ms
    if is_hesitation(last_run[-20:]):  # how the last 400 ms sounded: "mujhe ek... ummm"
        ms = max(ms, getattr(config, "HESITATION_SILENCE_MS", silence_ms))
    return max(1, ms // FRAME_MS)


HOLD_SECONDS = 60         # hold to talk: at most this long
HOLD_TAIL_FRAMES = 12     # ... and 240 ms after letting go


def record_phrase(read, detector, timeout=None, phrase_limit=None, silence_ms=None, preroll_ms=300,
                  should_stop=None, carry=None, already_speaking=False, short_answer=False, abandon=None,
                  on_frame=None, hold=None):
    """Record one phrase from read() (a 20 ms frame source). Returns PCM bytes, or b"" if nobody spoke.

    Waits up to `timeout` seconds for speech, keeps `preroll_ms` from before it started, and stops after the end of
    turn: `silence_ms` of silence (adaptive when not given: shorter after one short word, longer after an "umm") or
    `phrase_limit` seconds of speech.
    carry: frames heard before this call (the end of what was said while Jarvis was still talking): read first.
    already_speaking: the user is mid-sentence (an interruption): don't wait for speech to start.
    short_answer: a yes/no question was asked: a short "haan" ends sooner.
    abandon: checked every frame once speech started; True drops the phrase (returns b"").
    on_frame(frame, frames): each frame of the phrase as it's recorded (the chat window's live words).
    hold: "hold to talk" is down while hold() is true: no waiting for speech and no end on silence; letting go ends
    the phrase, HOLD_TAIL_FRAMES later.
    """
    timeout = config.LISTEN_TIMEOUT if timeout is None else timeout
    phrase_limit = config.PHRASE_LIMIT if phrase_limit is None else phrase_limit
    adaptive = silence_ms is None
    silence_ms = config.END_SILENCE_MS if silence_ms is None else silence_ms
    preroll = collections.deque(maxlen=max(1, preroll_ms // FRAME_MS))
    wait_frames = int(timeout * 1000 / FRAME_MS)
    limit_frames = int(phrase_limit * 1000 / FRAME_MS)
    silence_frames = max(1, silence_ms // FRAME_MS)
    carried = collections.deque(carry or ())

    held = {"was": False}

    def next_frame():
        return carried.popleft() if carried else read()

    def holding():
        if hold is None or not hold():
            return False
        held["was"] = True
        return True

    if already_speaking:
        frames = []
    else:
        voiced_run = 0
        for _ in range(wait_frames + len(carried)):  # 2 voiced frames in a row (40 ms) so a click doesn't count
            if should_stop and should_stop():
                return b""
            if holding():
                break
            frame = next_frame()
            preroll.append(frame)
            voiced_run = voiced_run + 1 if detector.is_speech(frame) else 0
            if voiced_run >= 2:
                break
        else:
            return b""
        frames = list(preroll)
    timing.mark("speech")
    quiet, voiced, run, last_run = 0, 0 if held["was"] else 2, [], []
    if held["was"]:
        limit_frames = max(limit_frames, HOLD_SECONDS * 1000 // FRAME_MS)
    while len(frames) < limit_frames:
        if abandon is not None and abandon():
            return b""
        frame = next_frame()
        frames.append(frame)
        if on_frame is not None:
            on_frame(frame, frames)
        if held["was"]:
            if should_stop and should_stop():
                return b""
            voiced += detector.is_speech(frame)
            if holding():
                quiet = 0
                continue
            quiet += 1  # let go: the last word's tail
            if quiet >= HOLD_TAIL_FRAMES:
                break
            continue
        if detector.is_speech(frame):
            quiet, voiced = 0, voiced + 1
            run.append(frame)
            continue
        if run:
            last_run, run = run, []
        quiet += 1
        if adaptive and quiet in (1, 10):  # decide once the pause starts, look again after 200 ms
            silence_frames = end_of_turn_frames(voiced, last_run, silence_ms, short_answer)
        if quiet >= silence_frames:
            frames = frames[:len(frames) - quiet + max(1, quiet // 3)]  # keep a little trailing silence
            break
    timing.mark("end")
    if held["was"] and voiced < 5:
        return b""  # held, but nothing was said
    return b"".join(frames)


# ---------------------------------------------------------------- wake word
def _skip_sklearn_import():
    """openwakeword/__init__ imports its custom-verifier trainer, which pulls in scikit-learn (6-12 s on a
    slow laptop). Jarvis never trains verifiers, so register a stub for that one module instead."""
    import sys
    import types

    name = "openwakeword.custom_verifier_model"
    if name in sys.modules or "openwakeword" in sys.modules:
        return

    def train_custom_verifier(*args, **kwargs):
        raise NotImplementedError("custom verifier training is disabled in Jarvis")

    stub = types.ModuleType(name)
    stub.train_custom_verifier = train_custom_verifier
    sys.modules[name] = stub


class WakeWord:
    """openWakeWord "hey jarvis", fully offline. Raises on load if the library or model is missing."""

    MODEL = "hey_jarvis"
    CHUNK_FRAMES = 4  # openWakeWord scores 80 ms chunks (4 x 20 ms)
    PENDING_CHUNKS = 5  # after the personal verifier fires, wait up to 400 ms for the base model to agree

    def __init__(self, sensitivity=None, load_verifier=True):
        self.base_sensitivity = config.WAKE_SENSITIVITY if sensitivity is None else sensitivity
        self.sensitivity = self.base_sensitivity
        self.model = self._load()
        self._buffer = []
        self.last_score = 0.0   # the latest 80 ms chunk's score (near-miss logging, "test wake word")
        self.chunks = 0         # 80 ms chunks scored so far
        self.base_score = 0.0   # the hey_jarvis model's own score for it
        self._recent_base = collections.deque(maxlen=12)  # its scores over the last second
        self._pending = None    # chunks since the verifier fired, while waiting for the base model
        self.verifier = None    # the personal verifier ("train my voice"), when there is one
        self._verifier_stamp = None
        self.trained_threshold = None  # the verifier's own threshold (from training)
        self.mic_threshold = None      # ... recalibrated for the mic in use (jarvis.wake_mic), when it has been
        self.mic_name = None           # the mic in use: training may have given it a model of its own
        self.model_name = None         # the verifier file in use
        if load_verifier:
            self.reload_verifier()

    # ------------------------------------------------------------ the personal verifier
    def _stamp(self):
        from jarvis import wake_training

        try:
            return (wake_training.info_path().stat().st_mtime, wake_training.verifier_path().stat().st_mtime)
        except OSError:
            return None

    def reload_verifier(self):
        """Load data/wake/verifier.* if it's there (else the plain hey_jarvis model), and set the threshold from
        it and Settings > Hey Jarvis sensitivity (WAKE_LEVEL)."""
        from jarvis import wake_training

        level = getattr(config, "WAKE_LEVEL", "medium")
        loaded = wake_training.load(self.mic_name)
        self._verifier_stamp = self._stamp()
        if loaded is None:
            self.verifier = None
            self.sensitivity = wake_training.level_threshold(self.base_sensitivity, level)
            return False
        self.verifier, info = loaded
        self.model_name = info.get("model")
        self.trained_threshold = float(info.get("threshold", 0.5))
        self.sensitivity = wake_training.level_threshold(self.mic_threshold or self.trained_threshold, level)
        self.confirm_base = float(info.get("confirm_base", wake_training.CONFIRM_BASE))
        log.info("[wake] your personal wake word model is on (threshold %.2f, %s sensitivity)", self.sensitivity,
                 level)
        return True

    def use_mic(self, name):
        """The mic in use changed: its own personal model and threshold, if training made one for it (else the
        default model). The per-mic room calibration (set_mic_threshold) comes after. True if the model changed."""
        if name == self.mic_name:
            return False
        before = self.model_name
        self.mic_name, self.mic_threshold = name, None
        self.reload_verifier()
        return self.model_name != before

    def set_mic_threshold(self, threshold):
        """The personal verifier's threshold for the mic in use (None: back to the trained one). Settings > Hey
        Jarvis sensitivity still moves it."""
        from jarvis import wake_training

        self.mic_threshold = threshold
        if self.verifier is not None:
            base = threshold or self.trained_threshold or 0.5
            self.sensitivity = wake_training.level_threshold(base, getattr(config, "WAKE_LEVEL", "medium"))

    def maybe_reload(self):
        """Pick up a model trained in the Settings window (another process) without a restart."""
        if self._stamp() != self._verifier_stamp:
            self.reload_verifier()

    def _load(self):
        _skip_sklearn_import()
        import openwakeword
        import openwakeword.utils
        from openwakeword.model import Model

        try:
            return Model(wakeword_models=[self.MODEL], inference_framework="onnx")
        except (ValueError, FileNotFoundError, OSError):
            log.info("[wake] downloading the %s model (one time)...", self.MODEL)
            openwakeword.utils.download_models([self.MODEL])
            return Model(wakeword_models=[self.MODEL], inference_framework="onnx")

    def feed(self, frame):
        """Add a 20 ms frame. Returns True when the wake word is heard, "confirm" when the personal verifier heard
        it but the base model barely did (plain "Jarvis": the caller checks the transcript), else False."""
        import numpy as np

        self._buffer.append(frame)
        if len(self._buffer) < self.CHUNK_FRAMES:
            return False
        chunk = np.frombuffer(b"".join(self._buffer), dtype=np.int16)
        self._buffer = []
        scores = self.model.predict(chunk)
        self.chunks = getattr(self, "chunks", 0) + 1
        base = float(max(scores.values())) if scores else 0.0
        self.base_score = score = base
        self._recent_base.append(base)
        if self.verifier is not None:
            try:
                score = self.verifier.score(np.asarray(self.model.preprocessor.get_features(16))[0])
            except Exception:
                log.debug("verifier failed; using the base score", exc_info=True)
        self.last_score = float(score)
        confirm_base = getattr(self, "confirm_base", 0.1)
        if self._pending is not None:  # the verifier fired; the base model peaks ~0.25 s later (seen in traces)
            self._pending += 1
            if max(self._recent_base) >= confirm_base:
                self.reset()
                return True
            if self._pending >= self.PENDING_CHUNKS:
                self.reset()
                return "confirm"  # the base model never rose: plain "Jarvis"? the caller checks the words
            return False
        if score >= self.sensitivity:
            log.debug("[wake] heard (score %.2f, base %.2f)", score, base)
            if self.verifier is None or max(self._recent_base) >= confirm_base:
                self.reset()
                return True
            self._pending = 0
        return False

    @property
    def pending(self):
        """The personal verifier fired and the base model's answer is awaited (a few chunks)."""
        return getattr(self, "_pending", None) is not None

    def reset(self):
        self._buffer = []
        if hasattr(self, "_recent_base"):
            self._recent_base.clear()
        self._pending = None
        try:
            self.model.reset()
        except Exception:
            pass
