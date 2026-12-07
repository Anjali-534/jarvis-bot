"""Report a problem: one zip on the Desktop with the recent logs and system info, personal content removed, ready to
email or attach to a GitHub issue.

    path = make_report("it didn't open WhatsApp")   # from the tray, or "report a problem" by voice
    python -m jarvis.report

What goes in: the last part of jarvis.log and actions.log with their structure kept (times, which part of Jarvis,
errors, timings, tracebacks) but the content redacted: what you said, what Jarvis said, quoted text, names (yours
and your contacts'), email addresses, phone numbers, API keys and tokens, web addresses' queries, and your Windows
user name in paths. Plus: the system check, Windows version / language / scaling, Jarvis's version, and the
settings that aren't secret or personal. Nothing is sent anywhere; you decide whether to share the zip.
"""
import datetime as dt
import json
import logging
import os
import re
import zipfile
from pathlib import Path

import config

log = logging.getLogger(__name__)

LOG_LINES = 3000
ACTION_LINES = 300
ISSUES_URL = "https://github.com/Anjali-534/jarvis-bot/issues/new/choose"

# settings that are safe to share as they are (everything else: only whether it's set)
SHAREABLE = {"STT_ENGINE", "WHISPER_MODEL", "LANGUAGE", "TTS_ENGINE", "TTS_VOICE", "PERSONA", "WAKE_WORDS",
             "WAKE_THRESHOLD", "FOLLOW_UP_SECONDS", "AI_PROVIDER", "AI_MODEL", "AI_ROUTER_MODEL", "AI_ROUTING",
             "GEMINI_MODEL", "HOTKEY", "START_WITH_WINDOWS", "ONE_SEC_AFTER", "VISION_CLICK", "TYPE_CONFIRM_CHARS"}

SECRET_PATTERNS = [
    re.compile(r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"), re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bAQ\.[0-9A-Za-z_.-]{20,}"), re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"), re.compile(r"\bxox[abpr]-[A-Za-z0-9-]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_.-]+"), re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}"),
    re.compile(r"\b(?:ya29|1//)[A-Za-z0-9_.-]{20,}"), re.compile(r"(?i)\b(?:key|token|secret|password)=([^&\s]+)"),
    re.compile(r"\borg_[A-Za-z0-9]{16,}"),
]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<![\w.:])\+?\d[\d \-]{7,}\d(?![\w.])")
URL_QUERY = re.compile(r"(https?://[^\s?#]+)[?#][^\s]*")
QUOTED = re.compile(r"'[^'\n]{1,300}'|\"[^\"\n]{1,300}\"|‘[^’\n]{1,300}’|“[^”\n]{1,300}”")
LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} [\d:,]+ \w+\s+[\w.]+: )(.*)$")
CONTENT = re.compile(r"^(You said:|Jarvis:|\[telegram\] (?:from|got)|\[whatsapp\]|\[memory\]|\[note\])\s*(.*)$")
INNER = re.compile(r"\((understood as|offered|offer accepted|\w+ is in use: understood as): ([^)]*)\)")
ACTION = re.compile(r"^(\[action\] |\[undo\] )?(\w+)(\s.*)?$")


def personal_words():
    """Names that must not appear in a report: the user's own and their contacts'."""
    words = {getattr(config, "USER_NAME", ""), getattr(config, "NICKNAME", "")}
    try:
        data = json.loads((config.DATA_DIR / "contacts.json").read_text(encoding="utf-8"))
        names = data if isinstance(data, dict) else {c.get("name", ""): 1 for c in data if isinstance(c, dict)}
        words |= set(names)
    except (OSError, ValueError, AttributeError):
        pass
    found = set()
    for word in words:
        for part in [word, *re.split(r"\s+", word or "")]:
            if part and len(part.strip()) >= 3:
                found.add(part.strip())
    return sorted(found, key=len, reverse=True)


def _redact_words(text, names):
    for name in names:
        text = re.sub(rf"(?i)\b{re.escape(name)}\b", "<name>", text)
    return text


def redact_text(text, names=(), user=None):
    """Remove secrets, emails, phones, URL queries, names and the Windows user name from any text."""
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("<secret>", text)
    text = EMAIL.sub("<email>", text)
    text = URL_QUERY.sub(r"\1?<query>", text)
    text = PHONE.sub("<phone>", text)
    user = user if user is not None else os.environ.get("USERNAME", "")
    if user:
        text = re.sub(rf"(?i)([\\/]Users[\\/]){re.escape(user)}(?=[\\/]|\b)", r"\1<user>", text)
    return _redact_words(text, names)


def redact_line(line, names=(), user=None):
    """A log line with its structure kept and its content removed."""
    found = LINE.match(line)
    head, message = (found.group(1), found.group(2)) if found else ("", line)
    content = CONTENT.match(message)
    if content:
        words = len(content.group(2).split())
        message = f"{content.group(1)} [{words} words redacted]"
    else:
        message = INNER.sub(lambda m: f"({m.group(1)}: [redacted])", message)
        message = QUOTED.sub("'[redacted]'", message)
        if message.startswith("[action]") or message.startswith("[undo]"):
            action = ACTION.match(message)
            if action and action.group(3):
                message = f"{action.group(1) or ''}{action.group(2)} [redacted]"
    return head + redact_text(message, names, user)  # the timestamp would look like a phone number


def redact_action_line(line, names=(), user=None):
    """actions.log: '2026-12-02 16:47:32  Set the volume to 100%' -> keep the time and the verb only."""
    found = re.match(r"^(\d{4}-\d{2}-\d{2} [\d:]+\s+)(\S+)(.*)$", line)
    if not found:
        return redact_text(line, names, user)
    flags = " [no undo]" if "[no undo]" in line else ""  # the time is kept as it is (not a phone number)
    return f"{found.group(1)}{found.group(2)} [redacted]{flags}" if found.group(3).strip() else line


def tail(path, count):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-count:]


def safe_settings():
    """Settings for the report: shareable values as they are, everything else only 'set' / 'not set'."""
    try:
        from jarvis import settings_store

        values = settings_store.load(config.DATA_DIR)
    except Exception:
        values = {}
    shown = {}
    for key in sorted(values):
        value = values[key]
        if key in SHAREABLE:
            shown[key] = value
        else:
            shown[key] = "set" if value not in ("", None, [], {}) else "not set"
    return shown


def version():
    try:
        from jarvis import __version__

        return __version__
    except Exception:
        return "unknown"


def summary_text(description="", checks=None, machine=None):
    from jarvis import sysinfo, system_check

    machine = machine or sysinfo.summary()
    checks = checks if checks is not None else system_check.run_all()
    lines = [f"Jarvis problem report, {dt.datetime.now():%Y-%m-%d %H:%M}", f"Jarvis version: {version()}", ""]
    if description:
        lines += ["What went wrong (in the user's words):", f"  {description}", ""]
    lines += ["Machine:"] + [f"  {k}: {v}" for k, v in machine.items()]
    lines += ["", "System check:", system_check.as_text(checks)]
    return "\n".join(lines)


def make_report(description="", folder=None, checks=None):
    """Write the zip (default: the Desktop) and return its path."""
    from jarvis import sysinfo

    names = personal_words()
    folder = Path(folder or sysinfo.known_folders().get("desktop") or Path.home())
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Jarvis-problem-report-{dt.datetime.now():%Y%m%d-%H%M}.zip"
    log_dir = Path(config.LOG_DIR)
    jarvis_log = "\n".join(redact_line(line, names) for line in tail(log_dir / "jarvis.log", LOG_LINES))
    actions_log = "\n".join(redact_action_line(line, names) for line in tail(log_dir / "actions.log", ACTION_LINES))
    description = redact_text(description or "", names)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README)
        archive.writestr("summary.txt", redact_text(summary_text(description, checks), names))
        archive.writestr("jarvis-log.txt", jarvis_log)
        archive.writestr("actions-log.txt", actions_log)
        archive.writestr("settings.json", json.dumps(safe_settings(), indent=2))
    log.info("[report] problem report written: %s", path.name)
    return path


README = """This zip was made by Jarvis's "Report a problem".

It holds the recent logs with personal content removed (what you said and what Jarvis said, names, numbers, emails
and keys are replaced by markers like [redacted] and <name>), system information and non-secret settings.
Open the files to check before you share them. Attach the zip to a GitHub issue:
""" + ISSUES_URL + "\n"


def reveal(path):
    """Show the zip selected in File Explorer."""
    import subprocess

    subprocess.Popen(["explorer", "/select,", str(path)])


def main():
    path = make_report(input("What went wrong (one line, optional)? ").strip())
    print(f"Written: {path}")


if __name__ == "__main__":
    main()
