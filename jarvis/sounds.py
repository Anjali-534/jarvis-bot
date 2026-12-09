"""Small sounds made here with numpy (no recordings): a soft sigh before a hurt reply (jarvis.emotion)."""
import numpy as np

RATE = 24000


def sigh(seconds=0.8, peak=2200, seed=7):
    """A soft breathy "haah": shaped noise (breath) with a faint low hum, swelling quickly and falling slowly.
    Quiet on purpose (speech peaks near 20000)."""
    rng = np.random.default_rng(seed)
    n = int(RATE * seconds)
    freqs = np.fft.rfftfreq(n, 1 / RATE)
    colour = (np.exp(-((freqs - 650) / 450) ** 2) + 0.6 * np.exp(-((freqs - 1250) / 500) ** 2)
              + 0.25 * np.exp(-((freqs - 2600) / 900) ** 2))
    colour[freqs < 150] = 0
    breath = np.fft.irfft(np.fft.rfft(rng.standard_normal(n)) * colour, n)
    t = np.arange(n) / RATE
    hum = 0.12 * (np.sin(2 * np.pi * 105 * t) + 0.4 * np.sin(2 * np.pi * 210 * t)) * np.abs(breath).mean() * 6
    rise = 0.18 * seconds / 0.8
    envelope = np.minimum(t / rise, 1.0) ** 1.5 * np.exp(-3.2 * np.maximum(t - rise, 0) / seconds)
    out = (breath + hum) * envelope
    out *= peak / max(float(np.abs(out).max()), 1e-9)
    return out.astype(np.int16)
