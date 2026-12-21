"""Files shared in the chat window: what's allowed, checked by content (not just the name), stored locally.

    meta = uploads.save("notes.pdf", data)   # raises Rejected with a message to show
    uploads.get(meta["id"]), uploads.path_of(meta), uploads.all_files()
    uploads.set_consent(id, True)            # may its content go to Groq / Gemini? (see config.UPLOAD_SEND)
    uploads.delete(id), uploads.delete_all(), uploads.clear_old()

Files live in LOCAL_DIR/uploads (never the repo), named by a random id; the original name is only kept in the
id's small .json next to it. Nothing here sends anything anywhere.
"""
import io
import json
import logging
import re
import secrets
import threading
import time
import zipfile

import config

log = logging.getLogger(__name__)

MB = 1024 * 1024
# extension -> (kind, MIME type)
ALLOWED = {
    ".png": ("image", "image/png"), ".jpg": ("image", "image/jpeg"), ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".pdf": ("document", "application/pdf"),
    ".docx": ("document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ".pptx": ("document", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    ".xlsx": ("document", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".txt": ("document", "text/plain"), ".md": ("document", "text/markdown"), ".csv": ("document", "text/csv"),
}
LIMITS = {"image": 10 * MB, "document": 25 * MB}
MAX_BYTES = max(LIMITS.values())   # the server refuses bigger request bodies before reading them
FOLDER_LIMIT = 300 * MB            # all uploads together
MAX_IMAGE_PIXELS = 60_000_000      # decompression bombs
_OFFICE_PART = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml", ".xlsx": "xl/workbook.xml"}
_ID = re.compile(r"^[0-9a-f]{16}$")
_lock = threading.Lock()


class Rejected(Exception):
    """The file isn't accepted; str(exc) says why, in words for the chat window."""


def folder():
    return config.LOCAL_DIR / "uploads"


def extension(name):
    match = re.search(r"(\.[A-Za-z0-9]{1,5})$", name or "")
    return match.group(1).lower() if match else ""


def clean_name(name):
    """A display name: no folders, no control characters, at most 120 characters."""
    name = re.split(r"[\\/]", name or "")[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", name).strip(" .") or "file"
    return name[-120:]


def _text_ok(data):
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False  # binary
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            data[:65536].decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


def _office_ok(ext, data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
            total = sum(info.file_size for info in archive.infolist())
    except (zipfile.BadZipFile, ValueError):
        return False
    if total > 400 * MB:  # a zip bomb, not a document
        raise Rejected("That file unpacks to something far too big to read.")
    return _OFFICE_PART[ext] in names


def _image_ok(data):
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            image.verify()
    except Exception:
        return False
    if width * height > MAX_IMAGE_PIXELS:
        raise Rejected("That picture is too large (more than 60 megapixels).")
    return True


def sniff(ext, data):
    """Does the content really match the extension? (A .pdf must be a PDF, a .png a PNG...)"""
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n") and _image_ok(data)
    if ext in (".jpg", ".jpeg"):
        return data.startswith(b"\xff\xd8\xff") and _image_ok(data)
    if ext == ".webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP" and _image_ok(data)
    if ext == ".pdf":
        return data.lstrip()[:5] == b"%PDF-"
    if ext in _OFFICE_PART:
        return data[:4] == b"PK\x03\x04" and _office_ok(ext, data)
    if ext in (".txt", ".md", ".csv"):
        return _text_ok(data)
    return False


def check(name, data):
    """(kind, mime) if `data` named `name` is allowed; raises Rejected otherwise."""
    ext = extension(name)
    if ext not in ALLOWED:
        allowed = ", ".join(sorted({e.lstrip(".") for e in ALLOWED} - {"jpeg"}))
        raise Rejected(f"I can't open {ext or 'that kind of'} files. I can read: {allowed}.")
    kind, mime = ALLOWED[ext]
    if not data:
        raise Rejected("That file is empty.")
    if len(data) > LIMITS[kind]:
        raise Rejected(f"That file is too big. {kind.title()}s can be up to {LIMITS[kind] // MB} MB.")
    if not sniff(ext, data):
        raise Rejected(f"That doesn't look like a real {ext.lstrip('.').upper()} file, so I didn't open it.")
    return kind, mime


def _meta_path(file_id):
    if not _ID.match(file_id or ""):
        raise KeyError(file_id)
    return folder() / f"{file_id}.json"


def path_of(meta):
    return folder() / f"{meta['id']}{meta['ext']}"


def _used():
    return sum(p.stat().st_size for p in folder().glob("*") if p.is_file()) if folder().exists() else 0


def save(name, data):
    """Check and store an upload. Returns its meta: id, name, ext, kind, mime, size, at, consent."""
    kind, mime = check(name, data)
    with _lock:
        folder().mkdir(parents=True, exist_ok=True)
        if _used() + len(data) > FOLDER_LIMIT:
            raise Rejected("The uploads folder is full. Delete some files first (Settings, Delete uploads).")
        meta = {"id": secrets.token_hex(8), "name": clean_name(name), "ext": extension(name), "kind": kind,
                "mime": mime, "size": len(data), "at": time.time(), "consent": None}
        path_of(meta).write_bytes(data)
        _write(meta)
    log.info("[uploads] saved %s (%s, %d KB)", meta["id"], kind, len(data) // 1024)
    return meta


def _write(meta):
    target = _meta_path(meta["id"])
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(meta), encoding="utf-8")
    temp.replace(target)


def get(file_id):
    """The meta of an upload, or None (unknown, deleted, or not an id)."""
    try:
        path = _meta_path(file_id)
    except KeyError:
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if path_of(meta).exists() else None


def all_files():
    if not folder().exists():
        return []
    metas = [get(p.stem) for p in folder().glob("*.json")]
    return sorted((m for m in metas if m), key=lambda m: m["at"])


def set_consent(file_id, allowed):
    meta = get(file_id)
    if meta is None:
        raise KeyError(file_id)
    meta["consent"] = bool(allowed)
    with _lock:
        _write(meta)
    return meta


def may_send(meta):
    """True/False: may this file's content go to Groq or Gemini? None: ask first."""
    setting = (getattr(config, "UPLOAD_SEND", "ask") or "ask").lower()
    if setting == "never":
        return False
    if setting == "always":
        return True
    return meta.get("consent")


def delete(file_id):
    """Delete one upload and everything made from it (its text, its page pictures). True if it existed."""
    try:
        _meta_path(file_id)
    except KeyError:
        return False
    found = False
    with _lock:
        for path in folder().glob(f"{file_id}*"):
            try:
                path.unlink()
                found = True
            except OSError:
                log.warning("[uploads] couldn't delete %s", path.name)
    return found


def delete_all():
    count = 0
    for meta in all_files():
        count += delete(meta["id"])
    for path in folder().glob("*") if folder().exists() else []:  # leftovers (a half-written file)
        try:
            path.unlink()
        except OSError:
            pass
    return count


def clear_old(days=None):
    """Delete uploads older than UPLOAD_KEEP_DAYS (at start)."""
    days = config.UPLOAD_KEEP_DAYS if days is None else days
    if not days or days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    return sum(delete(m["id"]) for m in all_files() if m["at"] < cutoff)


def public(meta):
    """What the chat window gets to see about a file (no paths)."""
    return {k: meta[k] for k in ("id", "name", "ext", "kind", "size", "consent")} | {"may_send": may_send(meta)}
