"""What belongs to this PC (the file index, caches, logs, voice clips) lives in %LOCALAPPDATA%\\Jarvis, never in a folder
that OneDrive or a roaming profile syncs. Settings, memory, chats, notes and sign-ins stay in the data folder.

Older versions kept all of it together: move() brings those files over once, when config loads. A file another
Jarvis still has open is left for the next start.
"""
import os
import shutil
from pathlib import Path

# In this order: the database before its -wal (without the database, its -wal must stay too)
FILES = ("file_index.db", "app_index.json", "cache.json", "voice_baseline.json", "voice_level.json", "frontend.json")
FOLDERS = ("logs", "tts_cache", "wake", "models", "crashes", "audit", "uploads", "backups", "samples")
OBSOLETE = ("file_index.json",)     # the index before 1.4.2: rebuilt from scratch, not worth moving


def _move_file(source, target):
    """Move one file; the newer one wins if both exist. False if it's in use."""
    try:
        if target.exists() and target.stat().st_mtime >= source.stat().st_mtime:
            source.unlink()
            return True
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(source, target)
        except PermissionError:
            return False
        except OSError:  # another drive: copy it whole first, then swap it in
            part = target.with_name(target.name + ".moving")
            shutil.copy2(source, part)
            os.replace(part, target)
            source.unlink()
        return True
    except FileNotFoundError:
        return True  # another Jarvis process moved it a moment ago
    except OSError:
        return False


def _move_folder(source, target):
    done = True
    for folder, _, names in os.walk(source, topdown=False):
        folder = Path(folder)
        for name in names:
            done &= _move_file(folder / name, target / (folder / name).relative_to(source))
        try:
            folder.rmdir()
        except OSError:
            done = False
    return done


def _move_database(source, target):
    """A database and its unsaved changes (-wal) belong together: both move, or neither does."""
    for suffix in ("-wal", "-shm"):
        extra = Path(str(target) + suffix)
        if extra.exists() and not target.exists():
            extra.unlink(missing_ok=True)
    newer_there = target.exists() and target.stat().st_mtime >= source.stat().st_mtime
    if not _move_file(source, target):
        return False
    for suffix in ("-wal", "-shm"):
        extra = Path(str(source) + suffix)
        if extra.exists():
            if newer_there:
                extra.unlink(missing_ok=True)
            else:
                _move_file(extra, Path(str(target) + suffix))
    return True


def move(source, target):
    """Move this PC's files out of the data folder. Returns the names that moved (nothing to do: an empty list)."""
    source, target = Path(source), Path(target)
    if not source.is_dir() or os.path.normcase(source.resolve()) == os.path.normcase(target.resolve()):
        return []
    moved = []
    for name in (*FILES, *FOLDERS):
        old = source / name
        if not old.exists():
            continue
        try:
            step = _move_database if name.endswith(".db") else _move_folder if old.is_dir() else _move_file
            if step(old, target / name):
                moved.append(name)
        except OSError:
            continue  # in use, or no permission: the next start tries again
    for name in OBSOLETE:
        try:
            (source / name).unlink()
        except OSError:
            pass
    return moved
