"""Wake-word near-miss checks: only real near-misses with real speech, capped, backing off; the personal model's
threshold per mic.

Live (2026-12-24): ~100 clips went to speech recognition in 7 minutes. 88 of them came in 5 minutes on a Bluetooth
headset, where the room is near-silent. The personal verifier (trained on the laptop mic) scores steady hiss and
near-silence at 0.2-0.85 (measured: digital silence 0.68, hiss of any level p50 ~0.4, max 0.85), and every score
over 0.2 counted as a near-miss of the 0.87 threshold.
"""
import collections
import logging

import numpy as np
import pytest

import config
from jarvis import audio, voice, wake_checks, wake_mic
from jarvis.assistant import Assistant
from helpers import FakeVoice
from test_speed import FakeSTT, make_voice

FB = audio.FRAME_BYTES


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def hiss(level=3, seed=0):
    return np.random.default_rng(seed).normal(0, level, audio.FRAME).astype(np.int16).tobytes()


def speech(level=3000, seed=0):
    return np.random.default_rng(seed).normal(0, level, audio.FRAME).astype(np.int16).tobytes()


class Detector:
    """Energy only (no webrtcvad): the same answer everywhere."""
    vad = None
    threshold = 120.0

    def is_speech(self, frame):
        return audio.rms(frame) > self.threshold

    def maybe_recalibrate(self):
        pass


# ---------------------------------------------------------------- the band
def test_only_a_narrow_band_under_the_threshold_is_a_near_miss(monkeypatch):
    monkeypatch.setattr(config, "WAKE_NEAR_MISS", 0.2)
    monkeypatch.setattr(config, "WAKE_NEAR_BAND", 0.15, raising=False)
    assert wake_checks.near_floor(0.87) == pytest.approx(0.72)        # it was 0.2: anything a quarter of the way
    assert wake_checks.near_floor(0.3) == pytest.approx(0.2)          # never under WAKE_NEAR_MISS
    monkeypatch.setattr(config, "WAKE_NEAR_MISS", 0)
    assert wake_checks.near_floor(0.87) is None                       # 0 still turns them off


# ---------------------------------------------------------------- real speech
def test_hiss_and_silence_hold_no_speech():
    d = Detector()
    assert wake_checks.voiced_seconds([hiss(3, i) for i in range(75)], d, 120) == 0
    assert wake_checks.voiced_seconds([b"\x00" * FB] * 75, d, 120) == 0
    assert wake_checks.voiced_seconds([hiss(90, i) for i in range(75)], d, 120) == 0     # laptop fan: under the bar


def test_a_spoken_phrase_holds_speech():
    d = Detector()
    frames = [hiss(3, i) for i in range(40)] + [speech(seed=i) for i in range(30)] + [hiss(3, i) for i in range(5)]
    assert wake_checks.voiced_seconds(frames, d, 120) == pytest.approx(0.6)


def test_webrtcvad_must_agree_when_there_is_one():
    class Vad:
        def is_speech(self, frame, rate):
            return False

    d = Detector()
    d.vad = Vad()
    assert wake_checks.voiced_seconds([speech(seed=i) for i in range(40)], d, 120) == 0  # loud, but not a voice


def test_the_floor_follows_the_users_level_on_this_mic():
    class Level:
        level_db = 70.0           # about 3160 RMS: the user, close to a headset

    d = Detector()
    assert wake_checks.voice_floor(d) == 120
    floor = wake_checks.voice_floor(d, Level())
    assert floor == pytest.approx(10 ** ((70 - 16) / 20))              # within the widest barge-in margin
    assert wake_checks.voiced_seconds([speech(300, i) for i in range(40)], d, floor) == 0   # a TV across the room


# ---------------------------------------------------------------- the budget
def test_no_speech_no_check():
    checks = wake_checks.Checks(Clock())
    assert checks.allow("near", 0.2) == (False, "no speech")
    assert checks.allow("confirm", 0.1) == (False, "no speech")
    assert checks.allow("confirm", 0.3) == (True, "")                  # a sure detection: some voice is enough
    assert checks.allow("near", 0.4) == (True, "")


def test_at_most_10_near_miss_checks_in_10_minutes(monkeypatch):
    monkeypatch.setattr(config, "WAKE_CHECKS_PER_10_MIN", 10, raising=False)
    clock = Clock()
    checks = wake_checks.Checks(clock)
    sent = 0
    for _ in range(60):                       # a near-miss with speech every 10 s, each one a hit (no back-off)
        if checks.allow("near", 1.0)[0]:
            checks.record("near")
            checks.result("near", True)
            sent += 1
        clock.advance(10)
    assert sent <= 10 + 1 and checks.skipped["10-minute cap"] > 0  # 10 per rolling 10 minutes over 10 minutes


def test_misses_in_a_row_back_off_longer_each_time():
    clock = Clock()
    checks = wake_checks.Checks(clock)
    for _ in range(3):
        checks.record("near")
        checks.result("near", False)
    assert checks.allow("near", 1.0) == (False, "backing off")
    clock.advance(31)
    assert checks.allow("near", 1.0)[0]
    for _ in range(3):
        checks.result("near", False)
    clock.advance(31)
    assert checks.allow("near", 1.0) == (False, "backing off")       # 60 s the second time
    clock.advance(30)
    assert checks.allow("near", 1.0)[0]


def test_the_wake_word_ends_the_back_off():
    checks = wake_checks.Checks(Clock())
    for _ in range(3):
        checks.result("near", False)
    checks.woke()
    assert checks.allow("near", 1.0)[0]


def test_plain_jarvis_is_never_blocked_by_the_cap_or_the_back_off(monkeypatch):
    monkeypatch.setattr(config, "WAKE_CHECKS_PER_10_MIN", 2, raising=False)
    checks = wake_checks.Checks(Clock())
    for _ in range(3):
        checks.record("near")
        checks.result("near", False)
    assert checks.allow("near", 1.0)[0] is False
    assert checks.allow("confirm", 1.0) == (True, "")                # the user waking Jarvis: always checked


def test_a_sure_detection_needs_only_some_voice_even_in_a_loud_room(sim):
    """The personal model is sure (plain "Jarvis", the base model silent): any real voice gets it checked, whatever
    the room's speech threshold. Hiss or silence doesn't (live: two such detections in 10 minutes of room noise)."""
    class Sure(VerifierLikeWake):
        def feed(self, frame):
            self.frames += 1
            self.chunks += self.frames % 4 == 0
            return "confirm" if self.frames == 40 else False

    loud = Detector()
    loud.threshold = 1430.0                       # a room full of talk: median ~1100
    stt = FakeSTT("Jarvis")
    v = sim_voice([speech(600, i) for i in range(20)] + [hiss(3, i) for i in range(100)], Sure(), stt)
    v.detector = loud
    v.mic.read = (lambda real: lambda: (sim.advance(0.02), real())[1])(v.mic.read)
    assert v._wait_for_wake() and v._second_chance_text == "jarvis"
    stt = FakeSTT("Jarvis")
    v = sim_voice([hiss(3, i) for i in range(200)], Sure(), stt)
    v.mic.read = (lambda real: lambda: (sim.advance(0.02), real())[1])(v.mic.read)
    assert not v._wait_for_wake() and stt.calls == []


def test_over_30_an_hour_is_a_warning_once(caplog):
    caplog.set_level(logging.INFO)
    clock = Clock()
    checks = wake_checks.Checks(clock)
    for _ in range(60):
        checks.record("confirm")
        clock.advance(30)
    assert checks.per_hour() == 60
    warnings = [r for r in caplog.records if "wake-word checks sent in the last hour" in r.getMessage()]
    assert len(warnings) == 2 and warnings[0].levelno == logging.WARNING   # at 31, then again 10 minutes later
    assert "31 wake-word checks" in warnings[0].getMessage()


def test_the_count_per_hour_forgets_older_checks():
    clock = Clock()
    checks = wake_checks.Checks(clock)
    for _ in range(5):
        checks.record("near")
    clock.advance(3601)
    assert checks.per_hour() == 0


def test_the_heartbeat_shows_checks_per_hour():
    v = FakeVoice()
    v.clip_checks = {"day": "2026-12-24", "count": 96}
    v.wake_checks = wake_checks.Checks(Clock())
    for _ in range(7):
        v.wake_checks.record("near")
    assert "wake checks 7/h (96 today)" in Assistant(v).heartbeat(force=True)


# ---------------------------------------------------------------- simulated streams through the wake loop
class VerifierLikeWake:
    """The personal verifier on a headset: every 80 ms window of hiss scores 0.2-0.86 (as measured), never firing.
    `said` maps chunk numbers to a score (a near-miss on a spoken phrase)."""
    sensitivity = 0.87

    def __init__(self, seed=0, said=None):
        self.rng = np.random.default_rng(seed)
        self.frames = self.chunks = 0
        self.last_score = 0.0
        self.said = said or {}
        self.verifier = None

    def feed(self, frame):
        self.frames += 1
        if self.frames % 4 == 0:
            self.chunks += 1
            self.last_score = self.said.get(self.chunks, float(self.rng.uniform(0.2, 0.86)))
        return False

    def reset(self):
        pass


class FastMic:
    """FakeMic with a deque (10 simulated minutes are 30,000 frames)."""

    def __init__(self, frames):
        self.frames, self.flushes = collections.deque(frames), 0

    def read(self):
        return self.frames.popleft() if self.frames else b"\x00" * FB

    def flush(self):
        self.flushes += 1


def sim_voice(frames, wake, stt=None):
    v = make_voice(wake=wake, stt_engine=stt)
    v.mic = FastMic(frames)
    v.detector = Detector()
    return v


def run_minutes(v, minutes, clock):
    real = v.mic.read

    def read():
        clock.advance(0.02)
        return real()

    v.mic.read = read
    end = clock.now + minutes * 60
    while clock.now < end and v.mic.frames:
        v._wait_for_wake()


@pytest.fixture
def sim(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(voice.time, "monotonic", clock)
    monkeypatch.setattr(voice, "beep", lambda: None)
    monkeypatch.setattr(config, "WAKE_NEAR_MISS", 0.2)
    monkeypatch.setattr(config, "WAKE_NEAR_BAND", 0.15, raising=False)
    monkeypatch.setattr(config, "WAKE_CHECKS_PER_10_MIN", 10, raising=False)
    return clock


def test_ten_minutes_of_headset_hiss_send_no_clips(sim):
    """The live case: before, every score over 0.2 was a near-miss (one every ~3 s, ~200 in 10 minutes)."""
    stt = FakeSTT("")
    v = sim_voice([hiss(3, i % 50) for i in range(30000)], VerifierLikeWake(), stt)
    v.wake_checks = wake_checks.Checks(sim)
    run_minutes(v, 10, sim)
    assert stt.calls == [] and v.wake_checks.per_hour() == 0


def test_ten_minutes_of_someone_talking_send_at_most_ten(sim):
    """Talk that keeps scoring just under the threshold (a phrase every 6 s, never "Jarvis"): checked at first,
    then the back-off and the cap hold it to a handful."""
    phrase = [speech(seed=i) for i in range(40)] + [hiss(3, i) for i in range(260)]   # 0.8 s talk, 5.2 s quiet
    frames = phrase * 100                                                             # 10 minutes
    said = {}
    for start in range(0, len(frames), len(phrase)):
        said[(start + 38) // 4] = 0.8                                     # in the band, at the end of each phrase
    stt = FakeSTT("haan main kal aaungi")
    v = sim_voice(frames, VerifierLikeWake(said=said), stt)
    v.wake_checks = wake_checks.Checks(sim)
    run_minutes(v, 10, sim)
    assert 1 <= len(stt.calls) <= 10
    assert v.wake_checks.skipped["backing off"] > 0


def test_a_near_miss_hey_jarvis_is_still_caught_among_the_hiss(sim):
    frames = [hiss(3, i % 50) for i in range(3000)] + [speech(seed=i) for i in range(40)] + \
        [hiss(3, i % 50) for i in range(200)]
    said = {3038 // 4: 0.8}
    stt = FakeSTT("Hey Jarvis lights on")
    v = sim_voice(frames, VerifierLikeWake(said=said), stt)
    v.wake_checks = wake_checks.Checks(sim)
    real = v.mic.read
    v.mic.read = lambda: (sim.advance(0.02), real())[1]
    heard = None
    for _ in range(200):
        if v._wait_for_wake():
            heard = v._second_chance_text
            break
    assert heard == "hey jarvis lights on" and len(stt.calls) == 1


def test_a_detection_waiting_for_the_base_model_is_not_a_near_miss(sim):
    class Pending(VerifierLikeWake):
        pending = True

    v = sim_voice([speech(seed=i) for i in range(100)], Pending(said={i: 0.8 for i in range(30)}))
    real = v.mic.read
    v.mic.read = lambda: (sim.advance(0.02), real())[1]
    for _ in range(100):
        v.wake.feed(v.mic.read())
        assert not v._near_miss_over()


# ---------------------------------------------------------------- the threshold per mic
def test_a_headset_with_a_noisy_score_gets_a_higher_threshold_but_every_clip_passes():
    noise = list(np.random.default_rng(0).uniform(0.2, 0.85, 3000))
    clips = [0.99, 1.0, 0.96, 0.91, 0.95]
    result = wake_mic.calibrate(noise, clips, trained=0.866)
    assert result["threshold"] == pytest.approx(0.88, abs=0.001)      # as high as the weakest clip allows
    assert result["clips_pass"] == len(clips)
    assert result["thin"] and result["margin"] < wake_mic.HEALTHY      # and the log says retraining would help


def test_a_quiet_mic_keeps_the_trained_threshold_with_a_healthy_margin():
    noise = list(np.random.default_rng(0).uniform(0.0, 0.45, 3000))
    result = wake_mic.calibrate(noise, [0.99, 0.91], trained=0.866)
    assert result["threshold"] == pytest.approx(0.866)                 # never easier than trained
    assert result["margin"] > 0.4 and not result["thin"]


def test_the_threshold_never_climbs_past_the_weakest_clip():
    result = wake_mic.calibrate([0.9] * 100, [0.93, 0.97], trained=0.866)
    assert result["threshold"] == pytest.approx(0.90) and result["clips_pass"] == 2


def test_clips_are_mixed_at_the_users_level_on_that_mic_over_its_room():
    clip = np.random.default_rng(1).normal(0, 1000, 16000).astype(np.int16)
    room = np.random.default_rng(2).normal(0, 3, 8000).astype(np.int16)
    mixed = wake_mic.mix(clip, room, voice_db=20 * np.log10(3000))
    middle = mixed[16000:32000].astype(float)
    assert np.sqrt(np.mean(middle ** 2)) == pytest.approx(3000, rel=0.1)
    assert 1 < np.sqrt(np.mean(mixed[:16000].astype(float) ** 2)) < 6  # the padding carries the room's hiss


class FakeVerifier:
    def score(self, windows):
        return np.asarray(windows, dtype=float)


class FakeFeatures:
    """Windows whose 'score' is the clip's loudest sample / 10000, capped at 1."""

    def windows(self, samples):
        peak = min(1.0, float(np.abs(samples).max()) / 10000)
        return np.array([peak]), None, None


def test_a_mic_is_calibrated_once_its_room_was_heard_and_it_is_remembered(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    results = []
    info = {"threshold": 0.866, "trained": "2026-12-02T20:00:26"}
    clips = [np.full(8000, 9500, dtype=np.int16), np.full(8000, 9900, dtype=np.int16)]
    cal = wake_mic.MicCalibration(lambda d, r: results.append((d, r)), features_factory=FakeFeatures,
                                  clips_loader=lambda i: clips, loader=lambda: (FakeVerifier(), info))
    mic = "Headset (3- AirPods Pro 2)"
    for i in range(int(wake_mic.MIN_SECONDS / wake_mic.CHUNK_SECONDS)):
        assert not cal.maybe_start(mic)
        cal.collector.add_score(mic, 0.2 + 0.6 * (i % 100) / 100)
        cal.collector.add_quiet(mic, hiss(3, i % 50))
    assert cal.maybe_start(mic)
    cal.running.join(10)
    device, result = results[0]
    # the room tops out at ~0.79: 0.10 above it, under the weakest clip (~0.95) less the cushion
    assert device == mic and result["threshold"] == pytest.approx(0.894, abs=0.005) and result["clips_pass"] == 2
    assert not result["thin"] and f"threshold for {mic}: 0.89" in caplog.text
    assert not cal.maybe_start(mic)                                     # once per mic
    again = wake_mic.MicCalibration(lambda d, r: None, loader=lambda: (FakeVerifier(), info))
    assert again.stored(mic)["threshold"] == pytest.approx(0.894, abs=0.005)
    retrained = dict(info, trained="2026-12-30T10:00:00")
    assert wake_mic.MicCalibration(lambda d, r: None, loader=lambda: (FakeVerifier(), retrained)).stored(mic) is None


def test_the_wake_word_takes_the_mics_threshold_and_the_sensitivity_setting(monkeypatch):
    monkeypatch.setattr(config, "WAKE_LEVEL", "medium", raising=False)
    wake = audio.WakeWord.__new__(audio.WakeWord)
    wake.verifier, wake.trained_threshold, wake.sensitivity = object(), 0.866, 0.866
    wake.set_mic_threshold(0.9)
    assert wake.sensitivity == pytest.approx(0.9)
    monkeypatch.setattr(config, "WAKE_LEVEL", "high", raising=False)
    wake.set_mic_threshold(0.9)
    assert wake.sensitivity == pytest.approx(0.9 * 0.75)                # High still hears you more easily
    wake.set_mic_threshold(None)
    assert wake.sensitivity == pytest.approx(0.866 * 0.75)


def test_switching_mics_switches_the_wake_threshold(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    monkeypatch.setattr(config, "WAKE_LEVEL", "medium", raising=False)
    stamp = "2026-12-02T20:00:26"
    wake_mic.save("Headset (3- AirPods Pro 2)", stamp, {"threshold": 0.9, "margin": 0.05})

    class Wake:
        verifier = object()
        sensitivity = 0.866
        mic_threshold = None

        def set_mic_threshold(self, t):
            self.mic_threshold = t
            self.sensitivity = t or 0.866

    v = make_voice(wake=Wake())
    v._wake_cal = wake_mic.MicCalibration(lambda d, r: None,
                                          loader=lambda: (object(), {"threshold": 0.866, "trained": stamp}))
    v._apply_mic_wake("Headset (3- AirPods Pro 2)")
    assert v.wake.sensitivity == 0.9
    v._apply_mic_wake("Microphone (Realtek(R) Audio)")                 # not measured yet: as trained
    assert v.wake.sensitivity == 0.866 and v.wake.mic_threshold is None


def test_the_room_is_watched_per_chunk_while_waiting(sim):
    class Mic:
        device_name = "Headset (3- AirPods Pro 2)"

    v = sim_voice([hiss(3, i % 50) for i in range(400)], VerifierLikeWake())
    v.wake.verifier = object()
    v._wake_cal = wake_mic.MicCalibration(lambda d, r: None, loader=lambda: None)
    v.mic.device_name = Mic.device_name
    v.mic.read = (lambda real: lambda: (sim.advance(0.02), real())[1])(v.mic.read)
    v._wait_for_wake()                                                  # one 1 s poll (simulated time)
    collected = v._wake_cal.collector
    assert collected.seconds(Mic.device_name) == pytest.approx(len(collected.scores[Mic.device_name]) * 0.08)
    assert 0 < len(collected.scores[Mic.device_name]) <= 100 / 4 + 1    # one score per 80 ms, 1 s of polling
    assert len(collected.room[Mic.device_name]) > 0


def test_sure_detections_that_keep_missing_need_clear_speech_for_a_while():
    """Another person talking keeps fooling the personal model: after 3 misses in a row, a sure detection needs
    the near-miss speech test (0.4 s at the user's level) for 30 s, then 60 s ... never blocked outright."""
    clock = Clock()
    checks = wake_checks.Checks(clock)
    for _ in range(3):
        checks.record("confirm")
        checks.result("confirm", False)
    assert checks.strict()
    clock.advance(31)
    assert not checks.strict()
    for _ in range(3):
        checks.result("confirm", False)
    clock.advance(31)
    assert checks.strict()                                                 # 60 s the second time
    checks.woke()
    assert not checks.strict()


def test_while_strict_a_quiet_voice_isnt_checked_but_the_user_is(sim):
    class Sure(VerifierLikeWake):
        def feed(self, frame):
            self.frames += 1
            self.chunks += self.frames % 4 == 0
            return "confirm" if self.frames == 40 else False

    def strict_voice(level):
        stt = FakeSTT("Jarvis")
        v = sim_voice([speech(level, i) for i in range(30)] + [hiss(3, i) for i in range(100)], Sure(), stt)
        v.wake_checks = wake_checks.Checks(sim)
        v.wake_checks.strict_until = sim.now + 60
        v.mic.read = (lambda real: lambda: (sim.advance(0.02), real())[1])(v.mic.read)
        return v, stt

    v, stt = strict_voice(90)                                              # across the room: under the 120 bar
    assert not v._wait_for_wake() and stt.calls == []
    v, stt = strict_voice(3000)                                            # the user at the mic
    assert v._wait_for_wake() and v._second_chance_text == "jarvis"
