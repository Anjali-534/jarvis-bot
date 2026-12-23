"""Fun voice effects, made on this PC with numpy only (the installer has no scipy): parrot mode and the characters.

    apply(samples, rate, effect, shift=0, reverse=False) -> int16 samples at the same rate

Effects (EFFECTS): chipmunk, giant, robot, echo, hall, radio, alien, slowmo, fast, tremble, plain.
* pitch_shift: a phase vocoder stretches the sound in time, then it's resampled back to its length, so the pitch moves
  and the speed doesn't (chipmunk +8 semitones, giant -6).
* robot: ring modulation (the voice times a 55 Hz sine) plus a short metallic comb.
* echo: a feedback comb filter (one repeat every 0.22 s, fading); hall: a small Schroeder reverb (4 combs, 2 all-passes).
* radio: a 300-3400 Hz band-pass (the phone band) and a little saturation.
* alien: up 4 semitones, a fast wobble (vibrato) and a ring-modulated shimmer.
* slowmo: slower and deeper (tape slowed down); fast: 1.6x faster at the same pitch.
* tremble: a gentle shake in loudness and pitch (an old voice, for the dadi character).
shift: extra semitones on top ("aur patli" +3, "aur moti" -3); reverse: played backwards ("ulta bol").
Everything stays in memory: nothing here reads or writes a file.
"""
import math

import numpy as np

EFFECTS = ("chipmunk", "giant", "robot", "echo", "hall", "radio", "alien", "slowmo", "fast", "tremble", "plain")
SEMITONES = {"chipmunk": 8, "giant": -6}
MAX_SECONDS = 30      # parrot clips are a sentence or two; longer input is cut


# ---------------------------------------------------------------- basics
def as_float(samples):
    x = np.asarray(samples)
    if x.dtype.kind in "iu":
        return x.astype(np.float32) / 32768.0
    return x.astype(np.float32)


def to_int16(x, like=None):
    """Back to 16-bit, never clipping: brought down if the effect made it louder than full scale."""
    x = np.asarray(x, dtype=np.float32)
    if not len(x):
        return np.zeros(0, dtype=np.int16)
    peak = float(np.abs(x).max())
    if peak > 0.95:
        x = x * (0.95 / peak)
    return np.clip(x * 32767.0, -32768, 32767).astype(np.int16)


def resample(x, rate_in, rate_out):
    """Band-limited resampling (FFT): x at rate_in -> the same sound at rate_out."""
    x = np.asarray(x, dtype=np.float32)
    if rate_in == rate_out or not len(x):
        return x.copy()
    n = max(1, int(round(len(x) * rate_out / rate_in)))
    spectrum = np.fft.rfft(x)
    out = np.zeros(n // 2 + 1, dtype=complex)
    keep = min(len(spectrum), len(out))
    out[:keep] = spectrum[:keep]
    return (np.fft.irfft(out, n) * (n / len(x))).astype(np.float32)


def speed(x, factor):
    """Play faster (factor > 1: higher and shorter) or slower (lower and longer), like a tape."""
    n = max(1, int(round(len(x) / factor)))
    return resample(x, len(x), n) if len(x) else x


def _frame_size(rate):
    return int(2 ** round(math.log2(rate * 0.04)))  # ~40 ms: 512 at 16 kHz, 1024 at 24 kHz


def stretch(x, ratio, rate=16000):
    """Time-stretch by `ratio` (2.0 = twice as long) at the same pitch: a phase vocoder."""
    x = np.asarray(x, dtype=np.float32)
    if abs(ratio - 1.0) < 1e-3 or len(x) < 8:
        return x.copy()
    n_fft = _frame_size(rate)
    hop = n_fft // 4
    window = np.hanning(n_fft).astype(np.float32)
    padded = np.concatenate([np.zeros(n_fft, np.float32), x, np.zeros(n_fft, np.float32)])
    count = 1 + (len(padded) - n_fft) // hop
    index = np.arange(n_fft)[None, :] + hop * np.arange(count)[:, None]
    spec = np.fft.rfft(padded[index] * window, axis=1).astype(np.complex64)  # [frames, bins]
    steps = np.arange(0, count - 1, 1.0 / ratio)
    advance = (2 * np.pi * hop * np.arange(spec.shape[1]) / n_fft).astype(np.float32)  # expected phase advance per hop
    k = steps.astype(int)
    frac = (steps - k)[:, None].astype(np.float32)
    a, b = spec[k], spec[k + 1]
    magnitude = (1 - frac) * np.abs(a) + frac * np.abs(b)
    delta = np.angle(b) - np.angle(a) - advance
    delta -= 2 * np.pi * np.round(delta / (2 * np.pi))
    increments = advance + delta                                   # each output frame's phase step
    phase = np.angle(spec[0]) + np.vstack([np.zeros((1, spec.shape[1]), np.float32),
                                           np.cumsum(increments[:-1], axis=0)])
    frames = (np.fft.irfft(magnitude * np.exp(1j * phase), n_fft, axis=1) * window).astype(np.float32)
    length = hop * (len(steps) - 1) + n_fft
    out = np.zeros(length, np.float32)
    norm = np.zeros(length, np.float32)
    where = np.arange(n_fft)[None, :] + hop * np.arange(len(steps))[:, None]
    np.add.at(out, where, frames)
    np.add.at(norm, where, np.broadcast_to(window ** 2, frames.shape))
    out /= np.maximum(norm, 1e-3)
    start = int(round(n_fft * ratio))   # the zero padding at the front, stretched like everything else
    wanted = int(round(len(x) * ratio))
    return out[start:start + wanted].astype(np.float32)


def pitch_shift(x, semitones, rate=16000):
    """Move the pitch by `semitones` and keep the length: stretch, then resample back."""
    if not semitones:
        return np.asarray(x, dtype=np.float32).copy()
    factor = 2 ** (semitones / 12.0)
    longer = stretch(x, factor, rate)
    return resample(longer, len(longer), len(x)) if len(x) else longer


# ---------------------------------------------------------------- filters
def _feedback(x, delay, gain, tail):
    """y[n] = x[n] + gain * y[n - delay], with `tail` samples of ring-out. Block-wise: exact, and fast in numpy."""
    y = np.concatenate([x, np.zeros(tail, np.float32)])
    for start in range(delay, len(y), delay):
        end = min(start + delay, len(y))
        y[start:end] += gain * y[start - delay:end - delay]
    return y


def _allpass(x, delay, gain):
    """Schroeder all-pass: y[n] = -g x[n] + x[n-D] + g y[n-D]."""
    y = np.zeros(len(x) + delay, np.float32)
    padded = np.concatenate([x, np.zeros(delay, np.float32)])
    y[:] = -gain * padded
    y[delay:] += padded[:-delay]
    for start in range(delay, len(y), delay):
        end = min(start + delay, len(y))
        y[start:end] += gain * y[start - delay:end - delay]
    return y


def band_pass(x, rate, low, high):
    spectrum = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1.0 / rate)
    mask = 1.0 / (1 + (low / np.maximum(freqs, 1.0)) ** 8) / (1 + (freqs / high) ** 8)  # 4th-order-ish slopes
    return np.fft.irfft(spectrum * mask, len(x)).astype(np.float32)


def ring(x, rate, freq, mix=1.0):
    t = np.arange(len(x)) / rate
    carrier = np.sin(2 * np.pi * freq * t).astype(np.float32)
    return ((1 - mix) * x + mix * x * carrier).astype(np.float32)


def vibrato(x, rate, freq=6.0, depth=0.004):
    """A pitch wobble: read the sound at a time that swings by +-depth seconds."""
    n = np.arange(len(x), dtype=np.float64)
    swing = depth * rate * np.sin(2 * np.pi * freq * n / rate)
    return np.interp(np.clip(n + swing, 0, len(x) - 1), n, x).astype(np.float32)


def echo(x, rate):
    delay = int(0.22 * rate)
    return 0.8 * _feedback(x, delay, 0.45, 4 * delay)


def hall(x, rate, wet=0.35):
    combs = ((0.0297, 0.77), (0.0371, 0.75), (0.0411, 0.73), (0.0437, 0.71))
    tail = int(0.8 * rate)
    out = np.zeros(len(x) + tail, np.float32)
    for seconds, gain in combs:
        y = _feedback(x, max(1, int(seconds * rate)), gain, tail)
        out += y[:len(out)] / len(combs)
    for seconds, gain in ((0.005, 0.7), (0.0017, 0.7)):
        out = _allpass(out, max(1, int(seconds * rate)), gain)[:len(out)]
    dry = np.concatenate([x, np.zeros(tail, np.float32)])
    return (1 - wet) * dry + wet * out


# ---------------------------------------------------------------- the effects
def _effect(x, rate, name):
    if name == "chipmunk":
        return pitch_shift(x, SEMITONES["chipmunk"], rate)
    if name == "giant":
        deep = pitch_shift(x, SEMITONES["giant"], rate)
        return deep + 0.3 * band_pass(deep, rate, 40, 300)
    if name == "robot":
        metal = _feedback(ring(x, rate, 55.0), max(1, int(0.006 * rate)), 0.4, 0)
        return metal
    if name == "echo":
        return echo(x, rate)
    if name == "hall":
        return hall(x, rate)
    if name == "radio":
        narrow = band_pass(x, rate, 300, 3400)
        peak = float(np.abs(narrow).max()) or 1.0
        crunchy = np.tanh(3.0 * narrow / peak) / np.tanh(3.0) * peak
        return band_pass(crunchy, rate, 300, 3400)  # the saturation's overtones stay inside the phone band too
    if name == "alien":
        high = vibrato(pitch_shift(x, 4, rate), rate, freq=7.0, depth=0.0025)
        return ring(high, rate, 320.0, mix=0.35)
    if name == "slowmo":
        return speed(x, 0.7)
    if name == "fast":
        return stretch(x, 1 / 1.6, rate)
    if name == "tremble":
        t = np.arange(len(x)) / rate
        shaky = vibrato(x, rate, freq=5.0, depth=0.0015)
        return shaky * (1 - 0.18 * (0.5 + 0.5 * np.sin(2 * np.pi * 5.5 * t))).astype(np.float32)
    return x


def apply(samples, rate, effect="plain", shift=0, reverse=False):
    """`samples` (int16 or float) with the effect, extra semitones and/or played backwards. Returns int16."""
    x = as_float(samples)[: int(MAX_SECONDS * rate)]
    if effect not in EFFECTS:
        raise ValueError(f"unknown effect {effect!r}")
    level = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    y = _effect(x, rate, effect)
    if shift:
        y = pitch_shift(y, shift, rate)
    if reverse:
        y = y[::-1]
    out_level = float(np.sqrt(np.mean(y ** 2))) if len(y) else 0.0
    if level > 0 and out_level > 0:
        y = y * min(4.0, level / out_level)  # about as loud as it went in
    return to_int16(y)


def measure_pitch(samples, rate=16000):
    """Median pitch in Hz (the same autocorrelation measure as jarvis.prosody), or None."""
    from jarvis import prosody

    found = prosody.features(np.asarray(samples), rate)
    return found.pitch if found is not None else None
