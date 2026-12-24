"""Wake word training on several mics, generated negatives, and a speech threshold that relaxes as the room
quietens.

Live (2026-12-24): the personal verifier, trained on the laptop mic, scored a Bluetooth headset's near-silence at
0.68 and its hiss up to 0.85 against a 0.87 threshold; and Jarvis, started while people talked nearby, kept a speech
threshold of 4608 for ten minutes.
"""
import json
import time
import types

import numpy as np
import pytest

import config
from jarvis import audio, wake_training as wt
from test_wake_training import FakeFeatures, LOUD_TALK, LOUD_WAKE, clip, session_data

LAPTOP = "Microphone (Realtek(R) Audio)"
HEADSET = "Headset (3- AirPods Pro 2)"


def save_session(name, mic, data=None):
    folder = wt.wake_dir() / "clips" / name
    for clip_name, samples in (data or session_data())["positive"] + (data or session_data())["negative"]:
        wt.save_wav(folder / f"{clip_name}.wav", samples.tobytes())
    if mic is not None:
        wt.note_session(folder, mic, 44100)
    return folder


def headset_data():
    """The same voice on another mic: louder (close to the mouth), a quieter room."""
    data = session_data(positives=8, alone=2)
    data["positive"] = [(n, (s.astype(np.int32) * 3 // 2).astype(np.int16)) for n, s in data["positive"]]
    return data


# ---------------------------------------------------------------- generated negatives
def test_every_training_adds_a_minute_of_silence_and_hiss():
    room = clip(40, 60)
    generated = wt.synthetic_negatives(room)
    seconds = sum(len(s) for _, s in generated) / wt.RATE
    assert 55 <= seconds <= 65
    names = [n for n, _ in generated]
    assert "syn_silence_0" in names and any("pink" in n for n in names) and any("white" in n for n in names)
    assert any(n.startswith("syn_room") for n in names)                    # this mic's room, quieter
    levels = [float(np.sqrt(np.mean(s.astype(float) ** 2))) for n, s in generated if "pink" in n]
    assert min(levels) < 5 and max(levels) > 100                            # headset hiss to a loud fan


def test_hiss_never_wakes_a_freshly_trained_model():
    model, threshold, report = wt.evaluate(session_data(), FakeFeatures(), base_threshold=0.5)
    assert report["after"]["hiss_false_per_hour"] == 0
    assert report["after"]["hey_jarvis"] == [8, 8]


def test_the_room_recording_is_a_minute_now():
    assert dict((k, s) for k, s, *_ in wt.NEGATIVE_STEPS)["room"] == 60


# ---------------------------------------------------------------- choosing a recipe per mic
def stats(found, false=0.0, hiss=0.0):
    return {"hey_jarvis": [found, 10], "jarvis_alone": [0, 0], "false_per_hour": false, "hiss_false_per_hour": hiss}


def test_detection_never_drops_below_the_old_recipe():
    candidates = {"old": stats(9, false=0, hiss=480), "pooled": stats(8, false=0, hiss=0)}
    assert wt.choose(candidates) == "old"                                  # fewer found: not allowed, however clean


def test_among_equally_good_detectors_the_fewest_false_wakes_win():
    candidates = {"old": stats(9, hiss=480), "pooled": stats(9, false=32.7), "own": stats(10, false=0)}
    assert wt.choose(candidates) == "own"
    assert wt.choose({"old": stats(9, hiss=480), "pooled": stats(9, false=0)}) == "pooled"


# ---------------------------------------------------------------- several mics
def test_a_session_remembers_its_mic():
    from test_wake_training import FakeRecorder

    recorder = FakeRecorder()
    recorder.mic = types.SimpleNamespace(device_name=HEADSET, native_rate=16000)
    folder = wt.record_session(recorder, lambda t: None, lambda *a: None)
    assert wt.session_mic(folder) == HEADSET
    assert wt.session_mic(folder.parent / "nonexistent") == ""


def test_training_on_a_new_mic_adds_to_the_clips_and_keeps_both(tmp_path):
    save_session("20261202-195338", LAPTOP)
    first = wt.train_session(wt.sessions()[0], FakeFeatures())
    assert first["clips"] == 10 and set(first["mics"]) == {LAPTOP}
    headset = save_session("20261225-100000", HEADSET, headset_data())
    report = wt.train_session(headset, FakeFeatures())
    assert report["sessions"] == 2 and report["clips"] == 20               # the laptop clips are still there
    assert set(report["mics"]) == {LAPTOP, HEADSET}
    for mic, entry in report["mics"].items():
        found = lambda s: s["hey_jarvis"][0] + s["jarvis_alone"][0]  # noqa: E731
        assert found(entry["after"]) >= found(entry["before"])            # never worse than the old recipe
        assert entry["recipe"] in wt.RECIPES and entry["clips"] == 10
    model, info = wt.load()
    assert set(info["mics"]) == {LAPTOP, HEADSET}
    assert "Per mic:" in wt.describe(report, hinglish=False)


def test_each_mic_gets_its_model_and_threshold(tmp_path, monkeypatch):
    save_session("20261202-195338", LAPTOP)
    save_session("20261225-100000", HEADSET, headset_data())
    report = wt.train_all(None, FakeFeatures())
    _, info = wt.load()
    for mic in (LAPTOP, HEADSET):
        verifier, mine = wt.load(mic)
        entry = info["mics"][mic]
        assert mine["threshold"] == entry["threshold"] and mine["model"] == entry["file"]
        assert (wt.wake_dir() / entry["file"]).exists()
    _, other = wt.load("USB mic nobody trained on")
    assert other["model"] == "verifier.npz" and other["threshold"] == pytest.approx(report["threshold"], abs=1e-3)


def test_sessions_from_before_mics_were_noted_still_train(tmp_path):
    save_session("20261202-195338", None)                                  # no session.json (December 2)
    report = wt.train_all(None, FakeFeatures())
    assert report["clips"] == 10 and list(report["mics"]) == ["first mic"]


def test_a_session_stopped_before_any_clip_is_skipped():
    save_session("20261202-195338", LAPTOP)
    empty = wt.wake_dir() / "clips" / "20261224-120000"
    wt.note_session(empty, HEADSET)
    report = wt.train_all(None, FakeFeatures())
    assert report["sessions"] == 1 and set(report["mics"]) == {LAPTOP}


# ---------------------------------------------------------------- the live wake word follows the mic
class FakeOww:
    preprocessor = types.SimpleNamespace(get_features=lambda n: np.zeros((1, wt.WINDOW, 96)))

    def predict(self, chunk):
        return {"hey_jarvis": 0.0}

    def reset(self):
        pass


def test_switching_mics_switches_the_personal_model(monkeypatch):
    monkeypatch.setattr(audio.WakeWord, "_load", lambda self: FakeOww())
    models = {LAPTOP: ("verifier.npz", 0.82), HEADSET: ("verifier-2.npz", 0.9)}

    def load(mic=None):
        file, threshold = models.get(mic, ("verifier.npz", 0.82))
        return object(), {"threshold": threshold, "model": file, "confirm_base": 0.1}

    monkeypatch.setattr(wt, "load", load)
    monkeypatch.setattr(config, "WAKE_LEVEL", "medium", raising=False)
    wake = audio.WakeWord(0.5)
    assert wake.use_mic(LAPTOP) is False and wake.sensitivity == pytest.approx(0.82)  # same file as the default
    assert wake.use_mic(HEADSET) is True and wake.model_name == "verifier-2.npz" and wake.sensitivity == 0.9
    assert wake.use_mic(HEADSET) is False
    assert wake.use_mic(LAPTOP) is True and wake.model_name == "verifier.npz"


# ---------------------------------------------------------------- the speech threshold relaxes as the room quietens
def tone(level, seed=0):
    return np.random.default_rng(seed).normal(0, level, audio.FRAME).astype(np.int16).tobytes()


def quiet_room(detector, seconds=30, level=60, blips=300):
    for i in range(int(seconds * 50)):
        detector.is_speech(tone(blips if i % 10 == 0 else level, i % 97))


def test_a_loud_start_relaxes_once_the_room_is_quiet():
    detector = audio.SpeechDetector()
    detector.vad = None
    detector.set_room(3545, 6000)                                          # started during loud talk
    assert detector.threshold > 4000
    quiet_room(detector)
    assert detector.maybe_relax(now=time.monotonic() + audio.RELAX_SECONDS + 1)
    assert audio.MIN_ENERGY <= detector.threshold < 400


def test_relaxing_waits_for_a_full_window_and_its_interval():
    detector = audio.SpeechDetector()
    detector.vad = None
    detector.set_room(3545, 6000)
    quiet_room(detector, seconds=10)
    assert not detector.maybe_relax(now=time.monotonic() + audio.RELAX_SECONDS + 1)   # 10 s isn't 30 s of room
    quiet_room(detector, seconds=25)
    assert not detector.maybe_relax(now=time.monotonic())                  # not 45 s since the last look
    assert detector.maybe_relax(now=time.monotonic() + audio.RELAX_SECONDS + 1)


def test_relaxing_never_raises_and_never_goes_under_the_floor():
    detector = audio.SpeechDetector()
    detector.vad = None
    detector.set_room(45, 100)
    before = detector.threshold
    quiet_room(detector, level=2000, blips=4000)                           # louder now: not this function's job
    assert not detector.maybe_relax(now=time.monotonic() + audio.RELAX_SECONDS + 1)
    assert detector.threshold == before
    silent = audio.SpeechDetector()
    silent.vad = None
    silent.set_room(500, 800)
    quiet_room(silent, level=1, blips=1)                                   # digital silence
    assert silent.maybe_relax(now=time.monotonic() + audio.RELAX_SECONDS + 1)
    assert silent.threshold == audio.MIN_ENERGY


def test_the_idle_wake_loop_relaxes_it(monkeypatch):
    detector = audio.SpeechDetector()
    detector.vad = None
    detector.set_room(3545, 6000)
    quiet_room(detector)
    detector._relaxed_at -= audio.RELAX_SECONDS + 1
    assert detector.maybe_recalibrate() and detector.threshold < 400
