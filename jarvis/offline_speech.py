"""The optional offline speech engine (faster-whisper), downloaded in the app instead of shipped in the installer.

The base installer leaves faster-whisper, CTranslate2 and PyAV out (about 140 MB). "Download offline speech
engine" (Settings > Microphone) fetches the exact wheels recorded at build time (packaging/offline_speech.json)
from PyPI into %APPDATA%\\Jarvis\\models\\site-packages, and the speech model itself into models\\hf on first
use. Nothing else is downloaded, and nothing is sent anywhere. activate() puts them on sys.path at startup.
"""
import json
import logging
import os
import shutil
import sys
import zipfile
from pathlib import Path

import config

log = logging.getLogger(__name__)

PYPI = "https://pypi.org/pypi/{name}/{version}/json"
MANIFEST = "offline_speech.json"


def models_dir():
    return config.LOCAL_DIR / "models"


def site_dir():
    return models_dir() / "site-packages"


def manifest():
    """[{"name", "version"}] pinned at build time (empty when running from source: pip has it all already)."""
    path = config.BASE_DIR / "packaging" / MANIFEST
    try:
        return json.loads(path.read_text(encoding="utf-8"))["packages"]
    except (OSError, ValueError, KeyError):
        return []


def installed():
    try:
        import importlib.util

        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def activate():
    """At startup: make a downloaded engine importable (sys.path + its DLL folders) and keep models in our folder."""
    site = site_dir()
    if not site.is_dir():
        return False
    if str(site) not in sys.path:
        sys.path.append(str(site))  # after the bundle, so bundled packages win
    for package in ("ctranslate2", "av", "av.libs", "tokenizers"):
        folder = site / package.replace(".", os.sep)
        if folder.is_dir() and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(folder))
            except OSError:
                pass
    os.environ.setdefault("HF_HOME", str(models_dir() / "hf"))
    return True


TAG = f"cp{sys.version_info.major}{sys.version_info.minor}"


def pick_wheel(files):
    """The wheel for this Python on 64-bit Windows: cp313-win_amd64, abi3, or pure Python (py3-none-any)."""
    def rank(f):
        name = f["filename"]
        if not name.endswith(".whl"):
            return None
        tags = name[:-4].split("-")[-3:]
        python, abi, platform = tags
        if platform not in ("win_amd64", "any"):
            return None
        if TAG in python.split("."):
            return 0
        if abi == "abi3" and platform == "win_amd64":
            return 1
        if platform == "any" and python.startswith(("py3", "py2.py3")):
            return 2
        return None

    usable = [f for f in files if rank(f) is not None]
    return min(usable, key=rank) if usable else None


def plan(get_json=None, packages=None):
    """[(name, version, url, size)] to download. Raises RuntimeError if a package has no usable wheel."""
    from jarvis import http

    get_json = get_json or (lambda url: http.get_json(url, timeout=20))
    result = []
    for item in packages if packages is not None else manifest():
        data = get_json(PYPI.format(**item))
        wheel = pick_wheel(data.get("urls", []))
        if wheel is None:
            raise RuntimeError(f"No Windows wheel for {item['name']} {item['version']}")
        result.append((item["name"], item["version"], wheel["url"], wheel.get("size", 0)))
    return result


def download(progress=lambda text: None, get_json=None, fetch=None, packages=None):
    """Download and unpack every wheel. progress(text) is called as it goes. Returns the total MB."""
    from jarvis import http

    fetch = fetch or (lambda url, path: _fetch(http, url, path))
    steps = plan(get_json, packages)
    total = sum(size for *_, size in steps)
    target = site_dir()
    staging = models_dir() / "downloading"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    done = 0
    for name, version, url, size in steps:
        progress(f"Downloading {name} {version} ({done // 2**20} of {total // 2**20} MB)...")
        wheel = staging / url.rsplit("/", 1)[-1]
        fetch(url, wheel)
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(staging / "site-packages")
        wheel.unlink()
        done += size
    shutil.rmtree(target, ignore_errors=True)
    (staging / "site-packages").rename(target)
    shutil.rmtree(staging, ignore_errors=True)
    activate()
    progress(f"Done: {total // 2**20} MB. Switch speech recognition to 'offline' to use it.")
    return total // 2**20


def _fetch(http, url, path):
    with http.session().get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        with open(path, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)


def remove():
    shutil.rmtree(models_dir(), ignore_errors=True)


def write_manifest(path, root="faster-whisper", skip=()):
    """Build time: record faster-whisper and everything it needs (exact installed versions)."""
    import importlib.metadata as md
    import re

    seen, order, todo = set(), [], [root]
    while todo:
        name = todo.pop()
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        if key not in skip:
            order.append({"name": dist.metadata["Name"], "version": dist.version})
        for requirement in dist.requires or []:
            if ";" in requirement and "extra ==" in requirement:
                continue
            todo.append(re.split(r"[ ;<>=!~\[(]", requirement.strip(), maxsplit=1)[0])
    Path(path).write_text(json.dumps({"packages": order}, indent=2), encoding="utf-8")
    return order
