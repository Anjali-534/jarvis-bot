"""Is this the enrolled device owner speaking? A speaker check on this PC, for the "my voice" consent (jarvis.my_voice).

    embed(samples16k)           -> a unit-length voice embedding (WeSpeaker ECAPA-TDNN512, 192 numbers)
    enrolled()                  -> the owner's embedding, from their own "Hey Jarvis" training clips, or None
    check(samples16k)           -> Check(same, score): is it the enrolled voice?

The model (WeSpeaker's ECAPA-TDNN, Apache-2.0 code, trained on VoxCeleb, CC BY 4.0) is part of the optional "My voice"
download (jarvis.my_voice.ENGINE), run with onnxruntime. Its input is the same Kaldi filterbank WeSpeaker uses
(80 mel bins, 25 ms frames every 10 ms, Hamming window, mean-normalised), computed here in numpy.
The enrolled embedding is kept in memory only; it is rebuilt from the training clips when needed. No audio leaves the PC.
"""
import logging
import math
from dataclasses import dataclass

import numpy as np

import config

log = logging.getLogger(__name__)

RATE = 16000
MODEL_FILE = "voxceleb_ECAPA512.onnx"
SAME = 0.45          # cosine score at or above which it's the enrolled voice. Measured 2026-12-23 against a real
                     # enrollment (24 "Hey Jarvis" clips): the owner's held-out clips (~2 s) 0.39-0.84, a minute of
                     # their normal talk 0.62; eight other voices (neural TTS, two Indian female) -0.08 to 0.22
MIN_SECONDS = 1.0    # less speech than this can't be checked


@dataclass
class Check:
    same: bool
    score: float
    reason: str = ""


# ---------------------------------------------------------------- Kaldi filterbank (as torchaudio.compliance.kaldi)
def _mel(f):
    return 1127.0 * np.log(1.0 + np.asarray(f, dtype=np.float64) / 700.0)


_BANKS = {}


def _mel_banks(bins=80, n_fft=512, rate=RATE, low=20.0, high=0.0):
    key = (bins, n_fft, rate, low, high)
    if key not in _BANKS:
        nyquist = rate / 2.0
        high = nyquist + high if high <= 0 else high
        mel_low, mel_high = _mel(low), _mel(high)
        delta = (mel_high - mel_low) / (bins + 1)
        mels = _mel(np.arange(n_fft // 2) * rate / n_fft)
        banks = np.zeros((bins, n_fft // 2 + 1), dtype=np.float64)  # the Nyquist bin stays 0, as in Kaldi
        for m in range(bins):
            left, center, right = mel_low + m * delta, mel_low + (m + 1) * delta, mel_low + (m + 2) * delta
            up = (mels - left) / (center - left)
            down = (right - mels) / (right - center)
            banks[m, : n_fft // 2] = np.maximum(0.0, np.minimum(up, down))
        _BANKS[key] = banks.astype(np.float32)
    return _BANKS[key]


def fbank(samples, rate=RATE, bins=80):
    """[frames, 80] log mel filterbank, mean-normalised over time (WeSpeaker's front end)."""
    x = np.asarray(samples)
    x = x.astype(np.float32) if x.dtype.kind in "iu" else np.asarray(x, dtype=np.float32) * 32768.0
    size, shift = int(rate * 0.025), int(rate * 0.010)
    if len(x) < size:
        return np.zeros((0, bins), np.float32)
    count = 1 + (len(x) - size) // shift                     # snip_edges
    frames = x[np.arange(size)[None, :] + shift * np.arange(count)[:, None]].astype(np.float64)
    frames -= frames.mean(axis=1, keepdims=True)              # remove_dc_offset
    previous = np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)
    frames = frames - 0.97 * previous                         # pre-emphasis
    window = 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(size) / (size - 1))  # Hamming
    n_fft = 1 << int(math.ceil(math.log2(size)))
    power = np.abs(np.fft.rfft(frames * window, n=n_fft, axis=1)) ** 2
    energies = power.astype(np.float32) @ _mel_banks(bins, n_fft, rate).T
    feats = np.log(np.maximum(energies, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


# ---------------------------------------------------------------- the model
_session = {}


def model_path():
    from jarvis import my_voice

    return my_voice.engine_dir() / MODEL_FILE


def available():
    return model_path().exists()


def _model():
    path = model_path()
    if _session.get("path") != path:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.log_severity_level = 3
        _session.update(path=path, run=ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"]))
    return _session["run"]


def speech_only(samples, rate=RATE):
    """The voiced part of a clip (quiet frames dropped), so silence and room noise don't count."""
    x = np.asarray(samples)
    frame = int(rate * 0.02)
    if len(x) < frame * 5:
        return x
    usable = x[: len(x) // frame * frame].astype(np.float32).reshape(-1, frame)
    level = np.sqrt((usable ** 2).mean(axis=1)) + 1e-6
    db = 20 * np.log10(level)
    floor, peak = float(np.percentile(db, 10)), float(db.max())
    keep = db > max(min(floor + 10.0, peak - 20.0), peak - 40.0)  # a trimmed clip is nearly all speech: keep it
    voiced = usable[keep]
    return voiced.ravel().astype(x.dtype) if voiced.size else x


def embed(samples, rate=RATE):
    """A unit-length embedding of who is speaking (192 numbers). Needs about a second of speech."""
    if rate != RATE:
        from jarvis import voice_fx

        samples = voice_fx.to_int16(voice_fx.resample(voice_fx.as_float(samples), rate, RATE))
    feats = fbank(speech_only(samples))
    if len(feats) < 50:
        raise ValueError("too little speech to tell who it is")
    vector = _model().run(["embs"], {"feats": feats[None]})[0][0]
    return (vector / (np.linalg.norm(vector) + 1e-9)).astype(np.float32)


def similarity(a, b):
    return float(np.dot(np.ravel(a), np.ravel(b)) / ((np.linalg.norm(a) * np.linalg.norm(b)) + 1e-9))


# ---------------------------------------------------------------- the enrolled owner
def training_clips():
    """The owner's own "Hey Jarvis" recordings from voice training (wake/clips/<session>/pos_*.wav), newest session."""
    from jarvis import wake_training

    for folder in reversed(wake_training.sessions()):
        clips = [wake_training.load_wav(p) for p in sorted(folder.glob("pos_*.wav"))]
        clips = [c for c in clips if len(c) >= RATE // 2]
        if len(clips) >= 5:
            return clips
    return []


_enrolled = {}


def enrolled():
    """The owner's voice embedding: the mean of their training clips (in memory only). None without enough clips."""
    clips = training_clips()
    if not clips:
        return None
    key = (len(clips), sum(len(c) for c in clips))
    if _enrolled.get("key") != key:
        joined = np.concatenate([speech_only(c) for c in clips])
        vectors = [embed(joined)]
        vectors += [embed(c) for c in clips if len(speech_only(c)) >= RATE * 0.6]
        mean = np.mean(vectors, axis=0)
        _enrolled.update(key=key, vector=(mean / (np.linalg.norm(mean) + 1e-9)).astype(np.float32))
    return _enrolled["vector"]


def check(samples, rate=RATE, reference=None):
    """Is `samples` the enrolled owner's voice? reference: an embedding to compare with instead (tests)."""
    if reference is None:
        reference = enrolled()
    if reference is None:
        return Check(False, 0.0, "not_enrolled")
    if len(speech_only(samples)) < MIN_SECONDS * rate:
        return Check(False, 0.0, "too_short")
    try:
        score = similarity(embed(samples, rate), reference)
    except ValueError:
        return Check(False, 0.0, "too_short")
    return Check(score >= SAME, round(score, 3), "" if score >= SAME else "other_voice")
