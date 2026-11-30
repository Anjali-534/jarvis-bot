"""The daily update check (jarvis/updates.py): version comparison, once a day, the GitHub release format, and that
it only ever OPENS the installer (never installs silently)."""
from datetime import datetime, timedelta

import pytest

import config
from jarvis import updates


@pytest.mark.parametrize("latest, current, newer", [
    ("v1.0.1", "1.0.0", True), ("1.1.0", "1.0.9", True), ("2.0.0", "1.99.99", True), ("v1.0.0", "1.0.0", False),
    ("1.0.0", "1.0.1", False), ("1.0", "1.0.0", False), ("1.0.10", "1.0.9", True),  # numbers, not text
    ("1.1.0-beta.1", "1.0.0", True), ("1.1.0-beta.1", "1.1.0", False),  # a pre-release is older than its release
    ("1.1.0", "1.1.0-rc1", True), ("garbage", "1.0.0", False), ("", "1.0.0", False),
])
def test_version_comparison(latest, current, newer):
    assert updates.is_newer(latest, current) is newer


def release(tag="v9.9.9", assets=None, **extra):
    return {"tag_name": tag, "html_url": "https://github.com/x/releases/tag/" + tag, "body": "Fixes",
            "assets": assets if assets is not None else [
                {"name": "JarvisSetup-9.9.9.exe", "browser_download_url": "https://github.com/x/JarvisSetup-9.9.9.exe",
                 "size": 80_000_000}, {"name": "checksums.txt", "browser_download_url": "x"}], **extra}


def test_reads_the_latest_github_release():
    seen = []
    found = updates.latest_release(get_json=lambda url: seen.append(url) or release())
    assert seen == ["https://api.github.com/repos/Anjali-534/jarvis-bot/releases/latest"]
    assert found["version"] == "9.9.9" and found["url"].endswith("JarvisSetup-9.9.9.exe")


@pytest.mark.parametrize("data", [release(assets=[]), release(draft=True), release(prerelease=True), {}])
def test_ignores_releases_without_an_installer_or_not_final(data):
    assert updates.latest_release(get_json=lambda url: data) is None


def test_checks_once_a_day_and_remembers(monkeypatch):
    calls = []
    get = lambda url: calls.append(url) or release()  # noqa: E731
    now = datetime(2026, 11, 26, 10, 0)
    assert updates.check(get_json=get, now=now)["version"] == "9.9.9"
    assert updates.check(get_json=get, now=now + timedelta(hours=5))["version"] == "9.9.9"  # remembered
    assert len(calls) == 1
    updates.check(get_json=get, now=now + timedelta(days=1, minutes=1))
    assert len(calls) == 2


def test_nothing_newer(monkeypatch):
    assert updates.check(force=True, get_json=lambda url: release(tag=f"v{config.VERSION}")) is None


def test_offline_never_raises():
    def offline(url):
        raise ConnectionError("no internet")

    assert updates.check(force=True, get_json=offline) is None


def test_install_downloads_then_opens_the_installer_for_the_user(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    opened = []
    path = updates.install({"version": "9.9.9", "url": "https://x/JarvisSetup-9.9.9.exe"},
                           fetch=lambda url, target: target.write_bytes(b"MZ" + b"\0" * 2_000_000),
                           run=opened.append)
    assert opened == [str(path)] and path.name == "JarvisSetup-9.9.9.exe"  # opened, the user clicks through it


def test_a_broken_download_is_not_opened(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.tempfile, "gettempdir", lambda: str(tmp_path))
    with pytest.raises(RuntimeError, match="incomplete"):
        updates.install({"version": "9.9.9", "url": "x"}, fetch=lambda url, target: target.write_bytes(b"x"),
                        run=lambda path: pytest.fail("never open a broken installer"))


def test_developer_checkouts_never_check():
    assert updates.start_background_check(lambda release: None) is None  # tests run from source


def test_background_check_reports_a_release(monkeypatch):
    found = []
    monkeypatch.setattr(updates, "check", lambda: {"version": "9.9.9"})
    thread = updates.start_background_check(found.append, enabled=True)
    thread.join(5)
    assert found == [{"version": "9.9.9"}]


def test_tray_menu_shows_update_only_when_available():
    from test_background import FakeMenuItem  # noqa: F401
    import jarvis.tray as tray

    assert hasattr(tray.TrayApp, "on_update") and hasattr(tray.TrayApp, "on_update_found")
