"""Which wake-word near-misses are worth a speech-recognition check.

A near-miss (the wake word model scored close to, but under, its threshold) can be a real "Hey Jarvis" said a bit
differently, so a short clip is transcribed and accepted if it starts with "Jarvis". Live (2026-12-24) that sent
~100 clips in 7 minutes: the personal verifier scores steady hiss and near-silence (what a Bluetooth headset sends
between words) at 0.2-0.85, and every score over 0.2 counted as a near-miss. Now a clip is sent only when:

* the score is in a narrow band just under the threshold (WAKE_NEAR_BAND wide),
* the last 1.5 s holds real speech: at least MIN_VOICED_SECONDS of frames that webrtcvad calls speech AND that are
  louder than this mic's speech threshold (and, once known, near the user's own level on this mic),
* fewer than WAKE_CHECKS_PER_10_MIN were sent in the last 10 minutes, and
* it isn't backing off: after BACKOFF_STREAK checks in a row that weren't the wake word, none for 30 s, then 60 s,
  120 s ... (at most 10 min), until one is the wake word or the wake word is heard outright.

A detection the personal verifier is sure of but the base model barely heard (plain "Jarvis") still needs its
transcript: it must hold some voice (CONFIRM_VOICED_SECONDS that webrtcvad calls speech, over the 120 floor, not the
room's threshold: a loud room must never make the user harder to hear), and the cap and the back-off never block
it. Live, the verifier "heard" the wake word in plain room noise twice in 10 minutes: no voice in either.
"""
import collections
import logging
import time

import numpy as np

import config

log = logging.getLogger(__name__)

MIN_VOICED_SECONDS = 0.4
CONFIRM_VOICED_SECONDS = 0.25   # a detection the personal model is sure of: any voice will do (never the user missed)
BACKOFF_STREAK = 3
BACKOFF_SECONDS = (30.0, 60.0, 120.0, 300.0, 600.0)
WINDOW_SECONDS = 600.0
WARN_PER_HOUR = 30
FRAME_SECONDS = 0.02


def band():
    return max(0.0, float(getattr(config, "WAKE_NEAR_BAND", 0.15)))


def cap():
    return max(0, int(getattr(config, "WAKE_CHECKS_PER_10_MIN", 10)))


def near_floor(threshold):
    """The lowest score that counts as a near-miss (None: near-miss checks are off)."""
    floor = float(getattr(config, "WAKE_NEAR_MISS", 0.2))
    if floor <= 0:
        return None
    return max(floor, threshold - band())


def voice_floor(detector, voice_level=None):
    """How loud a frame must be to count as the user speaking on this mic: the mic's speech threshold, and once the
    user's level on this mic is learned, no more than the barge-in margin under it."""
    floor = float(detector.threshold)
    usual = voice_level.level_db if voice_level is not None else None
    if usual is not None:
        from jarvis import duplex

        floor = max(floor, 10 ** ((usual - duplex.NEAR_MARGIN_DB["high"]) / 20.0))
    return floor


def voiced_seconds(frames, detector, floor):
    """Seconds of these 20 ms frames that are speech (webrtcvad, when there is one) and louder than floor."""
    from jarvis import audio

    count = 0
    vad = getattr(detector, "vad", None)
    for frame in frames:
        if len(frame) != audio.FRAME_BYTES or audio.rms(frame) <= floor:
            continue
        if vad is not None:
            try:
                if not vad.is_speech(frame, audio.RATE):
                    continue
            except Exception:
                pass
        count += 1
    return count * FRAME_SECONDS


class Checks:
    """The near-miss budget and the per-hour count. clock: time.monotonic (tests pass their own)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.sent = collections.deque()       # times of every clip sent (near-misses and confirmations)
        self.near_sent = collections.deque()  # ... of near-miss clips only (the 10-minute cap)
        self.misses = 0                       # near-miss checks in a row that weren't the wake word
        self.confirm_misses = 0               # ... sure detections (plain "Jarvis") in a row that weren't
        self.strict_until = 0.0               # until then a sure detection needs the near-miss speech test
        self.stricts = 0
        self.quiet_until = 0.0                # backing off until then
        self.backoffs = 0
        self.skipped = collections.Counter()  # why near-misses weren't checked (for the log / tests)
        self._warned_at = None

    def _trim(self, now):
        while self.sent and now - self.sent[0] > 3600:
            self.sent.popleft()
        while self.near_sent and now - self.near_sent[0] > WINDOW_SECONDS:
            self.near_sent.popleft()

    def allow(self, kind, voiced):
        """May a clip be sent? kind: "near" | "confirm". voiced: seconds of real speech in it. (ok, reason)"""
        now = self.clock()
        self._trim(now)
        if voiced < (MIN_VOICED_SECONDS if kind == "near" else CONFIRM_VOICED_SECONDS):
            return self._skip("no speech")
        if kind != "near":
            return True, ""
        if now < self.quiet_until:
            return self._skip("backing off")
        if len(self.near_sent) >= cap():
            return self._skip("10-minute cap")
        return True, ""

    def _skip(self, reason):
        self.skipped[reason] += 1
        return False, reason

    def record(self, kind):
        now = self.clock()
        self.sent.append(now)
        if kind == "near":
            self.near_sent.append(now)
        self._trim(now)
        per_hour = len(self.sent)
        if per_hour > WARN_PER_HOUR and (self._warned_at is None or now - self._warned_at > WINDOW_SECONDS):
            self._warned_at = now
            log.warning("[wake] %d wake-word checks sent in the last hour (over %d): something keeps scoring close "
                        "to the wake word", per_hour, WARN_PER_HOUR)

    def strict(self):
        """Are sure detections being held to the near-miss speech test (after several that weren't the wake word:
        other people talking in the room)? They're never blocked: the user, at their usual level, still passes."""
        return self.clock() < self.strict_until

    def result(self, kind, was_wake):
        """A sent clip's verdict: misses in a row start a back-off; a hit ends it."""
        if was_wake:
            self.woke()
            return
        if kind != "near":
            self.confirm_misses += 1
            if self.confirm_misses >= BACKOFF_STREAK:
                pause = BACKOFF_SECONDS[min(self.stricts, len(BACKOFF_SECONDS) - 1)]
                self.stricts += 1
                self.confirm_misses = 0
                self.strict_until = self.clock() + pause
                log.info("[wake] %d sure detections in a row weren't the wake word: for %.0f s they need clear "
                         "speech at your level", BACKOFF_STREAK, pause)
            return
        self.misses += 1
        if self.misses >= BACKOFF_STREAK:
            pause = BACKOFF_SECONDS[min(self.backoffs, len(BACKOFF_SECONDS) - 1)]
            self.backoffs += 1
            self.misses = 0
            self.quiet_until = self.clock() + pause
            log.info("[wake] %d near-misses in a row weren't the wake word: no near-miss checks for %.0f s",
                     BACKOFF_STREAK, pause)

    def woke(self):
        """The wake word was heard (outright, or a check confirmed it): the back-off is over."""
        self.misses = self.backoffs = self.confirm_misses = self.stricts = 0
        self.quiet_until = self.strict_until = 0.0

    def per_hour(self):
        self._trim(self.clock())
        return len(self.sent)


def summary(checks):
    """For the heartbeat: 'wake checks 4/h'."""
    return f"wake checks {checks.per_hour()}/h"


def as_array(frames):
    return np.frombuffer(b"".join(frames), dtype=np.int16)
