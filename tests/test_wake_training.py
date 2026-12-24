"""Personal wake word: recording session, training pipeline, calibration maths, verifier loading and its fallback,
plain "Jarvis", sensitivity levels and the clip-check counter. The openWakeWord model is replaced by deterministic
features, so the pipeline runs in milliseconds; the real model was checked live on synthetic voices (README of the
commit)."""
import json
import logging
import types

import numpy as np
import pytest
from helpers import FakeVoice, make_ctx

import config
from jarvis import audio, wake_training as wt
from jarvis.assistant import Assistant
from jarvis.router import handle
from test_speed import QUIET, SPEECH, FakeSTT, make_voice

LOUD_WAKE, LOUD_TALK = 5000, 1200   # (talk is not half the wake level: training learns a clip at half too)


def clip(value, seconds, rate=wt.RATE):
    return np.full(int(seconds * rate), value, dtype=np.int16)


class FakeFeatures:
    """Each 80 ms chunk becomes a 96-wide frame of its amplitude / 1000; a window is the last 16 frames. The base
    score is 0.3 for wake-word audio (her voice: under the 0.5 default), 0 otherwise."""

    def windows(self, samples, keepalive=None):
        frames, feats, base, ends = [np.zeros(96, dtype=np.float32)] * wt.WINDOW, [], [], []
        for start in range(0, len(samples) - wt.CHUNK + 1, wt.CHUNK):
            level = float(np.abs(samples[start:start + wt.CHUNK]).mean())
            frames = frames[1:] + [np.full(96, level / 1000, dtype=np.float32)]
            feats.append(np.stack(frames))
            base.append(0.3 if abs(level - LOUD_WAKE) < 1 else 0.0)
            ends.append((start + wt.CHUNK) / wt.RATE)
        return np.array(feats), np.array(base, dtype=np.float32), np.array(ends)


def session_data(positives=8, alone=2):
    pos = [(f"pos_{i:02d}_normal", np.concatenate([clip(0, 0.2), clip(LOUD_WAKE, 0.8), clip(0, 0.3)]))
           for i in range(positives)]
    pos += [(f"pos_{positives + i:02d}_jarvis", np.concatenate([clip(0, 0.2), clip(LOUD_WAKE, 0.5), clip(0, 0.3)]))
            for i in range(alone)]
    talk = np.concatenate([np.concatenate([clip(LOUD_TALK, 0.7), clip(0, 0.3)]) for _ in range(30)])
    return {"positive": pos, "negative": [("neg_talk", talk), ("neg_room", clip(0, 10))]}


# ---------------------------------------------------------------- calibration maths
def test_separable_scores_put_the_threshold_halfway():
    t, separable = wt.calibrate([0.9, 0.8, 0.95], [0.1, 0.4, 0.2])
    assert separable and t == pytest.approx(0.6)


def test_overlapping_scores_weigh_false_wakes_three_times_a_miss():
    t, separable = wt.calibrate([0.3, 0.7, 0.8, 0.9], [0.1, 0.5, 0.2, 0.2])
    assert not separable and 0.5 < t <= 0.7  # gives up the 0.3 clip rather than wake on the 0.5 negative


def test_calibration_is_clamped():
    assert wt.calibrate([0.05], [0.0])[0] == 0.2
    assert wt.calibrate([1.0], [0.99])[0] == 0.95
    assert wt.calibrate([], [0.3]) == (0.95, False)


@pytest.mark.parametrize("level, expected", [("medium", 0.6), ("high", 0.45), ("low", 0.76), (None, 0.6)])
def test_sensitivity_levels(level, expected):
    assert wt.level_threshold(0.6, level) == pytest.approx(expected)


def test_triggers_count_one_per_refractory_period():
    scores = [0.9, 0.9, 0.9, 0.1, 0.9]
    ends = [1.0, 1.08, 1.16, 3.0, 3.08]
    assert wt.triggers(scores, ends, 0.5) == 2


# ---------------------------------------------------------------- the verifier itself
def test_the_verifier_learns_and_survives_a_save(tmp_path):
    rng = np.random.default_rng(0)
    pos = rng.normal(1.0, 0.3, (40, wt.WINDOW, 96))
    neg = rng.normal(-1.0, 0.3, (200, wt.WINDOW, 96))
    model = wt.fit(np.concatenate([pos, neg]), np.r_[np.ones(40), np.zeros(200)], l2=0.1)
    assert model.score(pos).min() > 0.9 and model.score(neg).max() < 0.1
    model.save(tmp_path / "v.npz")
    again = wt.Verifier.load(tmp_path / "v.npz")
    assert np.allclose(again.score(pos[:5]), model.score(pos[:5]))
    assert isinstance(model.score(pos[0]), float)  # one window -> one number


# ---------------------------------------------------------------- the training pipeline
def test_training_improves_detection_without_false_wakes():
    model, threshold, report = wt.evaluate(session_data(), FakeFeatures(), base_threshold=0.5)
    assert report["before"]["hey_jarvis"] == [0, 8]          # the plain model scores her 0.3 < 0.5
    assert report["after"]["hey_jarvis"] == [8, 8] and report["after"]["jarvis_alone"] == [2, 2]
    assert report["after"]["false_per_hour"] == 0 and report["separable"]
    assert report["lowest_positive"] > threshold > report["highest_negative"]
    assert report["l2"] in wt.L2_CHOICES and report["negative_seconds"] == pytest.approx(40, abs=1)


def test_train_session_saves_and_load_reads_it(tmp_path):
    folder = tmp_path / "session"
    for name, samples in session_data()["positive"] + session_data()["negative"]:
        wt.save_wav(folder / f"{name}.wav", samples.tobytes())
    report = wt.train_session(folder, FakeFeatures())
    model, info = wt.load()
    assert info["report"] == json.loads(json.dumps(report)) and info["threshold"] == pytest.approx(report["threshold"],
                                                                                                  abs=1e-3)
    assert info["session"] == str(folder) and isinstance(model, wt.Verifier)
    assert "Pehle 8 mein se 0" in wt.describe(report) and "now 8" in wt.describe(report, hinglish=False)


def test_too_little_audio_is_refused():
    with pytest.raises(ValueError):
        wt.evaluate({"positive": session_data()["positive"][:1], "negative": []}, FakeFeatures())


def test_retrain_from_the_command_line(tmp_path, monkeypatch, capsys):
    folder = config.DATA_DIR / "wake" / "clips" / "20261202-100000"
    for name, samples in session_data()["positive"] + session_data()["negative"]:
        wt.save_wav(folder / f"{name}.wav", samples.tobytes())
    monkeypatch.setattr(wt, "Features", FakeFeatures)
    assert wt.main(["--retrain"]) == 0
    assert "now 8" in capsys.readouterr().out and wt.load() is not None


# ---------------------------------------------------------------- the recording session
class FakeRecorder:
    def __init__(self, bad_first=False):
        self.detector = types.SimpleNamespace(threshold=120)
        self.phrases, self.stretches, self.bad_first = 0, [], bad_first

    def phrase(self, timeout=6.0, limit=3.5):
        self.phrases += 1
        if self.bad_first and self.phrases == 1:
            return b""  # nothing heard: asked again
        return np.concatenate([clip(0, 0.2), clip(LOUD_WAKE, 0.6)]).tobytes()

    def seconds(self, seconds, keepalive=None):
        self.stretches.append(seconds)
        return clip(LOUD_TALK, 0.5).tobytes()


def test_the_session_records_24_wake_words_then_two_minutes_of_negatives():
    prompts, progress, locked = [], [], []
    recorder = FakeRecorder(bad_first=True)

    def prompt(text):
        prompts.append(text)
        locked.append(wt.paused())

    folder = wt.record_session(recorder, prompt, lambda d, n, l: progress.append((d, n)), hinglish=True)
    names = sorted(p.name for p in folder.glob("*.wav"))
    assert len([n for n in names if n.startswith("pos_")]) == 24
    assert {"neg_talk.wav", "neg_similar.wav", "neg_room.wav"} <= set(names)
    assert sum(recorder.stretches) == 140 and progress[-1] == (27, 27)   # a minute of this mic's room now
    assert "Sunai nahi diya" in prompts[1] and recorder.phrases == 25   # the empty first clip was asked again
    assert all(locked) and not wt.paused()                              # Jarvis doesn't wake while recording
    assert not any("hey jarvis" in p.lower() for p in prompts)          # spoken prompts never say the wake word


def test_on_screen_prompts_say_what_to_say():
    shown = []
    wt.record_session(FakeRecorder(), shown.append, lambda *a: None, hinglish=False, stopped=lambda: len(shown) > 2)
    assert "Say 'Hey Jarvis' in your normal voice" in shown[0]


def test_stopping_a_session_saves_no_model():
    calls = []
    assert wt.record_session(FakeRecorder(), calls.append, lambda *a: None, stopped=lambda: len(calls) >= 3) is None
    assert wt.load() is None and not wt.paused()


def test_the_listening_loop_pauses_while_clips_are_recorded(monkeypatch):
    voice = FakeVoice(["what time is it"])
    bot = Assistant(voice, wake_enabled=False)
    monkeypatch.setattr("jarvis.assistant.time.sleep", lambda s: None)
    with wt.TrainingLock():
        assert bot.listen_once() is None and voice.answers == ["what time is it"]
    assert bot.listen_once() == "time"


# ---------------------------------------------------------------- loading it at runtime, and the fallback
class FakeOww:
    def __init__(self, base):
        self.base = list(base)
        self.preprocessor = types.SimpleNamespace(get_features=lambda n: np.zeros((1, wt.WINDOW, 96)))

    def predict(self, chunk):
        return {"hey_jarvis": self.base.pop(0) if self.base else 0.0}

    def reset(self):
        pass


class FakeVerifier:
    def __init__(self, scores):
        self.scores = list(scores)

    def score(self, window):
        return self.scores.pop(0) if self.scores else 0.0


def make_wake(monkeypatch, base, verifier_scores=None, threshold=0.7):
    monkeypatch.setattr(audio.WakeWord, "_load", lambda self: FakeOww(base))
    if verifier_scores is not None:
        monkeypatch.setattr(wt, "load", lambda mic=None: (FakeVerifier(verifier_scores),
                                                 {"threshold": threshold, "confirm_base": 0.1}))
    return audio.WakeWord(0.5)


def feed_chunks(wake, n):
    return [wake.feed(QUIET) for _ in range(n * 4)][3::4]


def test_without_a_personal_model_the_plain_one_is_used(monkeypatch):
    wake = make_wake(monkeypatch, [0.3, 0.6])
    assert wake.verifier is None and wake.sensitivity == 0.5
    assert feed_chunks(wake, 2) == [False, True]


def test_the_level_moves_the_plain_threshold_too(monkeypatch):
    monkeypatch.setattr(config, "WAKE_LEVEL", "high")
    assert make_wake(monkeypatch, []).sensitivity == pytest.approx(0.375)


def test_the_personal_model_wakes_once_the_base_model_agrees(monkeypatch):
    # verifier fires at chunk 2; the base model rises 2 chunks later (live traces: ~0.25 s)
    wake = make_wake(monkeypatch, [0.0, 0.0, 0.0, 0.3], [0.1, 0.9, 0.9, 0.9])
    assert wake.verifier is not None and wake.sensitivity == 0.7
    assert feed_chunks(wake, 4) == [False, False, False, True]


def test_plain_jarvis_needs_the_words_checked(monkeypatch):
    wake = make_wake(monkeypatch, [0.01] * 10, [0.9] + [0.0] * 9)
    results = feed_chunks(wake, 7)
    assert results[audio.WakeWord.PENDING_CHUNKS] == "confirm" and results.count("confirm") == 1


def test_a_low_verifier_score_never_wakes_even_with_a_high_base(monkeypatch):
    wake = make_wake(monkeypatch, [0.9, 0.9], [0.1, 0.1])  # "Hey Travis": the base model fires, she didn't say it
    assert feed_chunks(wake, 2) == [False, False]


def test_a_model_trained_in_settings_is_picked_up_without_a_restart(monkeypatch):
    monkeypatch.setattr(audio.WakeWord, "_load", lambda self: FakeOww([]))
    wake = audio.WakeWord(0.5)
    assert wake.verifier is None
    folder = config.DATA_DIR / "s"
    for name, samples in session_data()["positive"] + session_data()["negative"]:
        wt.save_wav(folder / f"{name}.wav", samples.tobytes())
    wt.train_session(folder, FakeFeatures())
    wake.maybe_reload()
    assert wake.verifier is not None and wake.sensitivity == pytest.approx(wt.load()[1]["threshold"])


# ---------------------------------------------------------------- plain "Jarvis" and the clip counter
class ConfirmWake:
    sensitivity, last_score = 0.7, 0.0

    def __init__(self):
        self.count = 0

    def feed(self, frame):
        self.count += 1
        return "confirm" if self.count == 30 else False  # after 0.6 s of the phrase

    def reset(self):
        pass


@pytest.mark.parametrize("said, accepted", [("Jarvis", "jarvis"), ("Jarvis time kya hai", "jarvis time kya hai"),
                                            ("Hey Jarvis", "hey jarvis"), ("the weather is nice", "")])
def test_plain_jarvis_is_the_wake_word_once_the_words_say_so(monkeypatch, caplog, said, accepted):
    from jarvis import voice

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(voice, "beep", lambda: None)
    v = make_voice([SPEECH] * 30 + [QUIET] * 120, wake=ConfirmWake(), stt_engine=FakeSTT(said))
    assert v.listen(wake=True) == accepted and v.last_wake == bool(accepted)
    assert v.clip_checks["count"] == 1 and "sending a short clip for transcription (#1 today)" in caplog.text


def test_plain_jarvis_alone_gets_a_yes():
    from jarvis import persona

    bot = Assistant(FakeVoice(), wake_enabled=True)
    assert bot.step("jarvis", detected=True) is None  # the wake word alone: Jarvis asks what you want
    assert bot.ctx.voice.said[-1] in [v.format(**persona._verb_forms()) for v in persona.variants("yes")]


def test_the_heartbeat_shows_how_many_clips_were_checked():
    voice = FakeVoice()
    voice.clip_checks = {"day": "2026-12-02", "count": 3}
    assert "wake checks 0/h (3 today)" in Assistant(voice).heartbeat(force=True)


# ---------------------------------------------------------------- commands and the setting
@pytest.mark.parametrize("command", ["train my voice", "retrain my voice", "meri awaaz seekh lo",
                                     "train the wake word"])
def test_train_commands(monkeypatch, command):
    seen = []
    monkeypatch.setattr(wt, "voice_session", lambda ctx: seen.append(1) or "Ho gaya.")
    ctx = make_ctx()
    ctx.voice.mic = object()
    assert handle(ctx, command) == "train my voice" and seen == [1]


def test_counting_ten_wake_words():
    voice = FakeVoice()
    voice.wake = types.SimpleNamespace(sensitivity=0.7)
    voice.count_wake_hits = lambda expected, seconds: {"hits": 9, "confirmed": 1, "near": 1}
    ctx = make_ctx()
    ctx.voice = voice
    assert handle(ctx, "test wake word 10 times") == "count wake word"
    assert voice.said[-1] in ("10 mein se 9 baar suna. 1 baar lagbhag.", "I heard 9 of 10. 1 near misses.")


def test_count_wake_hits_counts_separate_detections(monkeypatch):
    from jarvis import voice

    class Every20:
        sensitivity, last_score = 0.7, 0.9

        def __init__(self):
            self.n = 0

        def feed(self, frame):
            self.n += 1
            return self.n % 20 == 0

        def reset(self):
            pass

    clock = {"t": 0.0}
    monkeypatch.setattr(voice.time, "monotonic", lambda: clock["t"])
    v = make_voice([QUIET] * 2000, wake=Every20())
    real = v.mic.read
    v.mic.read = lambda: (clock.__setitem__("t", clock["t"] + 0.02), real())[1]
    result = v.count_wake_hits(expected=3, seconds=30)
    assert result["hits"] >= 3 and result["near"] == 0


@pytest.mark.parametrize("level, saved", [("high", "high"), ("LOW", "low"), ("loud", "medium"), (None, "medium")])
def test_the_sensitivity_setting_is_validated(level, saved):
    from jarvis import setup_logic

    clean, errors = setup_logic.validate_assistant({"ASSISTANT_NAME": "Jarvis", "TTS_VOICE": "en-IN-PrabhatNeural",
                                                    "PERSONALITY": "friend", "WAKE_LEVEL": level})
    assert clean["WAKE_LEVEL"] == saved and not errors
