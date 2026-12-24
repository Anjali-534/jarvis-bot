"""Speak in YOUR OWN voice (optional, off by default): the device owner's consented voice clone, played on this PC only.

How it's set up (Settings > My voice, or "meri awaaz set up karo"):
1. The engine is an optional download (not in the installer): OpenVoice V2's tone-colour converter (MIT licence, the
   ONNX build by moonbox-dev, ~66 MB) and WeSpeaker's ECAPA speaker model (~25 MB) for the speaker check. Pinned by
   SHA-256, run with onnxruntime. Nothing is sent anywhere.
2. Consent: you read the consent sentence aloud ("Main <name>, Jarvis ko apni awaaz use karne ki permission deti hoon,
   aaj <date> ko"). It must match the text (speech recognition) AND be your voice: the speaker check compares it with
   your own "Hey Jarvis" training clips (jarvis.speaker). Both, or nothing is kept. It's heard as Hindi and as
   English (either may pass); only when the voice score is clearly high (FUZZY_NAME_SCORE) may the NAME match by
   sound ("Main <name>" heard as one word): the rest of the sentence and the date stay strict.
3. Samples: you read SAMPLE_LINES (about 1-2 minutes), each checked to be you again, recorded from the microphone
   only. Your tone of voice (256 numbers) is worked out from them.

How it's used: Jarvis's neural voice says the line, then the converter turns it into your voice. On a slow PC that is
many times slower than real time (measured on a Pentium Silver N5030: about 9x real time), so only SHORT lines are
spoken in your voice, made ahead of time in the background and cached; anything else uses the normal voice.

Guards (hard rules, in code):
* Only the enrolled device owner, recorded live from the microphone: add_sample() refuses any other source, and every
  sample and the consent must pass the speaker check. No files, links, calls or anyone else's recordings.
* render() only makes audio for this PC's speaker (purpose="local"): never for WhatsApp, Telegram, calls or anything
  sent to other people.
* The consent is bound to this PC and Windows user: copied elsewhere it doesn't work. A new install or user starts
  with nothing.
* "Delete my voice" removes the samples, the tone, the cache, the consent and the engine.
Files: %LOCALAPPDATA%\\Jarvis\\my_voice (consent.json, samples\\*.wav, tone.npy, cache\\*.wav, speed.json) and
%LOCALAPPDATA%\\Jarvis\\models\\my_voice (the engine).
"""
import difflib
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from datetime import date

import numpy as np

import config

log = logging.getLogger(__name__)

SR = 22050                 # the converter's sample rate
N_FFT, HOP = 1024, 256
SHORT_CHARS = 80           # lines up to this long may be spoken in your voice (made ahead and cached)
LIVE_RTF = 3.0             # converting at or under 3x real time: any line up to LIVE_CHARS may be made on the spot
LIVE_CHARS = 200
MIN_SAMPLE_SECONDS = 45    # speech needed across the samples
TEXT_MATCH = 0.6           # share of the consent sentence's words that must be heard
FUZZY_NAME_SCORE = 0.60    # a speaker score this high (well above speaker.SAME, 0.45) lets a mis-heard NAME pass on
                           # how it sounds: Google merged "Main <name>" into one word (2026-12-23, en-IN and hi-IN)
CONSENT_LANGUAGES = ("hi-IN", "en-IN")  # the consent is heard in both; either transcript may pass
PREGENERATE = 15           # common phrases made ahead after setup

HF = "https://huggingface.co/{repo}/resolve/{rev}/{path}?download=true"
ENGINE = [  # (file, repo, path, sha256, bytes)
    ("converter.onnx", "moonbox-dev/OpenVoiceV2-ONNX", "fp16/converter.onnx",
     "22a79ab872d1fd3b9da5853f7725b97fddac1a6eee18f8478ea5d010973fa4c3", 64313099),
    ("ref_encoder.onnx", "moonbox-dev/OpenVoiceV2-ONNX", "fp16/ref_encoder.onnx",
     "50742432520f98aabe70148674109fbe66a33f3a73fa5cd014edd600830b6321", 1635922),
    ("voxceleb_ECAPA512.onnx", "Wespeaker/wespeaker-voxceleb-ecapa-tdnn512", "voxceleb_ECAPA512.onnx",
     "f901ae3571912bad4e11e157744cb8b7d77a0b46923b83c410bdbb6c77d69736", 24861931),
]
LICENCES = ("OpenVoice V2 (MyShell, MIT; ONNX build by moonbox-dev, MIT) and WeSpeaker ECAPA-TDNN "
            "(Apache-2.0 code; trained on VoxCeleb, CC BY 4.0).")

SAMPLE_LINES = [
    "Aaj ka din kaafi accha tha, subah thodi der se uthi par kaam time pe ho gaya.",
    "Kal mujhe market jaana hai, sabzi aur doodh lena hai, aur shaam ko dost se milna hai.",
    "The quick brown fox jumps over the lazy dog, and then it runs back home before the rain.",
    "Mujhe chai bahut pasand hai, khaas karke baarish ke mausam mein, adrak wali.",
    "Please remind me to call the electrician tomorrow morning at around ten o'clock.",
    "Weekend pe main ek nayi movie dekhne ka soch rahi hoon, ya phir ghar pe hi aaram.",
    "Numbers one, two, three, four, five, six, seven, eight, nine and ten.",
    "Kya tum mujhe bata sakte ho ki aaj bahar mausam kaisa rahega?",
    "I usually work on my laptop in the afternoon, with some music playing softly.",
    "Thank you so much, ye bahut helpful tha, ab main aage ka kaam shuru karti hoon.",
    "Good night, kal subah jaldi uthna hai, toh alarm saat baje ka laga dena.",
    "Reading a few more sentences helps the assistant learn how my voice really sounds.",
]


class CloneRefused(RuntimeError):
    """A use of the voice clone the guards don't allow (a file as the source, sending it, someone else's voice)."""


# ---------------------------------------------------------------- where things are
def base_dir():
    return config.LOCAL_DIR / "my_voice"


def samples_dir():
    return base_dir() / "samples"


def cache_dir():
    return base_dir() / "cache"


def engine_dir():
    return config.LOCAL_DIR / "models" / "my_voice"


def consent_path():
    return base_dir() / "consent.json"


def tone_path():
    return base_dir() / "tone.npy"


def speed_path():
    return base_dir() / "speed.json"


def device_id():
    """This PC and Windows user (the consent only works where it was given)."""
    guid = ""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                            0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as key:
            guid = winreg.QueryValueEx(key, "MachineGuid")[0]
    except Exception:
        import platform

        guid = platform.node()
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return hashlib.sha256(f"{guid}|{user}|jarvis-my-voice".encode()).hexdigest()[:24]


# ---------------------------------------------------------------- the engine (optional download)
def engine_installed():
    return all((engine_dir() / name).exists() for name, *_ in ENGINE)


def engine_mb():
    return sum(size for *_, size in ENGINE) // 2 ** 20


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class DownloadStopped(RuntimeError):
    """The engine download was stopped by the user (nothing is installed)."""


def download_error(exc):
    """A failed download in plain words, for the screen and for speaking."""
    import requests

    if isinstance(exc, (DownloadStopped, EngineError)):
        return str(exc)
    if isinstance(exc, requests.exceptions.Timeout):
        return "the download timed out (slow or dropped internet). Try again"
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "couldn't reach huggingface.co: check the internet (or a firewall/VPN blocking it) and try again"
    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
        return f"huggingface.co answered {exc.response.status_code}; try again later"
    if isinstance(exc, OSError):
        return f"couldn't save the files ({exc.strerror or exc})"
    return f"{type(exc).__name__}: {exc}"


class EngineError(RuntimeError):
    """The engine couldn't be installed (a checksum or disk-space problem), said in plain words."""


def download_engine(progress=lambda text: None, fetch=None, rev="main", fraction=lambda share: None,
                    should_stop=lambda: False):
    """Download the engine files, check each one's SHA-256, then move them in. Returns the MB downloaded.
    progress(text): what's happening, about once per MB; fraction(0..1): for a progress bar; should_stop(): True to
    stop (DownloadStopped). Every step and failure goes to the log; nothing is installed unless all files check out."""
    from jarvis import http

    total = sum(size for *_, size in ENGINE)
    staging = engine_dir().with_name("my_voice.downloading")
    log.info("[my voice] engine download: %d MB from huggingface.co into %s", engine_mb(), engine_dir())
    try:
        staging.parent.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(staging.parent).free
        if free < total * 1.5:
            raise EngineError(f"not enough disk space: it needs about {total * 3 // 2 // 2 ** 20} MB free on "
                              f"{staging.drive or staging.anchor}, there's {free // 2 ** 20} MB")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        done = 0
        for name, repo, path, sha, size in ENGINE:
            shown = [-1]

            def on_bytes(got, name=name, start=done):
                if should_stop():
                    raise DownloadStopped("Download stopped. Nothing was installed.")
                mb = (start + got) // 2 ** 20
                fraction(min(1.0, (start + got) / total))
                if mb != shown[0]:
                    shown[0] = mb
                    progress(f"Step 1 of 3: downloading the engine ({name}), {mb} of {engine_mb()} MB...")

            on_bytes(0)
            target = staging / name
            url = HF.format(repo=repo, rev=rev, path=path)
            if fetch:
                fetch(url, target)
            else:
                _fetch(http, url, target, on_bytes)
            if _sha256(target) != sha:
                raise EngineError(f"{name} didn't match its checksum (a broken or changed download), so nothing "
                                  "was installed. Try again")
            done += size
            fraction(done / total)
            log.info("[my voice] downloaded and checked %s (%.1f MB)", name, size / 2 ** 20)
        shutil.rmtree(engine_dir(), ignore_errors=True)
        engine_dir().parent.mkdir(parents=True, exist_ok=True)
        staging.rename(engine_dir())
    except DownloadStopped:
        shutil.rmtree(staging, ignore_errors=True)
        log.info("[my voice] engine download stopped by the user")
        raise
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        log.warning("[my voice] engine download failed: %s", download_error(exc), exc_info=True)
        raise
    log.info("[my voice] engine installed (%d MB)", engine_mb())
    progress(f"Engine downloaded ({engine_mb()} MB). Next: read the consent sentence.")
    return engine_mb()


def _fetch(http, url, path, on_bytes=lambda got: None):
    with http.session().get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        got = 0
        with open(path, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)
                got += len(chunk)
                on_bytes(got)


# ---------------------------------------------------------------- consent
def _hinglish():
    from jarvis import persona

    return persona.hinglish()


def owner_name():
    return (config.USER_NAME or getattr(config, "NICKNAME", "") or "").split(" ")[0] or "main"


def consent_sentence(name=None, when=None, hinglish=None):
    """The sentence to read aloud, with today's date (an old recording of it can't be replayed another day)."""
    name = name or owner_name()
    when = when or date.today()
    day = f"{when.day} {when:%B %Y}"
    if _hinglish() if hinglish is None else hinglish:
        verb = "deti" if getattr(config, "USER_GENDER", "") == "female" else "deta"
        return f"Main {name}, {config.ASSISTANT_NAME} ko apni awaaz use karne ki permission {verb} hoon, aaj {day} ko."
    return f"I, {name}, give {config.ASSISTANT_NAME} permission to use my voice, today, {day}."


def _words(text):
    from jarvis import devanagari

    roman = devanagari.to_roman(text or "").lower()
    roman = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", roman)              # Google writes "23rd December"
    roman = re.sub(r"\bpa?r[ae]?m[ie](?:ss|sh|s)i?[ao]n\b", "permission", roman)  # "परमिशन" -> "paramishan"
    roman = re.sub(r"\bdi?s[ae]m?b[ae]r\b", "december", roman)                  # "दिसंबर" -> "disambar"
    return re.findall(r"[a-z0-9]+", roman)


def _edits(a, b):
    """Levenshtein distance: letters added, dropped or changed."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def _sounds_like(said, name):
    """The same name, mis-heard: Double Metaphone codes at most one edit apart (doubled letters collapsed) AND the
    spelling at most 40% different. 'manita' / 'mainanita' (MNT) yes; 'mainpriya' / 'mainanita' no."""
    from jarvis import names

    def codes(word):
        return {re.sub(r"(.)\1+", r"\1", code) for code in names.sound(word)}

    if not any(x == y or (min(len(x), len(y)) >= 3 and _edits(x, y) <= 1) for x in codes(said) for y in codes(name)):
        return False
    return 1 - _edits(said, name) / max(len(said), len(name)) >= 0.6


def _name_sounds_heard(said, name, lead):
    """Is the name in what was heard, by sound? Also "main" + name run together into one word ("manita")."""
    targets = [name] + ([lead + name] if lead else [])
    heard = said + [a + b for a, b in zip(said, said[1:])]
    return any(_sounds_like(word, target) for word in heard for target in targets if len(word) > 2)


def text_matches(heard, sentence, fuzzy_name=False):
    """Did they read the consent sentence? Most of its words, in order, plus the name, 'permission' and the day.
    fuzzy_name (only when the voice is clearly the owner's): the NAME may also match by how it sounds. Everything else
    stays strict."""
    return text_problem(heard, sentence, fuzzy_name) == ""


def text_problem(heard, sentence, fuzzy_name=False):
    """Why a transcript doesn't pass as the consent sentence ("" = it passes): for the log."""
    said, wanted = _words(heard), _words(sentence)
    if not said or not wanted:
        return "nothing heard"
    matcher = difflib.SequenceMatcher(None, wanted, said, autojunk=False)
    share = sum(block.size for block in matcher.get_matching_blocks()) / len(wanted)

    def bones(word):  # "meera" / "mira" (a Devanagari name read back in Roman letters): the same consonants
        return re.sub(r"[aeiouy]+", "", word)

    def has(word):
        return any(difflib.SequenceMatcher(None, word, w).ratio() >= 0.75 or (len(word) > 2 and bones(w) == bones(word))
                   for w in said)

    lead = wanted[0] if wanted[0] in ("main", "i") and len(wanted) > 1 else ""
    name = wanted[1] if lead else wanted[0]
    day = next((w for w in wanted if w.isdigit() and len(w) <= 2), None)
    problems = []
    if share < TEXT_MATCH:
        problems.append(f"only {share:.0%} of the words (needs {TEXT_MATCH:.0%})")
    if "permission" not in said:
        problems.append("no 'permission'")
    if day is not None and day not in said:
        problems.append(f"date {day} not heard")
    if not (has(name) or (fuzzy_name and _name_sounds_heard(said, name, lead))):
        problems.append("name not heard" + ("" if fuzzy_name else " (by sound not allowed: voice under "
                                                                   f"{FUZZY_NAME_SCORE:.2f})"))
    return "; ".join(problems)


def hear(pcm, transcribe):
    """Every different transcript of the consent, heard as Hindi AND as Indian English. transcribe(pcm, language)."""
    heard = []
    for language in CONSENT_LANGUAGES:
        try:
            text = (transcribe(pcm, language) or "").strip()
        except Exception as exc:
            log.warning("[my voice] %s speech recognition failed: %s", language, exc)
            continue
        log.info("[my voice] consent heard (%s): %r", language, text)
        if text and text not in heard:
            heard.append(text)
    return heard


@dataclass
class ConsentResult:
    ok: bool
    text_ok: bool
    speaker_ok: bool
    score: float
    reason: str = ""
    heard: str = ""          # the transcript that passed (else the first one)
    fuzzy_name: bool = False  # the name only matched by how it sounds


def verify_consent(samples, heard, sentence, reference=None):
    """Both must pass: the words (speech recognition) and the voice (the enrolled owner). heard: one transcript or a
    list (hear(): Hindi and English); any one may pass. The name may match by sound only when the voice score is at
    least FUZZY_NAME_SCORE."""
    from jarvis import speaker

    heards = [heard] if isinstance(heard, str) else [h for h in heard if h] or [""]
    found = speaker.check(samples, 16000, reference=reference)
    fuzzy = found.same and found.score >= FUZZY_NAME_SCORE
    passed = next((h for h in heards if text_matches(h, sentence)), None)
    loose = None
    if passed is None and fuzzy:
        loose = next((h for h in heards if text_matches(h, sentence, fuzzy_name=True)), None)
    text_ok = passed is not None or loose is not None
    reason = "" if text_ok and found.same else ("wrong_words" if not text_ok else found.reason or "other_voice")
    _log_attempt(samples, heards, sentence, found, fuzzy, passed, loose, speaker)
    return ConsentResult(text_ok and found.same, text_ok, found.same, found.score, reason,
                         heard=next((h for h in (passed, loose) if h is not None), heards[0]),
                         fuzzy_name=loose is not None)


def consent_feedback(result):
    """What to show after a failed try: the voice score, or what was heard and what it lacked."""
    from jarvis import speaker

    if not result.speaker_ok:
        if result.reason == "too_short":
            return "That was too short or too quiet to check your voice. Read the whole sentence, a bit louder."
        if result.reason == "not_enrolled":
            return "Train 'Hey Jarvis' first: that's how Jarvis knows the consent is you."
        return (f"That didn't sound like your enrolled voice (match {result.score:.2f}, needs {speaker.SAME:.2f}). "
                "Use the same microphone as for 'Hey Jarvis' training, in a quiet room.")
    heard = result.heard or "nothing"
    return f"The words didn't match. I heard: \"{heard}\". Read the sentence exactly as shown."


def _log_attempt(samples, heards, sentence, found, fuzzy, passed, loose, speaker):
    """One consent attempt, in full, so a failure can be explained from jarvis.log: the voice score and why, how much
    of the recording was speech, and every transcript with what it lacked."""
    try:
        speech = len(speaker.speech_only(samples)) / 16000
    except Exception:
        speech = 0.0
    log.info("[my voice] consent attempt: voice %.3f (%s; needs %.2f, name by sound from %.2f), %.1f s recorded, "
             "%.1f s speech; sentence %r", found.score, "same" if found.same else found.reason or "other_voice",
             speaker.SAME, FUZZY_NAME_SCORE, len(samples) / 16000, speech, sentence)
    for number, text in enumerate(heards, 1):
        if text == passed:
            verdict = "passes"
        elif text == loose:
            verdict = "passes (name by sound)"
        else:
            verdict = text_problem(text, sentence, fuzzy) or "passes"
        log.info("[my voice]   transcript %d/%d %r: %s", number, len(heards), text, verdict)


def save_consent(sentence, heard, result):
    """Keep the record of the consent (no audio): who, what was said, when, the scores, and for which PC and user."""
    record = {"id": uuid.uuid4().hex[:12], "name": owner_name(), "sentence": sentence, "heard": heard,
              "speaker_score": result.score, "name_by_sound": bool(getattr(result, "fuzzy_name", False)),
              "given": time.strftime("%Y-%m-%dT%H:%M:%S"), "device": device_id()}
    base_dir().mkdir(parents=True, exist_ok=True)
    consent_path().write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return record


def consent():
    """The consent record, if it was given on THIS PC by this Windows user; else None."""
    try:
        record = json.loads(consent_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("device") != device_id():
        return None
    return record


# ---------------------------------------------------------------- samples (live microphone only)
def add_sample(pcm, source, reference=None):
    """Keep one sample (16 kHz PCM bytes or int16) that was just recorded from the microphone. Refuses any other source
    and anyone else's voice. Returns the speaker Check."""
    if source != "mic":
        raise CloneRefused("only your own voice, recorded live from the microphone, can be used")
    if consent() is None:
        raise CloneRefused("read the consent sentence first")
    from jarvis import speaker

    samples = np.frombuffer(pcm, dtype=np.int16) if isinstance(pcm, (bytes, bytearray)) else np.asarray(pcm, np.int16)
    found = speaker.check(samples, 16000, reference=reference)
    if not found.same:
        return found
    samples_dir().mkdir(parents=True, exist_ok=True)
    number = len(list(samples_dir().glob("*.wav"))) + 1
    with wave.open(str(samples_dir() / f"{number:02d}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(samples.tobytes())
    return found


def _load_wav(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()


def sample_seconds():
    from jarvis import speaker

    total = 0.0
    for path in samples_dir().glob("*.wav"):
        samples, rate = _load_wav(path)
        total += len(speaker.speech_only(samples, rate)) / rate
    return total


def finish_setup():
    """Work out your tone of voice from the samples (the converter's 256-number embedding). True when ready."""
    if consent() is None or sample_seconds() < MIN_SAMPLE_SECONDS:
        return False
    from jarvis import voice_fx

    vectors = []
    for path in sorted(samples_dir().glob("*.wav")):
        samples, rate = _load_wav(path)
        vectors.append(converter().embed(voice_fx.resample(voice_fx.as_float(samples), rate, SR)))
    tone = np.mean(vectors, axis=0).astype(np.float32)
    np.save(tone_path(), tone)
    return True


def ready():
    """Set up on this PC: consent given here, tone worked out, engine downloaded."""
    return consent() is not None and tone_path().exists() and engine_installed()


def enabled():
    """Settings > My voice is on AND it's set up."""
    return bool(getattr(config, "MY_VOICE", False)) and ready()


# ---------------------------------------------------------------- the converter
def spectrogram(wav):
    """Linear magnitude spectrogram [1, 513, T] (OpenVoice's spectrogram_torch with center=False)."""
    x = np.pad(np.asarray(wav, np.float32), ((N_FFT - HOP) // 2, (N_FFT - HOP) // 2), mode="reflect")
    window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
    count = 1 + (len(x) - N_FFT) // HOP
    index = np.arange(N_FFT)[None, :] + HOP * np.arange(count)[:, None]
    s = np.fft.rfft(x[index] * window, axis=1)
    return np.sqrt(s.real.astype(np.float64) ** 2 + s.imag.astype(np.float64) ** 2 + 1e-6).T[None].astype(np.float32)


class Converter:
    """OpenVoice V2's tone-colour converter (onnxruntime). threads=1 runs on the calling thread (background work at
    low priority); more threads finish sooner while you wait."""

    def __init__(self, threads=1):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        folder = engine_dir()
        self.encoder = ort.InferenceSession(str(folder / "ref_encoder.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.model = ort.InferenceSession(str(folder / "converter.onnx"), options, providers=["CPUExecutionProvider"])
        self.lock = threading.Lock()

    def embed(self, wav22):
        return self.encoder.run(None, {"spec": spectrogram(wav22).transpose(0, 2, 1).copy()})[0][..., None]

    def convert(self, wav22, tone):
        """Speech at 22.05 kHz (float) -> the same words in the voice `tone` describes."""
        with self.lock:
            spec = spectrogram(wav22)
            noise = np.random.default_rng(0).standard_normal((1, 192, spec.shape[2])).astype(np.float32)
            out = self.model.run(None, {"spec": spec, "noise": noise, "src_se": self.embed(wav22),
                                        "tgt_se": np.asarray(tone, np.float32).reshape(1, 256, 1)})[0]
        return out[0, 0].astype(np.float32)


_converters = {}


def converter(threads=1):
    if threads not in _converters:
        _converters[threads] = Converter(threads)
    return _converters[threads]


# ---------------------------------------------------------------- speaking in your voice
def _key(text, voice):
    record = consent() or {}
    return hashlib.sha1(f"{record.get('id', '')}|{voice}|{text}".encode("utf-8")).hexdigest()[:20]


def cached(text, voice):
    """(int16 samples, rate) already made for this line, or None."""
    path = cache_dir() / f"{_key(text, voice)}.wav"
    if not enabled() or not path.exists():
        return None
    try:
        return _load_wav(path)
    except (OSError, wave.Error, EOFError):
        return None


def speed():
    """Measured conversion speed: {"rtf": seconds of work per second of audio, "runs": n}, or {}."""
    try:
        return json.loads(speed_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note_speed(work, audio):
    found = speed()
    runs = found.get("runs", 0)
    rtf = work / max(audio, 0.1)
    found = {"rtf": round((found.get("rtf", rtf) * runs + rtf) / (runs + 1), 2), "runs": runs + 1}
    try:
        speed_path().write_text(json.dumps(found), encoding="utf-8")
    except OSError:
        pass
    return found


def live_ok(text):
    """May this line be made on the spot (a fast enough PC)? Otherwise only made ahead (short lines, cached)."""
    rtf = speed().get("rtf")
    return rtf is not None and rtf <= LIVE_RTF and len(text) <= LIVE_CHARS


def render(text, engine, voice=None, purpose="local", threads=1):
    """Make `text` in your voice and cache it: (int16 samples, 22050). purpose must be "local" (this PC's speaker):
    the clone is never made for anything sent to other people."""
    if purpose != "local":
        raise CloneRefused("your voice clone only plays on this PC's speaker; it is never sent to anyone")
    if not ready():
        raise CloneRefused("my voice isn't set up on this PC")
    from jarvis import tts, voice_fx

    voice = voice or engine.voice
    mp3 = engine.synth(text) if voice == engine.voice else engine.synth(text, voice=voice)
    source = voice_fx.resample(voice_fx.as_float(tts.decode(mp3, 24000)), 24000, SR)
    started = time.perf_counter()
    out = converter(threads).convert(source, np.load(tone_path()))
    found = _note_speed(time.perf_counter() - started, len(source) / SR)
    log.info("[my voice] made %.1f s of %r (%.1fx real time on average)", len(source) / SR, text[:40], found["rtf"])
    samples = voice_fx.to_int16(out)
    cache_dir().mkdir(parents=True, exist_ok=True)
    with wave.open(str(cache_dir() / f"{_key(text, voice)}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(samples.tobytes())
    return samples, SR


# ---------------------------------------------------------------- made ahead, in the background
_queue = queue.Queue()
_worker = {"thread": None, "engine": None, "busy": None}
_queued = set()


def queue_line(text, engine, busy=lambda: False):
    """Make this short line in your voice in the background (low priority), for next time."""
    if not enabled() or len(text) > SHORT_CHARS or not text.strip():
        return False
    key = (text, engine.voice)
    if key in _queued or cached(text, engine.voice) is not None:
        return False
    _queued.add(key)
    _worker.update(engine=engine, busy=busy)
    _queue.put(text)
    if _worker["thread"] is None or not _worker["thread"].is_alive():
        _worker["thread"] = threading.Thread(target=_work, name="my-voice", daemon=True)
        _worker["thread"].start()
    return True


def _work():
    from jarvis import priority

    priority.set_thread(priority.BELOW_NORMAL)
    while True:
        try:
            text = _queue.get(timeout=30)
        except queue.Empty:
            return
        engine = _worker["engine"]
        try:
            while _worker["busy"] and _worker["busy"]():
                time.sleep(0.5)
            if enabled() and engine is not None and engine.available:
                render(text, engine)
        except Exception as exc:
            log.info("[my voice] couldn't make %r: %s", text[:40], exc)
        finally:
            _queued.discard((text, getattr(engine, "voice", None)))


def pregenerate(engine, busy=lambda: False):
    """After setup / at startup: the most common short lines, made ahead."""
    from jarvis import tts

    count = 0
    for text in tts.common_phrases():
        if count >= PREGENERATE:
            break
        if len(text) <= SHORT_CHARS and queue_line(text, engine, busy):
            count += 1
    return count


# ---------------------------------------------------------------- deleting it
def delete_all():
    """"Delete my voice": samples, tone, cache, consent and the engine. Turns the setting off."""
    while not _queue.empty():
        try:
            _queue.get_nowait()
        except queue.Empty:
            break
    _queued.clear()
    _converters.clear()
    from jarvis import speaker

    speaker._session.clear()
    removed = base_dir().exists() or engine_dir().exists()
    shutil.rmtree(base_dir(), ignore_errors=True)
    shutil.rmtree(engine_dir(), ignore_errors=True)
    config.MY_VOICE = False
    try:
        from jarvis import settings_store

        settings_store.update({"MY_VOICE": False})
    except Exception as exc:
        log.info("[my voice] couldn't save the setting: %s", exc)
    log.info("[my voice] deleted: samples, tone, cache, consent and engine")
    return removed and not base_dir().exists() and not engine_dir().exists()


def status():
    """'off' | 'no_engine' | 'no_consent' | 'no_samples' | 'ready' (set up, switch off) | 'on'."""
    if not engine_installed():
        return "no_engine"
    if consent() is None:
        return "no_consent"
    if not tone_path().exists():
        return "no_samples"
    return "on" if getattr(config, "MY_VOICE", False) else "ready"
