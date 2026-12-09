"""Your profile, like ChatGPT's or Claude's: photo, name, what to call you, work, about you, how Jarvis should respond,
language, and the learning switches. Saved in settings.json (the photo in data/profile/); a compact version (about
150 tokens at most) goes into the AI prompts.

    USER_NAME, NICKNAME, WORK, WORK_DETAIL, ABOUT_ME, CUSTOM_INSTRUCTIONS, LANGUAGE (english / hinglish / auto)
    LEARN_CONVERSATIONS, LEARN_CORRECTIONS, LEARN_HABITS, SUGGEST_ROUTINES, LEARN_WRITING_STYLE (off by default)
"""
import io
import logging
import re
from pathlib import Path

import config

log = logging.getLogger(__name__)

WORKS = {
    "": "Not set", "student": "Student", "developer": "Software developer / engineer",
    "founder": "Founder / business owner", "creative": "Designer / creative", "teacher": "Teacher / educator",
    "healthcare": "Healthcare", "sales": "Sales / marketing", "finance": "Finance", "homemaker": "Homemaker",
    "other": "Other",
}
LANGUAGES = {"english": "English", "hinglish": "Hinglish (Hindi + English)", "hindi": "Hindi (natural spoken Hindi)",
             "auto": "Auto (match how I talk)"}
DISPLAY_SCRIPTS = {"devanagari": "Hindi on screen in Devanagari (हिंदी)", "roman": "Hindi on screen in English letters"}
MAX_TEXT = 500
MAX_DETAIL = 120
PHOTO_MAX_BYTES = 10 * 1024 * 1024
PHOTO_SIZE = 512
PHOTO_TYPES = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff"}  # WebP: RIFF....WEBP (checked below)
LEARNING_SWITCHES = {"LEARN_CONVERSATIONS": True, "LEARN_CORRECTIONS": True, "LEARN_HABITS": True,
                     "SUGGEST_ROUTINES": True, "LEARN_WRITING_STYLE": False}
PROMPT_BUDGET = 600          # characters (~150 tokens) for the profile in prompts


class ProfileError(Exception):
    """A message safe to show the user."""


# ---------------------------------------------------------------- the photo
def photo_dir():
    return config.DATA_DIR / "profile"


def photo_path():
    return photo_dir() / "photo.png"


def image_kind(data):
    """'png' / 'jpeg' / 'webp' from the file's first bytes (not its name), or None."""
    for kind, magic in PHOTO_TYPES.items():
        if data.startswith(magic):
            return kind
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_photo(source):
    """Check (PNG, JPEG or WebP, up to 10 MB), crop to a centred square, resize to 512 px, save as
    data/profile/photo.png. Returns the saved path; raises ProfileError with a friendly reason."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    path = Path(source)
    try:
        size = path.stat().st_size
    except OSError:
        raise ProfileError("I can't open that file.") from None
    if size > PHOTO_MAX_BYTES:
        raise ProfileError(f"That photo is {size / 1024 / 1024:.1f} MB; the limit is 10 MB.")
    data = path.read_bytes()
    kind = image_kind(data)
    if kind is None:
        raise ProfileError("Please pick a PNG, JPEG or WebP photo.")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError) as exc:
        raise ProfileError(f"That {kind.upper()} file looks damaged ({exc}).") from None
    image = ImageOps.exif_transpose(image).convert("RGB")  # phone photos carry their rotation in EXIF
    side = min(image.size)
    left, top = (image.width - side) // 2, (image.height - side) // 2
    square = image.crop((left, top, left + side, top + side)).resize((PHOTO_SIZE, PHOTO_SIZE), Image.LANCZOS)
    photo_dir().mkdir(parents=True, exist_ok=True)
    tmp = photo_path().with_suffix(".tmp.png")
    square.save(tmp, "PNG")
    tmp.replace(photo_path())
    return photo_path()


def remove_photo():
    try:
        photo_path().unlink()
    except OSError:
        pass


def circle(size=96):
    """The photo as a circle (RGBA, transparent corners), for the Settings header; None if there's no photo."""
    from PIL import Image, ImageDraw

    if not photo_path().exists():
        return None
    image = Image.open(photo_path()).convert("RGBA").resize((size * 4, size * 4), Image.LANCZOS)
    mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, image.width - 1, image.height - 1), fill=255)
    image.putalpha(mask)
    return image.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- the fields
def _text(value, limit):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def validate(values):
    """The profile fields (not name/nickname/city: setup_logic.validate_profile checks those) -> (clean, errors)."""
    clean, errors = {}, {}
    work = str(values.get("WORK") or "").strip().lower()
    if work not in WORKS:
        errors["WORK"] = "Pick one of the options."
    else:
        clean["WORK"] = work
    clean["WORK_DETAIL"] = _text(values.get("WORK_DETAIL"), MAX_DETAIL)
    for key in ("ABOUT_ME", "CUSTOM_INSTRUCTIONS"):
        raw = str(values.get(key) or "")
        if len(raw.strip()) > MAX_TEXT:
            errors[key] = f"Up to {MAX_TEXT} characters, please ({len(raw.strip())} now)."
        clean[key] = _text(raw, MAX_TEXT)
    for key, default in LEARNING_SWITCHES.items():
        value = values.get(key, default)
        clean[key] = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    if "DISPLAY_SCRIPT" in values:
        script = str(values.get("DISPLAY_SCRIPT") or "").strip().lower()
        if script in DISPLAY_SCRIPTS:
            clean["DISPLAY_SCRIPT"] = script
        else:
            errors["DISPLAY_SCRIPT"] = "Pick one of the options."
    return clean, errors


def value(key, default=""):
    return getattr(config, key, default)


def switch(key):
    raw = getattr(config, key, LEARNING_SWITCHES.get(key, False))
    return raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "yes", "on")


def _cut(text, limit):
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "..."


def prompt_text(brief=False):
    """The profile for the AI prompts: who you are, your work, about you, and how to respond. Your custom
    instructions are kept whole as long as possible; "about you" is shortened first. At most ~150 tokens
    (brief, for routing: ~60)."""
    name = (config.USER_NAME or "").strip()
    nick = (config.NICKNAME or "").strip()
    who = name + (f" (call them {nick})" if nick and nick != name else "") if name else ""
    work = WORKS.get(str(value("WORK")).lower(), "") if value("WORK") else ""
    work = (work + (f": {value('WORK_DETAIL')}" if value("WORK_DETAIL") else "")).strip(": ")
    instructions = (value("CUSTOM_INSTRUCTIONS") or "").strip()
    about = (value("ABOUT_ME") or "").strip()
    budget = 160 if brief else PROMPT_BUDGET  # brief: the routing prompt (~40 tokens)
    parts = []
    if who:
        parts.append(f"User: {who}.")
    if work and work != "Not set":
        parts.append(f"Work: {work}.")
    head = " ".join(parts)
    tail = ""
    if instructions:  # your instructions first: they're only shortened if they alone don't fit
        label = "How they want replies: "
        tail = label + _cut(instructions, max(40, budget - len(head) - len(label) - 1))
    room = budget - len(head) - len(tail) - len(" About them: . ")
    if about and not brief and room > 40:
        parts.append(f"About them: {_cut(about, room)}.")
    if tail:
        parts.append(tail)
    text = " ".join(parts)
    return _cut(text, budget) if text else ""


# ---------------------------------------------------------------- the old name settings
def migrate_env(env_file=None):
    """The name used to live in .env (USER_NAME / NICKNAME). settings.json holds it now: copy anything missing
    there, then drop those lines from .env (a backup, .env.bak, is kept). Returns the keys moved."""
    from jarvis import settings_store

    env_file = Path(env_file or config.ENV_FILE)
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError:
        return []
    found = {}
    for line in lines:
        match = re.match(r"\s*(USER_NAME|NICKNAME)\s*=\s*(.*?)\s*$", line)
        if match and match.group(2).strip().strip("'\""):
            found[match.group(1)] = match.group(2).strip().strip("'\"")
    if not found:
        return []
    stored = settings_store.load()
    missing = {k: v for k, v in found.items() if not stored.get(k)}
    if missing:
        settings_store.update(missing)
    env_file.with_name(env_file.name + ".bak").write_text("".join(lines), encoding="utf-8")
    env_file.write_text("".join(l for l in lines if not re.match(r"\s*(USER_NAME|NICKNAME)\s*=", l)),
                        encoding="utf-8")
    for key, val in {**found, **{k: stored[k] for k in found if stored.get(k)}}.items():
        setattr(config, key, val)
    log.info("[profile] moved %s from .env to settings.json (backup: .env.bak)", ", ".join(found))
    return sorted(found)


# ---------------------------------------------------------------- "auto" language
_detected = {"hinglish": None}


def note_language(text):
    """LANGUAGE=auto: remember whether the user's latest message was Hinglish (persona.hinglish follows it)."""
    from jarvis import grammar

    words = re.findall(r"[a-z]+", (text or "").lower())
    if len(words) >= 2:
        _detected["hinglish"] = grammar._is_hinglish(words)


def detected_hinglish():
    return _detected["hinglish"]
