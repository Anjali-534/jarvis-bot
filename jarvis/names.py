"""Spoken names <-> real file names: "akme pich deck" is Acme_Pitch_Deck.pptx, "v two" is v2, "एक्मे" is acme.

    split_name("AcmePitchDeck_v2")      -> ["acme", "pitch", "deck", "v", "2"]
    parse("meri acme pitch deck ppt")   -> Query(words=["acme", "pitch", "deck"], exts={".pptx", ...}, ...)
    similarity("pich", "pitch")          -> 0.9   (they sound the same)

Both sides go through the same splitting, so they meet in the middle: separators, camelCase and letter/digit
boundaries become spaces, number words become digits, Hindi script becomes Roman letters. How alike two words are
comes from their spelling (difflib), their sound (Double Metaphone, a looser key for Hinglish spellings, and the bare
consonants, which is what's left of an English word after the Hindi recogniser wrote it: प्राइवेसी = privacy), and prefixes
("proj" -> "projects"). Nothing here touches the disk: jarvis/file_index.py searches with it.
"""
import difflib
import functools
import os
import re
from dataclasses import dataclass, field

from jarvis import translit

VERSION = 1  # raise it when split_name, sound, loose or bones change: the index then redoes its word tables

# ---------------------------------------------------------------- splitting names into words
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")       # pitchDeck, PDFReport
_DIGITS = re.compile(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")           # v2, 2026final
_SPLIT = re.compile(r"[^a-z0-9]+")
# Machine-made names (a UUID, a long hex or random id): nobody says them, so they stay one odd word
_MACHINE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|"
                      r"(?<![a-z0-9])(?=[a-z]*\d)(?=\d*[a-f])[0-9a-f]{12,}(?![a-z0-9])", re.IGNORECASE)

UNITS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
# Words that MAY be a number ("bill to" = "bill 2", "teen" = 3): the plain word is tried too
MAYBE_NUMBER = {"to": "2", "too": "2", "tu": "2", "do": "2", "for": "4", "won": "1", "ate": "8", "ek": "1",
                "teen": "3", "char": "4", "chaar": "4", "paanch": "5", "panch": "5", "chhe": "6", "che": "6",
                "saat": "7", "aath": "8", "nau": "9", "das": "10"}


def _is_number_word(word):
    return word in UNITS or word in TENS


def numbers(words):
    """['twenty', 'twenty', 'six'] -> ['2026']; ['v', 'two'] -> ['v', '2']; ['two', 'thousand', 'five'] -> ['2005']."""
    out, i = [], 0
    while i < len(words):
        if not _is_number_word(words[i]):
            out.append(words[i])
            i += 1
            continue
        values = []  # each "twenty six" / "nineteen" / "five" in a row
        while i < len(words) and _is_number_word(words[i]):
            if words[i] in TENS and i + 1 < len(words) and 1 <= UNITS.get(words[i + 1], 0) <= 9:
                values.append(TENS[words[i]] + UNITS[words[i + 1]])
                i += 2
            else:
                values.append(TENS.get(words[i], UNITS.get(words[i])))
                i += 1
            scale = {"hundred": 100, "thousand": 1000}.get(words[i]) if i < len(words) else None
            if scale:
                total = values.pop() * scale
                i += 1
                if i < len(words) and words[i] == "and":
                    i += 1
                rest = []
                while i < len(words) and _is_number_word(words[i]):
                    rest.append(words[i])
                    i += 1
                total += int(numbers(rest)[0]) if rest else 0
                values.append(total)
                break
        if len(values) == 2 and 10 <= values[0] <= 99 and 10 <= values[1] <= 99:  # a year: "twenty twenty six"
            values = [values[0] * 100 + values[1]]
        out += [str(v) for v in values]
    return out


def _tidy(word):
    return (word.lstrip("0") or "0") if word.isdigit() and len(word) < 4 else word  # "01" = "1"


@functools.lru_cache(maxsize=8192)
def _split(text):
    if translit.has_devanagari(text):
        text = romanize(text)
    text = _MACHINE.sub(lambda m: " " + m.group(0).replace("-", "").lower().replace("0", "o") + " ", text) \
        if len(text) >= 12 else text
    keep = [w for w in text.split() if len(w) >= 12 and re.fullmatch(r"[o1-9a-f]+", w)]
    text = _DIGITS.sub(" ", _CAMEL.sub(" ", text)) if not keep else \
        " ".join(w if w in keep else _DIGITS.sub(" ", _CAMEL.sub(" ", w)) for w in text.split())
    return tuple(_tidy(w) for w in numbers([w for w in _SPLIT.split(text.lower()) if w]))


def split_name(name):
    """'Final-Final report_01' -> ['final', 'final', 'report', '1']"""
    return list(_split(name))


def compact(words):
    return "".join(words)


# ---------------------------------------------------------------- Hindi script
_LETTERS = {"ए": "a", "बी": "b", "सी": "c", "डी": "d", "ई": "e", "एफ": "f", "जी": "g", "एच": "h", "आई": "i", "जे": "j",
            "के": "k", "एल": "l", "एम": "m", "एन": "n", "ओ": "o", "पी": "p", "क्यू": "q", "आर": "r", "एस": "s", "टी": "t",
            "यू": "u", "वी": "v", "डब्ल्यू": "w", "डब्लू": "w", "एक्स": "x", "वाई": "y", "जेड": "z", "जैड": "z"}
_LETTER = re.compile("|".join(sorted(_LETTERS, key=len, reverse=True)))
_SPELLED = re.compile(f"(?:{_LETTER.pattern}){{2,}}")
_NOT_LETTERS = {"बीवी", "जीजी"}
# English words file names use whose Hindi spelling is too short or too far off to go by sound
_FILE_WORDS = {translit.norm(hindi): english for english, spellings in {
    "new": "न्यू", "app": "ऐप एप एप्प ऐप्प", "up": "अप", "air": "एयर", "photo": "फोटो फ़ोटो", "photos": "फोटोज फोटोस",
    "file": "फाइल फ़ाइल", "files": "फाइल्स फाइलें", "folder": "फोल्डर फ़ोल्डर", "excel": "एक्सेल", "sheet": "शीट",
    "video": "वीडियो विडियो", "image": "इमेज", "images": "इमेजेस", "document": "डॉक्यूमेंट डॉक्युमेंट",
    "documents": "डॉक्यूमेंट्स डॉक्युमेंट्स", "zip": "ज़िप", "slides": "स्लाइड्स", "presentation": "प्रेजेंटेशन",
    "screenshot": "स्क्रीनशॉट", "deck": "डेक", "book": "बुक", "web": "वेब", "one": "वन", "two": "टू", "three": "थ्री",
    "four": "फोर", "five": "फाइव", "six": "सिक्स", "seven": "सेवन", "eight": "एट", "nine": "नाइन", "ten": "टेन",
    "software": "सॉफ्टवेयर", "application": "एप्लीकेशन एप्लिकेशन", "of": "ऑफ", "and": "एंड", "the": "द", "id": "आईडी",
    "audio": "ऑडियो", "doc": "डॉक", "docs": "डॉक्स", "picture": "पिक्चर तस्वीर", "recording": "रिकॉर्डिंग", "song": "सॉन्ग गाना",
    "powerpoint": "पावरपॉइंट पावरप्वाइंट", "pictures": "पिक्चर्स", "videos": "वीडियोज वीडियोस", "how": "हाउ", "it": "इट",
}.items() for hindi in spellings.split()}


def romanize(text):
    """'एक्मे पिच डेक' -> 'akme pich deck', 'जीएसटी-9' -> 'gst 9': spelled-out letters and known English words by
    dictionary, the rest by sound."""
    out, letters = [], []
    for word in translit.tokenize(re.sub(r"[-_/]", " ", text)):
        plain = translit.norm(word)
        if plain in _LETTERS:  # "जी एस टी", one letter at a time
            letters.append((_LETTERS[plain], word))
            continue
        out += _letters(letters)
        if translit.has_devanagari(word):
            english = translit._ENTRY_MAP.get(plain)
            if _SPELLED.fullmatch(plain) and plain not in _NOT_LETTERS:
                word = _LETTER.sub(lambda m: _LETTERS[m.group(0)], plain)
            elif plain in _FILE_WORDS:
                word = _FILE_WORDS[plain]
            else:
                word = english[0] if english and english[1] == "word" else translit.romanize_word(word)
        out.append(word)
    return " ".join(out + _letters(letters))


def _letters(run):
    """A row of single letters is one word; one alone (के, ए, आई) is a Hindi word."""
    real = [letter for letter, _ in run]
    out = ["".join(real)] if len(real) > 1 else [translit.romanize_word(word) for _, word in run]
    run.clear()
    return out


# ---------------------------------------------------------------- how words sound
_LOOSE = [(re.compile(p), r) for p, r in (
    (r"ph", "f"), (r"([kgtdbcs])h", r"\1"), (r"c(?=[eiy])", "s"), (r"ck|q|c", "k"), (r"x", "ks"), (r"[zj]", "j"),
    (r"w", "v"), (r"ee|ii|ey|ie|y", "i"), (r"oo|uu|ou", "u"), (r"aa+", "a"), (r"(.)\1+", r"\1"), (r"(?<=..)[aeih]$", ""))]


@functools.lru_cache(maxsize=16384)
def loose(word):
    """A key that ignores how Hinglish happens to be spelled: kitaab = kitab, wala = vala, deepak = dipak."""
    for pattern, new in _LOOSE:
        word = pattern.sub(new, word)
    return word


_BONES = [(re.compile(p), r) for p, r in (
    (r"^kn", "n"), (r"^wr", "r"), (r"^ps", "s"), (r"gn$", "n"), (r"tch", "C"), (r"tur(?=e)", "Cr"), (r"ph", "f"),
    (r"(?:ss|[tsc])ion", "Sn"), (r"[tc]i(?=al|an)", "S"), (r"sch", "sk"), (r"sh", "S"), (r"ch", "C"), (r"su(?=al)", "ja"),
    (r"igh", "i"), (r"dg(?=e)", "j"), (r"([kgtdbp])h", r"\1"), (r"cc(?=[eiy])", "ks"), (r"s?c(?=[eiy])", "s"),
    (r"ck", "k"), (r"qu", "kv"), (r"[cq]", "k"), (r"x", "ks"), (r"[zg]", "j"), (r"n(?=[pb])", "m"),
    (r"(?<=[aeiou])w(?![aeiouh])", ""), (r"w", "v"), (r"h(?![aeiou])", ""), (r"([^aeiou])\1+", r"\1"),
    (r"(?<=.)y", "i"), (r"^[aeiou]", "A"), (r"[aeiou]+", ""))]


@functools.lru_cache(maxsize=16384)
def bones(word):
    """The consonants as they're heard: 'cover' = 'kavar' (kvr), 'cancellation' = 'kainsileshan' (knslSn). Hindi
    spelling of English words gets the vowels wrong, hardly ever the consonants."""
    if not re.search(r"[aeiouy]", word):  # an acronym: hbb, gst
        return word.translate(_ACRONYM)
    for pattern, new in _BONES:
        word = pattern.sub(new, word)
    return word


_ACRONYM = str.maketrans("zgwcq", "jjvkk")


def _one_edit(a, b):
    """At most one letter added, dropped or changed."""
    if abs(len(a) - len(b)) > 1:
        return False
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    return a[start:] == b[start + 1:] or a[start + 1:] == b[start:] or a[start + 1:] == b[start + 1:]


_PAIRS = str.maketrans("dbjvCS", "tpkfss")  # heard one for the other: ride = rait, bag = back


def _same_bones(said, word):
    a, b = bones(said), bones(word)
    if a != b and min(len(a), len(b)) >= 2 and a.translate(_PAIRS) == b.translate(_PAIRS):
        alike = difflib.SequenceMatcher(None, loose(said), loose(word)).ratio()
        return round(0.68 + 0.14 * alike, 3) if alike >= 0.5 else 0.0
    if min(len(a), len(b)) < 2 or not (a == b or a.replace("j", "s") == b.replace("j", "s") or (
            min(len(a), len(b)) >= 4 and _one_edit(a, b))):
        return 0.0
    alike = difflib.SequenceMatcher(None, loose(said), loose(word)).ratio()
    if len(a) == len(b) == 2:
        return round(0.72 + 0.16 * alike, 3) if alike >= 0.5 and said[0] == word[0] and min(
            len(said), len(word)) >= 3 else 0.0
    if a == b:
        return round(0.78 + 0.14 * alike, 3)
    return round(0.7 + 0.16 * alike, 3) if alike >= 0.6 else 0.0


@functools.lru_cache(maxsize=16384)
def sound(word):
    """The Double Metaphone codes of a word: {'AKM'} for acme, akme and ackmee."""
    if word.isdigit() or len(word) < 2:
        return ()
    try:
        from metaphone import doublemetaphone
    except ImportError:  # the search still works on spelling alone
        return ()
    return tuple(c for c in dict.fromkeys(doublemetaphone(word)) if c)


SYNONYMS = {"resume": {"cv", "biodata"}, "cv": {"resume", "biodata"}, "biodata": {"resume", "cv"},
            "photo": {"img", "image", "pic"}, "pic": {"img", "image", "photo"}, "image": {"img", "photo", "pic"},
            "picture": {"img", "image", "photo", "pic"}, "docs": {"documents", "document", "doc"}, "doc": {"docs"}, "notes": {"note"}}


INSIDE = 0.86


@functools.lru_cache(maxsize=32768)
def similarity(said, word):
    """0..1: how well one spoken word matches one word of a name. 1 = the same, 0.9 = starts with or sounds like it."""
    if said == word or word in SYNONYMS.get(said, ()):
        return 1.0
    if said.isdigit() or word.isdigit():
        if MAYBE_NUMBER.get(said) == word:
            return 0.9
        return 0.85 if min(len(said), len(word)) >= 3 and word.startswith(said) else 0.0  # 2026 -> 20261217
    short, long_ = sorted((said, word), key=len)
    if len(said) >= 3 and word.startswith(said):
        return 0.92 if len(word) - len(said) <= 2 else 0.88
    if len(word) >= 4 and said.startswith(word) and len(said) - len(word) <= 2:  # "projects" -> project
        return 0.92
    if len(short) >= 2 and loose(said) == loose(word):
        return 0.92
    if len(short) == 2:  # "hp" of php; "re" of reco
        return 0.75 if word.startswith(said) and len(word) <= 5 else 0.6 if len(word) == 3 and said in word else 0.0
    if len(word) >= 3 and len(said) >= 5 and said.startswith(word) and word not in SOFT | FILLER:
        return 0.78  # shortened in the name: "balance" -> bal, "document" -> doc
    if len(said) >= 4 and said in word:  # "tracker" in acmetracker
        return INSIDE
    if len(short) < 3 or len(long_) > 2 * len(short) + 1:
        return 0.0
    alike = _same_bones(said, word)
    matcher = difflib.SequenceMatcher(None, said, word)
    floor = 0.55
    if matcher.real_quick_ratio() < floor or matcher.quick_ratio() < floor:
        return alike
    ratio = matcher.ratio()
    codes = set(sound(said)) & set(sound(word))
    if codes and max(map(len, codes)) >= 2 and ratio >= floor:
        return max(alike, round(min(0.93, 0.78 + 0.16 * ratio), 3))  # "pich" / "pitch"
    if ratio >= 0.72 and len(said) >= 4:
        return max(alike, round(ratio * 0.92, 3))
    return alike


# ---------------------------------------------------------------- what kind of thing was asked for
DOCS = {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".pages"}
SLIDES = {".pptx", ".ppt", ".key", ".odp", ".pdf"}
SHEETS = {".xlsx", ".xls", ".xlsm", ".csv", ".ods", ".numbers"}
IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp", ".svg"}
VIDEOS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"}
AUDIO = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"}
ARCHIVES = {".zip", ".rar", ".7z", ".tar", ".gz"}
# Spoken type words -> the extensions they mean. These words are optional in the name.
TYPE_WORDS = {
    "deck": SLIDES, "presentation": SLIDES, "slides": SLIDES, "ppt": SLIDES, "powerpoint": SLIDES,
    "pdf": {".pdf"}, "document": DOCS, "doc": DOCS, "word file": {".doc", ".docx"}, "sheet": SHEETS,
    "spreadsheet": SHEETS, "excel": SHEETS, "excel file": SHEETS, "photo": IMAGES, "picture": IMAGES,
    "image": IMAGES, "pic": IMAGES, "screenshot": IMAGES, "video": VIDEOS, "song": AUDIO, "audio": AUDIO,
    "recording": AUDIO, "zip": ARCHIVES, "archive": ARCHIVES,
}
# What speech recognition writes for the type words
MISHEARD = [(re.compile(p, re.IGNORECASE), r) for p, r in (
    (r"\bp\s*\.?\s*d\s*\.?\s*f\b|\bpee\s?dee\s?eff?\b|\bpdf's\b", "pdf"),
    (r"\bp\s*\.?\s*p\s*\.?\s*t\b|\bpee\s?pee\s?tee\b", "ppt"), (r"\bpower\s+point\b", "powerpoint"),
    (r"\b(?:foldar|foldr|polder|foldor|fold)\b", "folder"), (r"\bdirector(?:y|ies)\b", "folder"),
    (r"\b(?:exel|axel|excell)\b", "excel"), (r"\b(?:rijyume|rejume|rezume|resum|rizume|rejyume|rizyume)\b", "resume"),
    (r"\bread\s+me\b", "readme"), (r"\bpitch\s?tech\b", "pitch deck"))]
# At the end of what was said: an extension without its dot, and what "zip" and "ppt" turn into
_LAST_WORD = {**{e: {"." + e} for e in "py js ts css html csv docx xlsx pptx txt md json mp3 mp4 png jpg jpeg svg exe".split()},
              **dict.fromkeys(("jip", "jeep", "ship", "sip"), ARCHIVES), "pt": SLIDES}
FOLDER_WORD = re.compile(r"\bfolders?\b")
APP_WORD = re.compile(r"\b(?:app|application|software|program)\b")
FILE_WORD = re.compile(r"\bfiles?\b")
# Never part of the name you mean ("mera wala acme folder")
FILLER = {"my", "the", "a", "an", "file", "files", "that", "this", "called", "named", "meri", "mera", "mere", "wali",
          "wala", "wale", "waala", "vala", "vali", "vale", "ki", "ka", "ke", "ko", "please", "naam", "name", "apni", "apna", "apne", "wo", "woh",
          "vo", "ye", "yeh", "zara", "yaar", "of", "ek"}
SOFT = {"new", "old", "latest", "purani", "purana", "nayi", "naya", "and", "aur", "in", "on"}  # maybe part of it


@dataclass
class Query:
    words: list                                     # every word that could be in the name, in order
    soft: set = field(default_factory=set)          # positions of optional words (type words, "new", "old", "app")
    exts: set = field(default_factory=set)          # wanted file types
    folder: bool = False                            # "X folder"
    app: bool = False                               # "X app"
    file: bool = False                              # "X file", or a type word
    explicit_ext: bool = False                      # "main.py" / "main dot py"
    near: object = None                             # Near: the words of the index that match (set by file_index)

    @property
    def type_words(self):
        return [self.words[i] for i in sorted(self.soft)]

    @property
    def hard(self):
        return [w for i, w in enumerate(self.words) if i not in self.soft]


_TYPE_PATTERNS = [(re.compile(rf"\b{re.escape(p)}s?\b"), exts)
                  for p, exts in sorted(TYPE_WORDS.items(), key=lambda kv: -len(kv[0]))]
_SOFT_WORDS = SOFT | {w for p in TYPE_WORDS for w in p.split()} | {p + "s" for p in TYPE_WORDS}


def parse(text):
    """What you said -> a Query. 'the acme pitch deck' looks for acme + pitch (+ deck), slides first."""
    text = (text or "").strip(" .?!\"'")
    if translit.has_devanagari(text):
        text = romanize(text)
    text = re.sub(r"\s+dot\s+(\w{1,5})$", r".\1", text, flags=re.IGNORECASE)  # "main dot py"
    for pattern, new in MISHEARD:
        text = pattern.sub(new, text)
    low = text.lower()
    query = Query([], folder=bool(FOLDER_WORD.search(low)), app=bool(APP_WORD.search(low)),
                  file=bool(FILE_WORD.search(low)))
    explicit = re.search(r"(?<=\w)\.([a-z]\w{0,4}|7z)$", low)
    if explicit:
        query.exts, query.explicit_ext, query.file = {"." + explicit.group(1)}, True, True
        text = text[:explicit.start()]
    else:
        for pattern, exts in _TYPE_PATTERNS:
            if pattern.search(low):
                query.exts |= exts
                query.file = True
    words = split_name(text)
    both = query.app and (query.folder or query.file)  # "driver app folder": the app may be part of the name
    if both:
        query.app = False
    kept = [w for w in words if w not in FILLER and not FOLDER_WORD.fullmatch(w) and (both or not APP_WORD.fullmatch(w))]
    query.words = kept or [w for w in words if w not in ("folder", "folders")]  # "open the file": keep something
    query.soft = {i for i, w in enumerate(query.words) if w in _SOFT_WORDS or (both and APP_WORD.fullmatch(w))}
    last = len(query.words) - 1
    if last > 0 and query.words[last] in _LAST_WORD and not explicit:  # "privacy pdfs py", "platform tools jeep"
        query.exts |= _LAST_WORD[query.words[last]]
        query.soft.add(last)
        query.file = True
    if len(query.soft) == len(query.words) and not query.exts:  # "new folder", "old": then it IS the name
        query.soft = set()
    return query


# ---------------------------------------------------------------- comparing a whole name
def spans(query):
    """Runs of 2+ words said separately but maybe written together: 'family photo album' -> 'familyphotoalbum'."""
    n = len(query.words)
    return {(i, j): "".join(query.words[i:j]) for i in range(n) for j in range(i + 2, min(n, i + 5) + 1)}


class Near:
    """For one query: the index's words that match each word said, worked out once instead of for every name."""

    def __init__(self, words, joined):
        self.words = words      # [{word in the index: 0..1}] for each word said
        self.joined = joined    # {(i, j): {word: 0..1}} for "book bank" -> bookbank
        self.known = set()

    def learn(self, query, name_words):
        """Words from another source (Everything) that the index may not have."""
        together = spans(query)
        for real in set(name_words) - self.known:
            self.known.add(real)
            for said, found in [*zip(query.words, self.words), *((together[s], f) for s, f in self.joined.items())]:
                score = similarity(said, real)
                if score:
                    found[real] = score


def compare(query, name_words, joined=None):
    """(how much of what you said is in the name, how much of the name you said), each 0..1."""
    said, near = query.words, query.near
    if not said or not name_words:
        return 0.0, 0.0
    best, used = [0.0] * len(said), [0.0] * len(name_words)
    for i, word in enumerate(said):
        for k, real in enumerate(name_words):
            score = near.words[i].get(real, 0.0) if near else similarity(word, real)
            if score:
                best[i] = max(best[i], score)
                used[k] = max(used[k], score if score != INSIDE else min(score, len(word) / len(real)))
    if min(best) < 0.9:
        whole = compact(name_words)
        for (i, j), text in (joined if joined is not None else spans(query)).items():
            if len(text) < 5 or min(best[i:j]) >= 0.9:
                continue
            for k, real in enumerate(name_words):  # "book bank" -> bookbank
                if len(real) < 5 or len(real) <= max(map(len, said[i:j])):  # "power by" isn't "power"
                    continue
                score = near.joined.get((i, j), {}).get(real, 0.0) if near else similarity(text, real)
                if score:
                    best[i:j] = [max(b, score) for b in best[i:j]]
                    used[k] = max(used[k], score)
        for i, word in enumerate(said):  # "youtube" -> You Tube
            if best[i] < INSIDE and len(word) >= 4 and word in whole:
                best[i] = INSIDE
                start, position = whole.index(word), 0
                for k, real in enumerate(name_words):
                    overlap = min(start + len(word), position + len(real)) - max(start, position)
                    if overlap > 0:
                        used[k] = max(used[k], overlap / len(real))
                    position += len(real)
    of_said = total = missed = 0.0
    for i, (word, found) in enumerate(zip(said, best)):
        if i in query.soft and found < 0.9:  # an optional word that isn't there
            missed += word in SOFT
            continue
        weight = 0.6 if len(word) < 3 or word.isdigit() else 1.0
        of_said, total = of_said + weight * found, total + weight
    if not total:
        return 0.0, 0.0
    of_said = max(0.0, of_said / total - 0.03 * missed)
    of_name = sum(len(n) * u for n, u in zip(name_words, used)) / sum(map(len, name_words))
    if of_said < 0.85:  # said in other pieces than it's written: "appendix" -> app_index
        mine = bones(compact(query.hard))
        if len(mine) >= 4 and mine == bones(compact(name_words)):
            return 0.85, 0.85
    return of_said, of_name


def is_exact(query, name_words):
    """The name is just what was said (type words and small words aside)."""
    if name_words == query.words or name_words == query.hard:
        return True
    if query.folder and name_words[-1:] == ["folder"]:  # "new folder" -> New folder
        name_words = name_words[:-1]
    whole = compact(name_words)
    return bool(whole) and whole in (compact(query.words), compact(query.hard))


def stem_ext(name, is_dir):
    return (name, "") if is_dir else (os.path.splitext(name)[0], os.path.splitext(name)[1].lower())
