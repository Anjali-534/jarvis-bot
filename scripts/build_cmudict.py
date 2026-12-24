"""Build jarvis/assets/cmudict.dict.gz from the CMU Pronouncing Dictionary (BSD licence, Carnegie Mellon University).

    python scripts/build_cmudict.py path/to/cmudict.dict

Only the data is used (never the GPL "cmudict" Python package): letters-only words, the first pronunciation of each,
stress marks kept, sorted, gzipped (~1 MB). jarvis/english_dev.py reads it. The licence is in
jarvis/assets/CMUDICT-LICENSE.txt and must ship with it.
"""
import gzip
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "jarvis" / "assets" / "cmudict.dict.gz"


def build(source):
    entries = {}
    for line in Path(source).read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.split("#", 1)[0].strip()
        parts = line.split()
        if len(parts) < 2:
            continue
        word = parts[0].lower()
        if "(" in word or not re.fullmatch(r"[a-z]+", word) or word in entries:
            continue  # variants "(2)", "o'clock", "a.m." are left out; the first pronunciation wins
        entries[word] = " ".join(parts[1:])
    text = "".join(f"{w} {p}\n" for w, p in sorted(entries.items()))
    OUT.write_bytes(gzip.compress(text.encode("ascii"), compresslevel=9, mtime=0))
    return len(entries), OUT.stat().st_size


if __name__ == "__main__":
    count, size = build(sys.argv[1])
    print(f"{count} words, {size // 1024} KB -> {OUT}")
