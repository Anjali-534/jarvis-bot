"""Voice tone, on this PC, cheaply (numpy only: a few milliseconds per command even on a Pentium).

    features(samples, rate)  -> Features (pitch, pitch variation, loudness, speaking rate, pauses) or None
    BASELINE                 -> the user's usual voice: running averages, built from the voice-training clips and the
                                first week of use, then kept as it is
    hint(features)           -> ("tired" | "sad" | "stressed" | "excited", strength) or None

Only strong deviations from HER OWN baseline count (two or more measures at least 2 standard deviations away, in the
same direction), and only after 20 clips. A hint is just that: their words always win (jarvis.mood), and Jarvis asks
rather than tells. A clip's features are never stored: only the running averages are saved
(data/voice_baseline.json: count, means and variances).
"""
import json
import logging
import math
import time
from dataclasses import asdict, dataclass

import numpy as np

import config

log = logging.getLogger(__name__)

FRAME, HOP = 0.030, 0.015       # seconds
MAX_SECONDS = 8                 # only the first 8 s of a command are looked at
MAX_PITCH_FRAMES = 120          # pitch is measured on at most this many voiced frames
MIN_PITCH, MAX_PITCH = 75, 400  # Hz
MIN_CLIPS = 20                  # baseline clips before any hint
FIRST_WEEK = 7 * 24 * 3600      # everyday commands add to the baseline for a week, then it's kept
NAMES = ("pitch", "pitch_var", "energy", "rate", "pauses")


@dataclass
class Features:
    pitch: float       # median pitch, Hz
    pitch_var: float   # spread of pitch, semitones (a flat voice is low)
    energy: float      # mean loudness of speech, dB (relative: the mic's gain cancels out against the baseline)
    rate: float        # syllable-like peaks per second of speech
    pauses: float      # share of silence between the first and last word, 0-1


def _as_float(samples):
    x = np.asarray(samples)
    if x.dtype.kind in "iu":
        x = x.astype(np.float32) / float(np.iinfo(x.dtype).max)
    return x.astype(np.float32).ravel()


def features(samples, rate=16000):
    """Measure one clip of speech. None if there's too little voiced speech to say anything."""
    x = _as_float(samples)[: int(rate * MAX_SECONDS)]
    size, hop = int(rate * FRAME), int(rate * HOP)
    if len(x) < rate // 2 or size < 16:
        return None
    x = x - float(x.mean())
    frames = np.lib.stride_tricks.sliding_window_view(x, size)[::hop]
    loud = np.sqrt(np.mean(frames ** 2, axis=1)) + 1e-9
    db = 20 * np.log10(loud)
    # speech is 10 dB over the quietest frames, but never more than 6 dB under the loudest (a clip that's all speech)
    floor, peak = float(np.percentile(db, 5)), float(db.max())
    threshold = max(min(floor + 10.0, peak - 6.0), peak - 35.0)
    voiced = db > threshold
    if voiced.sum() < 10:
        return None
    # pitch: autocorrelation (by FFT) on up to MAX_PITCH_FRAMES voiced frames
    index = np.flatnonzero(voiced)
    if len(index) > MAX_PITCH_FRAMES:
        index = index[np.linspace(0, len(index) - 1, MAX_PITCH_FRAMES).astype(int)]
    windowed = frames[index] * np.hanning(size)
    n = 1 << int(math.ceil(math.log2(size * 2)))
    ac = np.fft.irfft(np.abs(np.fft.rfft(windowed, n=n)) ** 2, n=n)
    low, high = int(rate / MAX_PITCH), min(int(rate / MIN_PITCH), size - 1)
    lag = np.argmax(ac[:, low:high], axis=1) + low
    clarity = ac[np.arange(len(lag)), lag] / (ac[:, 0] + 1e-12)
    pitches = rate / lag[clarity > 0.3]
    if len(pitches) < 5:
        return None
    median = float(np.median(pitches))
    semitones = 12 * np.log2(pitches / median)
    # speaking rate: peaks of the smoothed loudness inside speech
    smooth = np.convolve(db, np.ones(5) / 5, mode="same")
    peaks = (smooth[1:-1] > smooth[:-2]) & (smooth[1:-1] >= smooth[2:]) & voiced[1:-1] & (smooth[1:-1] > threshold + 3)
    speech_seconds = voiced.sum() * HOP
    spoken = np.flatnonzero(voiced)
    span = voiced[spoken[0]: spoken[-1] + 1]
    return Features(pitch=median, pitch_var=float(np.std(semitones)), energy=float(db[voiced].mean()),
                    rate=float(peaks.sum() / max(speech_seconds, 0.1)), pauses=float(1.0 - span.mean()))


# ---------------------------------------------------------------- the user's baseline
class Baseline:
    """Running mean and variance per measure (Welford). Only these numbers are kept, never a clip."""

    def __init__(self, count=0, mean=None, m2=None, started=None):
        self.count = count
        self.mean = dict(mean or {})
        self.m2 = dict(m2 or {})
        self.started = started

    def add(self, feats):
        self.started = self.started or time.time()
        self.count += 1
        for name, value in asdict(feats).items():
            old = self.mean.get(name, 0.0)
            self.mean[name] = old + (value - old) / self.count
            self.m2[name] = self.m2.get(name, 0.0) + (value - old) * (value - self.mean[name])

    def std(self, name):
        if self.count < 2:
            return None
        return math.sqrt(self.m2.get(name, 0.0) / (self.count - 1))

    def z(self, feats):
        """Standard scores of a clip against the usual voice (small spreads are floored so noise can't look huge)."""
        floors = {"pitch": 8.0, "pitch_var": 0.4, "energy": 1.5, "rate": 0.3, "pauses": 0.04}
        out = {}
        for name, value in asdict(feats).items():
            spread = max(self.std(name) or 0.0, floors[name])
            out[name] = (value - self.mean.get(name, value)) / spread
        return out

    def learning(self, now=None):
        """Still building: during the first week of use (training clips always count)."""
        return self.started is None or (now or time.time()) - self.started < FIRST_WEEK

    def as_dict(self):
        return {"count": self.count, "mean": self.mean, "m2": self.m2, "started": self.started}


def baseline_path():
    return config.LOCAL_DIR / "voice_baseline.json"


def load():
    try:
        data = json.loads(baseline_path().read_text(encoding="utf-8"))
        return Baseline(data.get("count", 0), data.get("mean"), data.get("m2"), data.get("started"))
    except (OSError, ValueError, AttributeError):
        return Baseline()


def save(baseline):
    path = baseline_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline.as_dict()), encoding="utf-8")


def learn(feats, training=False, baseline=None):
    """Add a clip to the baseline: voice-training clips always, everyday commands during the first week."""
    base = baseline or load()
    if feats is None or not (training or base.learning()):
        return base
    base.add(feats)
    if baseline is None:
        save(base)
    return base


def hint(feats, baseline=None):
    """A strong, consistent deviation from the usual voice -> (guess, strength), else None."""
    base = baseline or load()
    if feats is None or base.count < MIN_CLIPS:
        return None
    z = base.z(feats)
    low = [n for n in ("energy", "rate", "pitch_var") if z[n] <= -2.0]
    high = [n for n in ("energy", "rate", "pitch") if z[n] >= 2.0]
    strength = lambda names: min(1.0, sum(abs(z[n]) for n in names) / (4.0 * len(names)))  # noqa: E731
    if len(low) >= 2:
        guess = "sad" if z["pitch"] <= -1.5 and z["pauses"] >= 1.5 else "tired"
        return guess, strength(low)
    if len(high) >= 2:
        guess = "stressed" if z["pauses"] <= -1.5 else "excited"
        return guess, strength(high)
    return None


LAST = {"shout": False}         # was the last command shouted? (jarvis.emotion: a scolding counts stronger)


def shouting(feats, baseline=None):
    """Much louder AND higher than the user's usual voice (both, so a close mic or a cold doesn't count)."""
    base = baseline or load()
    if feats is None or base.count < MIN_CLIPS:
        return False
    z = base.z(feats)
    return z["energy"] >= 2.0 and z["pitch"] >= 1.5


def from_audio(samples, rate=16000):
    """The whole step for one command: measure, learn (first week), hint. Errors never reach the user."""
    LAST["shout"] = False
    if not getattr(config, "VOICE_MOOD_HINTS", True):
        return None
    try:
        feats = features(samples, rate)
        if feats is None:
            return None
        base = load()
        LAST["shout"] = shouting(feats, base)
        found = hint(feats, base)
        if base.learning():
            learn(feats, baseline=base)
            save(base)
        return found
    except Exception:
        log.debug("[prosody] couldn't read the voice tone", exc_info=True)
        return None
