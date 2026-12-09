"""Singing, honestly: Jarvis isn't a singer, but it can try.

Each word of a lyric line is said by the neural voice at a note of a simple melody (edge-tts pitch and rate per
word), measured and nudged onto the note (a small resample), and placed on a beat over a light backing tune made
here with numpy: chords, a bass and a soft beat in the song's style (nothing recorded, nothing copied). Each line is
mixed and played as soon as it's ready, so the song starts after the first line, not the whole song.

    STYLES                   -> happy / fast / sad / lullaby / birthday: tempo, scale, chords, melody, beat
    birthday_lines(name)     -> the traditional "Happy Birthday to You" words (public domain)
    Singer(synth).line(...)  -> one sung line (voice + backing), 16-bit mono at RATE
    mix(voice, music)        -> the two together, the voice on top
    to_wav(samples)          -> WAV bytes
"""
import io
import logging
import math
import re
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger(__name__)

RATE = 24000
SCALES = {"major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10]}
WORD_PITCH = {"male": 195.0, "female": 290.0}   # Hz: a single word from the neural voices (measured, 2026-12)
SENTENCE_PITCH = {"male": 150.0, "female": 250.0}  # ... and the middle of a whole sentence
MAX_NUDGE = 3.0                                 # semitones a word may be resampled to reach its note


@dataclass
class Style:
    name: str
    bpm: int
    beats: int                    # per bar
    scale: str
    chords: list                  # chord roots (scale degrees from 0), one per bar, repeating
    melody: list                  # per line: scale degrees, one per word, repeating
    rate: int = 0                 # voice speed change, percent
    drums: bool = False
    pattern: str = "arpeggio"     # arpeggio | strum | pad | waltz
    music_db: float = -15.0       # the backing under the voice
    key: int = 0                  # semitones from the voice's natural pitch to the song's key note
    flow: bool = True             # words follow each other on half beats (False: the tune's own rhythm)


STYLES = {  # tempos where a beat is about one sung word
    "happy": Style("happy", 116, 4, "major", [0, 4, 5, 3],
                   [[0, 2, 4, 4, 5, 4, 2, 0], [4, 5, 4, 2, 4, 2, 1, 0], [2, 4, 5, 4, 2, 1, 2, 4], [4, 2, 1, 2, 1, 0, 0]],
                   rate=0, drums=True, pattern="strum", key=-2),
    "fast": Style("fast", 138, 4, "major", [0, 5, 3, 4],
                  [[0, 0, 2, 4, 4, 2, 4, 5], [5, 4, 2, 4, 2, 0, 1, 2], [2, 2, 4, 5, 4, 2, 1, 0], [4, 2, 4, 2, 1, 0, 0]],
                  rate=12, drums=True, pattern="strum", music_db=-14.0, key=-2),
    "sad": Style("sad", 92, 4, "minor", [0, 5, 2, 6],
                 [[4, 3, 2, 0, 2, 3, 2, 0], [0, 2, 3, 4, 3, 2, 1, 0], [4, 4, 3, 2, 3, 2, 0, -1], [2, 1, 0, 0]],
                 rate=-10, pattern="pad", music_db=-16.0, key=-1),
    "lullaby": Style("lullaby", 88, 3, "major", [0, 3, 0, 4],
                     [[4, 2, 0, 2, 4, 4, 4], [1, 1, 1, 2, 4, 4], [4, 2, 0, 2, 4, 4, 4, 2], [1, 1, 2, 1, 0]],
                     rate=-15, pattern="arpeggio", music_db=-17.0, key=-3),
    "birthday": Style("birthday", 104, 3, "major", [0, 4, 4, 0, 0, 3, 0, 4, 0], [],
                      rate=-5, pattern="waltz", key=0, flow=False),
}

# "Happy Birthday to You": the traditional tune (public domain), as (semitones from the key note, beats) per word
BIRTHDAY_TUNE = [
    [(-5, 1), (-3, 2), (0, 1), (-1, 2)],          # Happy birthday to you
    [(-5, 1), (-3, 2), (2, 1), (0, 2)],           # Happy birthday to you
    [(-5, 1), (7, 2), (0, 1), (-1, 2), (-3, 1)],  # Happy birthday dear <name>
    [(5, 1), (4, 2), (2, 1), (0, 3)],             # Happy birthday to you
]


def birthday_lines(name=""):
    name = (name or "").strip() or "friend"
    return ["Happy birthday to you", "Happy birthday to you", f"Happy birthday dear {name}",
            "Happy birthday to you"]


def words_of(line):
    return [w for w in re.findall(r"[\w'ऀ-ॿ]+", line or "") if w.strip("'")]


def notes_for(style, line_no, count):
    """[(semitones from the key note, beats)] for a line of `count` words: the style's melody, one note a word; the
    last word is held (two beats)."""
    if style.name == "birthday":
        tune = BIRTHDAY_TUNE[line_no % len(BIRTHDAY_TUNE)]
        notes = list(tune[:count])
        while len(notes) < count:  # a longer name: its extra words on the name's notes
            notes.insert(len(notes) - 1, tune[-2] if len(tune) > 1 else tune[-1])
        return notes
    scale = SCALES[style.scale]
    melody = style.melody[line_no % len(style.melody)]
    out = []
    for i in range(count):
        degree = melody[i % len(melody)]
        octave, step = divmod(degree, len(scale))
        out.append((scale[step] + 12 * octave, 2 if i == count - 1 else 1))
    return out


# ---------------------------------------------------------------- the voice part
def pitch_of(samples, rate=RATE):
    """Median pitch (Hz) of the voiced part of a short clip, or None (autocorrelation on 30 ms frames)."""
    x = np.asarray(samples, dtype=np.float32)
    size, hop = int(rate * 0.03), int(rate * 0.01)
    if len(x) < size * 3:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x - x.mean(), size)[::hop]
    loud = np.sqrt((frames ** 2).mean(axis=1))
    voiced = frames[loud > loud.max() * 0.25]
    if len(voiced) < 3:
        return None
    windowed = voiced * np.hanning(size)
    n = 1 << int(math.ceil(math.log2(size * 2)))
    ac = np.fft.irfft(np.abs(np.fft.rfft(windowed, n=n)) ** 2, n=n)
    low, high = int(rate / 450), int(rate / 70)
    lag = np.argmax(ac[:, low:high], axis=1) + low
    clarity = ac[np.arange(len(lag)), lag] / (ac[:, 0] + 1e-12)
    found = rate / lag[clarity > 0.35]
    return float(np.median(found)) if len(found) >= 3 else None


def trim(samples, rate=RATE):
    """Without the silence before and after the word."""
    x = np.asarray(samples)
    if not len(x):
        return x
    size = int(rate * 0.01)
    frames = x[: len(x) // size * size].astype(np.float32).reshape(-1, size)
    loud = np.sqrt((frames ** 2).mean(axis=1))
    keep = np.flatnonzero(loud > max(loud.max() * 0.015, 40))  # low: "h", "s", "f" at the start are quiet
    if not len(keep):
        return x[:0]
    start = max(0, keep[0] - 3) * size
    end = min(len(x), (keep[-1] + 4) * size)
    return x[start:end]


def resample(samples, ratio):
    """Higher by `ratio` (and shorter by the same): ratio 1.06 is about a semitone up."""
    x = np.asarray(samples, dtype=np.float32)
    if abs(ratio - 1) < 0.005 or len(x) < 2:
        return x
    count = max(2, int(len(x) / ratio))
    return np.interp(np.linspace(0, len(x) - 1, count), np.arange(len(x)), x)


MAX_STRETCH = 1.7      # a held note: the word made up to this much longer


def stretch(samples, factor, rate=RATE):
    """Longer by `factor` at the same pitch (WSOLA: 30 ms frames overlapped where they line up best), so a held
    note sounds held rather than slowed down."""
    x = np.asarray(samples, dtype=np.float32)
    size = int(rate * 0.03)
    if factor <= 1.02 or len(x) < size * 3:
        return x
    out_hop = size // 2
    in_hop = out_hop / factor
    tolerance = size // 4
    window = np.hanning(size)
    wanted = int(len(x) * factor)
    count = max(1, int((wanted - size) / out_hop) + 1)
    out = np.zeros(count * out_hop + size, dtype=np.float32)
    norm = np.zeros_like(out)
    previous = x[:size]
    for k in range(count):
        centre = min(int(k * in_hop), len(x) - size)
        lo, hi = max(0, centre - tolerance), min(len(x) - size, centre + tolerance)
        if k and hi > lo:
            want = previous[out_hop:out_hop + size // 2]
            region = x[lo:hi + size // 2]
            scores = np.correlate(region, want, mode="valid")[: hi - lo + 1]
            centre = lo + int(np.argmax(scores))
        frame = x[centre:centre + size]
        if len(frame) < size:
            break
        at = k * out_hop
        out[at:at + size] += frame * window
        norm[at:at + size] += window
        previous = x[centre:centre + size + out_hop] if centre + size + out_hop <= len(x) else frame
    norm[norm < 1e-3] = 1.0
    return (out / norm)[:wanted]


def fade(x, seconds=0.012, rate=RATE):
    x = np.array(x, dtype=np.float32)
    n = min(len(x) // 2, int(rate * seconds))
    if n:
        ramp = np.linspace(0, 1, n)
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


@dataclass
class Singer:
    """Sings lines with the neural voice. synth_line(text, pitch_hz, rate_percent) -> (16-bit samples at RATE,
    [(start s, length s, word)]): the whole line said once, cut into its words (they keep how they run into each
    other, so they're much easier to follow). synth(text, pitch_hz, rate_percent) -> samples: one word at a time,
    when there are no word marks."""
    synth: object = None
    synth_line: object = None
    gender: str = "male"
    workers: int = 6
    cents_off: list = field(default_factory=list)   # how far each word landed from its note (for the log / tests)

    def key_hz(self, style):
        return WORD_PITCH.get(self.gender, WORD_PITCH["male"]) * 2 ** (style.key / 12)

    def _on_note(self, audio, target, hold=0.0, limit=None):
        """A word moved onto its note (resampled, at most `limit` semitones) and held for `hold` seconds."""
        limit = MAX_NUDGE if limit is None else limit
        found = pitch_of(audio)
        if found:
            semitones = 12 * math.log2(target / found)
            nudge = max(-limit, min(limit, semitones))
            audio = resample(audio, 2 ** (nudge / 12))
            self.cents_off.append(round(100 * (semitones - nudge)))
        if hold and len(audio) / RATE < hold * 0.8:
            audio = stretch(audio, min(MAX_STRETCH, hold * 0.85 / max(len(audio) / RATE, 0.05)))
        return fade(audio)

    def _cut(self, text, notes_of, style, beat):
        """The line said once, cut at its word marks and each word put on its note. None without word marks."""
        if self.synth_line is None:
            return None
        key = self.key_hz(style)
        count = len(words_of(text))
        notes = notes_of(count)
        middle = key * 2 ** (sum(n for n, _ in notes) / len(notes) / 12)
        offset = int(max(-60, min(120, middle - SENTENCE_PITCH.get(self.gender, SENTENCE_PITCH["male"]))))
        audio, marks = self.synth_line(text, offset, style.rate)
        marks = [m for m in marks if m[2].strip()]
        if not marks:
            return None
        notes = notes_of(len(marks))
        audio = np.asarray(audio, dtype=np.float32)
        sung = []
        for i, (start, length, _) in enumerate(marks):
            end = marks[i + 1][0] if i + 1 < len(marks) else start + length + 0.2
            piece = trim(audio[int(start * RATE): int(end * RATE)])
            if not len(piece):
                piece = audio[int(start * RATE): int((start + length) * RATE)]
            semis, beats = notes[i]
            sung.append(self._on_note(piece, key * 2 ** (semis / 12), beats * beat if beats >= 2 else 0.0,
                                      limit=MAX_NUDGE + 1))
        return sung, notes

    def _word(self, word, target, rate, hold=0.0):
        """One word on its note: said at a pitch offset, asked again if it landed far off (a word's own intonation
        varies), nudged the rest of the way, and a held note stretched to `hold` seconds."""
        offset = round(target - WORD_PITCH.get(self.gender, WORD_PITCH["male"]))
        try:
            audio = trim(self.synth(word, offset, rate))
        except Exception as exc:  # one word the voice won't say at this pitch: plainly, else a short rest
            log.info("[sing] no audio for %r at %+d Hz (%s)", word, offset, exc)
            try:
                audio = trim(self.synth(word, 0, rate))
            except Exception:
                return np.zeros(int(RATE * 0.15), dtype=np.float32)
            return self._on_note(audio, target, hold)
        found = pitch_of(audio)
        if found and abs(12 * math.log2(target / found)) > MAX_NUDGE:
            offset = int(max(-80, min(160, offset + (target - found))))
            try:
                again = trim(self.synth(word, offset, rate))
            except Exception:
                again = audio
            again_found = pitch_of(again)
            if again_found and abs(math.log2(target / again_found)) < abs(math.log2(target / found)):
                audio, found = again, again_found
        return self._on_note(audio, target, hold) if found else self._on_note(audio, target, hold, limit=0)

    def voice_line(self, text, style, beat, line_no=0):
        """The line's words on their notes, placed on their beats (a word that runs long pushes the next along)."""
        notes_of = lambda count: notes_for(style, line_no, count)  # noqa: E731
        cut = None
        try:
            cut = self._cut(text, notes_of, style, beat)
        except Exception as exc:
            if self.synth is None:
                raise
            log.info("[sing] the whole line didn't work (%s); one word at a time", exc)
        if cut is not None:
            sung, notes = cut
        else:
            words = words_of(text)
            notes = notes_of(len(words))
            key = self.key_hz(style)
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                sung = list(pool.map(lambda wn: self._word(wn[0], key * 2 ** (wn[1][0] / 12), style.rate,
                                                           hold=wn[1][1] * beat if wn[1][1] >= 2 else 0.0),
                                     zip(words, notes)))
        starts, at, cursor = [], 0.0, 0.0
        step = beat / 2
        for audio, (_, beats) in zip(sung, notes):
            if style.flow:  # each word on the next half beat after the last one ends: rhythmic, without gaps
                start = math.ceil(max(cursor - 0.04, 0) / step) * step
            else:           # a set tune (Happy Birthday): its own rhythm, a long word pushing the next along
                start = max(at, cursor)
            starts.append(start)
            cursor = start + len(audio) / RATE + 0.02
            at += beats * beat
        length = max(at, cursor)
        out = np.zeros(int(length * RATE) + 1, dtype=np.float32)
        for audio, start in zip(sung, starts):
            i = int(start * RATE)
            out[i:i + len(audio)] += audio[: len(out) - i]
        return out

    def line(self, text, style, line_no=0, bar=0, intro=False, last=False):
        """One sung line, mixed with its backing: (samples int16, the bar the next line starts on)."""
        if not words_of(text):
            return np.zeros(0, dtype=np.int16), bar
        beat = 60.0 / style.bpm
        voice = self.voice_line(text, style, beat, line_no)
        bar_seconds = beat * style.beats
        lead = bar_seconds if intro else 0.0
        bars = max(1, math.ceil((len(voice) / RATE + 0.25 * beat) / bar_seconds)) + (1 if intro else 0)
        if last:
            bars += 1
        music = backing(style, bars, bar, self.key_hz(style), fade_in=intro, fade_out=last)
        track = np.zeros(len(music), dtype=np.float32)
        start = int(lead * RATE)
        track[start:start + len(voice)] += voice[: max(0, len(track) - start)]
        return mix(track, music, style.music_db), bar + bars


# ---------------------------------------------------------------- the backing tune
def _tone(freq, seconds, decay=3.0, harmonics=(1.0, 0.35, 0.15)):
    t = np.arange(int(seconds * RATE)) / RATE
    wave_ = sum(a * np.sin(2 * np.pi * freq * (i + 1) * t) for i, a in enumerate(harmonics))
    return wave_ * np.exp(-decay * t) * np.minimum(t / 0.008, 1)


def _kick(seconds=0.14):
    t = np.arange(int(seconds * RATE)) / RATE
    freq = 45 + 65 * np.exp(-t * 30)
    return np.sin(2 * np.pi * np.cumsum(freq) / RATE) * np.exp(-t * 22)


def _hat(seconds=0.03, seed=3):
    noise = np.random.default_rng(seed).standard_normal(int(seconds * RATE))
    return np.diff(noise, prepend=0) * np.exp(-np.arange(len(noise)) / (RATE * 0.008)) * 0.25


def _chord(style, root, key_hz):
    scale = SCALES[style.scale]
    out = []
    for step in (root, root + 2, root + 4):
        octave, degree = divmod(step, len(scale))
        out.append(key_hz * 2 ** ((scale[degree] + 12 * octave) / 12))
    return out


def backing(style, bars, start_bar=0, key_hz=195.0, fade_in=False, fade_out=False):
    """`bars` bars of the style's backing (float samples, peak about 1), from chord number `start_bar` on."""
    beat = 60.0 / style.bpm
    bar_len = int(beat * style.beats * RATE)
    out = np.zeros(bar_len * bars + int(RATE * 1.0), dtype=np.float32)
    for b in range(bars):
        root = style.chords[(start_bar + b) % len(style.chords)]
        chord = _chord(style, root, key_hz)
        at = b * bar_len

        def put(sound, offset, gain):
            i = at + int(offset * RATE)
            out[i:i + len(sound)] += gain * sound[: len(out) - i]

        put(_tone(chord[0] / 2, beat * style.beats, decay=1.2), 0, 0.5)   # the bass, held through the bar
        if style.pattern == "pad":
            for f in chord:
                put(_tone(f, beat * style.beats + 0.3, decay=0.4, harmonics=(1.0, 0.2)), 0, 0.22)
        elif style.pattern == "waltz":   # oom-pah-pah
            for k in range(1, style.beats):
                for f in chord:
                    put(_tone(f, beat * 0.9, decay=5.0), k * beat, 0.18)
        elif style.pattern == "strum":
            for k in range(style.beats * 2):
                for j, f in enumerate(chord):
                    put(_tone(f, beat, decay=6.0), k * beat / 2 + j * 0.012, 0.13 if k % 2 else 0.18)
        else:                            # arpeggio: one chord note a beat, gently
            for k in range(style.beats):
                put(_tone(chord[k % len(chord)] * (2 if k == style.beats - 1 else 1), beat * 1.5, decay=2.5),
                    k * beat, 0.28)
        if style.drums:
            for k in range(style.beats):
                if k % 2 == 0 or style.bpm >= 120:
                    put(_kick(), k * beat, 0.6)
                put(_hat(), k * beat + beat / 2, 0.5)
    out = out[: bar_len * bars]
    if fade_in:
        n = min(len(out), bar_len // 2)
        out[:n] *= np.linspace(0, 1, n)
    if fade_out:
        n = min(len(out), bar_len)
        out[-n:] *= np.linspace(1, 0, n)
    peak = float(np.abs(out).max()) or 1.0
    return out / peak


# ---------------------------------------------------------------- mixing
VOICE_RMS = 3000.0     # about the neural voice's speaking level (int16)


def mix(voice, music, music_db=-15.0):
    """Voice on top, the backing `music_db` under it; a soft limiter keeps the peaks clean. int16."""
    voice = np.asarray(voice, dtype=np.float32)
    music = np.asarray(music, dtype=np.float32)
    n = max(len(voice), len(music))
    voice = np.pad(voice, (0, n - len(voice)))
    music = np.pad(music, (0, n - len(music)))
    loud = voice[np.abs(voice) > 200]
    level = float(np.sqrt((loud ** 2).mean())) if len(loud) else VOICE_RMS
    music_rms = float(np.sqrt((music ** 2).mean())) or 1.0
    together = voice + music * (level * 10 ** (music_db / 20) / music_rms)
    limit = 28000.0
    together = limit * np.tanh(together / limit)
    return together.astype(np.int16)


def to_wav(samples, rate=RATE):
    """16-bit mono WAV bytes."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(np.asarray(samples, dtype=np.int16).tobytes())
    return buffer.getvalue()
