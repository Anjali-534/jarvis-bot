"""Update check: once a day at startup, compare this version with the latest GitHub Release. If it's newer, show a
toast and a tray menu item "Update available"; clicking it downloads JarvisSetup-<version>.exe and opens it.
Nothing is ever installed silently: the installer opens and you click through it.

Only the public release information is fetched (no data about you is sent). Developer checkouts don't check.
"""
import json
import logging
import re
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

import config

log = logging.getLogger(__name__)

REPO = "Anjali-534/jarvis-bot"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY = timedelta(days=1)
STATE_FILE = "update_check.json"


def parse_version(text):
    """'v1.2.3' -> (1, 2, 3, 1); a pre-release ('1.3.0-beta.2', '1.3.0rc1') sorts before its release."""
    text = (text or "").strip().lstrip("vV")
    found = re.match(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?(.*)$", text)
    if not found:
        return None
    major, minor, patch, rest = found.groups()
    final = 0 if rest.strip(" -_.+") and not rest.startswith("+") else 1
    return int(major), int(minor or 0), int(patch or 0), final


def is_newer(latest, current=None):
    new, old = parse_version(latest), parse_version(current or config.VERSION)
    return bool(new and old and new > old)


def _state_path():
    return config.DATA_DIR / STATE_FILE


def _load_state():
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def due(now=None):
    last = _load_state().get("checked")
    try:
        return (now or datetime.now()) - datetime.fromisoformat(last) >= CHECK_EVERY
    except (TypeError, ValueError):
        return True


def latest_release(get_json=None):
    """{"version", "url" (the installer), "page", "notes"} for the latest release, or None."""
    from jarvis import http

    get_json = get_json or (lambda url: http.get_json(url, timeout=10,
                                                      headers={"Accept": "application/vnd.github+json"}))
    data = get_json(LATEST)
    tag = data.get("tag_name") or ""
    installer = next((a for a in data.get("assets", []) if re.match(r"JarvisSetup-.*\.exe$", a.get("name", ""))),
                     None)
    if not tag or installer is None or data.get("draft") or data.get("prerelease"):
        return None
    return {"version": tag.lstrip("vV"), "url": installer["browser_download_url"], "page": data.get("html_url", ""),
            "notes": (data.get("body") or "")[:500], "size": installer.get("size", 0)}


def check(force=False, get_json=None, now=None):
    """The newer release, or None. Checks at most once a day unless forced; never raises."""
    if not force and not due(now):
        return _load_state().get("available")
    try:
        release = latest_release(get_json)
    except Exception as exc:
        log.info("[update] couldn't check for updates: %s", exc)
        return None
    available = release if release and is_newer(release["version"]) else None
    try:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _state_path().write_text(json.dumps({"checked": (now or datetime.now()).isoformat(timespec="seconds"),
                                             "available": available}), encoding="utf-8")
    except OSError:
        pass
    if available:
        log.info("[update] version %s is available (this is %s)", available["version"], config.VERSION)
    return available


def download_installer(release, fetch=None):
    """Download the installer to the temp folder. Returns its path."""
    from jarvis import http

    target = Path(tempfile.gettempdir()) / f"JarvisSetup-{release['version']}.exe"

    def default_fetch(url, path):
        with http.session().get(url, stream=True, timeout=60) as response:
            response.raise_for_status()
            with open(path, "wb") as out:
                for chunk in response.iter_content(1 << 20):
                    out.write(chunk)

    (fetch or default_fetch)(release["url"], target)
    if target.stat().st_size < 1024 * 1024:
        raise RuntimeError("the download looks incomplete")
    return target


def install(release, fetch=None, run=None):
    """Download and OPEN the installer (the user clicks through it). Returns its path."""
    import os

    path = download_installer(release, fetch)
    (run or os.startfile)(str(path))
    return path


def start_background_check(on_available, enabled=None):
    """At startup (installed app only): check in the background; call on_available(release) if there's one."""
    if enabled is None:
        enabled = config.FROZEN and not config.DEV
    if not enabled:
        return None

    def run():
        release = check()
        if release:
            on_available(release)

    thread = threading.Thread(target=run, name="update-check", daemon=True)
    thread.start()
    return thread
