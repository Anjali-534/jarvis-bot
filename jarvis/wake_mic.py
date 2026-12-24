"""The personal wake word's threshold, per microphone.

The personal verifier is trained on one mic (the one used for "train my voice"). Another mic sounds different: a
Bluetooth headset sends near-silence and steady hiss between words, which the verifier, never having heard it,
scores anywhere from 0.2 to 0.85 (measured 2026-12-24 on the trained model: 0.866 threshold, so almost no margin).

So each mic gets its own threshold, from two things measured on THAT mic:
* its room: the verifier's scores while waiting for the wake word (every 80 ms window not near a wake-up),
  collected live, and a few seconds of its quiet audio (kept in memory only, never saved);
* the user's own "Hey Jarvis" clips from the training session, mixed with that quiet audio (and brought to the
  user's usual level on that mic, once known), scored by the verifier.

The threshold aims MARGIN above the room's highest scores, but never above what every clip still passes (with a
small cushion) and never below the trained threshold: Hey Jarvis never gets harder for the user's own clips, and
never easier for the room. When the two can't both hold, the margin is logged as thin (retraining on that mic is the
real fix); the near-miss checks' speech test (jarvis.wake_checks) keeps hiss from costing transcriptions either way.
"""
import collections
import json
import logging
import threading
import time
from datetime import datetime

import numpy as np

import config

log = logging.getLogger(__name__)

MARGIN = 0.10             # wanted distance from the room's highest scores to the threshold
HEALTHY = 0.08            # a margin under this is logged as thin
CUSHION = 0.03            # the user's weakest clip must clear the threshold by this much
NOISE_QUANTILE = 99.5     # "the room's highest scores": ignores a stray window or two
MIN_SECONDS = 120.0       # of room scores on a mic before it's calibrated
ROOM_FRAMES = 500         # 10 s of quiet audio per mic, to mix the clips with
HIGHEST = 0.98
CHUNK_SECONDS = 0.08


def store_path():
    return config.LOCAL_DIR / "wake" / "mic_thresholds.json"


def _load():
    try:
        return json.loads(store_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def saved(device, model_stamp):
    """The stored calibration for this mic and this trained model, or None."""
    entry = _load().get(device or "")
    if isinstance(entry, dict) and entry.get("model") == model_stamp and "threshold" in entry:
        return entry
    return None


def save(device, model_stamp, result):
    data = _load()
    data[device or ""] = dict(result, model=model_stamp, updated=datetime.now().isoformat(timespec="seconds"))
    try:
        store_path().parent.mkdir(parents=True, exist_ok=True)
        tmp = store_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(store_path())
    except OSError as exc:
        log.debug("[wake] couldn't save the mic thresholds: %s", exc)


class Collector:
    """The room as the wake word sees it, per mic: verifier scores (80 ms windows) and quiet audio."""

    def __init__(self, seconds=600):
        self.scores = collections.defaultdict(lambda: collections.deque(maxlen=int(seconds / CHUNK_SECONDS)))
        self.room = collections.defaultdict(lambda: collections.deque(maxlen=ROOM_FRAMES))

    def add_score(self, device, score):
        self.scores[device].append(float(score))

    def add_quiet(self, device, frame):
        self.room[device].append(frame)

    def woke(self, device, seconds=2.0):
        """The wake word was just said: the windows that heard it aren't the room."""
        scores = self.scores[device]
        for _ in range(min(len(scores), int(seconds / CHUNK_SECONDS))):
            scores.pop()

    def seconds(self, device):
        return len(self.scores[device]) * CHUNK_SECONDS

    def ready(self, device):
        return self.seconds(device) >= MIN_SECONDS and len(self.room[device]) >= ROOM_FRAMES // 2


def _db(samples):
    frames = samples[: len(samples) // 320 * 320].astype(np.float64).reshape(-1, 320)
    levels = np.sqrt((frames ** 2).mean(axis=1))
    loud = levels[levels > max(60.0, levels.max() * 0.15)]
    return 20 * np.log10(np.median(loud)) if loud.size else None


def mix(clip, room, voice_db=None):
    """A clip as it would sound on this mic: at the user's level there (when known), over its room noise."""
    clip = clip.astype(np.float64)
    if voice_db is not None:
        level = _db(clip)
        if level is not None:
            clip = clip * 10 ** ((voice_db - level) / 20.0)
    pad = np.zeros(16000)
    clip = np.concatenate([pad, clip, pad])
    if room is not None and len(room):
        noise = np.resize(room.astype(np.float64), len(clip))
        clip = clip + noise
    return np.clip(clip, -32768, 32767).astype(np.int16)


def calibrate(noise_scores, positive_scores, trained):
    """The threshold for a mic from its room's scores and the user's clips (scored on that mic). Returns a dict:
    threshold, noise_high, weakest_clip, clips_pass, margin, thin."""
    noise_high = float(np.percentile(noise_scores, NOISE_QUANTILE)) if len(noise_scores) else 0.0
    weakest = float(min(positive_scores)) if len(positive_scores) else 1.0
    upper = min(HIGHEST, weakest - CUSHION)
    want = noise_high + MARGIN
    threshold = max(trained, min(want, upper))
    margin = threshold - noise_high
    return {"threshold": round(threshold, 3), "noise_high": round(noise_high, 3), "weakest_clip": round(weakest, 3),
            "clips_pass": int(sum(p >= threshold for p in positive_scores)), "clips": len(positive_scores),
            "margin": round(margin, 3), "thin": margin < HEALTHY}


def clip_scores(clips, room, verifier, features, voice_db=None):
    """The verifier's best score for each clip, mixed with this mic's room."""
    out = []
    for samples in clips:
        windows, _, _ = features.windows(mix(samples, room, voice_db))
        out.append(float(np.max(verifier.score(windows))) if len(windows) else 0.0)
    return out


def model_stamp(info):
    """Which trained model a calibration belongs to (the training time and, with several mics, the model file)."""
    info = info or {}
    return f"{info.get('trained', '')}|{info.get('model', '')}" if info.get("mics") else str(info.get("trained", ""))


class MicCalibration:
    """Runs a calibration for a mic in the background once it has enough room scores; tells on_result(device, dict).
    One at a time, once per mic per session (a stored one for the same model is used straight away)."""

    def __init__(self, on_result, features_factory=None, clips_loader=None, loader=None):
        self.on_result = on_result
        self.collector = Collector()
        self._features_factory = features_factory
        self._clips_loader = clips_loader
        self._loader = loader
        self.done = set()
        self.running = None

    def _load_model(self, device=None):
        if self._loader is not None:
            return self._loader()
        from jarvis import wake_training

        return wake_training.load(device)

    def _clips(self, info):
        if self._clips_loader is not None:
            return self._clips_loader(info)
        from pathlib import Path

        from jarvis import wake_training

        folders = wake_training.sessions()  # every mic's clips: the user's voice, however it was recorded
        if not folders:
            folder = Path(str((info or {}).get("session") or ""))
            folders = [folder] if folder.is_dir() else []
        return [samples for folder in folders for _, samples in wake_training.load_session(folder)["positive"]]

    def stored(self, device):
        """A saved calibration of this mic for the current model, if any (marks the mic done)."""
        loaded = self._load_model(device)
        if loaded is None:
            return None
        entry = saved(device, model_stamp(loaded[1]))
        if entry is not None:
            self.done.add(device)
        return entry

    def maybe_start(self, device, voice_db=None):
        if device in self.done or self.running is not None or not self.collector.ready(device):
            return False
        self.done.add(device)
        noise = list(self.collector.scores[device])
        room = np.frombuffer(b"".join(self.collector.room[device]), dtype=np.int16).copy()
        self.running = threading.Thread(target=self._run, args=(device, noise, room, voice_db), name="wake-mic-cal",
                                        daemon=True)
        self.running.start()
        return True

    def _run(self, device, noise, room, voice_db):
        started = time.perf_counter()
        try:
            loaded = self._load_model(device)
            if loaded is None:
                return
            verifier, info = loaded
            clips = self._clips(info)
            if not clips:
                log.info("[wake] no training clips found: the threshold for %s stays as trained", device)
                return
            if self._features_factory is not None:
                features = self._features_factory()
            else:
                from jarvis import wake_training

                features = wake_training.Features()
            positives = clip_scores(clips, room, verifier, features, voice_db)
            result = calibrate(noise, positives, float(info.get("threshold", 0.5)))
            result["seconds"] = round(len(noise) * CHUNK_SECONDS)
            save(device, model_stamp(info), result)
            log.info("[wake] threshold for %s: %.2f (room's highest scores %.2f, margin %.2f%s; your clips on this "
                     "mic: %d of %d pass, weakest %.2f; %.0f s)", device, result["threshold"], result["noise_high"],
                     result["margin"], ", THIN: retraining on this mic would help" if result["thin"] else "",
                     result["clips_pass"], result["clips"], result["weakest_clip"], time.perf_counter() - started)
            self.on_result(device, result)
        except Exception:
            log.exception("[wake] calibrating the threshold for %s failed", device)
        finally:
            self.running = None
