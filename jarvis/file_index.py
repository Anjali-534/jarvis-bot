"""Every file and folder name on this PC, in %LOCALAPPDATA%\\Jarvis\\file_index.db: names only, never contents.

* crawl: all fixed drives, any depth, except the folders in INDEX_EXCLUDE (Windows, Program Files, AppData,
  node_modules, .git, caches...). Your own folders first. It runs in its own low-priority process (index_worker.py),
  rests as long as it works, and waits while you're talking to Jarvis or a search is running.
* live: ReadDirectoryChangesW on your user folders (create / rename / delete show up within a second or two), and
  a nightly pass over everything that only re-lists the folders whose modified time changed.
* search(): "akme pich deck" -> the index's words that are spelled (FTS5 trigram) or sound like each one -> the names
  with those words -> scored by name, type, how recently and often you open it, and where it is. The last 50 searches
  are remembered until something changes.

Other sources, when they're there: Everything (es.exe) for instant whole-disk results, Windows' Recent list (what you
really opened, and when) and the Windows Search index (recently used files). `sources()` says which are active.

OneDrive's online-only files are indexed from their folder listing: nothing is downloaded.
"""
import contextlib
import fnmatch
import json
import logging
import os
import re
import shutil
import sqlite3
import string
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config
from jarvis import actions, names, priority, turns

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2
SKIP_FILES = re.compile(r"^(?:desktop\.ini|thumbs\.db|~\$.*|\.ds_store|ntuser\..*|file_index\.db.*)$|"
                        r"\.(?:tmp|crdownload|part|partial|lnk~)$", re.IGNORECASE)
# Indexed, but ranked below your own files: what builds and package managers write
NOISY = {".next", ".open-next", ".nuxt", "dist", "build", "out", "vendor", "site-packages", "target", "obj", "coverage",
         ".idea", ".vscode", ".expo", "bower_components", ".svn", ".hg", "_internal", ".wrangler", ".terraform",
         ".dart_tool", ".tox", "extensions", "testdata", "gradle"}
HEARD_AS = dict(zip("tdpbkjfvsSC", "dtbpjkvfSss"))  # consonants heard one for the other
LINK = 0x400            # FILE_ATTRIBUTE_REPARSE_POINT
FETCH = 200             # names scored per search
GOOD = 0.75             # a score this high is a real match
SURE = 0.7              # below this, ask before opening it
BUSY_MS = 1500          # how long a turn waits for the index process to finish writing
MAYBE = 0.5             # below this, it isn't what you meant


@dataclass(frozen=True)
class Entry:
    path: str
    mtime: float
    is_dir: bool = False
    size: int = 0
    opened: float = 0.0     # when you last opened it (Windows' Recent list, or through Jarvis)
    opens: int = 0          # how often you opened it through Jarvis
    noisy: bool = False     # build output, dependencies

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def stem(self):
        return self.name if self.is_dir else os.path.splitext(self.name)[0]

    @property
    def ext(self):
        return "" if self.is_dir else os.path.splitext(self.name)[1].lower()


def key(path):
    return os.path.normcase(os.path.normpath(str(path)))


# ---------------------------------------------------------------- what to leave out
def exclusions():
    return [p.strip() for p in re.split(r"[;\n]", config.INDEX_EXCLUDE) if p.strip()]


class Skipper:
    """Which folders aren't indexed: names ("node_modules", "*_cache") or places ("?:\\Windows", "go\\pkg\\mod")."""

    def __init__(self, patterns=None):
        patterns = [p.lower().replace("/", "\\").rstrip("\\") for p in (exclusions() if patterns is None else patterns)]
        plain = [p for p in patterns if "\\" not in p]
        self.exact = {p for p in plain if not re.search(r"[*?\[]", p)}
        self.globs = [re.compile(fnmatch.translate(p)) for p in plain if re.search(r"[*?\[]", p)]
        self.places = [re.compile(fnmatch.translate(p if re.match(r"^[a-z?*]:", p) else "*\\" + p.lstrip("\\")))
                       for p in patterns if "\\" in p]

    def __call__(self, path, name=None):
        name = (name or os.path.basename(path)).lower()
        if name in self.exact or any(g.match(name) for g in self.globs):
            return True
        low = path.lower()
        return any(p.match(low) for p in self.places) or actions.is_system(path)

    def inside(self, path, root):
        """Is anything between root and path (itself included) left out?"""
        parts = os.path.relpath(path, root).split(os.sep)
        at = str(root)
        for part in parts:
            if part in (".", ""):
                continue
            at = os.path.join(at, part)
            if self(at, part):
                return True
        return False


def is_noisy(path):
    return any(part in NOISY for part in path.lower().split(os.sep)[1:])


def listing(path):
    """[(name, is_dir, size, mtime, atime)] of one folder: one directory read, no file is opened (or downloaded).
    Links and junctions are skipped, so no loops. None if the folder can't be read."""
    out = []
    try:
        with os.scandir(path) as items:
            for item in items:
                try:
                    info = item.stat(follow_symlinks=False)
                    is_dir = item.is_dir(follow_symlinks=False)
                    if getattr(info, "st_file_attributes", 0) & LINK and (item.is_symlink() or item.is_junction()):
                        continue
                except OSError:
                    continue
                if is_dir or not SKIP_FILES.search(item.name):
                    out.append((item.name, is_dir, 0 if is_dir else info.st_size, info.st_mtime, info.st_atime))
    except OSError:
        return None
    return out


def is_virtualenv(items):
    """Whatever it's called."""
    return any(name == "pyvenv.cfg" for name, *_ in items)


# ---------------------------------------------------------------- the database
_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS dirs(id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE COLLATE NOCASE, mtime REAL);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, dir INTEGER NOT NULL, name TEXT NOT NULL, is_dir INTEGER,
    ext TEXT, size INTEGER, mtime REAL, atime REAL, noisy INTEGER, bones TEXT);
CREATE INDEX IF NOT EXISTS files_dir ON files(dir);
CREATE INDEX IF NOT EXISTS files_ext ON files(ext, mtime);
CREATE VIRTUAL TABLE IF NOT EXISTS names USING fts5(text, tokenize='trigram', content='', contentless_delete=1);
CREATE INDEX IF NOT EXISTS files_bones ON files(bones) WHERE bones != '';
CREATE TABLE IF NOT EXISTS words(id INTEGER PRIMARY KEY, word TEXT UNIQUE, sound1 TEXT, sound2 TEXT, loose TEXT,
    bones TEXT, noisy INTEGER);
CREATE TABLE IF NOT EXISTS has(word INTEGER, file INTEGER, PRIMARY KEY(word, file)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS words_s1 ON words(sound1);
CREATE INDEX IF NOT EXISTS words_s2 ON words(sound2) WHERE sound2 != '';
CREATE INDEX IF NOT EXISTS words_loose ON words(loose);
CREATE INDEX IF NOT EXISTS words_bones ON words(bones) WHERE bones != '';
CREATE VIRTUAL TABLE IF NOT EXISTS spelling USING fts5(word, tokenize='trigram', content='', contentless_delete=1);
CREATE TABLE IF NOT EXISTS usage(path TEXT PRIMARY KEY COLLATE NOCASE, opened REAL, opens INTEGER) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS picks(said TEXT PRIMARY KEY, value TEXT, times INTEGER) WITHOUT ROWID;
CREATE VIEW IF NOT EXISTS entries AS SELECT files.id, name, rtrim(dirs.path, '\\') || '\\' || name AS path, is_dir, ext, size,
    files.mtime AS modified, atime AS accessed, dirs.path AS parent FROM files JOIN dirs ON dirs.id = files.dir;
"""
_ROW = "SELECT f.name, d.path, f.is_dir, f.size, f.mtime, f.noisy FROM files f JOIN dirs d ON d.id = f.dir"


def _under(path):
    """SQL range for everything below a folder (']' comes right after the backslash)."""
    base = str(path).rstrip("\\/")
    return base + "\\", base + "]"


class Index:
    def __init__(self, path=None):
        self.path = Path(path or config.FILE_INDEX_DB)
        self._local = threading.local()
        self._connections = []
        self._write = threading.RLock()
        self._word_ids = {}         # word -> (id, only in noisy places)
        self._usage, self._usage_at, self._built = None, 0.0, None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._create()
        except sqlite3.DatabaseError:  # damaged (a power cut mid-write): it's only an index, start again
            log.warning("[files] the file index was damaged: starting a new one", exc_info=True)
            self.close()
            for suffix in ("", "-wal", "-shm"):
                Path(str(self.path) + suffix).unlink(missing_ok=True)
            self._create()

    def _create(self):
        db = self.db
        if db.execute("PRAGMA user_version").fetchone()[0] not in (0, SCHEMA_VERSION):
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view') AND name IN "
                                      "('files','dirs','names','words','has','spelling','entries','meta')").fetchall():
                db.execute(f"DROP {'VIEW' if name == 'entries' else 'TABLE'} {name}")
        db.executescript(_SCHEMA)
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        db.commit()

    @property
    def db(self):
        """This thread's connection (searches read while the crawler writes)."""
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=BUSY_MS / 1000 if _state["worker"] else 20, check_same_thread=False)
            self._connections.append(db)
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("PRAGMA synchronous = NORMAL")
            db.execute("PRAGMA cache_size = -12000")
            db.execute("PRAGMA mmap_size = 134217728")
            self._local.db = db
        return db

    def close(self):
        for db in self._connections:
            try:
                db.close()
            except sqlite3.Error:
                pass
        self._connections.clear()
        self._local = threading.local()

    def get(self, name, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (name,)).fetchone()
        return row[0] if row else default

    @contextlib.contextmanager
    def writing(self):
        """One transaction, one writer at a time."""
        try:
            with self._write, self.db as db:
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                    built = db.execute("SELECT value FROM meta WHERE key = 'built'").fetchone()
                    if built != self._built:  # the other process redid the words: these ids are old
                        self._built = built
                        self._word_ids.clear()
                yield db
        except BaseException:
            self._word_ids.clear()  # some of them may have been rolled back
            raise

    def put(self, name, value):
        with self.writing() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (name, str(value)))

    def knows(self, folder):
        return self.db.execute("SELECT 1 FROM dirs WHERE path = ?", (str(folder),)).fetchone() is not None

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM files").fetchone()[0]

    # ------------------------------------------------------------ writing
    def _word_id(self, db, word, noisy):
        """The word's id in the index (added if it's new), or None for machine-made ids nobody says."""
        known = self._word_ids.get(word)
        if known and known[1] <= noisy:
            return known[0]
        if len(word) > 40 or (len(word) >= 12 and re.search(r"\d", word)):
            return None
        sounds = (*names.sound(word), "", "")
        db.execute("INSERT INTO words(word, sound1, sound2, loose, bones, noisy) VALUES(?, ?, ?, ?, ?, ?) "
                   "ON CONFLICT(word) DO UPDATE SET noisy = min(noisy, excluded.noisy)",
                   (word, sounds[0], sounds[1], names.loose(word), "" if word.isdigit() else names.bones(word), noisy))
        word_id, noisy = db.execute("SELECT id, noisy FROM words WHERE word = ?", (word,)).fetchone()
        if known is None and len(word) >= 3 and not word.isdigit() and not db.execute(
                "SELECT 1 FROM spelling WHERE rowid = ?", (word_id,)).fetchone():
            db.execute("INSERT INTO spelling(rowid, word) VALUES(?, ?)", (word_id, word))
        if len(self._word_ids) > 40_000:
            self._word_ids.clear()
        self._word_ids[word] = (word_id, noisy)
        return word_id

    def _index_name(self, db, file_id, words, noisy):
        """The search tables for one name. Returns its bones."""
        whole = "".join(words)
        db.execute("INSERT INTO names(rowid, text) VALUES(?, ?)",
                   (file_id, " ".join(words) + (f" {whole}" if len(words) > 1 else "")))  # "youtube" finds "You Tube"
        for word in set(words):
            word_id = self._word_id(db, word, noisy)
            if word_id is not None:
                db.execute("INSERT OR IGNORE INTO has VALUES(?, ?)", (word_id, file_id))
        return names.bones(whole) if len(words) > 1 and len(whole) <= 40 else ""

    def _insert(self, db, dir_id, item, noisy):
        name, is_dir, size, mtime, atime = item
        stem, ext = names.stem_ext(name, is_dir)
        cursor = db.execute("INSERT INTO files(dir, name, is_dir, ext, size, mtime, atime, noisy) "
                            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)", (dir_id, name, int(is_dir), ext, size, mtime, atime, noisy))
        bones = self._index_name(db, cursor.lastrowid, names.split_name(stem), noisy)
        if bones:
            db.execute("UPDATE files SET bones = ? WHERE id = ?", (bones, cursor.lastrowid))

    def _delete(self, db, ids):
        for file_id in ids:
            row = db.execute("SELECT name, is_dir FROM files WHERE id = ?", (file_id,)).fetchone()
            for word in set(names.split_name(names.stem_ext(*row)[0])) if row else ():
                db.execute("DELETE FROM has WHERE word = (SELECT id FROM words WHERE word = ?) AND file = ?",
                           (word, file_id))
            db.execute("DELETE FROM names WHERE rowid = ?", (file_id,))
            db.execute("DELETE FROM files WHERE id = ?", (file_id,))

    def rebuild_words(self, stop=None):
        """The matcher changed: redo the search tables from the names already here, without a new crawl."""
        with self.writing() as db:
            self._word_ids.clear()
            for table in ("names", "words", "has", "spelling"):
                db.execute(f"DROP TABLE {table}")
            db.execute("DROP INDEX files_bones")
            for statement in _SCHEMA.split(";\n"):
                db.execute(statement)
            for file_id, name, is_dir, noisy in db.execute("SELECT id, name, is_dir, noisy FROM files").fetchall():
                if stop is not None and stop.is_set():
                    raise InterruptedError
                bones = self._index_name(db, file_id, names.split_name(names.stem_ext(name, is_dir)[0]), noisy)
                db.execute("UPDATE files SET bones = ? WHERE id = ?", (bones, file_id))
            db.execute("INSERT OR REPLACE INTO meta VALUES('built', ?)", (str(time.time()),))
        self.put("matcher", names.VERSION)
        changed()

    def _forget_tree(self, db, path):
        """Everything below a folder (the folder's own row belongs to its parent)."""
        low, high = _under(path)
        for (dir_id,) in db.execute("SELECT id FROM dirs WHERE path = ? OR (path > ? AND path < ?)",
                                    (str(path), low, high)).fetchall():
            self._delete(db, [i for i, in db.execute("SELECT id FROM files WHERE dir = ?", (dir_id,)).fetchall()])
            db.execute("DELETE FROM dirs WHERE id = ?", (dir_id,))

    def store(self, path, mtime, items, skip):
        """Make the index match one folder's listing. Returns the subfolders to visit."""
        path = str(path)
        kept = [i for i in items if not (i[1] and skip(os.path.join(path, i[0]), i[0]))]
        with self.writing() as db:
            row = db.execute("SELECT id FROM dirs WHERE path = ?", (path,)).fetchone()
            dir_id = row[0] if row else db.execute("INSERT INTO dirs(path) VALUES(?)", (path,)).lastrowid
            have = {} if row is None else {(name, bool(d)): (i, m, s) for i, name, d, m, s in db.execute(
                "SELECT id, name, is_dir, mtime, size FROM files WHERE dir = ?", (dir_id,))}
            noisy, news = int(is_noisy(path)), False
            for item in kept:
                old = have.pop((item[0], item[1]), None)
                if old is None:
                    news = True
                    self._insert(db, dir_id, item, int(noisy or (item[1] and item[0].lower() in NOISY)))
                elif old[1:] != (item[3], item[2]):
                    db.execute("UPDATE files SET mtime = ?, size = ?, atime = ? WHERE id = ?",
                               (item[3], item[2], item[4], old[0]))
            for (name, is_dir), (file_id, *_) in have.items():  # gone (or renamed)
                if is_dir:
                    self._forget_tree(db, os.path.join(path, name))
                self._delete(db, [file_id])
            db.execute("UPDATE dirs SET mtime = ? WHERE id = ?", (mtime, dir_id))
        if (news or have) and not noisy:
            changed()
        return [os.path.join(path, i[0]) for i in kept if i[1]]

    def visit(self, path, skip, full=False):
        """Bring one folder up to date; only re-lists it if its modified time changed. Returns its subfolders."""
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            self.remove(path)
            return []
        row = self.db.execute("SELECT id, mtime FROM dirs WHERE path = ?", (str(path),)).fetchone()
        if row and row[1] == mtime and not full:
            return [os.path.join(str(path), n) for n, in
                    self.db.execute("SELECT name FROM files WHERE dir = ? AND is_dir = 1", (row[0],))]
        items = listing(path)
        if items and is_virtualenv(items):
            self.remove(path)
            return []
        return self.store(path, mtime, items, skip) if items is not None else []

    def scan(self, roots, full=False, rest=None, report=None, stop=None, skip=None):
        """Walk every root, any depth. rest(seconds worked): pause between folders; report(0..1): progress."""
        skip = skip or Skipper()
        roots = [(Path(r), w) for r, w in (r if isinstance(r, tuple) else (r, 1.0) for r in roots)]
        total, done, seen = sum(w for _, w in roots) or 1.0, 0.0, set()
        for root, weight in roots:
            stack = [(str(root), weight)]
            while stack:
                if stop is not None and stop.is_set():
                    return False
                path, share = stack.pop()
                if key(path) in seen:
                    done += share
                    continue
                seen.add(key(path))
                started = time.monotonic()
                children = self.visit(path, skip, full)
                part = share / (len(children) + 1)
                done += part
                stack += [(child, part) for child in reversed(children)]
                if report:
                    report(min(done / total, 0.999))
                if rest:
                    rest(time.monotonic() - started)
        return True

    # ------------------------------------------------------------ small changes
    def refresh(self, folder, skip=None):
        """One folder changed: update it, and crawl any folder that's new in it."""
        skip = skip or Skipper()
        folder = str(folder)
        known = {p.lower() for p, in self.db.execute("SELECT path FROM dirs WHERE path > ? AND path < ?",
                                                     _under(folder))}
        items = listing(folder)
        if items is None:
            if not os.path.isdir(folder):
                self.remove(folder)
            return
        if is_virtualenv(items):
            self.remove(folder)
            return
        try:
            mtime = os.stat(folder).st_mtime
        except OSError:
            return
        new = [c for c in self.store(folder, mtime, items, skip) if c.lower() not in known]
        if new:
            self.scan(new, skip=skip)

    def add(self, path):
        """Something was just made or moved here."""
        path = Path(path)
        if self.db.execute("SELECT 1 FROM dirs WHERE path = ?", (str(path.parent),)).fetchone():
            self.refresh(path.parent)
            return
        try:  # its folder isn't indexed yet: add just this
            info = path.stat()
        except OSError:
            return
        with self.writing() as db:
            dir_id = db.execute("INSERT INTO dirs(path) VALUES(?)", (str(path.parent),)).lastrowid
            self._insert(db, dir_id, (path.name, path.is_dir(), info.st_size, info.st_mtime,
                                       info.st_atime), int(is_noisy(str(path.parent))))
        changed()

    def remove(self, path, news=True):
        path = str(path)
        parent, name = os.path.split(path.rstrip("\\/"))
        with self.writing() as db:
            self._forget_tree(db, path)
            row = db.execute("SELECT id FROM dirs WHERE path = ?", (parent,)).fetchone()
            if row:
                self._delete(db, [i for i, in db.execute(
                    "SELECT id FROM files WHERE dir = ? AND name = ? COLLATE NOCASE", (row[0], name)).fetchall()])
        if news and not is_noisy(path):
            changed()

    def drop_excluded(self, skip):
        """The exclusions changed: forget the folders that are now left out."""
        gone = [os.path.join(parent, name) for parent, name in self.db.execute(
            "SELECT d.path, f.name FROM files f JOIN dirs d ON d.id = f.dir WHERE f.is_dir = 1").fetchall()
            if skip(os.path.join(parent, name), name)]
        for path in gone:
            self.remove(path)
        return len(gone)

    # ------------------------------------------------------------ what you open
    def usage(self):
        if self._usage is None or time.monotonic() - self._usage_at > 60:  # the other process adds to it too
            self._usage_at = time.monotonic()
            self._usage = {key(p): (opened or 0.0, opens or 0) for p, opened, opens in
                           self.db.execute("SELECT path, opened, opens FROM usage")}
        return self._usage

    def note_opened(self, path, when=None, by_jarvis=True):
        """You opened it: recently used and often used things come first."""
        opened, opens = self.usage().get(key(path), (0.0, 0))
        opened, opens = max(opened, when or time.time()), opens + int(by_jarvis)
        with self.writing() as db:
            db.execute("INSERT INTO usage VALUES(?, ?, ?) ON CONFLICT(path) DO UPDATE SET "
                       "opened = max(opened, excluded.opened), opens = opens + ?",
                       (str(path), opened, opens, int(by_jarvis)))
        self._usage[key(path)] = (opened, opens)
        forget_searches()

    def picked(self, said, value=None):
        """What you chose last time you said this ("app", or a path); with a value: remember it."""
        said = " ".join(names.parse(said).words)
        if value is not None:
            try:
                with self.writing() as db:
                    db.execute("INSERT INTO picks VALUES(?, ?, 1) ON CONFLICT(said) DO UPDATE SET value = excluded.value, "
                               "times = times + 1", (said, str(value)))
            except sqlite3.OperationalError:  # the index process is writing: not worth failing the turn for
                log.info("[files] couldn't remember that choice now")
            forget_searches()
        row = self.db.execute("SELECT value FROM picks WHERE said = ?", (said,)).fetchone()
        return row[0] if row else None

    # ------------------------------------------------------------ searching
    def similar_words(self, said, limit=24, wide=False):
        """{word in the index: 0..1}: the same, starting with it, sounding or spelled like it.
        wide: look for typos even when something else is close ("best" may have been "test")."""
        found = {said, *names.SYNONYMS.get(said, ())}
        if said in names.MAYBE_NUMBER:
            found.add(names.MAYBE_NUMBER[said])

        def look(where, *values, order="noisy, length(word)", most=16):
            found.update(w for w, in self.db.execute(f"SELECT word FROM words WHERE {where} ORDER BY {order} LIMIT {most}",
                                                     values))

        if said.isdigit() and len(said) < 3 or len(said) < 2:
            return {w: 1.0 if w == said else 0.9 for w in found}
        look("word >= ? AND word < ?", said, said + "\uffff")
        if not said.isdigit():
            if len(said) >= 5:  # "balance" -> bal
                look(f"word IN ({','.join('?' * (len(said) - 3))})", *(said[:n] for n in range(3, len(said))))
            close = f"noisy, abs(length(word) - {len(said)})"
            look("loose = ?", names.loose(said))
            if len(said) == 2:
                look("length(word) = 3 AND word LIKE ?", f"_{said}")
            else:
                for code in names.sound(said):
                    look("sound1 = ?", code, order=close)
                    look("sound2 = ? AND sound2 != ''", code, order=close)
                self._look_bones(names.bones(said), look, close)
        fts = "id IN (SELECT rowid FROM spelling WHERE spelling MATCH ?{})"
        if len(said) >= 4 and not said.isdigit():
            look(fts.format(""), f'"{said}"')  # "tracker" in acmetracker
        scored = {w: names.similarity(said, w) for w in found}
        if len(said) >= 4 and not said.isdigit() and (wide or not any(
                s >= 0.85 and (w != said or self._files_with(w)) for w, s in scored.items())):  # nothing close: a typo?
            grams = " OR ".join(f'"{said[i:i + 3]}"' for i in range(len(said) - 2))
            look(fts.format(" ORDER BY rank LIMIT 25"), grams)
            scored = {w: names.similarity(said, w) for w in found}
        best = sorted((w for w, s in scored.items() if s >= 0.6), key=lambda w: -scored[w])[:limit]
        return {w: scored[w] for w in best}

    @staticmethod
    def _look_bones(bones, look, close):
        """Words with the same consonants, or one more, one less or one different."""
        if len(bones) < 2:
            return
        same = {bones, bones.replace("j", "s"), *(bones[:i] + "s" + bones[i + 1:] for i, c in enumerate(bones) if c == "j"),
                *(bones[:i] + HEARD_AS[c] + bones[i + 1:] for i, c in enumerate(bones) if c in HEARD_AS)}
        if len(bones) >= 5:
            same |= {bones[:i] + bones[i + 1:] for i in range(len(bones))}
        look(f"bones IN ({','.join('?' * len(same))}) AND bones != ''", *same, order=close, most=24)
        if len(bones) >= 4:
            start = bones[:(len(bones) + 1) // 2]
            look("bones >= ? AND bones < ? AND bones != '' AND abs(length(bones) - ?) <= 1", start, start + "\uffff",
                 len(bones), order=close, most=24)

    def near(self, query, wide=False):
        """The index's words that match each word said, and each run of words said ("book bank" -> bookbank)."""
        words = [{w: s for w, s in self.similar_words(word, wide=wide).items() if s >= 0.9 or i not in query.soft}
                 for i, word in enumerate(query.words)]
        together = {span: text for span, text in names.spans(query).items() if len(text) >= 5}
        marks = ",".join("?" * len(together))
        real = [w for w, in self.db.execute(
            f"SELECT word FROM words WHERE word IN ({marks}) UNION SELECT word FROM words WHERE loose IN ({marks}) UNION "
            f"SELECT word FROM words WHERE bones IN ({marks}) AND bones != '' LIMIT 200",
            [*together.values(), *map(names.loose, together.values()), *map(names.bones, together.values())])
            if len(w) >= 5] if together else []
        joined = {span: {w: s for w in real if len(w) > max(map(len, query.words[slice(*span)]))
                         and (s := names.similarity(text, w)) >= 0.8} for span, text in together.items()}
        return names.Near(words, joined)

    def _files_with(self, word):
        return [f for f, in self.db.execute("SELECT file FROM has WHERE word = (SELECT id FROM words WHERE word = ?)",
                                            (word,))]

    def _points(self, query, near):
        """{file id: how much of what you said its name has} (a first estimate, to fetch only the best)."""
        points, total = {}, 0.0
        for i, word in enumerate(query.words):
            alike = dict(near.words[i])
            for (a, b), found in near.joined.items():
                if a <= i < b:
                    alike.update({w: max(s, alike.get(w, 0.0)) for w, s in found.items()})
            weight = 0.4 if i in query.soft else 0.6 if len(word) < 3 or word.isdigit() else 1.0
            total += 0.0 if i in query.soft else weight
            files = {}
            if len(word) >= 5 and max(alike.values(), default=0.0) < names.INSIDE:  # "youtube" -> You Tube
                for cut in range(2, len(word) - 1):
                    first = self._files_with(word[:cut])
                    if first:
                        files.update(dict.fromkeys(set(first) & set(self._files_with(word[cut:])), names.INSIDE))
            for real, score in sorted(alike.items(), key=lambda kv: kv[1]):  # the best one last
                files.update(dict.fromkeys(self._files_with(real), score))
            for file_id, score in files.items():
                points[file_id] = points.get(file_id, 0.0) + weight * score
        whole = names.bones("".join(query.hard))
        if len(whole) >= 4:
            for file_id, in self.db.execute("SELECT id FROM files WHERE bones = ? AND bones != '' LIMIT 100", (whole,)):
                points[file_id] = max(points.get(file_id, 0.0), 0.85 * total)
        return points, total or 0.4

    def _rows(self, query, where, value, within, limit):
        order, values = [], [value]
        if within:
            where += " AND (d.path = ? OR (d.path > ? AND d.path < ?))"
            values += [str(within), *_under(within)]
        if query.exts:
            order.append(f"f.ext IN ({','.join('?' * len(query.exts))}) DESC")
            values += sorted(query.exts)
        if query.folder:
            order.append("f.is_dir DESC")
        order += ["f.noisy", "length(f.name)", "f.mtime DESC"]
        return self.db.execute(f"{_ROW} WHERE {where} ORDER BY {', '.join(order)} LIMIT {limit}", values).fetchall()

    def _entry(self, row):
        name, parent, is_dir, size, mtime, noisy = row
        path = os.path.join(parent, name)
        opened, opens = self.usage().get(key(path), (0.0, 0))
        return Entry(path, mtime, bool(is_dir), size or 0, opened, opens, bool(noisy))

    def candidates(self, query, within=None, wide=False):
        """Entries worth scoring for a parsed query."""
        if not query.hard and query.exts and set(query.words) == set(query.type_words):  # "my latest pdf"
            marks = ",".join("?" * len(query.exts))
            rows = self.db.execute(f"{_ROW} WHERE f.ext IN ({marks}) AND f.noisy = 0 ORDER BY f.mtime DESC LIMIT 60",
                                   sorted(query.exts))
            return [self._entry(r) for r in rows]
        query.near = self.near(query, wide)
        points, total = self._points(query, query.near)
        levels = {}
        for file_id, score in points.items():
            levels.setdefault(round(score / total, 1), []).append(file_id)
        rows = []
        for level in sorted(levels, reverse=True):
            if level < 0.5 or len(rows) >= FETCH:
                break
            rows += self._rows(query, "f.id IN (SELECT value FROM json_each(?))", json.dumps(levels[level]), within,
                               FETCH - len(rows))
        if not rows and any(len(w) >= 3 for w in query.words):  # part of a name, across its words
            match = " OR ".join(f'"{w}"' for w in {*query.words, "".join(query.words)} if len(w) >= 3)
            rows = self._rows(query, "f.id IN (SELECT rowid FROM names WHERE names MATCH ?)", match, within, FETCH)
        return [self._entry(r) for r in rows]


# ---------------------------------------------------------------- ranking
_home = {"key": None, "roots": ()}


def _user_roots():
    from jarvis.skills import files

    stamp = id(files.known_folders)
    if _home["key"] != stamp:
        _home.update(key=stamp, roots=tuple(key(p) for p in [*files.known_folders().values(), Path.home()]))
    return _home["roots"]


def _depth(path):
    """(is it yours, how many folders down from Desktop / Documents / the drive)."""
    low = key(path)
    inside = [r for r in _user_roots() if low == r or low.startswith(r + os.sep)]
    if inside:
        return True, low[len(max(inside, key=len)):].count(os.sep) - 1
    return False, low.count(os.sep) - 1


def score(query, entry, now=None, joined=None, picked=None):
    """How well an entry answers the query, about 0..1.3, or None. Exact name > every word > fuzzy; then what you
    use, then how close to the surface it is, with your own folders before the rest."""
    now = now or time.time()
    if not query.hard and query.exts and set(query.words) == set(query.type_words):
        if entry.ext not in query.exts:
            return None
        base, in_name = 0.6, False
    else:
        name_words = names.split_name(entry.stem)
        of_said, of_name = names.compare(query, name_words, joined)
        if of_said < (0.7 if len(query.hard or query.words) == 1 else 0.58):
            return None
        base = 0.7 * of_said + 0.2 * of_name * of_said
        in_name = bool(set(query.type_words) & {w.rstrip("s") for w in name_words} | set(query.type_words) & set(name_words))
        if names.is_exact(query, name_words):
            base += 0.17 if names.compact(name_words) == names.compact(query.words) else 0.15
        elif of_said >= 0.999:
            base += 0.08
        elif of_name >= 0.95 and len(name_words) > 1:  # the whole name was said, and a word that was misheard
            base += 0.1
    if query.folder:
        base += 0.12 if entry.is_dir else -0.2
    if query.exts and not (query.folder and entry.is_dir):
        base += 0.12 if entry.ext in query.exts else 0.0 if in_name else -0.08 if entry.is_dir else -0.15
    elif query.file and entry.is_dir:
        base -= 0.12
    if query.app:
        base += 0.12 if entry.ext in (".exe", ".lnk") else -0.2
    used = max(entry.opened, min(entry.mtime, now))
    days = (now - used) / 86400
    base += 0.06 if days < 7 else 0.03 if days < 60 else 0.0
    base += 0.02 if entry.opened and now - entry.opened < 30 * 86400 else 0.0
    base += min(0.08, 0.025 * entry.opens)
    if picked and key(picked) == key(entry.path):  # you chose this one last time
        base += 0.15
    yours, depth = _depth(entry.path)
    base -= min(0.06, 0.012 * max(0, depth))
    base += 0.03 if yours else 0.0
    if entry.is_dir and os.path.basename(os.path.dirname(entry.path)).lower() == entry.name.lower():
        base -= 0.06  # jarvis\\jarvis: the outer one
    if entry.noisy:
        base -= 0.2
    if entry.name.startswith("."):
        base -= 0.1
    return round(base, 4)


def _until_stopped(entries):
    """The entries one by one; ends the search (turns.Cancelled) if the user stopped this turn."""
    for entry in entries:
        turns.check()
        yield entry


def rank(said, entries, now=None, picked=None):
    query = said if isinstance(said, names.Query) else names.parse(said)
    if not query.words:
        return []
    joined = names.spans(query)
    scored = [(s, e) for s, e in ((score(query, e, now, joined, picked), e) for e in _until_stopped(entries))
              if s is not None]
    scored.sort(key=lambda pair: (-pair[0], -max(pair[1].mtime, pair[1].opened)))
    return scored


# ---------------------------------------------------------------- the last 50 searches
_searches = OrderedDict()   # (what was said, where) -> (when, the changes counter then, results)
REMEMBERED = 50


def forget_searches():
    _searches.clear()


def changed():
    """A name appeared or went: earlier results may be wrong now."""
    _set("changes", _see("changes") + 1)


def _remembered(where):
    """The results of the same search a moment ago, if nothing changed since (while the first crawl still finds new
    names all the time: for a minute) and the best ones are still there."""
    when, changes, ranked = _searches.get(where, (0.0, -1, ()))
    good_for = 600 if changes == _see("changes") else 60 if _see("phase") else 0
    if not ranked or time.monotonic() - when > good_for:
        return None
    if not all(os.path.lexists(e.path) for _, e in ranked[:3]):
        return None
    _searches.move_to_end(where)
    return list(ranked)


@contextlib.contextmanager
def _searching():
    """The crawler waits, and this thread goes first: a busy PC would make a 0.1 s search take over a second."""
    before = _see("hold")
    hold(5)
    try:
        with priority.ahead(priority.HIGHEST):
            yield
    finally:
        _set("hold", max(before, time.monotonic()))


def search(said, within=None, now=None):
    """[(score, Entry)], best first."""
    query = names.parse(said)
    if not query.words:
        return []
    where = (" ".join(str(said).lower().split()), str(within or ""), str(config.FILE_INDEX_DB))
    with _searching():
        ranked = _remembered(where) if now is None else None
        if ranked is None:
            ensure()
            changes = _see("changes")
            ranked = _search(query, said, within, now)
            if now is None and ranked and ranked[0][0] >= GOOD:  # a weak or empty result is worth another look
                _searches[where] = (time.monotonic(), changes, tuple(ranked))
                while len(_searches) > REMEMBERED:
                    _searches.popitem(last=False)
        return ranked


def _search(query, said, within, now):
    index = get()
    turns.check()
    found = index.candidates(query, within)
    turns.check()
    if es_path():
        have = {key(e.path) for e in found}
        more = [e for e in everything(query) if key(e.path) not in have
                and (not within or key(e.path).startswith(key(within) + os.sep))]
        if query.near:
            for entry in more:
                query.near.learn(query, names.split_name(entry.stem))
        found += more
    picked = index.picked(said)
    ranked = rank(query, found, now, picked)
    if query.hard and (not ranked or ranked[0][0] < GOOD):  # nothing convincing: one of the words may be misheard
        more = rank(query, index.candidates(query, within, wide=True), now, picked)
        ranked = max(ranked, more, key=lambda r: r[0][0] if r else 0.0)
    return _still_there(index, [pair for pair in ranked if pair[0] >= MAYBE])


def _still_there(index, ranked, check=6):
    """Drop top results that were deleted since the last look (another drive, a missed change)."""
    kept = []
    for pair in ranked:
        if len(kept) >= check:
            kept.append(pair)
        elif os.path.lexists(pair[1].path):
            kept.append(pair)
        else:
            try:
                index.remove(pair[1].path, news=False)  # no other search loses anything
            except sqlite3.OperationalError:  # the crawler is writing: the watcher or the nightly check drops it
                log.debug("couldn't drop %s now", pair[1].path)
    return kept


# ---------------------------------------------------------------- Everything (voidtools), if installed
_es = {"path": None, "checked": 0.0, "ok": False}


def es_path():
    """es.exe, if Everything is installed and running. Looked for at most every 10 minutes."""
    if time.monotonic() - _es["checked"] < 600 and _es["checked"]:
        return _es["path"] if _es["ok"] else None
    _es["checked"] = time.monotonic()
    places = [shutil.which("es"), shutil.which("es.exe")]
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            places += [os.path.join(base, "Everything", "es.exe"), os.path.join(base, "Microsoft", "WinGet", "Links", "es.exe")]
    _es["path"] = next((p for p in places if p and os.path.isfile(p)), None)
    _es["ok"] = bool(_es["path"]) and _run_es(_es["path"], ["-n", "1", "windows"]) is not None
    return _es["path"] if _es["ok"] else None


def _run_es(exe, args):
    """The paths es.exe prints, or None if Everything isn't running."""
    try:
        done = subprocess.run([exe, *args], capture_output=True, timeout=3, creationflags=getattr(
            subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace").splitlines() if done.returncode == 0 else None


def everything(query, limit=150):
    """Whole-disk matches from Everything for the words said and the ones that sound like them."""
    exe = es_path()
    if not exe:
        return []
    parts = []
    for word in query.hard or query.words:
        near = [w for w in get().similar_words(word, 5) if len(w) >= 2] or [word]
        parts.append("<" + "|".join(near) + ">")
    skip, found = Skipper(), []
    for path in _run_es(exe, ["-n", str(limit), "-sort", "dm", *parts]) or []:
        drive = os.path.splitdrive(path)[0] + "\\"
        if skip.inside(path, drive) or SKIP_FILES.search(os.path.basename(path)):
            continue
        try:
            info = os.stat(path)
        except OSError:
            continue
        opened, opens = get().usage().get(key(path), (0.0, 0))
        found.append(Entry(path, info.st_mtime, os.path.isdir(path), info.st_size, opened, opens, is_noisy(path)))
    return found


# ---------------------------------------------------------------- what you opened lately (Windows keeps this)
def recent_items(since=0.0):
    """[(path, when)] from Windows' Recent list: what you opened in any app."""
    folder = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Recent"
    out = []
    try:
        import pythoncom
        from win32com.shell import shell

        links = [(e.path, e.stat().st_mtime) for e in os.scandir(folder) if e.name.lower().endswith(".lnk")]
        for path, when in links:
            if when <= since:
                continue
            try:
                link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                                  shell.IID_IShellLink)
                link.QueryInterface(pythoncom.IID_IPersistFile).Load(path)
                target = link.GetPath(0)[0]
            except pythoncom.com_error:
                continue
            if target and re.match(r"^[A-Za-z]:\\", target):
                out.append((target, when))
    except (ImportError, OSError):
        log.debug("no Recent list", exc_info=True)
    return out


def windows_search_recent(days=14, limit=200):
    """[(path, when)] the Windows Search index says were used lately; None if it's off. Slow: background only."""
    try:
        import win32com.client

        db = win32com.client.Dispatch("ADODB.Connection")
        db.CommandTimeout = 60
        db.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
        since = datetime.fromtimestamp(time.time() - days * 86400)
        rows = db.Execute(f"SELECT TOP {limit} System.ItemPathDisplay, System.DateAccessed FROM SystemIndex WHERE "
                          f"SCOPE='file:' AND System.DateAccessed > '{since:%Y-%m-%d}' ORDER BY System.DateAccessed DESC")
        rows = rows[0] if isinstance(rows, tuple) else rows
        out = []
        while not rows.EOF:
            path, when = rows.Fields.Item(0).Value, rows.Fields.Item(1).Value
            if path and when and re.match(r"^[A-Za-z]:\\", path):
                out.append((path, when.timestamp()))
            rows.MoveNext()
        db.Close()
        return out
    except Exception:  # the service is off, or its provider isn't there
        log.debug("Windows Search isn't available", exc_info=True)
        return None


def learn_recent(index, windows_search=True):
    """Fold what Windows knows about recently used files into the ranking."""
    since = float(index.get("recent_seen", 0) or 0)
    items = recent_items(since)
    skip = Skipper()
    for path, when in items:
        if not actions.is_system(path):
            index.note_opened(path, when, by_jarvis=False)
    if items:
        index.put("recent_seen", max(w for _, w in items))
    found = windows_search_recent() if windows_search else None
    index.put("windows_search", "" if found is None else len(found))
    for path, when in found or []:
        name = os.path.basename(path)
        if name.startswith(".") or skip.inside(path, os.path.splitdrive(path)[0] + "\\"):
            continue
        index.note_opened(path, when, by_jarvis=False)
    return len(items), found


# ---------------------------------------------------------------- the one index, and the background work
USE_WORKER = os.name == "nt"
_state = {"index": None, "phase": "", "progress": 0.0, "hold": 0.0, "changes": 0, "watching": 0, "thread": None,
          "watcher": None, "logged": -1, "worker": None, "shared": None, "roots": None}
_lock = threading.Lock()
_stop = threading.Event()


def _see(name):
    """hold, phase, progress, changes or watching: shared with the index process if there is one."""
    shared = _state["shared"]
    return _state[name] if shared is None else shared[name]


def _set(name, value):
    shared = _state["shared"]
    if shared is None:
        _state[name] = value
    else:
        shared[name] = value


def get():
    with _lock:
        index = _state["index"]
        if index is None or index.path != Path(config.FILE_INDEX_DB):
            if index is not None:
                index.close()
            index = _state["index"] = Index()
        return index


def reset():
    """Close the index (tests, "reset everything")."""
    stop()
    with _lock:
        if _state["index"] is not None:
            _state["index"].close()
        _state.update(index=None, phase="", progress=0.0, hold=0.0, logged=-1)
    forget_searches()
    _stop.clear()
    _home["key"] = None


def ready():
    return bool(get().get("crawled"))


def running():
    worker, thread = _state["worker"], _state["thread"]
    return worker is not None and worker.running() or thread is not None and thread.is_alive()


def ensure():
    """No index and nothing building one (a script, a test): look through your own folders now."""
    if running() or ready() or get().get("quick"):
        return
    from jarvis.skills import files

    get().scan(files.index_roots())
    get().put("quick", time.time())


def hold(seconds=8.0):
    """You're using Jarvis: the crawler waits this long."""
    _set("hold", max(_see("hold"), time.monotonic() + seconds))


def _turn_hook(event, ctx, value):
    if event == "begin":
        hold(120.0)
    else:
        _set("hold", time.monotonic() + 6.0)


def _mark_hook(name):
    """You said "Hey Jarvis" or started talking: the turn itself comes once it's understood."""
    if name in ("wake", "speech"):
        hold(15.0)


def held():
    return time.monotonic() < _see("hold")


def _rest(worked):
    """Between folders: rest as long as we worked, and wait while you're using Jarvis."""
    _stop.wait(min(0.5, worked))
    while held() and not _stop.is_set():
        _stop.wait(0.25)


def fixed_drives():
    if os.name != "nt":
        return []
    import ctypes

    kind = ctypes.windll.kernel32.GetDriveTypeW
    return [Path(f"{letter}:\\") for letter in string.ascii_uppercase if kind(f"{letter}:\\") == 3]  # DRIVE_FIXED


def _my_folders():
    if _state["roots"] is not None:  # the index process: Jarvis passed them on
        return [Path(p) for p in _state["roots"]]
    from jarvis.skills import files

    return files.index_roots()


def crawl_roots():
    """[(folder, share of the progress bar)]: your folders first, then the rest of your profile, then the drives."""
    mine = _my_folders()
    roots = [(p, 0.5 / len(mine)) for p in mine]
    home = Path.home()
    if home.is_dir():
        roots.append((home, 0.2))
    drives = fixed_drives()
    return roots + [(d, 0.3 / len(drives)) for d in drives]


def progress_note(hinglish=False):
    """'Indexing your files… 40%', or '' when it's done."""
    if _see("phase") != "crawl":
        return ""
    percent = int(_see("progress") * 100)
    return f"Files index ho rahi hain… {percent}%" if hinglish else f"Indexing your files… {percent}%"


def _report(fraction):
    _set("progress", max(_see("progress"), fraction))
    step = int(_see("progress") * 10)
    if step != _state["logged"]:
        _state["logged"] = step
        log.info("[files] %s", progress_note() or f"checking for changes… {step * 10}%")


def crawl(rest=_rest, full=False):
    """The whole PC. The first time every folder is listed; later only the changed ones. Resumes if interrupted."""
    index = get()
    first = not index.get("crawled")
    skip = Skipper()
    now_excluded = ";".join(sorted(p.lower() for p in exclusions()))
    before = index.get("excluded")
    if before is not None and before != now_excluded:
        log.info("[files] the exclusions changed: %d folders dropped", index.drop_excluded(skip))
        full = True  # folders that are no longer left out: list everything again
    _state["logged"] = -1
    _set("progress", 0.0)
    _set("phase", "crawl" if first else "rescan")
    started = time.monotonic()
    try:
        if index.count() and index.get("matcher") != str(names.VERSION):
            index.rebuild_words(stop=_stop)
        index.put("matcher", names.VERSION)
        done = index.scan(crawl_roots(), full=full, rest=rest, report=_report, stop=_stop, skip=skip)
        if done:
            index.put("excluded", now_excluded)
            if first:
                index.put("crawl_seconds", round(time.monotonic() - started))
            index.put("crawled", time.time())
            log.info("[files] %s: %d names in %.0f s", "indexed the whole PC" if first else "up to date",
                     index.count(), time.monotonic() - started)
        return done
    finally:
        _set("phase", "")


def nightly_due(last, now=None):
    """Once a day: at night (1-6 am) if the PC is on, otherwise as soon as a day has passed."""
    now = now or datetime.now()
    hours = (now.timestamp() - float(last or 0)) / 3600
    return hours >= 24 or (hours >= 12 and 1 <= now.hour < 6)


def _low_priority():
    """Below normal, not idle: an idle thread holding Python's lock would make the voice loop stutter."""
    priority.set_thread(priority.BELOW_NORMAL)


def _background():
    try:
        import pythoncom

        pythoncom.CoInitialize()
    except ImportError:
        pass
    if _state["shared"] is None:
        _low_priority()
    _stop.wait(5)  # let Jarvis start first
    recent_at = 0.0
    while not _stop.is_set():
        try:
            _rest(0.0)  # not while you're talking to Jarvis
            if time.monotonic() - recent_at > 1800 or not recent_at:
                learn_recent(get(), windows_search=ready())
                recent_at = time.monotonic()
            if nightly_due(get().get("crawled")):
                crawl()
                log.info("[files] sources: %s", "; ".join(sources()))
        except Exception:
            log.exception("[files] the file index hit a problem")
        _stop.wait(300)


def start():
    """Index in the background and keep it live."""
    from jarvis import router, timing

    if running():
        return
    _stop.clear()
    if _turn_hook not in router.TURN_HOOKS:
        router.TURN_HOOKS.append(_turn_hook)
    if _mark_hook not in timing.MARK_HOOKS:
        timing.MARK_HOOKS.append(_mark_hook)
    if USE_WORKER and _start_worker():
        threading.Thread(target=_warm_up, name="file-index-warm", daemon=True).start()
        return
    _state["watcher"] = Watcher()
    _state["watcher"].start()
    _state["thread"] = threading.Thread(target=_background, name="file-index", daemon=True)
    _state["thread"].start()


def _start_worker():
    from jarvis import index_worker

    try:
        get()  # makes (or repairs) the index file before two processes use it
        worker = index_worker.Worker(_my_folders())
        worker.start()
    except Exception:
        log.exception("[files] couldn't start the index process: indexing inside Jarvis instead")
        return False
    _state.update(worker=worker, shared=worker.shared)
    get().db.execute(f"PRAGMA busy_timeout = {BUSY_MS}")  # this thread's connection is older than the worker
    return True


def _warm_up():
    """Read the index into memory, so the first search is as quick as the rest."""
    try:
        _user_roots()
        for said in ("project folder", "resume pdf"):
            _search(names.parse(said), said, None, None)
    except Exception:
        log.debug("warm-up failed", exc_info=True)


def work(shared, roots, ended):
    """The index process: crawl and watch until Jarvis ends."""
    _state.update(shared=shared, roots=roots)
    _state["watcher"] = Watcher()
    _state["watcher"].start()
    _state["thread"] = threading.Thread(target=_background, name="file-index", daemon=True)
    _state["thread"].start()
    ended.wait()
    stop()


def stop():
    _stop.set()
    worker, _state["worker"] = _state["worker"], None
    if worker is not None:
        worker.stop()
        _state["shared"] = None
        return
    for name in ("thread", "watcher"):
        thread, _state[name] = _state[name], None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(3)


def sources():
    """Which ones are in use, for the log and Settings."""
    index, out = get(), []
    out.append(f"own index ({index.count():,} names" + ("" if ready() else ", still building") + ")")
    out.append("Everything" if es_path() else "Everything: not installed")
    out.append(f"Windows Recent list ({len(index.usage()):,} files used)")
    found = index.get("windows_search")
    out.append("Windows Search" if found else "Windows Search: not used yet" if found is None else "Windows Search: off")
    out.append("live watching" if _see("watching") else "not watching")
    return out


# ---------------------------------------------------------------- live changes
def watch_roots():
    """[(folder, with subfolders?)]: everything of yours except AppData and the other left-out folders."""
    skip, home = Skipper(), Path.home()
    folders = [Path(p) for p in _my_folders()]
    items = listing(home) or []
    folders += [home / name for name, is_dir, *_ in items if is_dir and not skip(str(home / name), name)
                and not name.startswith(".")]
    kept = []
    for folder in sorted(folders, key=lambda p: len(str(p))):  # a folder inside another is already covered
        if not any(key(folder) == key(k) or key(folder).startswith(key(k) + os.sep) for k, _ in kept):
            kept.append((folder, True))
    return kept[:60] + [(home, False)]


class Watcher(threading.Thread):
    """ReadDirectoryChangesW on your folders: changed folders are re-listed a second later, together."""
    FLAGS = 0x1 | 0x2       # file names, folder names
    BUFFER = 65536
    SETTLE = 1.0

    def __init__(self, roots=None):
        super().__init__(name="file-watch", daemon=True)
        self.roots = roots
        self.halt = threading.Event()
        self.watching = threading.Event()

    def join(self, timeout=None):
        self.halt.set()
        super().join(timeout)

    def run(self):
        try:
            self._run()
        except Exception:
            log.exception("[files] live watching stopped; the nightly check still runs")

    def _run(self):
        import pywintypes
        import win32con
        import win32event
        import win32file

        watches, skip, dirty = [], Skipper(), {}
        for root, deep in self.roots if self.roots is not None else watch_roots():
            try:
                handle = win32file.CreateFile(
                    str(root), 0x0001, win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
                    None, win32con.OPEN_EXISTING, win32con.FILE_FLAG_BACKUP_SEMANTICS | win32con.FILE_FLAG_OVERLAPPED,
                    None)
            except pywintypes.error:
                continue
            overlapped = pywintypes.OVERLAPPED()
            overlapped.hEvent = win32event.CreateEvent(None, True, False, None)
            watch = [str(root), deep, handle, overlapped, win32file.AllocateReadBuffer(self.BUFFER)]
            win32file.ReadDirectoryChangesW(handle, watch[4], deep, self.FLAGS, overlapped)
            watches.append(watch)
        self.watching.set()
        _set("watching", 1)
        try:
            while watches and not self.halt.is_set() and not (self.roots is None and _stop.is_set()):
                got = win32event.WaitForMultipleObjects([w[3].hEvent for w in watches], False, 250)
                if 0 <= got - win32event.WAIT_OBJECT_0 < len(watches):
                    root, deep, handle, overlapped, buffer = watch = watches[got - win32event.WAIT_OBJECT_0]
                    try:
                        size = win32file.GetOverlappedResult(handle, overlapped, True)
                        changes = win32file.FILE_NOTIFY_INFORMATION(buffer, size) if size else None
                        win32event.ResetEvent(overlapped.hEvent)
                        win32file.ReadDirectoryChangesW(handle, buffer, deep, self.FLAGS, overlapped)
                    except pywintypes.error:  # the folder is gone
                        handle.Close()
                        watches.remove(watch)
                        continue
                    if changes is None:  # too many at once to list: check the whole folder for changes
                        dirty[root] = (time.monotonic(), True, root)
                    for _, name in changes or ():
                        path = os.path.join(root, name)
                        if not SKIP_FILES.search(os.path.basename(path)):
                            dirty.setdefault(os.path.dirname(path), (time.monotonic(), False, root))
                if dirty and not held():
                    self._settle(dirty, skip)
        finally:
            _set("watching", 0)
            for watch in watches:
                watch[2].Close()

    def _settle(self, dirty, skip):
        now = time.monotonic()
        for folder in [f for f, (since, *_) in dirty.items() if now - since >= self.SETTLE]:
            _, whole, root = dirty.pop(folder)
            try:
                if skip.inside(folder, root):
                    continue
                if whole:
                    get().scan([folder], rest=lambda worked: self.halt.wait(min(0.5, worked)), stop=self.halt)
                elif get().knows(folder):  # a new folder comes with its parent's change; the rest is left out
                    get().refresh(folder, skip)
            except sqlite3.Error:
                log.warning("[files] couldn't update %s", folder, exc_info=True)


# ---------------------------------------------------------------- python -m jarvis.file_index: build it now
def main():
    import jarvis.skills  # noqa: F401

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    log.setLevel(logging.INFO)
    _low_priority()
    crawl(rest=lambda worked: None)
    learn_recent(get())
    size = sum(p.stat().st_size for p in get().path.parent.glob("file_index.db*"))
    print(f"{get().count():,} names, {size / 1e6:.0f} MB. Sources: {'; '.join(sources())}")


if __name__ == "__main__":
    main()
