"""English words and names inside Hindi, written in Devanagari the way Hindi writes them: India -> इंडिया, laptop ->
लैपटॉप, WhatsApp -> व्हाट्सएप (never letter by letter: "India" once came out as इंदिअ).

In order:
1. STANDARD: the usual Devanagari spelling of common English words and names.
2. The CMU Pronouncing Dictionary (assets/cmudict.dict.gz, BSD licence, CMU; 117k words): the word's English sounds,
   written with Hindi's conventions for English (t/d -> ट/ड, the "o" of "top" -> ऑ, "a" of "cat" -> ऐ, nasal before
   a consonant -> anusvara, onset clusters joined: स्कूल, प्ले, कंप्यूटर).
3. English spelling rules -> the same sounds, for an English-looking word the dictionary doesn't have.
devanagari.spell (Hindi spelling rules) stays for Indian names and Hindi words.

The dictionary stays compressed on disk and is read on first use into one sorted block (~3 MB), searched by
bisection: no 117k-entry dict in memory.
"""
import gzip
import re
import threading
from array import array
from pathlib import Path

ASSET = Path(__file__).resolve().parent / "assets" / "cmudict.dict.gz"

# The usual Devanagari spelling (what Hindi newspapers and apps write). Keys in their English spelling.
_STANDARD = """
India इंडिया | match मैच | phone फ़ोन | file फ़ाइल | WhatsApp व्हाट्सएप | laptop लैपटॉप | mobile मोबाइल
computer कंप्यूटर | Google गूगल | YouTube यूट्यूब | Instagram इंस्टाग्राम | Facebook फ़ेसबुक | Twitter ट्विटर
Netflix नेटफ़्लिक्स | Amazon अमेज़न | Flipkart फ़्लिपकार्ट | Zomato ज़ोमैटो | Swiggy स्विगी | Uber उबर | Ola ओला
Paytm पेटीएम | Spotify स्पॉटिफ़ाई | Microsoft माइक्रोसॉफ़्ट | Windows विंडोज़ | Android एंड्रॉइड | iPhone आईफ़ोन
Apple एप्पल | Samsung सैमसंग | Chrome क्रोम | Gmail जीमेल | Telegram टेलीग्राम | LinkedIn लिंक्डइन | email ईमेल
internet इंटरनेट | WiFi वाईफ़ाई | Bluetooth ब्लूटूथ | cricket क्रिकेट | IPL आईपीएल | team टीम | score स्कोर
Pakistan पाकिस्तान | America अमेरिका | England इंग्लैंड | Australia ऑस्ट्रेलिया | London लंदन | Dubai दुबई
China चीन | Japan जापान | Canada कनाडा | Mumbai मुंबई | Bangalore बैंगलोर | Bengaluru बेंगलुरु | Kolkata कोलकाता
Chennai चेन्नई | Hyderabad हैदराबाद | Pune पुणे | Noida नोएडा | Gurgaon गुड़गांव | Gurugram गुरुग्राम | Jaipur जयपुर
Goa गोवा | Bollywood बॉलीवुड | Hollywood हॉलीवुड | meeting मीटिंग | office ऑफ़िस | college कॉलेज | school स्कूल
exam एग्ज़ाम | doctor डॉक्टर | hospital हॉस्पिटल | password पासवर्ड | message मैसेज | video वीडियो | photo फ़ोटो
camera कैमरा | battery बैटरी | charger चार्जर | music म्यूज़िक | song सॉन्ग | movie मूवी | app ऐप | website वेबसाइट
online ऑनलाइन | okay ओके | OK ओके | sorry सॉरी | thanks थैंक्स | please प्लीज़ | hello हैलो | coffee कॉफ़ी
pizza पिज़्ज़ा | AI एआई | Jarvis जार्विस | ChatGPT चैटजीपीटी | Excel एक्सेल | PDF पीडीएफ़ | Monday मंडे
"""


def _build():
    table = {}
    for chunk in _STANDARD.replace("\n", " | ").split("|"):
        parts = chunk.split()
        if len(parts) == 2:
            table[parts[0].lower()] = (parts[0], parts[1])
    return table


STANDARD = _build()                                          # 'india' -> ('India', 'इंडिया')
REVERSE = {dev: english for english, dev in STANDARD.values()}  # 'इंडिया' -> 'India'


def standard(word):
    found = STANDARD.get((word or "").lower())
    return found[1] if found else None


# ---------------------------------------------------------------- the pronouncing dictionary (lazy, bisected)
_lock = threading.Lock()
_data = {}


def _load():
    with _lock:
        if "blob" not in _data:
            try:
                blob = gzip.decompress(ASSET.read_bytes())
            except OSError:
                blob = b""
            starts = array("I", [0])
            starts.extend(m.end() for m in re.finditer(b"\n", blob) if m.end() < len(blob))
            _data.update(blob=blob, starts=starts)
    return _data["blob"], _data["starts"]


def phonemes(word):
    """['IH1', 'N', 'D', 'IY0', 'AH0'] for 'india', or None."""
    key = (word or "").lower().encode("ascii", "ignore")
    if not key.isalpha():
        return None
    blob, starts = _load()
    lo, hi = 0, len(starts)
    while lo < hi:
        mid = (lo + hi) // 2
        start = starts[mid]
        end = blob.find(b" ", start)
        here = blob[start:end]
        if here < key:
            lo = mid + 1
        elif here > key:
            hi = mid
        else:
            stop = blob.find(b"\n", end)
            return blob[end + 1:stop if stop >= 0 else len(blob)].decode().split()
    return None


# ---------------------------------------------------------------- sounds -> Devanagari (Hindi's way with English)
_C = {"B": "ब", "CH": "च", "D": "ड", "DH": "द", "F": "फ़", "G": "ग", "HH": "ह", "JH": "ज", "K": "क", "L": "ल",
      "M": "म", "N": "न", "NG": "ं", "P": "प", "R": "र", "S": "स", "SH": "श", "T": "ट", "TH": "थ", "V": "व",
      "W": "व", "Y": "य", "Z": "ज़", "ZH": "ज़"}
_V = {"AA": ("आ", "ा"), "AE": ("ऐ", "ै"), "AH": ("अ", ""), "AO": ("ऑ", "ॉ"), "AW": ("आउ", "ाउ"), "AY": ("आइ", "ाइ"),
      "EH": ("ए", "े"), "EY": ("ए", "े"), "IH": ("इ", "ि"), "IY": ("ई", "ी"), "OW": ("ओ", "ो"), "OY": ("ऑय", "ॉय"),
      "UH": ("उ", "ु"), "UW": ("ऊ", "ू")}
_JOINS = {"Y", "R", "W", "L"}          # second sound of an onset cluster: प्य, क्र, स्व, प्ल
_NASAL = {"N", "M"}
_GLIDE_AFTER = {"IY", "AY", "OY", "EY", "IH"}  # India: ...डि + य + ा
_VIRAMA, _ANUSVARA = "्", "ं"


def _vowel(sound):
    return sound in _V or sound == "ER"


def from_phonemes(phones, spelling=""):
    """Devanagari for a list of CMU sounds. spelling: the English word (AA is ऑ in "top" but आ in "father")."""
    sounds = [(re.sub(r"\d", "", p), (re.findall(r"\d", p) or [""])[0]) for p in phones]
    sounds = [(s, st) for s, st in sounds if s in _V or s in _C or s == "ER"]
    has_o = "o" in (spelling or "").lower()
    n = len(sounds)
    out, pending = [], False   # pending: the last thing written is a consonant still waiting for its vowel

    def at(k):
        return sounds[k][0] if 0 <= k < n else None

    for i, (sound, stress) in enumerate(sounds):
        prev, nxt, after = at(i - 1), at(i + 1), at(i + 2)
        if sound == "ER":
            if pending:
                out.append("र")              # कंप्यूटर
            elif prev in _GLIDE_AFTER:
                out.append("यर")             # फ़ायर
            else:
                out.append("अर")
            pending = True
            continue
        if sound in _V:
            indep, matra = _V[sound]
            if sound == "AA":
                indep, matra = ("ऑ", "ॉ") if has_o and nxt != "R" else ("आ", "ा")
            elif sound == "AH" and nxt is None and stress == "0":
                indep, matra = "आ", "ा"      # India, pizza, data: a final schwa is said "aa"
            elif _vowel(nxt or "") and sound in ("AY", "OY"):
                indep, matra = indep[:-1], matra[:-1]  # फ़ायर: the "i" becomes the glide
            elif _vowel(nxt or "") and sound == "IY":
                indep, matra = "इ", "ि"      # इंडिया, not इंडीया
            if pending:
                out.append(matra)
            elif prev in _GLIDE_AFTER or prev in ("AY", "OY"):
                out.append("य" + matra)        # a vowel after an "ee"-like vowel: a y glide
            elif prev == "UW":
                out.append("व" + matra)
            else:
                out.append(indep)
            pending = False
            continue
        if sound == "NG":                    # मीटिंग, इंग्लैंड: ं, plus ग unless a G or K follows
            out.append(_ANUSVARA if nxt in ("G", "K") else _ANUSVARA + "ग")
            pending = nxt not in ("G", "K")
            continue
        consonant_next = nxt is not None and not _vowel(nxt)
        if sound in _NASAL and consonant_next and i and _vowel(prev or "") and nxt not in _JOINS | {"HH", "V"}:
            out.append(_ANUSVARA)            # कंप्यूटर, इंडिया (but कैन्यन)
            pending = False
            continue
        out.append(_C[sound])
        pending = True
        if consonant_next:
            if nxt == "Y" and after == "AH" and i + 2 == n - 1:
                out.append("ि")              # ऑस्ट्रेलिया: -lia
                pending = False
            elif (nxt in _JOINS or not _vowel(prev or "a") or i + 1 == n - 1
                  or (after is not None and not _vowel(after))):
                out.append(_VIRAMA)          # प्य, स्कूल, ऑस्ट्रे, टेस्ट (a final cluster)
            # else the inherent vowel stays written: लैपटॉप, फ़्लिपकार्ट
    return "".join(out)


# ---------------------------------------------------------------- spelling -> sounds (the last resort)
_RULES = [  # (spelling, sounds), longest first; magic e and the final y are handled below
    ("tion", "SH AH0 N"), ("sion", "ZH AH0 N"), ("sch", "S K"), ("tch", "CH"), ("dge", "JH"), ("ph", "F"),
    ("ck", "K"), ("ch", "CH"), ("sh", "SH"), ("th", "TH"), ("qu", "K W"), ("wh", "W"), ("gh", ""), ("ng", "NG"),
    ("ce", "S EH1"), ("ci", "S IH1"), ("cy", "S IY0"), ("c", "K"), ("ue", "UW1"),
    ("ee", "IY1"), ("ea", "IY1"), ("oo", "UW1"), ("ou", "AW1"), ("ow", "OW1"), ("oa", "OW1"), ("ai", "EY1"),
    ("ay", "EY1"), ("oi", "OY1"), ("oy", "OY1"), ("au", "AO1"), ("aw", "AO1"), ("ie", "IY1"), ("er", "ER0"),
    ("x", "K S"), ("a", "AE1"), ("e", "EH1"), ("i", "IH1"), ("o", "AA1"), ("u", "AH1"), ("y", "Y"),
    ("b", "B"), ("d", "D"), ("f", "F"), ("g", "G"), ("h", "HH"), ("j", "JH"), ("k", "K"), ("l", "L"), ("m", "M"),
    ("n", "N"), ("p", "P"), ("r", "R"), ("s", "S"), ("t", "T"), ("v", "V"), ("w", "W"), ("z", "Z"),
]
_LONG = {"a": "EY1", "i": "AY1", "o": "OW1", "u": "UW1", "e": "IY1"}


def guess_phonemes(word):
    """Rough English sounds from the spelling: a phonetic guess, for words the dictionary doesn't have."""
    w = re.sub(r"(.)\1", r"\1", (word or "").lower())            # "Swiggy" -> "swigy"
    w = re.sub(r"[^a-z]", "", w)
    magic = re.search(r"([aeiou])([^aeiouwy])e$", w)               # "Mike", "Kate": the vowel says its name
    if magic:
        w = w[:-1]
    out, i = [], 0
    while i < len(w):
        if magic and i == magic.start(1):
            out.append(_LONG[w[i]])
            i += 1
            continue
        if w[i] == "y" and i == len(w) - 1 and i:
            out.append("IY0" if len(w) > 3 else "AY1")             # "happy" / "my"
            i += 1
            continue
        if w[i] == "a" and i == len(w) - 1 and i:
            out.append("AH0")                                      # "Zomata", "Lucia": a final a is a schwa
            i += 1
            continue
        for spelling, sounds in _RULES:
            if w.startswith(spelling, i):
                out.extend(sounds.split())
                i += len(spelling)
                break
        else:
            i += 1
    return out


# ---------------------------------------------------------------- names: English or Indian?
# An English name usually shows it in the spelling; Indian names (Meera, Rohan, Priya) go to Hindi spelling rules
_ENGLISH_LOOK = re.compile(r"ia$|c(?!h)|[xq]|ph|ck|tion|sion|gh|[^aeiouy]e$|w[^aeiouh]|oo[^n]|ou|ey$|[^aeiouhy]y$|"
                           r"([bcdfgklmnprstvz])\1[^aeiou]|^(?:wh|wr|kn|cl|fl|gl|pl|bl|cr|fr|sc)")
_STRONG = re.compile(r"c(?!h)|[xq]|ph|ck|tion|sion|gh|[^aeiouy]e$|w[^aeiouh]")


def english_name(word):
    """Devanagari for a capitalised word that isn't Hindi (a name, a place, a brand), or None: Hindi rules then."""
    w = (word or "").lower()
    found = standard(w)
    if found:
        return found
    if not _ENGLISH_LOOK.search(w):
        return None
    phones = phonemes(w)
    if phones:
        return from_phonemes(phones, w)
    if _STRONG.search(w):
        return from_phonemes(guess_phonemes(w), w)
    return None


def to_devanagari(word):
    """Any English word in Devanagari (a dictionary spelling, its sounds, or a phonetic guess)."""
    found = standard(word)
    if found:
        return found
    phones = phonemes(word) or guess_phonemes(word)
    return from_phonemes(phones, word) if phones else word
