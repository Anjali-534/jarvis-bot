"""Switching microphones (earphones in / out) while Jarvis runs.

The real log this comes from (2026-12-24, earphones unplugged mid-session):

    [audio] mic restarted (microphones changed: 2 -> 1)
    [heartbeat] Listening... | mic 46 frames/s | mic restarts 1 (last 14:06:02: microphones changed: 2 -> 1) | ...
    You said: where were you
    [listen] heard 0.5 s of speech but couldn't make out words   (x4)

Why: the laptop mic was opened at 16 kHz (it runs at 44.1 kHz): about 6% of its audio was lost in gaps (46.9 frames/s
measured, 50 at its own rate). The speech threshold was still the earphones' (their room level ~3: the 120 floor),
but the laptop mic's fan / typing noise peaks at 120-220, so 40 ms blips of noise became 0.5 s "phrases" (300 ms
pre-roll + 2 voiced frames: the shortest phrase there is) with no words. The echo canceller and barge-in levels were
the earphones' (no echo) while Jarvis now played through the laptop speakers.
"""
import collections
import logging
import queue
import threading
import time

import numpy as np
import pytest

import config
from jarvis import audio, duplex, voice

FB = audio.FRAME_BYTES
REAL_RECORD = audio.record_phrase


# ---------------------------------------------------------------- fake devices
class Device:
    """A microphone as PortAudio sees it: its own rate, how loud the room is on it (steady noise plus blips of
    louder noise in `blip_every` of every 10 blocks), and the (rate, channels) its driver refuses."""

    def __init__(self, name, rate, noise, blip=0.0, blip_every=0, channels=1, refuse=()):
        self.name, self.rate, self.noise, self.blip, self.blip_every = name, rate, noise, blip, blip_every
        self.max_channels, self.refuse = channels, set(refuse)

    def info(self):
        return {"name": self.name, "defaultSampleRate": float(self.rate), "maxInputChannels": self.max_channels,
                "hostApi": 0}


AIRPODS = Device("Headset (3- AirPods Pro 2)", 16000, noise=3)
LAPTOP = Device("Microphone (Realtek(R) Audio)", 44100, noise=45, blip=200, blip_every=2)


class DeviceStream:
    def __init__(self, device, rate, channels):
        self.device, self.rate, self.channels = device, rate, channels
        self.blocks = 0
        self.closed = threading.Event()
        self.rng = np.random.default_rng(7)

    def read(self, n, exception_on_overflow=False):
        if self.closed.is_set():
            raise OSError("stream closed")
        level = self.device.blip if self.blocks % 10 < self.device.blip_every else self.device.noise
        # room noise (fan hum, typing) lives below 4 kHz: coarse noise stretched to the mic's rate, scaled to `level`
        coarse = self.rng.normal(0, 1, max(4, n * 4000 // self.rate))
        samples = np.interp(np.linspace(0, len(coarse) - 1, n), np.arange(len(coarse)), coarse)
        samples *= level / (samples.std() or 1)
        if self.channels > 1:
            samples = np.repeat(samples, self.channels)
        self.blocks += 1
        time.sleep(0.0005)
        return np.clip(samples, -32768, 32767).astype(np.int16).tobytes()

    def stop_stream(self):
        pass

    def close(self):
        self.closed.set()


class FakePyAudio:
    """pyaudio stand-in: PyAudio() sees the current default device; open() records what was asked for."""
    paInt16 = 8

    def __init__(self, env):
        self.env, self.opens, self.streams = env, [], []
        module = self

        class PA:
            def get_default_input_device_info(self):
                return module.env["default"].info()

            def get_device_info_by_index(self, index):
                return module.env["default"].info()

            def open(self, **kw):
                device = module.env["default"]
                module.opens.append(dict(kw, device=device.name))
                if (kw["rate"], kw["channels"]) in device.refuse:
                    raise OSError(-9997, "Invalid sample rate")
                stream = DeviceStream(device, kw["rate"], kw["channels"])
                module.streams.append(stream)
                return stream

            def terminate(self):
                pass

        self.PyAudio = PA


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def env(monkeypatch):
    state = {"default": AIRPODS, "count": 2}
    monkeypatch.setattr(audio, "input_device_index", lambda pa=None: None)
    monkeypatch.setattr(audio, "input_device_count", lambda: state["count"])
    return state


def make_mic(env, on_change=None):
    c = Clock()
    module = FakePyAudio(env)
    mic = audio.MicStream(pyaudio_module=module, clock=c, sleep=lambda s: c.advance(s), on_change=on_change)
    return mic, module, c


def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def drain(mic, seconds):
    return [mic.read() for _ in range(int(seconds * 50))]


def unplug_earphones(env, mic, c, to=LAPTOP):
    env["default"], env["count"] = to, env["count"] - 1
    c.advance(audio.DEVICE_CHECK_SECONDS + 0.1)
    mic.read()


# ---------------------------------------------------------------- opening at the mic's own rate
def test_the_mic_is_opened_at_its_own_rate_and_resampled_to_16k(env):
    env["default"] = LAPTOP
    mic, module, _ = make_mic(env)
    try:
        frames = drain(mic, 2)
        assert module.opens[0]["rate"] == 44100 and module.opens[0]["channels"] == 1
        assert module.opens[0]["frames_per_buffer"] == 882          # 20 ms at 44.1 kHz
        assert all(len(f) == FB for f in frames)                     # 320 samples at 16 kHz, always
        stream = module.streams[0]
        assert abs(mic.frames - stream.blocks) <= 1                  # 50 frames a second: nothing lost in the change
        assert mic.native_rate == 44100 and mic.device_name == "Microphone (Realtek(R) Audio)"
    finally:
        mic.close()


def test_a_16k_mic_is_read_as_it_is(env):
    mic, module, _ = make_mic(env)
    try:
        drain(mic, 0.5)
        assert module.opens[0]["rate"] == 16000 and module.opens[0]["frames_per_buffer"] == audio.FRAME
    finally:
        mic.close()


def test_a_mic_that_refuses_its_own_rate_falls_back_to_16k(env):
    env["default"] = Device("Old USB mic", 48000, noise=20, refuse={(48000, 1)})
    mic, module, _ = make_mic(env)
    try:
        assert [o["rate"] for o in module.opens] == [48000, 16000]
        assert all(len(f) == FB for f in drain(mic, 0.5))
    finally:
        mic.close()


def test_a_stereo_only_mic_is_mixed_down(env):
    env["default"] = Device("Array mic", 48000, noise=300, channels=2, refuse={(48000, 1), (16000, 1)})
    mic, module, _ = make_mic(env)
    try:
        assert (module.opens[-1]["rate"], module.opens[-1]["channels"]) == (48000, 2)
        frames = drain(mic, 1)[10:]
        level = np.median([audio.rms(f) for f in frames])
        assert all(len(f) == FB for f in frames) and 200 < level < 320   # both channels averaged, not doubled
    finally:
        mic.close()


def test_the_log_names_the_device_and_rate(env, caplog):
    caplog.set_level(logging.INFO)
    mic, _, c = make_mic(env)
    try:
        drain(mic, 0.2)
        unplug_earphones(env, mic, c)
        assert "microphone: Headset (3- AirPods Pro 2) at 16000 Hz, 1 channel" in caplog.text
        assert ("mic restarted (microphones changed: 2 -> 1): now Microphone (Realtek(R) Audio) at 44100 Hz"
                in caplog.text)
        assert "Microphone (Realtek(R) Audio) at 44100 Hz, 1 channel (resampled to 16 kHz)" in caplog.text
    finally:
        mic.close()


# ---------------------------------------------------------------- the resampler
def _tone(rate, freq, seconds=1.0, amp=8000):
    t = np.arange(int(rate * seconds)) / rate
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def _run(resampler, samples, block, channels=1):
    out = []
    for i in range(0, len(samples) - block + 1, block):
        out += resampler.process(samples[i:i + block].tobytes(), channels)
    return np.frombuffer(b"".join(out), dtype=np.int16).astype(np.float64), out


@pytest.mark.parametrize("rate", [44100, 48000, 22050, 32000])
def test_the_resampler_gives_50_whole_frames_a_second(rate):
    _, frames = _run(audio.Resampler(rate), _tone(rate, 440, 2.0), int(audio.FRAME * rate / audio.RATE))
    assert len(frames) == 100 and all(len(f) == FB for f in frames)


def test_speech_band_passes_and_high_frequencies_dont_fold_back():
    rate = 44100
    speech, _ = _run(audio.Resampler(rate), _tone(rate, 440), 882)
    hiss, _ = _run(audio.Resampler(rate), _tone(rate, 12000), 882)   # above 8 kHz: would alias to 4 kHz
    assert np.sqrt(np.mean(speech[200:] ** 2)) == pytest.approx(8000 / np.sqrt(2), rel=0.02)
    assert np.sqrt(np.mean(hiss[200:] ** 2)) < 20                     # was ~5600 with plain interpolation


def test_no_clicks_at_block_edges():
    """The fractional position is carried across blocks: a clean sine stays a clean sine (block sizes vary)."""
    rate = 44100
    samples = _tone(rate, 440, 2.0)
    resampler, out, i = audio.Resampler(rate), [], 0
    for size in [882, 881, 883, 400, 1500] * 1000:
        if i + size > len(samples):
            break
        out += resampler.process(samples[i:i + size].tobytes())
        i += size
    y = np.frombuffer(b"".join(out), dtype=np.int16).astype(np.float64)[400:]
    n = np.arange(len(y)) / audio.RATE
    basis = np.stack([np.sin(2 * np.pi * 440 * n), np.cos(2 * np.pi * 440 * n), np.ones_like(n)], 1)
    fit, *_ = np.linalg.lstsq(basis, y, rcond=None)
    assert np.abs(y - basis @ fit).max() < 20


# ---------------------------------------------------------------- the room is measured on every new mic
def test_every_device_change_measures_the_room_on_the_new_mic(env):
    changes = []
    mic, _, c = make_mic(env, on_change=changes.append)
    try:
        assert wait_for(lambda: changes)
        first = changes[0]
        assert first.first and first.name == AIRPODS.name and first.rate == 16000 and first.median < 10
        unplug_earphones(env, mic, c)
        assert wait_for(lambda: len(changes) == 2)
        laptop = changes[1]
        assert not laptop.first and laptop.name == LAPTOP.name and laptop.rate == 44100
        assert 30 < laptop.median < 70 and 150 < laptop.p90 < 260   # fan hum, and the louder blips
        assert mic.info is laptop
    finally:
        mic.close()


def test_plugging_back_in_measures_again(env):
    changes = []
    mic, _, c = make_mic(env, on_change=changes.append)
    try:
        assert wait_for(lambda: changes)
        unplug_earphones(env, mic, c)
        assert wait_for(lambda: len(changes) == 2)
        env["default"], env["count"] = AIRPODS, 2
        c.advance(audio.DEVICE_CHECK_SECONDS + 0.1)
        mic.read()
        assert wait_for(lambda: len(changes) == 3)
        assert changes[2].name == AIRPODS.name and changes[2].median < 10
    finally:
        mic.close()


# ---------------------------------------------------------------- the listener follows the mic
class FakeCanceller:
    name = "fake AEC"

    def process(self, frame, far):
        return frame


def bare_voice(tmp_path, mic=None):
    v = voice.Voice.__new__(voice.Voice)
    v.text_mode, v.mute = False, True
    v._language = "en-IN"
    v.mic = mic
    v.detector = audio.SpeechDetector()
    v.detector.vad = None                    # energy only: the same answer on every machine
    v.voice_level = duplex.VoiceLevel(tmp_path / "voice_level.json")
    v.duplex = duplex.Processor(duplex.Reference())
    v.duplex.canceller = FakeCanceller()
    v.wake = None
    v._mic_changed_at = None
    v._unclear, v._unclear_said = 0, False
    return v


def loud_phrase(level=3000, frames=40):
    return np.random.default_rng(1).normal(0, level, frames * audio.FRAME).astype(np.int16).tobytes()


def test_a_device_change_resets_everything_tuned_to_the_old_mic(env, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    rebuilt = []
    monkeypatch.setattr(duplex, "make_canceller", lambda: rebuilt.append(1) or FakeCanceller())
    v = bare_voice(tmp_path)
    mic, _, c = make_mic(env, on_change=lambda info: v._on_mic_change(info))
    v.mic = mic
    try:
        assert wait_for(lambda: mic.info is not None)
        v.voice_level.use_device(mic.device_name)
        for _ in range(duplex.LEVEL_SAMPLES):        # the earphones: close to the mouth, loud
            v.voice_level.learn(loud_phrase(3000), v.detector.threshold)
        assert v.voice_level.level_db is not None
        v.duplex.talked = 500
        old_floors = (v.duplex.floor_raw, v.duplex.floor_out)
        assert v.detector.threshold == audio.MIN_ENERGY          # quiet earphones: the floor

        unplug_earphones(env, mic, c)
        assert wait_for(lambda: mic.info is not None and mic.info.name == LAPTOP.name)
        assert wait_for(lambda: rebuilt)
        # the speech threshold now clears the laptop room's noise peaks
        assert 180 < v.detector.threshold < 300
        # the voice level is the laptop mic's own (none yet): the earphones' loud level doesn't turn the user away
        assert v.voice_level.device == LAPTOP.name and v.voice_level.level_db is None
        assert v.voice_level.phrase_near(loud_phrase(400), v.detector.threshold, 13.0)
        # barge-in starts over: echo levels, the canceller, the headphone check
        assert v.duplex.talked == 0 and (v.duplex.floor_raw, v.duplex.floor_out) != old_floors
        assert v._mic_changed_at is not None
        line = [r.getMessage() for r in caplog.records if "mic changed to" in r.getMessage()][-1]
        assert "Microphone (Realtek(R) Audio): 44100 Hz -> 16 kHz, 1 ch" in line
        assert "room level" in line and "median" in line and "p90" in line
        assert "speech threshold 120 -> " in line and "not learned yet" in line
    finally:
        mic.close()


def test_each_mic_keeps_its_own_voice_level(tmp_path):
    level = duplex.VoiceLevel(tmp_path / "voice_level.json")
    assert level.use_device(AIRPODS.name) is None
    for _ in range(duplex.LEVEL_SAMPLES):
        level.learn(loud_phrase(3000), 120)
    airpods_db = level.level_db
    assert level.use_device(LAPTOP.name) is None                     # a new mic starts unlearned
    for _ in range(duplex.LEVEL_SAMPLES):
        level.learn(loud_phrase(600), 120)
    laptop_db = level.level_db
    assert laptop_db < airpods_db - 10
    assert level.use_device(AIRPODS.name) == pytest.approx(airpods_db)  # back to the earphones: theirs again
    again = duplex.VoiceLevel(tmp_path / "voice_level.json")         # and it's all kept across restarts
    assert again.use_device(LAPTOP.name) == pytest.approx(laptop_db, abs=0.1)
    assert again.use_device(AIRPODS.name) == pytest.approx(airpods_db, abs=0.1)


def test_an_older_voice_level_file_still_loads(tmp_path):
    path = tmp_path / "voice_level.json"
    path.write_text('{"levels": [60.0, 61.0, 62.0]}', encoding="utf-8")
    level = duplex.VoiceLevel(path)
    assert level.level_db == pytest.approx(61.0)
    assert level.use_device("Some mic") is None


def test_startup_uses_the_profile_of_the_mic_in_use(tmp_path, monkeypatch):
    path = tmp_path / "voice_level.json"
    path.write_text('{"by_device": {"Microphone (Realtek(R) Audio)": [50, 51, 52]}}', encoding="utf-8")
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    monkeypatch.setattr(config, "BARGE_IN", True, raising=False)
    monkeypatch.setattr(duplex, "make_canceller", lambda: None)
    v = voice.Voice.__new__(voice.Voice)
    v.mute = False
    v.mic = type("Mic", (), {"device_name": LAPTOP.name, "processor": None})()
    v._voice_switched = lambda a, b: None
    v._setup_duplex()
    assert v.voice_level.device == LAPTOP.name and v.voice_level.level_db == pytest.approx(51)


def test_device_changed_resets_barge_in(monkeypatch):
    rebuilt = threading.Event()
    monkeypatch.setattr(duplex, "make_canceller", lambda: rebuilt.set() or "fresh")
    processor = duplex.Processor(duplex.Reference(), canceller="old")
    processor.talked = 999
    floors = processor.floor_raw, processor.floor_out
    duplex._headphones.update(at=time.monotonic(), value=True)
    processor.device_changed()
    assert processor.talked == 0 and not processor.converged
    assert processor.floor_raw is not floors[0] and processor.floor_out is not floors[1]
    assert duplex._headphones["at"] < 0                                   # asked again on the next frame
    assert rebuilt.wait(2) and wait_for(lambda: processor.canceller == "fresh")


# ---------------------------------------------------------------- the threshold clears the room's noise peaks
def test_noise_blips_on_the_laptop_mic_no_longer_become_phrases(env, tmp_path, monkeypatch):
    """The real log's four "heard 0.5 s ... couldn't make out words": with the earphones' calibration (threshold at
    the 120 floor) the laptop mic's blips of noise start phrases; after the switch is handled, they don't."""
    monkeypatch.setattr(config, "LISTEN_TIMEOUT", 3, raising=False)
    env["default"] = LAPTOP
    mic, _, _ = make_mic(env)
    try:
        detector = audio.SpeechDetector()
        detector.vad = None
        detector.set_room(3, 2)                                  # what the earphones measured
        drain(mic, 0.3)
        old = audio.record_phrase(mic.read, detector, timeout=3)
        assert old                                               # noise alone started a "phrase" (no words in it)
        assert wait_for(lambda: mic.info is not None)
        detector.set_room(mic.info.median, mic.info.p90)         # what the laptop mic measured
        mic.flush()
        assert audio.record_phrase(mic.read, detector, timeout=3) == b""
    finally:
        mic.close()


def test_the_noise_peak_is_capped_when_someone_talks_during_the_measurement():
    detector = audio.SpeechDetector()
    assert detector.set_room(45, 200) == pytest.approx(220)
    assert detector.set_room(60, 2500) <= audio.PEAK_CAP * audio.MIN_ENERGY * audio.PEAK_FACTOR + 1
    assert detector.set_room(3, 2) == audio.MIN_ENERGY


def test_a_measurement_during_talk_never_sets_a_deaf_threshold():
    """Live (2026-12-24): calibrated while people talked nearby (median ~280, peaks in the thousands), the 3x cap
    gave a speech threshold of 1205, over the user's own voice at that mic. The peak term now adds at most 400."""
    detector = audio.SpeechDetector()
    assert detector.set_room(281, 3400) == pytest.approx(440)         # 281 x 1.3 = 365 from the median alone
    assert detector.set_room(45, 3400) == pytest.approx(264)


def test_calibrate_also_takes_the_noise_peaks():
    def frame(level):
        return np.full(audio.FRAME, level, dtype=np.int16).tobytes()

    detector = audio.SpeechDetector()
    assert detector.calibrate([frame(45)] * 40 + [frame(200)] * 10) == pytest.approx(220)
    assert detector.calibrate([frame(500)] * 25) == pytest.approx(650)        # steady room: as before


def test_idle_recalibration_only_lowers_the_noise_peak(monkeypatch):
    detector = audio.SpeechDetector()
    detector.set_room(45, 200)
    detector._quiet.extend([40.0] * 200)                       # the fan stopped
    detector.calibrated_at -= audio.RECALIBRATE_IDLE_SECONDS + 1
    assert detector.maybe_recalibrate() and detector.threshold == audio.MIN_ENERGY


# ---------------------------------------------------------------- three unclear phrases in a row
class Mic:
    device_name = LAPTOP.name

    def __init__(self):
        self.flushes = 0

    def read(self):
        return b"\x00" * FB

    def flush(self):
        self.flushes += 1


class STT:
    def __init__(self, text=""):
        self.text = text

    def transcribe(self, pcm, language):
        return self.text


def listening_voice(tmp_path, monkeypatch, lean="hi"):
    from jarvis import language

    v = bare_voice(tmp_path, mic=Mic())
    v.voice_level = None
    v.stt = STT("")
    v._queue, v._tts_ok, v._thread = queue.Queue(), False, None
    v._stop_speech, v._cancel_wait = threading.Event(), threading.Event()
    v._hushed, v.last_wake, v._spoke = False, False, False
    v._watcher, v._watched, v.pending_command = None, False, None
    v.recognizer = v._legacy_source = None
    v._recent = collections.deque(maxlen=voice.NEAR_MISS_PREROLL_FRAMES)
    v.mute = False
    v.spoken, v.calibrations = [], []
    v.speak = lambda text, wait=True: v.spoken.append(text)
    real = v.calibrate
    v.calibrate = lambda seconds=voice.CALIBRATE_SECONDS: v.calibrations.append(seconds) or real(seconds)
    v._own_voice = lambda text: False
    monkeypatch.setattr(language, "lean", lambda: lean)
    blip = np.random.default_rng(3).normal(0, 200, 25 * audio.FRAME).astype(np.int16).tobytes()  # 0.5 s
    monkeypatch.setattr(audio, "record_phrase", lambda *a, **k: blip)
    return v


def test_three_unclear_phrases_recalibrate_and_say_so_once(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    v = listening_voice(tmp_path, monkeypatch)
    v._mic_changed_at = time.monotonic() - 20                  # the earphones came out 20 s ago
    assert v.listen() == "" and v.listen() == ""
    assert v.spoken == [] and v.calibrations == []
    assert v.listen() == ""
    assert v.spoken == ["Mic badla hai, ek second…", "ab bol."]
    assert v.calibrations == [voice.RECALIBRATE_SECONDS] == [1.0]
    assert "3 phrases in a row without words since the mic changed" in caplog.text
    assert "recalibrated on Microphone (Realtek(R) Audio)" in caplog.text
    assert caplog.text.count("couldn't make out words") == 3
    for _ in range(3):                                         # still nothing: measured again, but said only once
        v.listen()
    assert v.spoken == ["Mic badla hai, ek second…", "ab bol."] and len(v.calibrations) == 2


def test_a_heard_phrase_ends_the_run(tmp_path, monkeypatch):
    v = listening_voice(tmp_path, monkeypatch)
    v._mic_changed_at = time.monotonic()
    v.listen(), v.listen()
    v.stt.text = "where were you"
    assert v.listen() == "where were you"
    v.stt.text = ""
    v.listen(), v.listen()
    assert v.spoken == []                                      # two in a row, not three
    v.listen()
    assert v.spoken[0] == "Mic badla hai, ek second…"
    v.stt.text = "ok"
    v.listen()
    v.stt.text = ""
    for _ in range(3):
        v.listen()
    assert v.spoken.count("Mic badla hai, ek second…") == 2    # a new run can say it again


def test_without_a_mic_change_it_doesnt_claim_one(tmp_path, monkeypatch):
    v = listening_voice(tmp_path, monkeypatch, lean="en")
    for _ in range(3):
        v.listen()
    assert v.spoken == ["I couldn't hear that clearly, one second…", "go ahead."]


def test_recalibration_after_the_run_stops_the_blips(tmp_path, monkeypatch, env):
    """End to end on the fake laptop mic: earphone-level threshold, three blip phrases, the recalibration, then
    the same room starts no phrase at all."""
    monkeypatch.setattr(config, "LISTEN_TIMEOUT", 2, raising=False)
    env["default"] = LAPTOP
    mic, _, _ = make_mic(env)
    try:
        v = listening_voice(tmp_path, monkeypatch)
        v.mic = mic
        v.detector.set_room(3, 2)                              # left over from the earphones
        monkeypatch.setattr(audio, "record_phrase", REAL_RECORD)
        heard = [v.listen() for _ in range(3)]
        assert heard == ["", "", ""] and v.calibrations == [1.0]
        assert v.detector.threshold > 180
        mic.flush()
        assert REAL_RECORD(mic.read, v.detector, timeout=2) == b""
    finally:
        mic.close()

