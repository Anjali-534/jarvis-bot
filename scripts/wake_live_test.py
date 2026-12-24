"""Live test of the wake word on this PC's microphone (developer tool; Jarvis itself can keep running).

    python scripts/wake_live_test.py noise 10     10 minutes of normal room noise: how many clips WOULD be sent
                                                  for a near-miss check (nothing is sent: a stub stands in for
                                                  speech recognition), and how many the old rule would have sent
    python scripts/wake_live_test.py hey 10       say "Hey Jarvis" 10 times (a few seconds apart): how many are
                                                  detected (plain detections, and the ones confirmed from the
                                                  transcript, which uses the real speech recognition)

It uses the real mic stream, wake model, personal verifier, speech detector and near-miss rules (jarvis.wake_checks).
"""
import argparse
import collections
import logging
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from jarvis import audio, duplex, voice, wake_checks  # noqa: E402


class StubSTT:
    """Counts what would be transcribed; hears no words."""
    name = "stub"

    def __init__(self):
        self.calls = 0

    def transcribe(self, pcm, language):
        self.calls += 1
        return ""


def make_voice(stt):
    v = voice.Voice.__new__(voice.Voice)
    v.text_mode, v.mute = False, True
    v._language = config.SPEECH_LANGUAGE
    v._cancel_wait, v._stop_speech = threading.Event(), threading.Event()
    v._wake_ready = threading.Event()
    v._wake_failed = False
    v.mic = audio.MicStream()
    v.detector = audio.SpeechDetector()
    v.calibrate()
    v.voice_level = duplex.VoiceLevel(config.LOCAL_DIR / "voice_level.json")
    v.voice_level.use_device(v.mic.device_name)
    v.wake = audio.WakeWord()
    v._wake_ready.set()
    v.stt = stt
    v.recognizer = v._legacy_source = None
    v.clip_checks = {"day": "", "count": 0}
    v.wake_checks = wake_checks.Checks()
    v._wake_cal = None
    v._wake_chunk = 0
    v._recent = collections.deque(maxlen=voice.NEAR_MISS_PREROLL_FRAMES)
    v._near = {"peak": 0.0, "at": 0.0}
    v._second_chance_text = None
    v.mic_state = "ok"
    v._apply_mic_wake(v.mic.device_name)
    return v


def noise(minutes):
    stt = StubSTT()
    v = make_voice(stt)
    threshold = v.wake.sensitivity
    print(f"mic: {v.mic.device_name} at {v.mic.native_rate} Hz; speech threshold {v.detector.threshold:.0f}; "
          f"wake threshold {threshold:.2f} ({v.wake.model_name or 'standard model'}); near-miss band "
          f"{wake_checks.near_floor(threshold):.2f}-{threshold:.2f}")
    old = {"peak": 0.0, "at": 0.0, "count": 0}
    scores = []
    real_feed = v.wake.feed

    def feed(frame):  # also count what the old rule (any score >= 0.2 that came and went) would have sent
        fired = real_feed(frame)
        score = v.wake.last_score
        if len(scores) < v.wake.chunks:
            scores.append(score)
        now = time.monotonic()
        if score >= 0.2:
            old["peak"], old["at"] = max(old["peak"], score), now
        elif old["peak"] and now - old["at"] > voice.NEAR_MISS_SETTLE:
            old["count"], old["peak"] = old["count"] + 1, 0.0
        return fired

    v.wake.feed = feed
    end = time.monotonic() + minutes * 60
    woke = 0
    while time.monotonic() < end:
        if v._wait_for_wake():
            woke += 1
    v.mic.close()
    import numpy as np

    s = np.array(scores or [0.0])
    print(f"\n{minutes} min of room noise: {stt.calls} clips would be sent (target: under 10); the old rule: "
          f"{old['count']}. Wake-ups: {woke}. Not checked: {dict(v.wake_checks.skipped)}")
    print(f"wake scores: median {np.median(s):.2f}, p90 {np.percentile(s, 90):.2f}, p99.5 "
          f"{np.percentile(s, 99.5):.2f}, max {s.max():.2f}; windows in the band: "
          f"{int(((s >= wake_checks.near_floor(threshold)) & (s < threshold)).sum())} of {len(s)}")


def hey(count):
    from jarvis import stt as stt_module

    v = make_voice(stt_module.make(language=config.SPEECH_LANGUAGE))
    print(f"mic: {v.mic.device_name}; wake threshold {v.wake.sensitivity:.2f} ({v.wake.model_name or 'standard'}). "
          f"Say \"Hey Jarvis\" {count} times, "
          "a few seconds apart.")
    result = v.count_wake_hits(expected=count, seconds=20 + count * 6,
                               on_hit=lambda n: print(f"  heard {n} of {count}"))
    v.mic.close()
    print(f"\n{result['hits']} of {count} detected (target: {int(count * 0.9)}+); {result['confirmed']} of them "
          f"confirmed from the transcript; near misses: {result['near']}; clips sent: {v.clip_checks['count']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("noise", "hey"))
    parser.add_argument("amount", type=float, help="minutes of noise, or how many times you'll say it")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("jarvis.audio").setLevel(logging.WARNING)
    if args.mode == "noise":
        noise(args.amount)
    else:
        hey(int(args.amount))


if __name__ == "__main__":
    main()
