"""Personal wake word: record your "Hey Jarvis", train a speaker-specific verifier, calibrate the threshold.

    python -m jarvis.wake_training --retrain     retrain from the last recording session, print the report
    "train my voice" / "meri awaaz seekh lo"     the guided session by voice (or Settings > Hey Jarvis)

The verifier follows openWakeWord's custom-verifier design: a logistic regression (with feature scaling) on the
hey_jarvis model's own audio embeddings (16 x 96 per 1.28 s window). It is trained here in numpy because
openWakeWord's trainer needs scikit-learn, which the installed app doesn't ship (and which takes seconds to import),
and because that trainer only keeps positive windows the base model already scores >= 0.5, which is exactly what
fails for voices it scores low. Here, positive windows are the ones ending just after each recorded phrase.

At runtime (audio.WakeWord) the verifier scores every 80 ms window. A detection where the base model heard almost
nothing (plain "Jarvis") is confirmed from the transcript before it counts.

Files (in the data folder, never uploaded): wake/verifier.npz, wake/verifier.json (threshold + report),
wake/clips/<session>/*.wav (the recordings, for retraining).
"""
import json
import logging
import math
import random
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config

log = logging.getLogger(__name__)

RATE = 16000
CHUNK = 1280                 # openWakeWord's 80 ms step
WINDOW = 16                  # embedding frames per window (the hey_jarvis model's input)
TAIL_SECONDS = 0.6           # silence after it, so windows ending after the phrase exist
POSITIVE_SPAN = 0.48         # positive windows end within this long after the phrase ends
SEGMENT_SECONDS = 2.0        # negatives are grouped in segments for cross-validation and per-hour counting
REFRACTORY = 1.5             # one trigger per this many seconds
FOLDS = 4
CONFIRM_BASE = 0.1           # a detection with a base score under this is confirmed from the transcript
LEVELS = ("low", "medium", "high")

# (kind, what Jarvis says, what Settings shows). The spoken prompt never says the wake word itself.
POSITIVE_STEPS = (
    [("normal", "Normal awaaz mein bolo", "Say 'Hey Jarvis' in your normal voice")] * 4
    + [("soft", "Thoda dheere bolo", "Say 'Hey Jarvis' softly")] * 3
    + [("loud", "Thoda zor se bolo", "Say 'Hey Jarvis' a bit louder")] * 2
    + [("far", "Do-teen kadam door jaake bolo", "Say 'Hey Jarvis' from two or three steps away")] * 4
    + [("fast", "Jaldi se bolo", "Say 'Hey Jarvis' quickly")] * 2
    + [("slow", "Aaraam se, dheere-dheere bolo", "Say 'Hey Jarvis' slowly")] * 2
    + [("noise", "Gaana ya pankha chala ke bolo", "Put on music or a fan, then say 'Hey Jarvis'")] * 3
)
JARVIS_STEPS = [("jarvis", "Ab sirf 'Jarvis' bolo, 'hey' ke bina", "Say just 'Jarvis', without 'hey'")] * 4
NEGATIVE_STEPS = [
    ("talk", 60, "Ab ek minute normal baat karo, jaise kisi dost se. Bas 'Jarvis' mat bolna.",
     "Now talk normally for a minute, as if to a friend. Just don't say 'Jarvis'."),
    ("similar", 20, "Ab ye bolo, ek-ek karke: Hey Travis. Jaipur. Service. Harvest. Hey Paris.",
     "Now say these, one by one: Hey Travis. Jaipur. Service. Harvest. Hey Paris."),
    ("room", 30, "Ab aadha minute bilkul chup raho.", "Now stay quiet for half a minute."),
]


def wake_dir():
    return config.LOCAL_DIR / "wake"


def verifier_path():
    return wake_dir() / "verifier.npz"


def info_path():
    return wake_dir() / "verifier.json"


def lock_path():
    return wake_dir() / "training.lock"


# ---------------------------------------------------------------- pausing the live wake word while recording
def paused():
    """True while a training session records (Settings window or voice): Jarvis must not wake on the clips."""
    try:
        return time.time() - lock_path().stat().st_mtime < 15 * 60
    except OSError:
        return False


class TrainingLock:
    def __enter__(self):
        wake_dir().mkdir(parents=True, exist_ok=True)
        lock_path().write_text(str(time.time()), encoding="utf-8")
        return self

    def __exit__(self, *exc):
        try:
            lock_path().unlink()
        except OSError:
            pass
        return False


# ---------------------------------------------------------------- clips on disk
def save_wav(path, pcm):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


def load_wav(path):
    import numpy as np

    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def sessions():
    root = wake_dir() / "clips"
    return sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name) if root.is_dir() else []


def load_session(folder):
    """{"positive": [(name, samples)], "negative": [(name, samples)]} from a session folder."""
    folder = Path(folder)
    data = {"positive": [], "negative": []}
    for path in sorted(folder.glob("*.wav")):
        kind = "positive" if path.stem.startswith("pos_") else "negative"
        data[kind].append((path.stem, load_wav(path)))
    return data


# ---------------------------------------------------------------- features (openWakeWord's own embeddings)
class Features:
    """Runs audio through the hey_jarvis model (a separate instance from the live one) and returns, for every 80 ms
    step, the 16 x 96 embedding window and the base score."""

    def __init__(self, wake=None):
        if wake is None:
            from jarvis import audio

            wake = audio.WakeWord(load_verifier=False)
        self.model = wake.model

    def windows(self, samples, keepalive=None):
        import numpy as np

        self.model.reset()
        feats, base, ends = [], [], []
        for start in range(0, len(samples) - CHUNK + 1, CHUNK):
            if keepalive and start % (CHUNK * 250) == 0:
                keepalive()
            prediction = self.model.predict(samples[start:start + CHUNK])
            base.append(max(prediction.values()) if prediction else 0.0)
            feats.append(np.asarray(self.model.preprocessor.get_features(WINDOW))[0])
            ends.append((start + CHUNK) / RATE)
        return np.array(feats, dtype=np.float32), np.array(base, dtype=np.float32), np.array(ends)


def speech_span(samples, frame=320):
    """(start, end) seconds of the loud part of a clip (where the phrase is)."""
    import numpy as np

    if len(samples) < frame:
        return 0.0, len(samples) / RATE
    frames = samples[: len(samples) // frame * frame].astype(np.float32).reshape(-1, frame)
    levels = np.sqrt((frames ** 2).mean(axis=1))
    loud = np.nonzero(levels >= max(levels.max() * 0.15, 60.0))[0]
    if loud.size == 0:
        return 0.0, len(samples) / RATE
    return loud[0] * frame / RATE, (loud[-1] + 1) * frame / RATE


# ---------------------------------------------------------------- the verifier (logistic regression, numpy)
@dataclass
class Verifier:
    mean: "object"
    std: "object"
    w: "object"
    b: float

    def score(self, windows):
        """Probability that each window (or one window, 16 x 96) ends on the user's wake word."""
        import numpy as np

        x = np.asarray(windows, dtype=np.float32)
        single = x.ndim == 2
        x = x.reshape(1 if single else x.shape[0], -1)
        z = ((x - self.mean) / self.std) @ self.w + self.b
        p = 1.0 / (1.0 + np.exp(-np.clip(z, -40, 40)))
        return float(p[0]) if single else p

    def save(self, path):
        import numpy as np

        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(path).with_suffix(".tmp.npz")
        np.savez(tmp, mean=self.mean, std=self.std, w=self.w, b=np.array([self.b]))
        tmp.replace(path)

    @classmethod
    def load(cls, path):
        import numpy as np

        with np.load(path) as data:
            return cls(data["mean"], data["std"], data["w"], float(data["b"][0]))


def fit(windows, labels, l2=1.0, steps=400, rate=0.05):
    """Class-balanced, L2-regularised logistic regression (Adam, full batch) on flattened, standardised windows."""
    import numpy as np

    x = np.asarray(windows, dtype=np.float32).reshape(len(windows), -1)
    y = np.asarray(labels, dtype=np.float32)
    mean, std = x.mean(axis=0), x.std(axis=0) + 1e-4
    z = (x - mean) / std
    weights = np.where(y > 0.5, 0.5 / max(1.0, y.sum()), 0.5 / max(1.0, (1 - y).sum()))
    w, b = np.zeros(z.shape[1], dtype=np.float32), 0.0
    m_w, v_w, m_b, v_b = np.zeros_like(w), np.zeros_like(w), 0.0, 0.0
    penalty = l2  # strong, like openWakeWord's (C=0.001): few clips, 1,536 features; weak L2 memorises the voice
    for step in range(1, steps + 1):
        p = 1.0 / (1.0 + np.exp(-np.clip(z @ w + b, -40, 40)))
        error = weights * (p - y)
        grad_w = z.T @ error + 2 * penalty * w
        grad_b = float(error.sum())
        m_w, v_w = 0.9 * m_w + 0.1 * grad_w, 0.999 * v_w + 0.001 * grad_w ** 2
        m_b, v_b = 0.9 * m_b + 0.1 * grad_b, 0.999 * v_b + 0.001 * grad_b ** 2
        scale = rate * math.sqrt(1 - 0.999 ** step) / (1 - 0.9 ** step)
        w -= scale * m_w / (np.sqrt(v_w) + 1e-8)
        b -= scale * m_b / (math.sqrt(v_b) + 1e-8)
    return Verifier(mean.astype(np.float32), std.astype(np.float32), w.astype(np.float32), float(b))


# ---------------------------------------------------------------- calibration and levels
def calibrate(positive_scores, negative_scores, margin=0.5, low=0.2, high=0.95, miss_cost=1.0, false_cost=3.0):
    """The threshold from held-out scores: halfway (margin) between the highest negative and the lowest positive
    when they separate; otherwise the cut that costs least (a false wake counts 3x a miss). Returns (t, separable)."""
    pos = sorted(float(s) for s in positive_scores)
    neg = sorted(float(s) for s in negative_scores)
    if not pos:
        return high, False
    neg_max = neg[-1] if neg else 0.0
    if pos[0] > neg_max:
        t = neg_max + margin * (pos[0] - neg_max)
        return min(high, max(low, t)), True
    candidates = sorted(set(pos + [n + 1e-6 for n in neg]))
    best, best_cost = high, float("inf")
    for t in candidates:
        missed = sum(p < t for p in pos) / len(pos)
        false = sum(n >= t for n in neg) / max(1, len(neg))
        cost = miss_cost * missed + false_cost * false
        if cost < best_cost - 1e-12:
            best, best_cost = t, cost
    return min(high, max(low, best)), False


def level_threshold(threshold, level):
    """Settings > Hey Jarvis sensitivity: High hears you more easily, Low wakes less by mistake."""
    level = (level or "medium").lower()
    if level == "high":
        return max(0.05, threshold * 0.75)
    if level == "low":
        return min(0.98, threshold + (1 - threshold) * 0.4)
    return threshold


def triggers(scores, ends, threshold, refractory=REFRACTORY):
    """How many separate wake-ups a stream of window scores gives (one per refractory period)."""
    count, last = 0, -1e9
    for score, t in zip(scores, ends):
        if score >= threshold and t - last >= refractory:
            count, last = count + 1, t
    return count


# ---------------------------------------------------------------- training and evaluation
def _segments(ends):
    return (ends // SEGMENT_SECONDS).astype(int)


SEPARATOR = 1.5   # silence between clips in the one stream (longer than a 1.28 s window, so clips never mix)
SHIFTS = (0,)      # one pass: each phrase already gives ~6 positive windows (a second, shifted pass doubled the time)


def prepare(data, features, shifts=SHIFTS, keepalive=None):
    """All clips as ONE stream through the model (one reset instead of one per clip: about 10x faster), then the
    windows of each clip: positives end just after the phrase, lead-ins (silence before it) are negatives, and
    negative recordings give every window."""
    import numpy as np

    gap = int(SEPARATOR * RATE)
    parts, pieces, cursor = [np.zeros(gap, dtype=np.int16)], [], gap
    for shift in shifts:
        for i, (name, samples) in enumerate(data["positive"]):
            parts.append(np.zeros(shift, dtype=np.int16))
            cursor += shift
            pieces.append(("pos", i, shift, cursor, cursor + len(samples)))
            parts += [samples.astype(np.int16), np.zeros(gap, dtype=np.int16)]
            cursor += len(samples) + gap
    for j, (name, samples) in enumerate(data["negative"]):
        pieces.append(("neg", j, 0, cursor, cursor + len(samples)))
        parts += [samples.astype(np.int16), np.zeros(gap, dtype=np.int16)]
        cursor += len(samples) + gap
    feats, base, ends = features.windows(np.concatenate(parts), keepalive)
    window = WINDOW * 0.08
    clips = [{"name": name, "pos": [], "lead": [], "all": None, "base": None, "alone": "jarvis" in name}
             for name, _ in data["positive"]]
    streams = []
    for kind, index, shift, a, b in pieces:
        t0, t1 = a / RATE, b / RATE
        if kind == "pos":
            s0, s1 = speech_span(data["positive"][index][1])
            s0, s1 = t0 + s0, t0 + s1
            clip = clips[index]
            clip["pos"].append(feats[(ends >= s1) & (ends <= s1 + POSITIVE_SPAN)])
            clip["lead"].append(feats[(ends >= t0 - SEPARATOR + window + 0.05) & (ends < s0)])
            if shift == 0:  # what the live model would see for this clip: every window touching it
                mask = (ends > t0) & (ends <= t1 + TAIL_SECONDS)
                clip["all"], clip["base"] = feats[mask], base[mask]
        else:
            mask = (ends > t0) & (ends <= t1)
            rel = ends[mask] - t0
            streams.append({"name": data["negative"][index][0], "all": feats[mask], "base": base[mask], "ends": rel,
                            "seg": _segments(rel), "seconds": t1 - t0})
    empty = np.empty((0, WINDOW, 96), dtype=np.float32)
    for clip in clips:
        clip["pos"] = np.concatenate(clip["pos"]) if clip["pos"] else empty
        clip["lead"] = np.concatenate(clip["lead"]) if clip["lead"] else empty
    return clips, streams


def _train_on(clips, streams, pos_idx, neg_segments, l2):
    import numpy as np

    xs, ys = [], []
    for i in pos_idx:
        c = clips[i]
        if len(c["pos"]):
            xs.append(c["pos"])
            ys.append(np.ones(len(c["pos"])))
        if len(c["lead"]):
            xs.append(c["lead"])
            ys.append(np.zeros(len(c["lead"])))
    for s_i, s in enumerate(streams):
        mask = np.isin(s["seg"], list(neg_segments.get(s_i, ())))
        if mask.any():
            xs.append(s["all"][mask])
            ys.append(np.zeros(int(mask.sum())))
    return fit(np.concatenate(xs), np.concatenate(ys), l2=l2)


L2_CHOICES = (0.01, 0.1)  # tried by cross-validation; the one that separates best is kept


def _cross_validate(clips, streams, l2, folds, seed):
    """Out-of-fold scores: every clip and negative segment is scored by a model that never saw it."""
    import numpy as np

    rng = random.Random(seed)
    folds = max(2, min(folds, len(clips)))
    clip_fold = [i % folds for i in range(len(clips))]
    rng.shuffle(clip_fold)
    seg_fold = {(s_i, int(seg)): rng.randrange(folds) for s_i, s in enumerate(streams) for seg in np.unique(s["seg"])}
    pos_oof = [0.0] * len(clips)
    neg_oof = [np.zeros(len(s["all"]), dtype=np.float32) for s in streams]
    for fold in range(folds):
        train_neg = {}
        for (s_i, seg), f in seg_fold.items():
            if f != fold:
                train_neg.setdefault(s_i, set()).add(seg)
        model = _train_on(clips, streams, [i for i in range(len(clips)) if clip_fold[i] != fold], train_neg, l2)
        for i in range(len(clips)):
            if clip_fold[i] == fold:
                pos_oof[i] = float(model.score(clips[i]["all"]).max())
        for s_i, s in enumerate(streams):
            mask = np.array([seg_fold[(s_i, int(seg))] == fold for seg in s["seg"]])
            if mask.any():
                neg_oof[s_i][mask] = model.score(s["all"][mask])
    return pos_oof, neg_oof


def evaluate(data, features=None, l2=None, base_threshold=None, folds=FOLDS, seed=0, keepalive=None):
    """Cross-validated scores, the calibrated threshold, before/after detection and false wake-ups per hour, and
    the final model (trained on everything with the best L2). Returns (model, threshold, report)."""
    import numpy as np

    features = features or Features()
    base_threshold = config.WAKE_SENSITIVITY if base_threshold is None else base_threshold
    clips, streams = prepare(data, features, keepalive=keepalive)
    if len(clips) < 2 or not streams:
        raise ValueError("Need at least 2 wake word clips and some normal talk / room noise.")
    seconds = sum(s["seconds"] for s in streams)
    per_hour = 3600.0 / max(seconds, 1e-6)
    hey = [i for i, c in enumerate(clips) if not c["alone"]]
    alone = [i for i, c in enumerate(clips) if c["alone"]]
    best = None
    for choice in ((l2,) if l2 is not None else L2_CHOICES):
        if keepalive:
            keepalive()
        pos_oof, neg_oof = _cross_validate(clips, streams, choice, folds, seed)
        segment_max = [float(neg_oof[s_i][s["seg"] == seg].max()) for s_i, s in enumerate(streams)
                       for seg in np.unique(s["seg"])]
        threshold, separable = calibrate(pos_oof, segment_max)
        false = sum(triggers(neg_oof[s_i], s["ends"], threshold) for s_i, s in enumerate(streams))
        found = sum(p >= threshold for p in pos_oof)
        key = (false, -found, -(min(pos_oof) - max(segment_max)))
        log.info("[training] L2 %g: %d/%d found, %d false, margin %.2f", choice, found, len(pos_oof), false, -key[2])
        if best is None or key < best[0]:
            best = (key, choice, pos_oof, neg_oof, segment_max, threshold, separable)
    _, chosen, pos_oof, neg_oof, segment_max, threshold, separable = best
    report = {
        "clips": len(clips), "negative_seconds": round(seconds, 1), "threshold": round(threshold, 3),
        "separable": separable, "l2": chosen,
        "before": {"threshold": base_threshold,
                   "hey_jarvis": [sum(float(clips[i]["base"].max()) >= base_threshold for i in hey), len(hey)],
                   "jarvis_alone": [sum(float(clips[i]["base"].max()) >= base_threshold for i in alone), len(alone)],
                   "false_per_hour": round(sum(triggers(s["base"], s["ends"], base_threshold) for s in streams)
                                           * per_hour, 1)},
        "after": {"hey_jarvis": [sum(pos_oof[i] >= threshold for i in hey), len(hey)],
                  "jarvis_alone": [sum(pos_oof[i] >= threshold for i in alone), len(alone)],
                  "false_per_hour": round(sum(triggers(neg_oof[s_i], s["ends"], threshold)
                                              for s_i, s in enumerate(streams)) * per_hour, 1)},
        "lowest_positive": round(min(pos_oof), 3), "highest_negative": round(max(segment_max), 3),
    }
    final = _train_on(clips, streams, list(range(len(clips))),
                      {s_i: set(int(x) for x in np.unique(s["seg"])) for s_i, s in enumerate(streams)}, chosen)
    return final, threshold, report


def save_model(model, threshold, report, session=None):
    model.save(verifier_path())
    info = {"threshold": threshold, "trained": datetime.now().isoformat(timespec="seconds"),
            "session": str(session or ""), "report": report, "confirm_base": CONFIRM_BASE}
    tmp = info_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(info, indent=2), encoding="utf-8")
    tmp.replace(info_path())


def load():
    """(Verifier, info dict) for the personal wake word, or None when there's no (readable) trained model."""
    try:
        info = json.loads(info_path().read_text(encoding="utf-8"))
        return Verifier.load(verifier_path()), info
    except (OSError, ValueError, KeyError):
        return None


def train_session(folder, features=None, keepalive=None):
    """Train from a recorded session folder, save the model, return the report."""
    model, threshold, report = evaluate(load_session(folder), features, keepalive=keepalive)
    save_model(model, threshold, report, folder)
    log.info("[wake] trained a personal verifier: %s", json.dumps(report))
    return report


def describe(report, hinglish=True):
    """The report in one or two spoken sentences."""
    b, a = report["before"], report["after"]
    if hinglish:
        text = (f"Pehle {b['hey_jarvis'][1]} mein se {b['hey_jarvis'][0]} 'Hey Jarvis' pakadta tha, ab "
                f"{a['hey_jarvis'][0]}.")
        if a["jarvis_alone"][1]:
            text += f" Sirf 'Jarvis': {a['jarvis_alone'][0]} mein se {a['jarvis_alone'][1]}."
        text += (f" Galti se jaagna: pehle {b['false_per_hour']:g}, ab {a['false_per_hour']:g} baar ghante mein "
                 f"({report['negative_seconds']:.0f} second ke test pe).")
        return text
    text = f"Before, I caught {b['hey_jarvis'][0]} of {b['hey_jarvis'][1]} 'Hey Jarvis'; now {a['hey_jarvis'][0]}."
    if a["jarvis_alone"][1]:
        text += f" Just 'Jarvis': {a['jarvis_alone'][0]} of {a['jarvis_alone'][1]}."
    text += (f" False wake-ups: {b['false_per_hour']:g} an hour before, {a['false_per_hour']:g} now "
             f"(tested on {report['negative_seconds']:.0f} seconds).")
    return text


# ---------------------------------------------------------------- recording a session
class Recorder:
    """Records from a MicStream: one phrase (waits for speech, stops at silence), or a fixed stretch."""

    def __init__(self, mic, detector):
        self.mic, self.detector = mic, detector

    def phrase(self, timeout=6.0, limit=3.5):
        from jarvis import audio

        self.mic.flush()
        return audio.record_phrase(self.mic.read, self.detector, timeout=timeout, phrase_limit=limit,
                                   silence_ms=500)

    def seconds(self, seconds, keepalive=None):
        from jarvis import audio

        self.mic.flush()
        frames = []
        for i in range(int(seconds * 1000 / audio.FRAME_MS)):
            frames.append(self.mic.read())
            if keepalive and i % 50 == 0:
                keepalive()
        return b"".join(frames)


def good_clip(pcm, detector):
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16)
    if len(samples) < 0.3 * RATE:
        return False
    start, end = speech_span(samples)
    return end - start >= 0.25 and float(np.abs(samples).max()) > 2.0 * max(60.0, getattr(detector, "threshold", 120))


def learn_tone(pcm, chunk_seconds=6):
    """Training clips also teach Jarvis the user's usual voice tone (jarvis.prosody): only running averages are kept,
    never the clip's numbers. The minute of normal talk counts in 6-second pieces."""
    try:
        import numpy as np

        from jarvis import prosody

        if not getattr(config, "VOICE_MOOD_HINTS", True):
            return 0
        samples = np.frombuffer(pcm, dtype=np.int16)
        step = 16000 * chunk_seconds
        base, learned = prosody.load(), 0
        for start in range(0, max(len(samples), 1), step):
            feats = prosody.features(samples[start:start + step], 16000)
            if feats is not None:
                base.add(feats)
                learned += 1
        if learned:
            prosody.save(base)
        return learned
    except Exception:
        log.debug("[voice] couldn't learn the voice tone from a training clip", exc_info=True)
        return 0


def record_session(recorder, prompt, progress, beep=lambda: None, keepalive=lambda: None, hinglish=True,
                   stopped=lambda: False):
    """The guided recording: 20 "Hey Jarvis", 4 "Jarvis", then talk, sound-alikes and room noise. prompt(text)
    tells the user what to do; progress(done, total, label) reports. Returns the session folder (or None if
    stopped)."""
    folder = wake_dir() / "clips" / datetime.now().strftime("%Y%m%d-%H%M%S")
    steps = POSITIVE_STEPS + JARVIS_STEPS
    total = len(steps) + len(NEGATIVE_STEPS)
    done = 0
    with TrainingLock():
        for number, (kind, spoken, shown) in enumerate(steps, 1):
            for attempt in range(3):
                if stopped():
                    return None
                keepalive()
                prompt(f"{number}. {spoken if hinglish else shown}")
                beep()
                pcm = recorder.phrase()
                if pcm and good_clip(pcm, recorder.detector):
                    save_wav(folder / f"pos_{number:02d}_{kind}.wav", pcm)
                    learn_tone(pcm)
                    break
                prompt("Sunai nahi diya, ek baar aur." if hinglish else "I didn't hear that; once more.")
            done += 1
            progress(done, total, kind)
        for kind, seconds, spoken, shown in NEGATIVE_STEPS:
            if stopped():
                return None
            keepalive()
            prompt(spoken if hinglish else shown)
            beep()
            pcm = recorder.seconds(seconds, keepalive)
            save_wav(folder / f"neg_{kind}.wav", pcm)
            if kind == "talk":
                learn_tone(pcm)
            done += 1
            progress(done, total, kind)
    return folder


def voice_session(ctx):
    """"Train my voice": the whole session by voice, inside the listening loop. Returns what to say at the end."""
    from jarvis import persona

    voice = ctx.voice
    hinglish = persona.hinglish()
    if getattr(voice, "mic", None) is None or getattr(voice, "detector", None) is None:
        return ("Iske liye microphone chahiye." if hinglish else "This needs the microphone.")
    assistant = ctx.state.get("assistant")

    def keepalive():  # a 4-minute session is not a stuck command
        if assistant is not None:
            assistant.tick = time.monotonic()

    def prompt(text):
        ctx.say(text)
        wait = getattr(voice, "wait_idle", None)
        if wait:
            wait()

    def progress(done, total, label):
        log.info("[training] %d/%d (%s)", done, total, label)

    from jarvis import voice as voice_module

    ctx.say("Main tumhari awaaz seekhunga: char minute lagenge. Har baar beep ke baad 'Hey Jarvis' bolna, jab tak "
            "main kuch aur na kahun." if hinglish else
            "I'll learn your voice; it takes about four minutes. After each beep, say 'Hey Jarvis', unless I ask "
            "for something else.")
    folder = record_session(Recorder(voice.mic, voice.detector), prompt, progress, beep=voice_module.beep,
                            keepalive=keepalive, hinglish=hinglish)
    if folder is None:
        return "Theek hai, ruk gaya." if hinglish else "Okay, stopped."
    ctx.say("Recording ho gayi, ab seekh raha hoon..." if hinglish else "Recorded. Training now...")
    try:
        report = train_session(folder, keepalive=keepalive)
    except Exception as exc:
        log.exception("[training] failed")
        return (f"Training nahi ho payi: {exc}" if hinglish else f"Training failed: {exc}")
    wake = getattr(voice, "wake", None)
    if wake is not None and hasattr(wake, "reload_verifier"):
        wake.reload_verifier()
    return describe(report, hinglish)


def main(argv=None):
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Personal wake word training")
    parser.add_argument("--retrain", nargs="?", const="latest", help="retrain from a session folder (default: latest)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.retrain:
        folder = sessions()[-1] if args.retrain == "latest" and sessions() else Path(args.retrain)
        if not folder or not Path(folder).is_dir():
            print("No recorded session yet. Say 'train my voice' first.")
            return 1
        report = train_session(folder)
        print(json.dumps(report, indent=2))
        print(describe(report, hinglish=False))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
