"""Find, open and tidy your files by name: "open my resume", "acme pitch deck kholo", "zip the jarvis folder".

Finding is jarvis/file_index.py's job: every file and folder name on this PC (never the contents), any depth, kept
live, matched by spelling, sound and what you usually open. This module is what you can say about them.

Changing files always asks first and can be undone ("undo that"): create folder, rename, move, zip, delete.
Delete only ever sends to the Recycle Bin. Nothing in Windows, Program Files, AppData or other system folders
is ever touched.
"""
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import config
from jarvis import actions, desktop, file_index, hinglish as hi, names, turns
from jarvis.file_index import SKIP_FILES, Entry
from jarvis.router import SpokenError, on_startup, skill, speak_list

log = logging.getLogger(__name__)

FOLDER_NAMES = {"desktop": "Desktop", "documents": "Documents", "document": "Documents", "docs": "Documents",
                "downloads": "Downloads", "download": "Downloads", "pictures": "Pictures", "photos": "Pictures",
                "videos": "Videos", "music": "Music", "onedrive": "OneDrive", "one drive": "OneDrive"}
_FOLDER = r"(desktop|documents|docs|downloads|pictures|photos|videos|music|onedrive|one drive)"
RUNNABLE = {".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".scr", ".com", ".reg", ".hta",
            ".lnk", ".jar", ".appx", ".msix"}
YOUR_WORD = 2.0     # the score of what your own word means (Settings, My words): above any name


# ---------------------------------------------------------------- folders
def known_folders():
    """{"Desktop": Path, ...}: where Windows really keeps them (OneDrive often moves Desktop and Documents)."""
    folders = {}
    try:
        from win32com.shell import shell, shellcon

        for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"):
            folders[name] = Path(shell.SHGetKnownFolderPath(getattr(shellcon, f"FOLDERID_{name}")))
    except Exception:
        home = Path.home()
        folders = {name: home / name for name in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")}
    if os.environ.get("OneDrive"):
        folders["OneDrive"] = Path(os.environ["OneDrive"])
    return folders


def folder(name):
    """'downloads' -> Path to the Downloads folder (or None)."""
    key = FOLDER_NAMES.get((name or "").lower().strip())
    path = known_folders().get(key) if key else None
    return path if path and path.exists() else None


def index_roots():
    """Your own folders: indexed first, and watched for changes."""
    roots, seen = [], set()
    for path in [*known_folders().values(), *config.PROJECT_ROOTS]:
        key = os.path.normcase(str(path))
        if key not in seen and Path(path).is_dir():
            seen.add(key)
            roots.append(Path(path))
    return roots


# ---------------------------------------------------------------- the index (jarvis/file_index.py)
def reset_index():
    file_index.reset()


def add_to_index(path):
    """Keep the index right after Jarvis creates, renames or moves something (no waiting for the watcher)."""
    try:
        file_index.get().add(path)
    except Exception:
        log.warning("[files] couldn't add %s to the index", path, exc_info=True)


def drop_from_index(path):
    try:
        file_index.get().remove(path)
    except Exception:
        log.warning("[files] couldn't drop %s from the index", path, exc_info=True)


def rank(query, items=None, within=None, now=None):
    """[(score, Entry)] best first, from the whole index (or just the given entries)."""
    from jarvis import my_words

    if items is not None:
        return file_index.rank(my_words.in_index_words(query), items, now)
    mine = my_words.place_for(query) if within is None else None  # your own word for it wins over any name
    if mine is None:
        place, rest = my_words.inside(query) if within is None else (None, query)
        if place:  # "google pitch deck": the pitch deck in your gooble folder, if there is one
            found = file_index.search(rest, place, now)
            if found and found[0][0] >= file_index.GOOD:
                return found
        return file_index.search(my_words.in_index_words(query), within, now)
    entry = Entry(mine, os.stat(mine).st_mtime, os.path.isdir(mine))
    return [(YOUR_WORD, entry)] + [pair for pair in file_index.search(query, within, now)[:3]
                             if file_index.key(pair[1].path) != file_index.key(mine)]


TIE = 0.05


def hl(hinglish, english):
    from jarvis import persona

    return hinglish if persona.hinglish() else english


def _known_parent(path):
    """('Desktop', 'Work\\\\jarvis'): the main folder something is in, and the rest of the way down."""
    folders = sorted(known_folders().items(), key=lambda kv: -len(str(kv[1])))
    for name, base in folders:
        if file_index.key(path) == file_index.key(base):
            return name, ""
        if file_index.key(path).startswith(file_index.key(base) + os.sep):
            return name, os.path.relpath(path, base)
    return "", str(path)


def where(entry):
    """'in Documents' / 'in the jarvis folder on Desktop' / 'in the Work folder on the D drive'."""
    parent = Path(entry.path).parent
    known, rest = _known_parent(parent)
    if known and not rest:
        return f"in {known}"
    drive = parent.drive.rstrip(":").upper()
    if not parent.name:
        return f"on the {drive} drive"
    place = f" in {known}" if known else f" on the {drive} drive" if drive else ""
    return f"in the {parent.name} folder{place}"


def where_hi(entry):
    """'Desktop pe' / 'Desktop pe Work mein' / 'Documents ke Work folder mein' / 'D drive pe Work mein'."""
    parent = Path(entry.path).parent
    known, rest = _known_parent(parent)
    if not known:
        drive = f"{parent.drive[:1].upper()} drive"
        return f"{drive} pe {parent.name} mein" if parent.name else f"{drive} mein"
    if known == "Desktop":
        return f"Desktop pe {parent.name} mein" if rest else "Desktop pe"
    return f"{known} ke {parent.name} folder mein" if rest else f"{known} mein"


def when(entry, now=None):
    moment = datetime.fromtimestamp(entry.mtime)
    days = ((now or datetime.now()).date() - moment.date()).days
    if days <= 0:
        return "changed today"
    if days == 1:
        return "changed yesterday"
    if days < 30:
        return f"changed {days} days ago"
    return f"changed in {moment:%B %Y}"


def describe(entry):
    return f"{entry.name} {hl(where_hi(entry), where(entry))}".strip()


_DRIVE_SAID = re.compile(r"\b([a-z])\s*[:-]?\s*(?:drive|colon)\b")
_NONE = re.compile(r"\b(?:none|neither|nothing|no|nahi|nahin|cancel|koi nahi|rehne do|chhodo|chodo)\b")


def pick_place(answer, options):
    """'pehla' / 'the second one' / 'D drive wala' / 'desktop pe jo hai' / 'jarvis wala' / 'the pdf' -> an Entry."""
    from jarvis import translit
    from jarvis.skills import app_index

    answer = (answer or "").lower().strip(" .?!")
    if translit.has_devanagari(answer):
        answer = translit._PHRASE_RE.sub(lambda m: translit._ENTRY_MAP[m.group(1)][0],
                                         " ".join(translit.tokenize(translit.norm(answer))))
        answer = translit.to_roman(answer)
        answer = re.sub(r"\bpahal\w*|\bpehal\w*", "pehla", answer)
        answer = re.sub(r"\bd[u]?sar\w*", "doosra", answer)
        answer = re.sub(r"\bt[i]?sar\w*", "teesra", answer)
    if not answer or _NONE.search(answer):
        return None

    def only(found):
        return found[0] if len(found) == 1 else None

    drive = _DRIVE_SAID.search(answer)
    if drive:
        return only([o for o in options if Path(o.path).drive.lower() == drive.group(1) + ":"])
    index = app_index.ordinal(answer, len(options))
    if index is not None:
        return options[index]
    if re.search(r"\bfolder\b", answer):
        hit = only([o for o in options if o.is_dir])
        if hit:
            return hit
    kinds = names.parse(answer)
    if kinds.exts:
        hit = only([o for o in options if o.ext in kinds.exts])
        if hit:
            return hit
    said = [w for w in names.split_name(answer) if w not in names.FILLER | {"one", "jo", "hai", "pe", "mein", "me", "in",
                                                                           "on", "folder"}]
    best = []
    for option in options:  # by the folder it's in, then by its name
        parent = Path(option.path).parent
        known, _ = _known_parent(parent)
        places = names.split_name(parent.name) + [known.lower()]
        own = names.split_name(option.stem)
        near = sum(max((names.similarity(w, p) for p in places), default=0.0) for w in said)
        best.append((near, sum(max((names.similarity(w, p) for p in own), default=0.0) for w in said), option))
    for position in (0, 1):
        ranked = sorted(best, key=lambda b: -b[position])
        if ranked[0][position] >= 0.8 and (len(ranked) == 1 or ranked[0][position] > ranked[1][position] + 0.1):
            return ranked[0][2]
    return app_index.pick(answer, options, label=lambda e: e.stem)


ORDINALS_HI = ("pehla", "doosra", "teesra")


def choose(ctx, query, ranked, verb="open"):
    """One clear winner, or read out the top 3 with where they are and ask which. Returns an Entry or None."""
    if not ranked:
        return None
    top = ranked[0][0]
    close = [e for s, e in ranked[:3] if top - s <= TIE]
    if len(close) == 1 and top < file_index.SURE and ctx is not None:  # part of it was misheard: don't guess
        entry = close[0]
        return entry if ctx.confirm(hl(f"{describe(entry)} mila. Yahi wala?",
                                       f"The closest is {describe(entry)}. Is that the one?")) else None
    if len(close) == 1 or ctx is None:
        return close[0]
    options = [e for _, e in ranked[:3] if top - _ <= 3 * TIE]
    many = len([1 for s, _ in ranked if top - s <= 3 * TIE])
    from jarvis import persona

    if persona.hinglish():
        listing = "; ".join(f"{ORDINALS_HI[n]}, {describe(e)}" for n, e in enumerate(options))
        prompt = f"{many} mile. {listing}. Kaunsa?"
    else:
        listing = "; ".join(f"{n}, {describe(e)}" for n, e in enumerate(options, 1))
        prompt = f"I found {many} matches. {listing}. Which one should I {verb}?"
    entry = pick_place(ctx.ask(prompt), options)
    if entry is not None:
        try:
            file_index.get().picked(query, entry.path)  # said again, this one comes first
        except Exception:
            log.debug("couldn't remember the pick", exc_info=True)
    return entry


# ---------------------------------------------------------------- side effects (tests replace these)
def open_path(path):
    desktop.start(str(path))


def reveal(path):
    """Open Explorer with this file or folder selected."""
    subprocess.Popen(f'explorer /select,"{os.path.normpath(str(path))}"')


def trash(path):
    from send2trash import send2trash

    send2trash(str(path))


def restore_from_bin(original):
    """Put a file Jarvis sent to the Recycle Bin back where it was."""
    import win32com.client

    original = Path(original)
    recycle = win32com.client.Dispatch("Shell.Application").NameSpace(10)
    matches = []
    for item in recycle.Items():
        came_from = str(item.ExtendedProperty("System.Recycle.DeletedFrom") or "")
        if os.path.normcase(came_from) != os.path.normcase(str(original.parent)):
            continue
        if item.Name in (original.name, original.stem) and item.Path.lower().endswith(original.suffix.lower()):
            matches.append(item)
    if not matches:
        raise SpokenError(f"I couldn't find {original.name} in the Recycle Bin any more.")
    item = matches[-1]
    item.InvokeVerb("undelete")
    for _ in range(20):
        if original.exists():
            return True
        time.sleep(0.1)
    shutil.move(item.Path, str(original))  # the verb didn't run: move it back ourselves
    return True


# ---------------------------------------------------------------- finding a target
def fresh_matches(query):
    """Files whose name contains the query, directly inside the main folders (Desktop, Documents, Downloads...):
    one directory listing each, no deep scan. Found ones are added to the index."""
    wanted = re.sub(r"[^a-z0-9]+", "", query.lower())
    found = []
    if not wanted:
        return found
    for base in known_folders().values():
        turns.check()
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for path in children:
            # "audit-rename-a.txt" names the extension too: compare with the whole name, not only the stem
            if wanted in re.sub(r"[^a-z0-9]+", "", path.stem.lower()) or \
                    wanted in re.sub(r"[^a-z0-9]+", "", path.name.lower()):
                try:
                    found.append(Entry(str(path), path.stat().st_mtime, path.is_dir()))
                except OSError:
                    continue
                add_to_index(path)
    return found


def looks_like_path(text):
    return bool(re.match(r"^[a-z]:[\\/]", text.strip(), re.IGNORECASE))


def resolve(ctx, query, verb="open", wants_dir=None):
    """The one file or folder the user means (asking if unclear). SpokenError if there's none."""
    from jarvis import learning, my_words

    query = query.strip(" .?!\"'")
    taught = my_words.place_for(query)  # your word for it: "office folder" -> D:\Work (confirmed once)
    if taught:
        query = taught
    if looks_like_path(query):
        path = actions.guard(Path(query), verb)
        if not path.exists():
            raise SpokenError(f"I can't find {query}.")
        return Entry(str(path), path.stat().st_mtime, path.is_dir())
    known = folder(re.sub(r"^(?:my|the|mera|meri)\s+", "", query).replace(" folder", ""))
    if known is not None and verb == "open":
        return Entry(str(known), known.stat().st_mtime, True)
    if re.search(r"\.\w{1,5}$", query):  # an exact file name ("audit-rename-a.txt") in a main folder wins outright
        exact = [e for e in fresh_matches(query) if e.name.lower() == query.lower()]
        if len(exact) == 1:
            actions.guard(exact[0].path, verb)
            return exact[0]
    ranked = rank(query + (" folder" if wants_dir else ""))
    if not ranked:
        ranked = rank(query, fresh_matches(query))  # made after the last index scan (seen live: a new Desktop file)
    entry = choose(ctx, query, ranked, verb)
    if entry is None:
        raise SpokenError(f"I couldn't find anything called {query}." if not ranked else "Okay, I left it.")
    actions.guard(entry.path, verb)
    asked = len([s for s, _ in ranked[:3] if ranked[0][0] - s <= TIE]) > 1  # choose() asked which one
    if asked and ctx is not None:
        learning.propose_alias(ctx, "path", query, entry.path, label=entry.name)  # you picked it: next time, direct
    return entry


def open_entry(ctx, entry):
    if entry.ext in RUNNABLE and not ctx.confirm(f"{entry.name} is a program or script. Run it?"):
        actions.note(f"Didn't run {entry.path} (you said no)")
        return "Okay, I didn't run it."
    open_path(entry.path)
    opened(entry)
    actions.record(f"Opened {entry.path}")
    return f"Opening {entry.name}."


_last_opened = {"path": None, "at": 0.0}


def just_opened(seconds=120):
    """What Jarvis opened a moment ago (the wrong thing, if you say "galat"), or None."""
    return _last_opened["path"] if time.monotonic() - _last_opened["at"] < seconds else None


def opened(entry):
    """What you open often comes first next time."""
    _last_opened.update(path=entry.path, at=time.monotonic())
    try:
        file_index.get().note_opened(entry.path)
    except Exception:
        log.debug("couldn't note the open", exc_info=True)


def show_in_folder(entry):
    """Say where it is, with Explorer open and it selected."""
    actions.guard(entry.path, "show")
    reveal(entry.path)
    actions.record(f"Showed {entry.path} in its folder")
    return hl(f"{entry.name} {where_hi(entry)} hai. Folder khol diya.",
              f"{entry.name} is {where(entry)}. I've opened the folder.")


def not_found(name):
    """Nothing matched: say so, and say if the index is still being built."""
    note = file_index.progress_note(hl("1", "") == "1")
    if note:
        return hl(f"{name} abhi nahi mila. {note}, thodi der mein phir poochna.",
                  f"I couldn't find {name} yet. {note}, so try again in a bit.")
    return hl(f"{name} naam ki koi cheez nahi mili.", f"I couldn't find anything called {name}.")


def is_fileish(text):
    query = names.parse(text)
    return bool(query.exts or query.file or query.folder or re.search(r"\b(?:resume|cv|biodata)\b", text.lower())
                or looks_like_path(text))


# ---------------------------------------------------------------- skills: opening and finding
@skill("open folder", rf"^(?:please\s+)?(?:open|show|go to)\s+(?:me\s+)?(?:my\s+|the\s+)?{_FOLDER}\s+folder$",
       rf"^(?:please\s+)?(?:open|go to)\s+(?:my\s+|the\s+)?{_FOLDER}$",
       rf"{hi.LEAD}{hi.MY}{_FOLDER}(?:\s+folder)?{hi.OPEN}$",
       category="files", help=["open my Downloads folder"])
def open_folder(ctx, command, match):
    path = folder(match.group(1))
    if path is None:
        return f"I can't find your {match.group(1)} folder."
    open_path(path)
    actions.record(f"Opened the {path.name} folder")
    return f"Opening {path.name}."


_DRIVE = r"([a-z])\s*(?:drive|:|colon)"


@skill("open drive", rf"^(?:please\s+)?(?:open|show|go to)\s+(?:me\s+)?(?:my\s+|the\s+)?{_DRIVE}(?:\s+drive)?$",
       rf"^(?:please\s+)?(?:open|show)\s+(?:the\s+)?(?:local\s+)?disk\s+([a-z])$",
       rf"{hi.LEAD}{hi.MY}{_DRIVE}(?:{hi.OPEN}|\s+(?:pe|par|mein|me)\s+(?:jao|chalo){hi.KAR})$",
       category="files", help=["open the C drive", "D drive kholo"])
def open_drive(ctx, command, match):
    letter = match.group(1).upper()
    root = Path(f"{letter}:/")
    if not root.exists():
        return f"There's no {letter} drive on this laptop."
    open_path(root)
    actions.record(f"Opened the {letter}: drive")
    return f"Opening the {letter} drive."


def child_named(base, name):
    """The file or folder directly in `base` (or one level down) the user named: exact, then starts-with, then
    closest spelling. None if nothing is close."""
    import difflib

    wanted = re.sub(r"\s+", " ", name.lower().strip(" .'\""))
    try:
        entries = list(Path(base).iterdir())
    except OSError:
        return None
    names = {e.name.lower(): e for e in entries}
    stems = {e.stem.lower(): e for e in entries}
    if wanted in names or wanted in stems:
        return names.get(wanted) or stems[wanted]
    starts = [e for n, e in names.items() if n.startswith(wanted)]
    if len(starts) == 1:
        return starts[0]
    close = difflib.get_close_matches(wanted, list(stems), n=1, cutoff=0.8)
    if close:
        return stems[close[0]]
    for entry in entries:  # one level down: Desktop\Work\<name>
        if entry.is_dir() and not entry.name.startswith("."):
            try:
                for inner in entry.iterdir():
                    if inner.name.lower() == wanted or inner.stem.lower() == wanted:
                        return inner
            except OSError:
                continue
    return None


@skill("open in folder", rf"^(?:please\s+)?open\s+(?:the\s+|my\s+)?(.+?)\s+(?:folder\s+|file\s+)?(?:in|on|from)\s+"
                         rf"(?:my\s+|the\s+)?{_FOLDER}$",
       rf"{hi.LEAD}{hi.MY}{_FOLDER}\s+(?:pe|par|mein|me|main|se)\s+(?:wala\s+|wali\s+)?(.+?)(?:\s+(?:folder|file))?"
       rf"(?:\s+(?:ko|wala|wali))?{hi.OPEN}$",
       category="files", help=["open Projects in desktop", "desktop pe Projects folder kholo"])
def open_in_folder(ctx, command, match):
    if match.re.pattern.startswith("^(?:please"):
        name, where = match.group(1), match.group(2)
    else:
        where, name = match.group(1), match.group(2)
    base = folder(where)
    if base is None:
        return None
    found = child_named(base, re.sub(r"^(?:the|my)\s+", "", name))
    if found is None:
        return f"I couldn't find {name} in {base.name}."
    if found.is_file():
        return open_entry(ctx, Entry(str(found), found.stat().st_mtime, False))
    open_path(found)
    actions.record(f"Opened {found}")
    return f"Opening {found.name}."


@skill("latest download", r"\b(?:open|show|play|launch)\s+(?:me\s+)?(?:the\s+|my\s+)?(?:latest|last|newest|most recent|recent)\s+"
                          r"(?:download|downloaded file|file (?:i|that i) downloaded|file in downloads)\b",
       rf"{hi.LEAD}(?:latest|last|naya|nayi)\s+(?:download|downloaded file)(?:\s+wali file)?{hi.OPEN}$",
       category="files", help=["open the latest download"])
def latest_download(ctx, command, match):
    downloads = folder("downloads")
    if downloads is None:
        return "I can't find your Downloads folder."
    newest = newest_files(downloads, 1)
    if not newest:
        return "Your Downloads folder is empty."
    return open_entry(ctx, newest[0])


def newest_files(path, count=None, since=None):
    """The newest files directly in a folder (fresh from disk, not the index)."""
    found = []
    try:
        with os.scandir(path) as listing:
            for item in listing:
                if item.is_file() and not SKIP_FILES.search(item.name):
                    mtime = item.stat().st_mtime
                    if since is None or mtime >= since:
                        found.append(Entry(item.path, mtime, False))
    except OSError:
        return []
    found.sort(key=lambda e: -e.mtime)
    return found[:count] if count else found


@skill("downloads today", r"\b(?:files?|what|stuff)\s+(?:did\s+)?i\s+download(?:ed)?\s+(today|yesterday|this week)\b",
       r"\b(?:show|list|what are)\s+(?:me\s+)?(?:my\s+|the\s+)?(?:files|downloads)\s+(?:i\s+)?(?:downloaded\s+)?(today|yesterday|this week)\b",
       r"\b(today|yesterday)(?:'s)?\s+downloads\b", r"\baaj\s+(?:kya|kaun si files?)\s+download\b()",
       category="files", help=["show files I downloaded today"])
def downloads_today(ctx, command, match):
    downloads = folder("downloads")
    if downloads is None:
        return "I can't find your Downloads folder."
    span = (match.group(1) or "today").lower()
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = None
    if span == "yesterday":
        start, end = start - timedelta(days=1), start
    elif span == "this week":
        start -= timedelta(days=start.weekday())
    files = [e for e in newest_files(downloads, since=start.timestamp()) if end is None or e.mtime < end.timestamp()]
    if not files:
        return f"You haven't downloaded anything {span}."
    return speak_list(ctx, f"You downloaded {len(files)} file{'s' if len(files) > 1 else ''} {span}:",
                      [e.name for e in files])


# Hindi script that didn't translate to a command ("एक्मे पिच डेक वाला फोल्डर खोलो", more than three words)
_OPEN_DEV = (r"^(.+?)\s+(?:को\s+)?(?:खोलो|खोल\s+दो|खोल\s+दे|खोल|खोलना|खोलिए|ओपन\s+करो|ओपन\s+कर\s+दो|ओपन)$")
_WHERE_DEV = r"^(.+?)\s+(?:कहां|कहाँ|कहा|किधर)\s+(?:है|हैं|पड़ा है|पड़ी है|रखा है|रखी है)\??$"
_NOT_A_NAME = re.compile(r"^(?:it|this|that|ye|yeh|wo|woh|isko|usko|ise|use|something|kuch)$")


def _stated_app(key):
    """An app or website said by its own name: "chrome", "youtube", "what's app", "visual studio code"."""
    from jarvis.skills import app_index, apps

    if apps.is_known_target(key) and not (app_index.match(key) and app_index.match(key)[0][0] < app_index.CLEAR_WIN
                                          and key not in apps.APPS and key not in apps.WEBSITES
                                          and app_index.spoken_query(key) not in apps.APPS):
        return True
    return False


def _app_score(key):
    from jarvis.skills import app_index

    found = app_index.match(key, sounds=True)
    return found[0][0] if found else 0.0


def _yours_exactly(query, ranked):
    """A folder or file of yours with exactly this name, near the surface: as likely as the app of that name."""
    for points, entry in ranked[:3]:
        yours, depth = file_index._depth(entry.path)
        if yours and depth <= 3 and not entry.noisy and names.is_exact(query, names.split_name(entry.stem)) \
                and entry.ext not in RUNNABLE:
            return entry
    return None


def _app_or(ctx, key, entry):
    """'jarvis' is an app and a folder: ask once, then remember. True = the app."""
    index = file_index.get()
    before = index.picked(key)
    if before is None:
        kind = "folder" if entry.is_dir else "file"
        answer = ctx.ask(hl(f"{key} app bhi hai aur {kind} bhi, {where_hi(entry)}. App kholun ya {kind}?",
                            f"{key} is an app and also a {kind} {where(entry)}. Open the app or the {kind}?"))
        if not answer or _NONE.search(answer):
            return None
        before = "app" if re.search(r"\b(?:app|application|software|first|pehla|pehli)\b", answer) else entry.path
        index.picked(key, before)
    return before == "app"


@skill("open file", r"^(?:please\s+)?(?:open|launch)\s+(?:up\s+)?(.+)$",
       rf"{hi.LEAD}{hi.MY}(.+?){hi.OPEN}$", _OPEN_DEV,
       category="files", help=["open my resume", "meri resume khol", "acme pitch deck kholo", "open the acme folder"],
       tool="open_file", params={"name": "file name the user said, e.g. my resume, acme pitch deck"},
       command="open my {name} file", keywords=('file khol', 'resume khol'))
def open_file(ctx, command, match):
    from jarvis.skills import apps

    target = match.group(1).strip(" .?!")
    if re.search(r"\b(?:in|on|with)\s+(?:vs\s?code|visual studio(?: code)?|code|chrome|edge|firefox|youtube|spotify)$|"
                 r"\bproject$|\bsettings$|\bsettings page$|"
                 r"^(?:vs\s?code|visual studio(?: code)?|code)\s+(?:mein|me|main|mai|pe|par)\b|"
                 r"\b(?:vs\s?code|visual studio(?: code)?)\s+(?:mein|me|main|mai)$", target) or _NOT_A_NAME.match(target):
        return None  # VS Code ("Visual Studio mein Projects folder kholo"), a browser, a project or a settings page
    if re.fullmatch(r"(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|in|org|net|io|co|ai|app|dev|edu|gov|me|tv|uk|us|"
                    r"info|biz|xyz|so|gg|ly)(?:/\S*)?", target.lower().replace(" dot ", ".")):
        return None  # "open youtube.com" is a website (".com" would otherwise look like an old DOS program)
    inside = re.match(r"(?:the\s+)?folder\s+(?:of|for|containing|with|that has)\s+(.+)$", target)
    if inside:  # "open the folder of my resume": where it is, with it selected
        return _show(ctx, inside.group(1))
    query = names.parse(target)
    fileish = is_fileish(target) or bool(re.match(r"(?:my|meri|mera|mere)\s", command.split(" ", 1)[-1]))
    key = re.sub(r"^(?:the|my|meri|mera|mere)\s+", "", target)
    app = 0.0 if fileish else 1.0 if _stated_app(key) else _app_score(key)
    if query.app and app:
        return None  # "X app": the installed apps
    ranked = rank(target)
    if not ranked:
        ranked = rank(target, fresh_matches(target))  # made a moment ago
    if ranked and ranked[0][0] == YOUR_WORD:
        if not fileish and (app >= 0.95 or key in apps.WEBSITES or key in apps.APPS):
            return None  # "open google" is still the website; "open google folder" is what you taught
        return open_entry(ctx, ranked[0][1])
    if app:
        mine = _yours_exactly(query, ranked)
        if mine is None:
            if app >= 0.95 or not ranked or ranked[0][0] < file_index.GOOD + 0.15 or app >= ranked[0][0]:
                return None  # an app or a website
        elif app >= 0.95:
            use_app = _app_or(ctx, key, mine)
            if use_app is None:
                return hl("Theek hai, kuch nahi khola.", "Okay, I didn't open anything.")
            if use_app:
                return None
            return open_entry(ctx, mine)
    if not ranked:
        if fileish and not apps.is_known_target(key):
            return not_found(key)
        return None  # "open figma": the app skill tries the Start menu
    if not fileish and ranked[0][0] < file_index.GOOD:
        return None
    entry = choose(ctx, target, ranked)
    if entry is None:
        return hl("Theek hai, kuch nahi khola.", "Okay, I didn't open anything.")
    actions.guard(entry.path, "open")
    return open_entry(ctx, entry)


def _show(ctx, target):
    """'resume kahan hai?': the place, and Explorer with it selected. None if nothing is really called that."""
    ranked = rank(target) or rank(target, fresh_matches(target))
    if not ranked or (not is_fileish(target) and ranked[0][0] < file_index.GOOD):
        return not_found(target) if is_fileish(target) else None
    entry = choose(ctx, target, ranked, verb="show")
    if entry is None:
        return hl("Theek hai.", "Okay, I left them.")
    return show_in_folder(entry)


_WHERE = re.compile(r"^(?:please\s+)?where\b|\b(?:kahan|kaha|kidhar)\b|कह[ाा]|किधर")


@skill("find file", r"^(?:please\s+)?(?:find|locate|look for|search my (?:laptop|pc|computer|files) for|"
                    r"where(?:'s| is| are)(?: my| the)?)\s+"
                    r"(?:me\s+)?(.+?)(?:\s+(?:on|in)\s+my\s+(?:laptop|pc|computer|files))?\??$",
       rf"{hi.LEAD}{hi.MY}(.+?){hi.FIND}$",
       rf"{hi.LEAD}{hi.MY}(.+?)\s+(?:kahan|kaha|kidhar)\s+(?:hai|h|hain|padi hai|pada hai|rakha hai|rakhi hai)\??$",
       _WHERE_DEV,
       category="files", help=["find the acme pitch deck", "where is my resume", 'meri resume kahan hai'],
       tool="find_file", params={"name": "file or folder name, e.g. acme pitch deck"}, command="find my {name} file", keywords=('file dhoondh', 'kahan hai', 'file kahan'))
def find_file(ctx, command, match):
    target = match.group(1).strip(" .?!")
    if re.search(r"\bout\b|^(?:a|an|some|me a|nearby|good)\b|\b(?:near me|nearby|online|restaurant|job|flight)\b", target):
        return None  # "find a good restaurant": the web
    if _WHERE.search(command):  # "where is X": only something really called that, else it's a question for the AI
        if not is_fileish(target) and not re.search(r"^where(?:'s| is) my\b|\b(?:meri|mera|mere)\b", command):
            ranked = rank(target)
            if not ranked or not names.is_exact(names.parse(target), names.split_name(ranked[0][1].stem)):
                return None
        return _show(ctx, target)
    ranked = rank(target) or rank(target, fresh_matches(target))
    if not ranked:
        if not is_fileish(target):
            return None  # not a file, let the AI answer
        return not_found(re.sub(r'^(?:my|the) +', '', target))
    top = ranked[0][0]
    close = [e for s, e in ranked[:3] if top - s <= TIE]
    if len(close) == 1:
        entry = close[0]
        if ctx.confirm(f"Found {describe(entry)}, {when(entry)}. Want me to open it?"):
            actions.guard(entry.path, "open")
            return open_entry(ctx, entry)
        return "Okay."
    entry = choose(ctx, target, ranked)
    if entry is None:
        return "Okay, I left them."
    actions.guard(entry.path, "open")
    return open_entry(ctx, entry)


@skill("refresh files", r"^(?:please\s+)?(?:refresh|rescan|re-?index|rebuild|update)\s+(?:the\s+|my\s+)?(?:files?|file index)$",
       category="files", help=["refresh files"])
def refresh_files(ctx, command, match):
    index = file_index.get()
    index.scan(index_roots())  # your own folders now; the rest of the PC is checked every night
    return f"Done. I know the names of {index.count():,} files and folders now."


@skill("file index status", r"^(?:what(?:'s| is)\s+the\s+)?(?:file\s+)?index(?:ing)?\s+(?:status|progress)\??$",
       rf"{hi.LEAD}(?:files?\s+)?index(?:ing)?\s+(?:kitn[ai]|kahan tak)\s+(?:hu[ai]|ho gay[ai]|pahunch[ai])(?:\s+hai)?\??$",
       category="files", help=["file index status"])
def index_status(ctx, command, match):
    note = file_index.progress_note(hl("1", "") == "1")
    count = file_index.get().count()
    return note or hl(f"Poora index taiyaar hai: {count:,} naam.", f"The index is ready: {count:,} names.")


# ---------------------------------------------------------------- skills: changing files (always asks first)
BAD_NAME = re.compile(r'[\\/:*?"<>|]')


def _clean_name(name):
    name = re.sub(r"\s+dot\s+(\w{1,5})$", r".\1", name.strip(" .'\""))
    if not name or BAD_NAME.search(name) or name in (".", ".."):
        raise SpokenError("That name has characters Windows doesn't allow in file names.")
    return name


CREATE_FOLDER_HI = (rf"{hi.LEAD}(?:{_FOLDER}\s+(?:pe|par|mein|me|main)\s+)?(?:ek\s+)?(?:naya\s+|nayi\s+)?(.+?)\s+"
                    r"(?:naam|name|nam)\s+(?:ka|se|wala)\s+(?:ek\s+)?(?:naya\s+)?folder\s+"
                    r"(?:bana|banao|bana\s+do|bana\s+de|banado|create\s+karo|create\s+kar\s+do)(?:\s+(?:na|please))?$")


@skill("create folder", r"^(?:please\s+)?(?:create|make|add)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called\s+|named\s+)?(.+?)"
                        rf"(?:\s+(?:on|in)\s+(?:my\s+|the\s+)?{_FOLDER})?$",
       r"^(?:please\s+)?new\s+folder\s+(?:called\s+|named\s+)?(.+?)" + rf"(?:\s+(?:on|in)\s+(?:my\s+|the\s+)?{_FOLDER})?$",
       CREATE_FOLDER_HI,
       category="files", help=["create folder Projects on desktop", "desktop pe Projects naam ka folder banao"])
def create_folder(ctx, command, match):
    if match.re.pattern == CREATE_FOLDER_HI:  # "desktop pe X naam ka folder banao": the place comes first
        where, raw = match.group(1), match.group(2)
    else:
        raw, where = match.group(1), match.group(2)
    original = ctx.state.get("original") or ""
    if original.lower() == command:  # keep the capitals she said: "Audit Test", not "audit test"
        found = match.re.search(original)
        if found:
            raw = found.group(2) if match.re.pattern == CREATE_FOLDER_HI else found.group(1)
    name = _clean_name(raw)
    where_to = folder(where or "desktop")
    if where_to is None:
        return "I can't find that folder."
    path = where_to / name
    actions.guard(path, "create")
    if path.exists():
        return f"There's already a {name} in {where_to.name}."
    if not ctx.confirm(f"Create a folder called {name} in {where_to.name}?"):
        actions.note(f"Didn't create {path} (you said no)")
        return "Okay, I didn't create it."
    with turns.finish(f"{name} folder ban gaya tha", f"The folder {name} had already been made"):
        path.mkdir(parents=False)
        add_to_index(path)

    def undo():
        if any(path.iterdir()):
            raise SpokenError(f"{name} has files in it now, so I left it.")
        path.rmdir()
        drop_from_index(path)

    actions.record(f"Created the folder {path}", undo=undo, undo_text=f"remove the empty folder {name}")
    return f"Created {name} in {where_to.name}."


@skill("rename file", r"^(?:please\s+)?rename\s+(?:my\s+|the\s+)?(.+?)\s+(?:to|as|into)\s+(.+)$",
       category="files", help=["rename notes.txt to ideas.txt", 'notes.txt ka naam ideas.txt kar'],
       params={"name": "file or folder to rename", "new_name": "the new name"}, command="rename {name} to {new_name}",
       risky=True, confirms=True, keywords=('naam badal', 'rename kar'))
def rename_file(ctx, command, match):
    if re.search(r"\broutine\b", match.group(1)):
        return None
    entry = resolve(ctx, match.group(1), "rename")
    old = Path(entry.path)
    new_name = _clean_name(match.group(2))
    if not entry.is_dir and not Path(new_name).suffix:
        new_name += old.suffix  # keep .pdf when you just say the new name
    new = old.with_name(new_name)
    actions.guard(new, "rename")
    if new.exists():
        return f"There's already something called {new_name} there."
    if not ctx.confirm(f"Rename {old.name} to {new_name}?"):
        actions.note(f"Didn't rename {old} (you said no)")
        return "Okay, I didn't rename it."
    with turns.finish(f"Naam badal ke {new_name} kar diya tha", f"It had already been renamed to {new_name}"):
        old.rename(new)
        drop_from_index(old)
        add_to_index(new)

    def undo():
        if old.exists():
            raise SpokenError(f"Something called {old.name} is back there, so I can't rename it back.")
        new.rename(old)
        drop_from_index(new)
        add_to_index(old)

    actions.record(f"Renamed {old} to {new_name}", undo=undo, undo_text=f"rename {new_name} back to {old.name}")
    return f"Renamed it to {new_name}."


@skill("move file", r"^(?:please\s+)?move\s+(?:my\s+|the\s+)?(.+?)\s+(?:to|into|in)\s+(?:my\s+|the\s+)?(.+?)(?:\s+folder)?$",
       rf"{hi.LEAD}{hi.MY}(.+?)\s+(?:ko\s+)?(?:my\s+|meri\s+)?(.+?)\s+(?:mein|me|pe|par)\s+(?:move|daal|daalo|daal do|rakh|rakho|rakh do)"
       rf"{hi.KAR}$",
       category="files", help=["move resume to Documents", 'resume ko Documents mein move kar'],
       params={"name": "file or folder to move", "destination": "folder, e.g. documents"},
       command="move {name} to {destination}", risky=True, confirms=True, keywords=('move kar', 'file shift'))
def move_file(ctx, command, match):
    name, dest_name = match.group(1).strip(), match.group(2).strip()
    if re.search(r"\b(?:screen|monitor|display|left|right|desktop \d|next desktop|this|it|window)\b", dest_name) or \
            re.search(r"^(?:this|it|the window|this window)$", name):
        return None  # windows: "move this to the other screen"
    entry = resolve(ctx, name, "move")
    source = Path(entry.path)
    destination = folder(dest_name)
    if destination is None:
        dest = resolve(ctx, dest_name + " folder", "move into", wants_dir=True)
        destination = Path(dest.path)
    actions.guard(destination, "move into")
    target = destination / source.name
    if target.exists():
        return f"{destination.name} already has a {source.name}."
    if os.path.normcase(str(source.parent)) == os.path.normcase(str(destination)):
        return f"It's already in {destination.name}."
    if not ctx.confirm(f"Move {source.name} from {source.parent.name} to {destination.name}?"):
        actions.note(f"Didn't move {source} (you said no)")
        return "Okay, I didn't move it."
    with turns.finish(f"{source.name} {destination.name} mein move ho gayi thi",
                      f"{source.name} had already been moved to {destination.name}"):
        shutil.move(str(source), str(target))
        drop_from_index(source)
        add_to_index(target)

    def undo():
        if source.exists():
            raise SpokenError(f"There's a new {source.name} where it was, so I can't move it back.")
        shutil.move(str(target), str(source))
        drop_from_index(target)
        add_to_index(source)

    actions.record(f"Moved {source} to {destination}", undo=undo,
                   undo_text=f"move {source.name} back to {source.parent.name}")
    return f"Moved {source.name} to {destination.name}."


@skill("zip file", r"^(?:please\s+)?(?:zip|compress)\s+(?:up\s+)?(?:my\s+|the\s+)?(.+?)$",
       rf"{hi.LEAD}{hi.MY}(.+?)\s+(?:ko\s+)?(?:zip|compress){hi.KAR}$",
       category="files", help=["zip the jarvis folder"])
def zip_file(ctx, command, match):
    entry = resolve(ctx, match.group(1), "zip")
    source = Path(entry.path)
    base = source.parent / (source.stem if not entry.is_dir else source.name)
    archive, n = base.with_name(base.name + ".zip"), 2
    while archive.exists():
        archive, n = base.with_name(f"{base.name} ({n}).zip"), n + 1
    actions.guard(archive, "create")
    if not ctx.confirm(f"Zip {source.name} into {archive.name}?"):
        actions.note(f"Didn't zip {source} (you said no)")
        return "Okay, I didn't zip it."
    with turns.finish(f"{archive.name} ban gayi thi", f"{archive.name} had already been made"):
        if entry.is_dir:
            made = shutil.make_archive(str(archive.with_suffix("")), "zip", root_dir=str(source.parent),
                                       base_dir=source.name)
        else:
            import zipfile

            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
                out.write(source, source.name)
            made = str(archive)
        add_to_index(made)

    def undo():
        trash(made)
        drop_from_index(made)

    actions.record(f"Zipped {source} into {made}", undo=undo, undo_text=f"send {Path(made).name} to the Recycle Bin")
    return f"Made {Path(made).name} next to it."


@skill("delete file", r"^(?:please\s+)?(?:delete|remove|trash|bin|get rid of|recycle)\s+(?:my\s+|the\s+)?(.+?)(?:\s+(?:file|folder))?$",
       rf"{hi.LEAD}{hi.MY}(.+?)\s+(?:ko\s+)?(?:delete|hata|hatao|hata do|mita|mitao|mita do|uda|uda do){hi.KAR}$",
       category="files", help=["delete old notes.txt", 'purani notes.txt delete kar'],
       params={"name": "file or folder to send to the Recycle Bin"}, command="delete {name} file", risky=True,
       confirms=True, keywords=('file delete', 'file hata', 'file mita'))
def delete_file(ctx, command, match):
    target = re.sub(r"^(?:file|folder)\s+(?:named\s+|called\s+)?", "", match.group(1).strip())  # "delete the file X"
    named_file = bool(re.search(r"\.\w{1,5}$|\s+dot\s+\w{1,5}$", target))  # "notes.txt" is a file
    if not named_file and re.search(r"\b(?:reminders?|notes|event|meeting|routine|contact|emails?|drafts?|calendar|"
                                    r"timer|history|conversation|this|that|it|recycle bin|temp files)\b", target):
        return None  # other skills' things, or nothing specific
    entry = resolve(ctx, target, "delete")
    path = Path(entry.path)
    kind = "folder" if entry.is_dir else "file"
    if not ctx.confirm(f"Move the {kind} {path.name} from {path.parent.name} to the Recycle Bin?"):
        actions.note(f"Didn't delete {path} (you said no)")
        return "Okay, I didn't delete it."
    with turns.finish(f"{path.name} Recycle Bin mein chali gayi thi",
                      f"{path.name} had already gone to the Recycle Bin"):
        trash(path)
        drop_from_index(path)

    def undo():
        restore_from_bin(path)
        add_to_index(path)

    actions.record(f"Sent {path} to the Recycle Bin", undo=undo, undo_text=f"restore {path.name} from the Recycle Bin")
    return f"Moved {path.name} to the Recycle Bin. Say undo that to bring it back."


# ---------------------------------------------------------------- the background index
@on_startup
def _index_in_background(ctx):
    if desktop.IS_WINDOWS:
        file_index.start()


def stop_indexing():
    file_index.stop()
