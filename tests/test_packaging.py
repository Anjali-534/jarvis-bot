"""Packaging pieces that run inside the app: the optional offline speech download, crash logs, the entry point,
and that the build files agree with each other. (The build itself is checked by scripts/build.ps1's self-test.)"""
import io
import json
import re
import zipfile
from pathlib import Path

import pytest

import config
from jarvis import alarms, crash, offline_speech

REAL_SCHTASKS = alarms.run_schtasks  # kept before conftest replaces it in each test

ROOT = Path(config.REPO_DIR)


# ---------------------------------------------------------------- offline speech engine
def wheel(name):
    return {"filename": name, "url": f"https://files.example/{name}", "size": 1024 * 1024}


def test_picks_the_wheel_for_this_python_on_windows():
    files = [wheel("ctranslate2-4.9.1-cp313-cp313-win_amd64.whl"), wheel("ctranslate2-4.9.1-cp313-cp313-manylinux.whl"),
             wheel("ctranslate2-4.9.1-cp312-cp312-win_amd64.whl"), {"filename": "ctranslate2-4.9.1.tar.gz", "url": "x"}]
    assert offline_speech.pick_wheel(files)["filename"] == "ctranslate2-4.9.1-cp313-cp313-win_amd64.whl"
    assert offline_speech.pick_wheel([wheel("av-19.0.2-cp312-abi3-win_amd64.whl"),
                                      wheel("av-19.0.2-cp312-abi3-macosx.whl")])["filename"].endswith("win_amd64.whl")
    assert offline_speech.pick_wheel([wheel("tqdm-4.67.1-py3-none-any.whl")]) is not None
    assert offline_speech.pick_wheel([wheel("x-1-cp311-cp311-win_amd64.whl")]) is None


def fake_wheel_bytes(package):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{package}/__init__.py", "VERSION = 'fake'\n")
    return buffer.getvalue()


def test_download_unpacks_into_the_data_folder_and_activates(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    packages = [{"name": "fake-whisper-pkg", "version": "1.0"}, {"name": "fake-helper", "version": "2.0"}]
    pypi = {
        "fake-whisper-pkg": [wheel("fake_whisper_pkg-1.0-py3-none-any.whl")],
        "fake-helper": [wheel(f"fake_helper-2.0-{offline_speech.TAG}-{offline_speech.TAG}-win_amd64.whl")],
    }
    fetched, said = [], []

    def get_json(url):
        name = url.split("/pypi/")[1].split("/")[0]
        return {"urls": pypi[name]}

    def fetch(url, path):
        fetched.append(url)
        package = "fake_whisper_pkg" if "whisper" in url else "fake_helper"
        Path(path).write_bytes(fake_wheel_bytes(package))

    monkeypatch.setattr("sys.path", list(__import__("sys").path))
    total = offline_speech.download(progress=said.append, get_json=get_json, fetch=fetch, packages=packages)
    assert total == 2 and len(fetched) == 2
    site = tmp_path / "models" / "site-packages"
    assert (site / "fake_whisper_pkg" / "__init__.py").exists() and (site / "fake_helper").is_dir()
    assert str(site) in __import__("sys").path and said[-1].startswith("Done: 2 MB")
    assert not (tmp_path / "models" / "downloading").exists()


def test_a_missing_wheel_stops_before_downloading(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="No Windows wheel"):
        offline_speech.download(get_json=lambda url: {"urls": [wheel("x-1-cp313-cp313-macosx.whl")]},
                                fetch=lambda url, path: pytest.fail("nothing may be downloaded"),
                                packages=[{"name": "x", "version": "1"}])


def test_the_shipped_manifest_is_pinned():
    data = json.loads((ROOT / "packaging" / "offline_speech.json").read_text(encoding="utf-8"))
    names = {p["name"].lower() for p in data["packages"]}
    assert {"faster-whisper", "ctranslate2", "av"} <= names
    assert all(re.fullmatch(r"[\w.]+", p["version"]) for p in data["packages"])


# ---------------------------------------------------------------- crash logs
def test_crash_log_is_written_to_the_data_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        path = crash.write_report(type(exc), exc, exc.__traceback__)
    text = path.read_text(encoding="utf-8")
    assert path.parent == tmp_path / "crashes" and "RuntimeError: boom" in text and config.VERSION in text


def test_unhandled_errors_log_and_show_one_dialog(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    shown = []
    monkeypatch.setattr(crash, "show_dialog", lambda path: shown.append(path))
    try:
        raise ValueError("main thread failure")
    except ValueError as exc:
        crash._excepthook(type(exc), exc, exc.__traceback__)
    assert len(shown) == 1 and shown[0].exists()


def test_background_thread_errors_are_logged_without_a_dialog(monkeypatch, tmp_path):
    import threading

    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    monkeypatch.setattr(crash, "show_dialog", lambda path: pytest.fail("no dialog for a background thread"))
    try:
        raise KeyError("worker")
    except KeyError as exc:
        args = threading.ExceptHookArgs((type(exc), exc, exc.__traceback__, threading.current_thread()))
        crash._thread_hook(args)
    assert len(list((tmp_path / "crashes").glob("crash-*.txt"))) == 1


def test_the_dialog_never_shows_in_tests():
    assert crash.show_dialog(None) is False


# ---------------------------------------------------------------- the build files agree
def test_build_files_reference_each_other():
    spec = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")
    iss = (ROOT / "packaging" / "jarvis.iss").read_text(encoding="utf-8")
    build = (ROOT / "scripts" / "build.ps1").read_text(encoding="utf-8")
    assert "jarvis_app.py" in spec and 'name="Jarvis"' in spec and "console=False" in spec
    for heavy in ("faster_whisper", "ctranslate2", "scipy", "sklearn"):
        assert f'"{heavy}"' in spec
    assert "PrivilegesRequired=lowest" in iss and "JarvisSetup-{#AppVersion}" in iss and "--reset-data" in iss
    assert "Tasks: desktopicon" in iss and "Tasks: startup" in iss
    assert "jarvis.spec" in build and "jarvis.iss" in build and "JARVIS_SIGN_CERT" in build and "--selftest" in build
    assert (ROOT / "packaging" / "jarvis.ico").exists() and (ROOT / "LICENSE").read_text().startswith("MIT License")


def test_entry_point_dispatch(monkeypatch):
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import jarvis_app

    called = []
    monkeypatch.setattr("jarvis.setup_logic.reset_everything", lambda: called.append("reset"))
    assert jarvis_app.main(["--reset-data"]) == 0 and called == ["reset"]


def test_uninstall_steps_never_crash(monkeypatch):
    """The uninstaller runs these silently and waits: an exception must not become a crash dialog it waits on."""
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import jarvis_app

    def boom():
        raise RuntimeError("schtasks hung")

    monkeypatch.setattr("jarvis.alarms.remove_all", boom)
    monkeypatch.setattr("jarvis.setup_logic.reset_everything", boom)
    assert jarvis_app.main(["--remove-alarms"]) == 1
    assert jarvis_app.main(["--reset-data"]) == 1


def test_a_slow_schtasks_is_a_failure_not_a_crash(monkeypatch):
    import subprocess

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get("timeout"))

    monkeypatch.setattr(alarms.subprocess, "run", slow)
    code, output = REAL_SCHTASKS(["/Query", "/FO", "CSV", "/NH"])
    assert code == 1 and "timed out after 90 s" in output


def test_seed_data_copies_the_bundled_voice_cache(monkeypatch, tmp_path):
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import jarvis_app

    bundled = tmp_path / "bundle" / "tts_cache"
    bundled.mkdir(parents=True)
    (bundled / "abc.mp3").write_bytes(b"mp3")
    monkeypatch.setattr(config, "BASE_DIR", tmp_path / "bundle")
    monkeypatch.setattr(config, "TTS_CACHE_DIR", tmp_path / "data" / "tts_cache")
    jarvis_app.seed_data()
    assert (tmp_path / "data" / "tts_cache" / "abc.mp3").read_bytes() == b"mp3"
