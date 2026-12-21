"""Your own words, for the ones speech recognition gets wrong: a folder called "gooble" is heard as "google", say.

* "galat, gooble matlab mera project folder": the folder that sounds like it is found and confirmed, both the word you
  used and the word that was heard are learned, and it's opened.
* In file and folder search a learned word wins over everything else. Outside it nothing changes: "open google" is
  still the website, "open google folder" is your folder.
* Settings > My words lists them (what you say -> what it means).

They're stored with the other aliases in jarvis.learning, on this PC.
"""
import difflib
import logging
import os
import re
from pathlib import Path

from jarvis import learning

log = logging.getLogger(__name__)

_WRONG = r"(?:(?:no|nope|nahi|nahin|na|galat(?:\s+(?:hai|kiya))?|wrong(?:\s+one)?|arre)\b[\s,.!]*)"
CORRECTIONS = [re.compile(p, re.IGNORECASE) for p in (
    rf"^{_WRONG}+(?:by|when\s+i\s+say)\s+['\"]?(?P<phrase>.{{2,40}}?)['\"]?\s*,?\s+i\s+mean\s+(?P<value>[^?]+?)[.!]?$",
    rf"^{_WRONG}+['\"]?(?P<phrase>[^?]{{2,40}}?)['\"]?\s+(?:ka\s+matlab|(?:ka\s+)?meaning|matlab|means?)\s+"
    r"(?!(?:kya|what)\b)(?P<value>[^?]+?)(?:\s+(?:hai|h|hota\s+hai|tha))?[.!]?$")]
NOT_A_WORD = {"mera", "meri", "mere", "iska", "uska", "tera", "iski", "uski", "is", "us", "my", "this", "that", "it", "i"}
_PLACE = re.compile(r"\b(?:folder|file|project|directory|document|pdf|photo|video|फोल्डर)\b", re.IGNORECASE)
_AROUND = re.compile(r"\b(?:the|my|mera|meri|mere|apna|apni|wala|wali|ka|ki|ke|folder|project|directory|please|open|launch|"
                     r"find|show|kholo|khol|kholna|do|de|dikhao|dikha)\b", re.IGNORECASE)
ALIKE = 0.5         # "google" ~ "gooble" is 0.83, and names that are heard further off are still above this
MAIN_LEVELS = 2     # a "project folder" is on the Desktop or in a folder there


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


def bare(text):
    """'open the google folder' -> 'google'."""
    return " ".join(_AROUND.sub(" ", learning.norm(text)).split())


# ---------------------------------------------------------------- using them (the file search)
def _paths():
    if learning.paused():
        return []
    found = [(learning.norm(a["phrase"]), a["value"]) for a in learning.aliases("path")]
    return sorted((f for f in found if f[0]), key=lambda f: -len(f[0]))


def place_for(said):
    """The folder or file you mean, if you said one of your words and nothing else ("the google folder"); or None."""
    text, plain = learning.norm(said), bare(said)
    for phrase, value in _paths():
        if (phrase == text or phrase == plain or bare(phrase) == plain and plain) and os.path.exists(value):
            return value
    return None


def inside(said):
    """'google pitch deck' -> (your folder for "google", "pitch deck"): something in a folder you have a word for."""
    text = learning.norm(said)
    for phrase, value in _paths():
        rest = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", " ", text)
        if rest != text and bare(rest) and os.path.isdir(value):
            return value, re.sub(r"\b(?:folder|project|directory)\s+(?:mein|me|main|ka|ki|ke|wala|wali)\b", " ", rest).strip()
    return None, said


def in_index_words(said):
    """'google pitch deck' -> 'gooble pitch deck': your word replaced by the real name, for a word among others."""
    text = learning.norm(said)
    for phrase, value in _paths():
        name = os.path.splitext(os.path.basename(value.rstrip("\\/")))[0]
        new = re.sub(rf"(?<!\w){re.escape(phrase)}(?!\w)", lambda _: name.lower(), text)
        if new != text and os.path.exists(value):
            text = new
    return text if text != learning.norm(said) else said


# ---------------------------------------------------------------- learning them
def _main_folders():
    """Folders on your Desktop, in Documents and so on, and the ones directly in those."""
    from jarvis import file_index
    from jarvis.skills import files

    skip, out, level = file_index.Skipper(), {}, [str(p) for p in files.index_roots()]
    for _ in range(MAIN_LEVELS):
        below = []
        for parent in level:
            for name, is_dir, *_ in file_index.listing(parent) or ():
                path = os.path.join(parent, name)
                if is_dir and not name.startswith(".") and not skip(path, name):
                    out.setdefault(file_index.key(path), path)
                    below.append(path)
        level = below[:300]
    return list(out.values())


def _alike(word, name):
    from jarvis import names

    word, name = word.replace(" ", ""), re.sub(r"[^a-z0-9]", "", name.lower())
    return max(difflib.SequenceMatcher(None, word, name).ratio(), names.similarity(word, name)) if word and name else 0.0


def find_place(value, heard, wrong=None):
    """The folder or file you described ("mera project folder"), given how your word was heard. A path, or None.
    wrong: what was just opened, and isn't it."""
    from jarvis import file_index
    from jarvis.skills import files

    raw = value.strip(" .'\"")
    if files.looks_like_path(raw):
        return raw if os.path.exists(raw) else None
    named = bare(raw)
    if named:  # "gooble matlab hamara book bank folder"
        ranked = files.rank(raw)
        return ranked[0][1].path if ranked and ranked[0][0] >= file_index.GOOD else None
    scored = [(max(_alike(bare(word), os.path.basename(path)) for word in heard), -path.count(os.sep), path)
              for path in _main_folders() if not wrong or file_index.key(path) != file_index.key(wrong)]
    best = max(scored, default=(0.0, 0, None))
    return best[2] if best[0] >= ALIKE else None


def _forms(phrase):
    """The word as heard now, and as it was heard in the command you're correcting."""
    import time

    found, last = [phrase], learning._state.get("last_action")
    if last and time.time() - last["at"] < learning.CORRECTION_SECONDS:
        before = bare(last["you"])
        if before and before != bare(phrase) and len(before.split()) <= 3 and _alike(bare(phrase), before) >= ALIKE:
            found.append(before)
    return found


def _place_text(path):
    from jarvis.skills import files

    entry = files.Entry(path, 0.0, os.path.isdir(path))
    kind = "folder" if entry.is_dir else "file"
    return f"{entry.name} {kind}, {files.where_hi(entry)}", f"the {entry.name} {kind} {files.where(entry)}"


def teach(ctx, phrase, value, wrong=None):
    """Learn that phrase means value, after a yes. Returns (what it means or None, the reply)."""
    kind = learning.guess_kind(value)
    if kind == "path" or kind == "thing" and _PLACE.search(value):
        forms = _forms(phrase)
        path = find_place(value, forms, wrong)
        if path is None:
            answer = ctx.ask(hl(f"'{phrase}' matlab kaunsa folder? Uska naam bolo.", f"Which folder is '{phrase}'? Say its name."))
            path = find_place(f"{answer} folder", forms) if answer and bare(answer) else None
            if path is None:
                return None, hl("Wo nahi mila. Settings mein My words se bhi jod sakte ho.",
                                "I couldn't find that. You can also add it in Settings, My words.")
        hindi, english = _place_text(path)
        quoted = hl(" aur ", " and ").join(f"'{f}'" for f in forms)
        if not ctx.confirm(hl(f"{quoted} matlab {hindi}, hai na?", f"{quoted} means {english}, right?")):
            return None, hl("Theek hai, nahi rakha.", "Okay, I left it.")
        for form in forms:
            learning.set_alias("path", form, path)
        return path, hl(f"Yaad rahega: {quoted} matlab {os.path.basename(path)}.",
                        f"Got it: {quoted} means {os.path.basename(path)}.")
    known = learning.known_alias(kind, phrase)
    if known and (known["value"] != value or not known.get("confirmed")):
        learning.delete_item(known["id"])  # you're teaching it again
    if learning.propose_alias(ctx, kind, phrase, value):
        return value, hl(f"Yaad rahega: '{phrase}' matlab {value}.", f"Got it: '{phrase}' means {value}.")
    return None, hl("Theek hai, nahi rakha.", "Okay, I left it.")


def correction(command):
    """(your word, what it means) from "galat, gooble matlab mera project folder", or None."""
    for pattern in CORRECTIONS:
        match = pattern.match((command or "").strip())
        if match:
            phrase, value = match.group("phrase").strip(" ,'\""), match.group("value").strip(" ,.'\"")
            if phrase.lower() not in NOT_A_WORD and bare(phrase) and value:
                return phrase, value
    return None


def handle_correction(ctx, command):
    """Learn the word, then do what you wanted in the first place. The skill's name, or None if it isn't one."""
    found = correction(command)
    if not found or learning.paused() or not learning.enabled("LEARN_CORRECTIONS"):
        return None
    if not _PLACE.search(found[1]) and learning.guess_kind(found[1]) == "thing":
        return None  # "no, love means trust" is just talking
    from jarvis.skills import files

    meaning, reply = teach(ctx, *found, wrong=files.just_opened())
    learning._state["last_action"] = None
    if meaning and os.path.exists(meaning):
        from jarvis import actions
        from jarvis.router import SpokenError

        try:
            actions.guard(meaning, "open")
            path = Path(meaning)
            reply += " " + files.open_entry(ctx, files.Entry(meaning, path.stat().st_mtime, path.is_dir()))
        except SpokenError as exc:
            reply += f" {exc}"
    ctx.say(reply)
    return "teach word"


# ---------------------------------------------------------------- Settings
def listed():
    """[{id, said, meaning, kind}] for the Settings list, by what you say."""
    return sorted(({"id": a["id"], "said": a["phrase"], "meaning": a["value"], "kind": a["kind"],
                    "missing": a["kind"] == "path" and not os.path.exists(a["value"])} for a in learning.aliases()),
                  key=lambda w: w["said"].lower())


def add(said, meaning):
    """From Settings: learn it without asking. Returns an error text, or ''."""
    said, meaning = " ".join((said or "").split()), (meaning or "").strip().strip('"')
    if not bare(said) or len(said) > 40:
        return "Type the word or short phrase as you say it."
    if not meaning:
        return "Choose a folder or file, or type what it means."
    kind = learning.guess_kind(meaning)
    if kind == "path" and not os.path.exists(meaning):
        return "That folder or file doesn't exist."
    if kind == "thing" and _PLACE.search(meaning):
        meaning = find_place(meaning, [said])
        if meaning is None:
            return "I couldn't find that folder. Use Browse."
        kind = "path"
    learning.set_alias(kind, said, meaning)
    return ""
