"""Build time: pre-generate the voice cache shipped in the installer (short, nameless replies in the default voices:
English ones by the English voice, Hindi ones in Devanagari by the Hindi voice), so a new install says "One sec." or
"हो गया!" instantly. Needs internet (edge-tts). Output: packaging/build/tts_cache.

    python packaging/build_tts_cache.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "packaging" / "build" / "tts_cache"
os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-tts-build-")  # a clean, nameless user
os.environ["JARVIS_NO_VAULT"] = "1"
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from jarvis import persona, tts  # noqa: E402


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    config.TTS_CACHE_DIR = OUT
    config.USER_NAME = config.NICKNAME = ""
    phrases = set()
    for personality in ("friend", "professional"):
        for language in ("english", "hinglish"):
            config.PERSONALITY, config.LANGUAGE = personality, language
            phrases.update(p for p in tts.common_phrases() if "{" not in p)
    made = 0
    for text, voice in tts.spoken_parts(sorted(phrases), config.TTS_VOICE):
        for attempt in range(3):  # a fresh engine each try: one timeout makes an engine pause for a minute
            try:
                tts.EdgeTTS().synth(text, timeout=20, voice=voice)
                made += 1
                break
            except tts.Unsayable:
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"skipped {text!r}: {exc}")
    print(f"{made} phrases in {OUT} ({sum(f.stat().st_size for f in OUT.glob('*.mp3')) // 1024} KB), voices "
          f"{config.TTS_VOICE} and {tts.hindi_voice()}")
    persona.set_mode(None)


if __name__ == "__main__":
    main()
