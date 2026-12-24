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
    ("room", 60, "Ab ek minute bilkul chup raho.", "Now stay quiet for a minute."),  # this mic's room: negatives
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

# What must never wake Jarvis, added to every training automatically. Live (2026-12-24): a verifier trained on the
# laptop mic scored a Bluetooth headset's near-silence at 0.68 and its hiss up to 0.85 (threshold 0.87): it had
# never heard either. (kind, RMS level); each piece SYNTHETIC_PIECE seconds, ~1 minute with the room copies.
SYNTHETIC = (("silence", 0), ("white", 1), ("white", 3), ("white", 10), ("white", 30), ("pink", 2), ("pink", 6),
             ("pink", 20), ("pink", 60), ("pink", 150), ("brown", 5), ("brown", 40), ("hum", 20))
SYNTHETIC_PIECE = 4.0
ROOM_GAINS = (0.3, 0.1)        # the mic's own room noise, quieter (a quieter room, a headset)
AUGMENT_GAINS = (2.0,)         # each wake word clip is also learned louder (a close mic; training only: detection is
                               # always tested on the real clips). Measured on 24 real clips over 5 splits: a louder
                               # copy cut false wake-ups on talk 33 -> 7 an hour; quieter / over-hiss copies didn't help


def noise(kind, n, level, rng):
    """n samples of generated noise at this RMS level: silence, white, pink, brown hiss, or mains hum."""
    import numpy as np

    if kind == "silence" or level <= 0:
        return np.zeros(n, dtype=np.int16)
    white = rng.normal(0, 1, n)
    if kind == "hum":
        t = np.arange(n) / RATE
        x = sum(np.sin(2 * np.pi * f * t) / k for k, f in enumerate((50, 100, 150), 1)) + 0.1 * white
    elif kind in ("pink", "brown"):
        spectrum = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(n, 1 / RATE)
        freqs[0] = freqs[1] if len(freqs) > 1 else 1.0
        spectrum = spectrum / (np.sqrt(freqs) if kind == "pink" else freqs)
        spectrum[0] = 0
        x = np.fft.irfft(spectrum, n)
    else:
        x = white
    x = x / (x.std() or 1.0) * level
    return np.clip(x, -32768, 32767).astype(np.int16)


def synthetic_negatives(room=None, seed=0):
    """About a minute of what must never wake Jarvis: digital silence, hiss of every colour and level, mains hum,
    and this mic's own room noise played quieter. [(name, samples)]"""
    import numpy as np

    rng = np.random.default_rng(seed)
    n = int(SYNTHETIC_PIECE * RATE)
    out = [(f"syn_{kind}_{level}", noise(kind, n, level, rng)) for kind, level in SYNTHETIC]
    if room is not None and len(room) >= n:
        piece = np.asarray(room[:n], dtype=np.float64)
        out += [(f"syn_room_x{gain:g}", (piece * gain).astype(np.int16)) for gain in ROOM_GAINS]
    return out


def augmented(samples, rng=None):
    """Training-only copies of a wake word clip: louder, clipped like a real mic."""
    import numpy as np

    x = np.asarray(samples, dtype=np.float64)
    return [np.clip(x * gain, -32768, 32767).astype(np.int16) for gain in AUGMENT_GAINS]


def prepare(data, features, shifts=SHIFTS, keepalive=None, augment=False):
    """All clips as ONE stream through the model (one reset instead of one per clip: about 10x faster), then the
    windows of each clip: positives end just after the phrase, lead-ins (silence before it) are negatives, and
    negative recordings give every window. data["synthetic"] (generated negatives) are streams marked synthetic;
    augment adds training-only copies of each clip (clip["aug"], clip["aug_lead"])."""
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
    if augment:
        rng = np.random.default_rng(1)
        for i, (name, samples) in enumerate(data["positive"]):
            for k, copy in enumerate(augmented(samples, rng)):
                pieces.append(("aug", i, k, cursor, cursor + len(copy)))
                parts += [copy, np.zeros(gap, dtype=np.int16)]
                cursor += len(copy) + gap
    negatives = ([(name, samples, False) for name, samples in data["negative"]]
                 + [(name, samples, True) for name, samples in data.get("synthetic", ())])
    for j, (name, samples, synthetic) in enumerate(negatives):
        pieces.append(("neg", j, 0, cursor, cursor + len(samples)))
        parts += [np.asarray(samples).astype(np.int16), np.zeros(gap, dtype=np.int16)]
        cursor += len(samples) + gap
    feats, base, ends = features.windows(np.concatenate(parts), keepalive)
    window = WINDOW * 0.08
    clips = [{"name": name, "pos": [], "lead": [], "aug": [], "aug_lead": [], "all": None, "base": None,
              "alone": "jarvis" in name} for name, _ in data["positive"]]
    streams = []
    for kind, index, shift, a, b in pieces:
        t0, t1 = a / RATE, b / RATE
        if kind in ("pos", "aug"):
            s0, s1 = speech_span(data["positive"][index][1])
            s0, s1 = t0 + s0, t0 + s1
            clip = clips[index]
            pos = feats[(ends >= s1) & (ends <= s1 + POSITIVE_SPAN)]
            lead = feats[(ends >= t0 - SEPARATOR + window + 0.05) & (ends < s0)]
            clip["pos" if kind == "pos" else "aug"].append(pos)
            clip["lead" if kind == "pos" else "aug_lead"].append(lead)
            if kind == "aug":
                clip.setdefault("copies", []).append((shift, pos, lead))  # (which copy, its windows)
            if kind == "pos" and shift == 0:  # what the live model would see for this clip: every window touching it
                mask = (ends > t0) & (ends <= t1 + TAIL_SECONDS)
                clip["all"], clip["base"] = feats[mask], base[mask]
        else:
            name, _, synthetic = negatives[index]
            mask = (ends > t0) & (ends <= t1)
            rel = ends[mask] - t0
            streams.append({"name": name, "all": feats[mask], "base": base[mask], "ends": rel,
                            "seg": _segments(rel), "seconds": t1 - t0, "synthetic": synthetic})
    empty = np.empty((0, WINDOW, 96), dtype=np.float32)
    for clip in clips:
        for key in ("pos", "lead", "aug", "aug_lead"):
            clip[key] = np.concatenate(clip[key]) if clip[key] else empty
    return clips, streams


def _train_on(clips, streams, pos_idx, neg_segments, l2, augment=True):
    import numpy as np

    xs, ys = [], []
    for i in pos_idx:
        c = clips[i]
        for key, label in (("pos", 1), ("lead", 0)) + ((("aug", 1), ("aug_lead", 0)) if augment else ()):
            if len(c.get(key, ())):
                xs.append(c[key])
                ys.append(np.full(len(c[key]), label))
    for s_i, s in enumerate(streams):
        mask = np.isin(s["seg"], list(neg_segments.get(s_i, ())))
        if mask.any():
            xs.append(s["all"][mask])
            ys.append(np.zeros(int(mask.sum())))
    return fit(np.concatenate(xs), np.concatenate(ys), l2=l2)


L2_CHOICES = (0.01, 0.03, 0.1)  # tried by cross-validation; the one that separates best is kept


def _cross_validate(clips, streams, l2, folds, seed, augment=True, synthetic=True):
    """Out-of-fold scores: every clip and negative segment is scored by a model that never saw it. synthetic=False
    trains without the generated negatives (they're still scored: the old recipe, for the before/after report)."""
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
            if f != fold and (synthetic or not streams[s_i].get("synthetic")):
                train_neg.setdefault(s_i, set()).add(seg)
        model = _train_on(clips, streams, [i for i in range(len(clips)) if clip_fold[i] != fold], train_neg, l2,
                          augment)
        for i in range(len(clips)):
            if clip_fold[i] == fold:
                pos_oof[i] = float(model.score(clips[i]["all"]).max())
        for s_i, s in enumerate(streams):
            mask = np.array([seg_fold[(s_i, int(seg))] == fold for seg in s["seg"]])
            if mask.any():
                neg_oof[s_i][mask] = model.score(s["all"][mask])
    return pos_oof, neg_oof


def _per_hour(streams, scores, threshold, synthetic):
    """False wake-ups per hour over the real (or the generated) negatives."""
    chosen = [i for i, s in enumerate(streams) if bool(s.get("synthetic")) == synthetic]
    seconds = sum(streams[i]["seconds"] for i in chosen)
    if not chosen or seconds <= 0:
        return 0.0
    return round(sum(triggers(scores[i], streams[i]["ends"], threshold) for i in chosen) * 3600.0 / seconds, 1)


def cross_validated(clips, streams, augment=True, synthetic=True, l2=None, folds=FOLDS, seed=0, keepalive=None):
    """The best L2 by held-out results. Returns dict: l2, pos (per-clip held-out max), neg (per-stream scores),
    threshold, separable, found, false (real), hiss_false (generated), margin."""
    import numpy as np

    best = None
    for choice in ((l2,) if l2 is not None else L2_CHOICES):
        if keepalive:
            keepalive()
        pos_oof, neg_oof = _cross_validate(clips, streams, choice, folds, seed, augment, synthetic)
        used = [s_i for s_i, s in enumerate(streams) if synthetic or not s.get("synthetic")]
        segment_max = [float(neg_oof[s_i][streams[s_i]["seg"] == seg].max()) for s_i in used
                       for seg in np.unique(streams[s_i]["seg"])]
        threshold, separable = calibrate(pos_oof, segment_max)
        false = sum(triggers(neg_oof[s_i], streams[s_i]["ends"], threshold) for s_i in used)
        found = sum(p >= threshold for p in pos_oof)
        key = (false, -found, -(min(pos_oof) - max(segment_max)))
        log.info("[training] L2 %g%s: %d/%d found, %d false, margin %.2f", choice,
                 "" if synthetic else " (old recipe)", found, len(pos_oof), false, -key[2])
        if best is None or key < best["key"]:
            best = {"key": key, "l2": choice, "pos": pos_oof, "neg": neg_oof, "threshold": threshold,
                    "separable": separable, "found": found, "highest_negative": max(segment_max),
                    "false": _per_hour(streams, neg_oof, threshold, False),
                    "hiss_false": _per_hour(streams, neg_oof, threshold, True)}
    return best


def detection(clips, scores, threshold, indices=None):
    """{"hey_jarvis": [found, of], "jarvis_alone": [found, of]} for these clips' held-out scores."""
    indices = range(len(clips)) if indices is None else indices
    hey = [i for i in indices if not clips[i]["alone"]]
    alone = [i for i in indices if clips[i]["alone"]]
    return {"hey_jarvis": [sum(scores[i] >= threshold for i in hey), len(hey)],
            "jarvis_alone": [sum(scores[i] >= threshold for i in alone), len(alone)]}


def with_negatives(data):
    """The session plus the generated negatives (from its own room recording), unless it has them already."""
    if "synthetic" in data:
        return data
    room = next((samples for name, samples in data["negative"] if name.endswith("room")), None)
    return dict(data, synthetic=synthetic_negatives(room))


def evaluate(data, features=None, l2=None, base_threshold=None, folds=FOLDS, seed=0, keepalive=None, augment=True,
             synthetic=True):
    """Cross-validated scores, the calibrated threshold, before/after detection and false wake-ups per hour (real
    negatives; generated hiss and silence separately), and the final model (trained on everything with the best
    L2). Returns (model, threshold, report)."""
    import numpy as np

    features = features or Features()
    base_threshold = config.WAKE_SENSITIVITY if base_threshold is None else base_threshold
    if synthetic:
        data = with_negatives(data)
    clips, streams = prepare(data, features, keepalive=keepalive, augment=augment)
    if len(clips) < 2 or not any(not s["synthetic"] for s in streams):
        raise ValueError("Need at least 2 wake word clips and some normal talk / room noise.")
    best = cross_validated(clips, streams, augment, synthetic, l2, folds, seed, keepalive)
    threshold = best["threshold"]
    real = [s for s in streams if not s["synthetic"]]
    seconds = sum(s["seconds"] for s in real)
    base_max = [float(c["base"].max()) for c in clips]
    report = {
        "clips": len(clips), "negative_seconds": round(seconds, 1), "threshold": round(threshold, 3),
        "separable": best["separable"], "l2": best["l2"],
        "before": dict(detection(clips, base_max, base_threshold), threshold=base_threshold,
                       false_per_hour=round(sum(triggers(s["base"], s["ends"], base_threshold) for s in real)
                                            * 3600.0 / max(seconds, 1e-6), 1)),
        "after": dict(detection(clips, best["pos"], threshold), false_per_hour=best["false"],
                      hiss_false_per_hour=best["hiss_false"]),
        "lowest_positive": round(min(best["pos"]), 3), "highest_negative": round(best["highest_negative"], 3),
    }
    final = _train_on(clips, streams, list(range(len(clips))), _all_segments(streams, synthetic), best["l2"],
                      augment)
    return final, threshold, report


def _all_segments(streams, synthetic=True):
    import numpy as np

    return {s_i: set(int(x) for x in np.unique(s["seg"])) for s_i, s in enumerate(streams)
            if synthetic or not s.get("synthetic")}


def save_model(model, threshold, report, session=None, mics=None, extra=None):
    """The default model (verifier.npz) and its info; mics: {mic name: {"file", "threshold", ...}} for mics that
    use another model file (already saved next to it)."""
    model.save(verifier_path())
    info = {"threshold": threshold, "trained": datetime.now().isoformat(timespec="seconds"),
            "session": str(session or ""), "report": report, "confirm_base": CONFIRM_BASE}
    if mics:
        info["mics"] = mics
    if extra:
        info.update(extra)
    tmp = info_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(info, indent=2), encoding="utf-8")
    tmp.replace(info_path())


def load(mic=None):
    """(Verifier, info dict) for the personal wake word on this mic (its own model and threshold when training
    chose one for it, else the default), or None when there's no (readable) trained model. info["model"] names
    the file used."""
    try:
        info = json.loads(info_path().read_text(encoding="utf-8"))
        entry = (info.get("mics") or {}).get(mic) if mic is not None else None
        if entry and entry.get("file") and entry["file"] != verifier_path().name:
            return Verifier.load(wake_dir() / entry["file"]), dict(info, threshold=entry["threshold"],
                                                                   model=entry["file"], mic=mic)
        if entry:
            info = dict(info, threshold=entry["threshold"], mic=mic)
        return Verifier.load(verifier_path()), dict(info, model=verifier_path().name)
    except (OSError, ValueError, KeyError):
        return None


# ---------------------------------------------------------------- several mics
SESSION_INFO = "session.json"
OWN_MODEL_CLIPS = 8   # a mic needs this many clips of its own before it can get a model of its own


def session_mic(folder):
    """The mic a session was recorded on ("" for sessions from before this was noted)."""
    try:
        return str(json.loads((Path(folder) / SESSION_INFO).read_text(encoding="utf-8")).get("mic", ""))
    except (OSError, ValueError):
        return ""


def note_session(folder, mic, rate=None):
    Path(folder).mkdir(parents=True, exist_ok=True)
    (Path(folder) / SESSION_INFO).write_text(json.dumps({"mic": mic or "", "rate": rate,
                                                         "recorded": datetime.now().isoformat(timespec="seconds")}),
                                             encoding="utf-8")


def merged(folders):
    """All sessions of one mic as one data set, with the generated negatives (from the first one's room)."""
    data = {"positive": [], "negative": []}
    for i, folder in enumerate(folders):
        session = load_session(folder)
        tag = Path(folder).name
        data["positive"] += [(f"{name}@{tag}", samples) for name, samples in session["positive"]]
        data["negative"] += [(f"{name}@{tag}", samples) for name, samples in session["negative"]]
    room = next((s for name, s in data["negative"] if name.split("@")[0].endswith("room")), None)
    data["synthetic"] = synthetic_negatives(room)
    return data


def _mic_result(result, clips, streams, owners, stream_owners, mic):
    """One mic's share of a cross-validation: its clips found and its negatives' false wake-ups per hour."""
    idx = [i for i, m in enumerate(owners) if m == mic]
    sidx = [i for i, m in enumerate(stream_owners) if m == mic]
    threshold = result["threshold"]
    out = detection(clips, result["pos"], threshold, idx)
    sub, scores = [streams[i] for i in sidx], [result["neg"][i] for i in sidx]
    out.update(threshold=round(threshold, 3), false_per_hour=_per_hour(sub, scores, threshold, False),
               hiss_false_per_hour=_per_hour(sub, scores, threshold, True), l2=result["l2"])
    return out


def _found(stats):
    return stats["hey_jarvis"][0] + stats["jarvis_alone"][0]


# The recipes compared for each mic, in order of preference when equally good: one model for all mics with the
# generated negatives ("pooled"), the same plus a louder copy of each clip ("copies"), a model of the mic's own,
# and the old recipe (no generated negatives, no copies).
RECIPES = ("pooled", "copies", "own", "old")


def choose(candidates):
    """The best recipe for one mic: never fewer of the user's clips found than the old recipe (no generated
    negatives, no clip copies), then the fewest false wake-ups (real + hiss), then the most found."""
    floor = _found(candidates["old"])
    ok = [name for name in RECIPES if name in candidates and _found(candidates[name]) >= floor]
    return min(ok, key=lambda name: (candidates[name]["false_per_hour"] + candidates[name]["hiss_false_per_hour"],
                                     -_found(candidates[name]), RECIPES.index(name)))


def train_all(folders=None, features=None, keepalive=None):
    """Train on every recorded session, from every mic: training on a new mic adds to the clips, it never replaces
    them. For each mic, the old recipe, one model for all mics (new recipe) and, with enough clips, a model of its
    own are cross-validated on that mic's held-out clips and negatives, and the best is kept (choose()). Saves the
    models; returns the report (with "mics": per mic, before = old recipe, after = the chosen one)."""
    import collections

    folders = [Path(f) for f in (folders if folders is not None else sessions())]
    folders = [f for f in folders if any(f.glob("pos_*.wav"))]  # a session stopped before its first clip: nothing
    if not folders:
        raise ValueError("No recorded session yet.")
    features = features or Features()
    groups = collections.OrderedDict()
    for folder in folders:
        groups.setdefault(session_mic(folder), []).append(folder)
    prepared = {}
    for mic, mic_folders in groups.items():
        if keepalive:
            keepalive()
        prepared[mic] = prepare(merged(mic_folders), features, keepalive=keepalive, augment=True)
    clips, streams, owners, stream_owners = [], [], [], []
    for mic, (c, s) in prepared.items():
        clips += c
        streams += s
        owners += [mic] * len(c)
        stream_owners += [mic] * len(s)
    if len(clips) < 2 or not any(not s["synthetic"] for s in streams):
        raise ValueError("Need at least 2 wake word clips and some normal talk / room noise.")
    runs = {"pooled": cross_validated(clips, streams, False, True, keepalive=keepalive),
            "copies": cross_validated(clips, streams, True, True, keepalive=keepalive),
            "old": cross_validated(clips, streams, False, False, keepalive=keepalive)}
    per_mic, own = {}, {}
    for mic in groups:
        candidates = {name: _mic_result(runs[name], clips, streams, owners, stream_owners, mic) for name in runs}
        mine_clips, mine_streams = prepared[mic]
        if len(groups) > 1 and len(mine_clips) >= OWN_MODEL_CLIPS:
            own[mic] = cross_validated(mine_clips, mine_streams, False, True, keepalive=keepalive)
            candidates["own"] = _mic_result(own[mic], mine_clips, mine_streams, [mic] * len(mine_clips),
                                            [mic] * len(mine_streams), mic)
        per_mic[mic] = {"candidates": candidates, "recipe": choose(candidates)}
    # the default (any mic without clips of its own): the shared recipe most mics chose, never one that finds fewer
    # of some mic's clips than the old recipe did
    shared = [name for name in ("pooled", "copies")
              if all(_found(m["candidates"][name]) >= _found(m["candidates"]["old"]) for m in per_mic.values())]
    default = min(shared, key=lambda name: (-sum(m["recipe"] == name for m in per_mic.values()),
                                            RECIPES.index(name))) if shared else "old"
    models = {}

    def model(name, mic=None):
        key = (name, mic)
        if key not in models:
            if name == "own":
                c, s = prepared[mic]
                models[key] = _train_on(c, s, range(len(c)), _all_segments(s), own[mic]["l2"], False)
            else:
                models[key] = _train_on(clips, streams, range(len(clips)), _all_segments(streams, name != "old"),
                                        runs[name]["l2"], name == "copies")
        return models[key]

    default_model = model(default)
    mics, report_mics = {}, {}
    for n, (mic, info) in enumerate(per_mic.items(), 1):
        recipe = info["recipe"]
        chosen = info["candidates"][recipe]
        if recipe == default:
            file = verifier_path().name
        else:
            file = f"verifier-{n}.npz"
            model(recipe, mic).save(wake_dir() / file)
        mics[mic] = {"file": file, "threshold": chosen["threshold"], "recipe": recipe}
        report_mics[mic or "first mic"] = {"recipe": recipe, "before": info["candidates"]["old"], "after": chosen,
                                          "clips": len(prepared[mic][0])}
    best = runs[default]
    real = [s for s in streams if not s["synthetic"]]
    seconds = sum(s["seconds"] for s in real)
    base_threshold = config.WAKE_SENSITIVITY
    base_max = [float(c["base"].max()) for c in clips]
    report = {
        "clips": len(clips), "negative_seconds": round(seconds, 1), "threshold": round(best["threshold"], 3),
        "separable": best["separable"], "l2": best["l2"], "recipe": default, "sessions": len(folders),
        "before": dict(detection(clips, base_max, base_threshold), threshold=base_threshold,
                       false_per_hour=round(sum(triggers(s["base"], s["ends"], base_threshold) for s in real)
                                            * 3600.0 / max(seconds, 1e-6), 1)),
        "after": dict(detection(clips, best["pos"], best["threshold"]), false_per_hour=best["false"],
                      hiss_false_per_hour=best["hiss_false"]),
        "lowest_positive": round(min(best["pos"]), 3), "highest_negative": round(best["highest_negative"], 3),
        "mics": report_mics,
    }
    save_model(default_model, best["threshold"], report, folders[-1], mics)
    return report


def train_session(folder, features=None, keepalive=None):
    """A session was recorded (or retrain from it): train on it AND every earlier session (all mics), save the
    models, return the report."""
    folder = Path(folder)
    folders = sessions()
    if folder.resolve() not in [f.resolve() for f in folders]:
        folders.append(folder)
    report = train_all(folders, features, keepalive)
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
        return text + describe_mics(report, hinglish)
    text = f"Before, I caught {b['hey_jarvis'][0]} of {b['hey_jarvis'][1]} 'Hey Jarvis'; now {a['hey_jarvis'][0]}."
    if a["jarvis_alone"][1]:
        text += f" Just 'Jarvis': {a['jarvis_alone'][0]} of {a['jarvis_alone'][1]}."
    text += (f" False wake-ups: {b['false_per_hour']:g} an hour before, {a['false_per_hour']:g} now "
             f"(tested on {report['negative_seconds']:.0f} seconds).")
    return text + describe_mics(report, hinglish)


def describe_mics(report, hinglish=True):
    """With clips from more than one mic: one short sentence per mic (held-out clips found, before -> after)."""
    mics = report.get("mics") or {}
    if len(mics) < 2:
        return ""
    parts = []
    for mic, entry in mics.items():
        b, a = entry["before"], entry["after"]
        found = lambda x: x["hey_jarvis"][0] + x["jarvis_alone"][0]  # noqa: E731
        total = a["hey_jarvis"][1] + a["jarvis_alone"][1]
        parts.append(f"{mic}: {found(a)}/{total} (" + ("pehle" if hinglish else "before") + f" {found(b)})")
    return " " + ("Har mic pe: " if hinglish else "Per mic: ") + "; ".join(parts) + "."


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
    mic = getattr(recorder, "mic", None)
    note_session(folder, getattr(mic, "device_name", "") or "", getattr(mic, "native_rate", None))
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

    ctx.say("Main tumhari awaaz seekhunga: paanch minute lagenge. Har baar beep ke baad 'Hey Jarvis' bolna, jab tak "
            "main kuch aur na kahun." if hinglish else
            "I'll learn your voice; it takes about five minutes. After each beep, say 'Hey Jarvis', unless I ask "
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
