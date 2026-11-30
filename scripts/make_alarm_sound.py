"""Generate jarvis/assets/alarm.wav: a loud two-tone "beep beep beep" pattern that loops cleanly (stdlib only).

    python scripts/make_alarm_sound.py
"""
import math
import struct
import wave
from pathlib import Path

RATE = 22050
OUT = Path(__file__).resolve().parents[1] / "jarvis" / "assets" / "alarm.wav"


def tone(freq, seconds, volume=0.9):
    count = int(RATE * seconds)
    fade = int(RATE * 0.01)
    samples = []
    for i in range(count):
        envelope = min(1.0, i / fade, (count - i) / fade)
        value = math.sin(2 * math.pi * freq * i / RATE) + 0.35 * math.sin(2 * math.pi * 2 * freq * i / RATE)
        samples.append(int(32767 * volume * envelope * value / 1.35))
    return samples


def silence(seconds):
    return [0] * int(RATE * seconds)


def main():
    pattern = []
    for _ in range(3):  # beep beep beep, pause: 1.6 s, repeated by the player
        pattern += tone(1046, 0.13) + silence(0.05) + tone(1318, 0.13) + silence(0.12)
    pattern += silence(0.32)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(OUT), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(struct.pack(f"<{len(pattern)}h", *pattern))
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
