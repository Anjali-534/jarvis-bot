"""The file index's own process, pausing it, and the last 50 searches."""
import os
import site
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import config
from jarvis import file_index, index_worker, priority, router, timing
from jarvis.skills import files
from test_deep_search import build, first, pc  # noqa: F401  (pc is a fixture)
from test_laptop_control import desk  # noqa: F401

REAL_POPEN, REAL_START = subprocess.Popen, file_index.start  # tests normally get a start() that does nothing

windows = pytest.mark.skipif(os.name != "nt", reason="Windows only")


def wait_for(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


@pytest.fixture
def home(monkeypatch):
    """A made-up user folder. Not pytest's: that's in AppData, which the index process never looks at."""
    with tempfile.TemporaryDirectory(prefix="jarvis-test-", dir=Path.home(), ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        folders = {name: root / name for name in ("Desktop", "Documents")}
        for path in folders.values():
            path.mkdir()
        monkeypatch.setattr(files, "known_folders", lambda: folders)
        monkeypatch.setattr(files, "index_roots", lambda: list(folders.values()))
        monkeypatch.setattr(Path, "home", lambda: root)
        monkeypatch.setattr(config, "LANGUAGE", "english")
        yield root
        file_index.reset()


@pytest.fixture
def worker(home, monkeypatch):
    monkeypatch.setattr(file_index, "USE_WORKER", True)
    monkeypatch.setattr(subprocess, "Popen", REAL_POPEN)
    monkeypatch.setenv("USERPROFILE", str(home))  # the process's home: nothing of the real user's
    monkeypatch.setenv("PYTHONUSERBASE", site.getuserbase())  # pywin32 may be installed there, below APPDATA
    monkeypatch.setenv("APPDATA", str(home / "none"))
    monkeypatch.setenv("AI_API_KEY", "not-for-the-worker")
    file_index.get().put("crawled", time.time())  # no crawl of the whole PC: only the live part
    file_index.get().scan([home])
    REAL_START()
    yield file_index._state["worker"]
    file_index.stop()
    router.TURN_HOOKS.remove(file_index._turn_hook)
    timing.MARK_HOOKS.remove(file_index._mark_hook)


@windows
def test_the_index_process_watches_at_a_low_priority_and_ends_with_jarvis(home, worker):
    import psutil

    assert worker is not None and file_index.running()
    process = psutil.Process(worker.process.pid)
    assert wait_for(lambda: file_index._see("watching"))
    family = [p for p in (process, *process.children()) if p.name().lower().startswith("python")]  # a virtual environment's python.exe starts the real one
    assert all(p.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS for p in family)
    assert family[-1].ionice() == psutil.IOPRIO_VERYLOW and "AI_API_KEY" not in family[-1].environ()
    assert "live watching" in file_index.sources()
    made = home / "Documents" / "purple elephant.txt"
    made.write_text("x")
    assert wait_for(lambda: first("purple elephant") == made.name)
    made.unlink()
    assert wait_for(lambda: first("purple elephant") is None)
    file_index.stop()
    assert not file_index.running() and wait_for(lambda: not process.is_running(), 5)


@windows
def test_the_worker_waits_while_you_talk(home, worker):
    assert wait_for(lambda: file_index._see("watching"))
    file_index._turn_hook("begin", None, None)
    before = file_index._see("changes")
    (home / "Documents" / "silent turtle.txt").write_text("x")
    time.sleep(3)
    assert file_index._see("changes") == before
    file_index._set("hold", 0.0)
    assert wait_for(lambda: file_index._see("changes") > before) and first("silent turtle") == "silent turtle.txt"


@windows
def test_the_installed_app_starts_it_on_a_brand_new_pc(monkeypatch, tmp_path):
    """The packaged app's self-test caught this: its folder didn't exist yet, so Windows refused to start it."""
    started = []

    class Process:
        pid = 1

    monkeypatch.setattr(config, "FROZEN", True)
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path / "not" / "there yet")
    monkeypatch.setattr(subprocess, "Popen", lambda command, cwd, **k: started.append((command, os.path.isdir(cwd))) or Process())
    index_worker.Worker([tmp_path])._launch()
    assert started == [([sys.executable, "--index-worker"], True)]


@windows
def test_it_ends_when_jarvis_dies(tmp_path):
    code = ("import sys, time, config, pathlib\nfrom jarvis import index_worker\n"
            "w = index_worker.Worker([config.LOCAL_DIR]); w.start(); print(w.process.pid, flush=True); time.sleep(60)")
    env = {**os.environ, "JARVIS_HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path), "PYTHONPATH": str(config.REPO_DIR)}
    (tmp_path / "home").mkdir()
    jarvis = REAL_POPEN([sys.executable, "-c", code], cwd=config.REPO_DIR, env=env, stdout=subprocess.PIPE, text=True)
    import psutil

    worker = psutil.Process(int(jarvis.stdout.readline()))
    family = [jarvis.pid, *(p.pid for p in psutil.Process(jarvis.pid).children(recursive=True))]
    assert worker.pid in family
    for p in psutil.Process(jarvis.pid).children():
        if p.pid != worker.pid and p.name().lower().startswith("python") and "index_worker" not in " ".join(p.cmdline()):
            p.kill()  # a virtual environment's real python
    jarvis.kill()
    assert wait_for(lambda: not worker.is_running(), 30)


@windows
def test_a_turn_doesnt_wait_long_for_the_worker_writing(home, worker):
    import sqlite3

    index = file_index.get()
    busy = sqlite3.connect(index.path)
    busy.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        index.picked("acme", str(home / "Desktop"))  # not remembered, but no error either
        assert time.monotonic() - started < 5
        assert index.picked("acme") is None and file_index.search("documents") is not None
    finally:
        busy.rollback()
        busy.close()


def test_without_a_second_process_it_still_works(pc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(file_index, "USE_WORKER", True)

    def refuse(self):
        raise OSError("blocked")

    monkeypatch.setattr(index_worker.Worker, "_launch", refuse)
    assert not file_index._start_worker() and file_index._state["shared"] is None
    assert first("anjali") == "ANJALI"


# ---------------------------------------------------------------- pausing
def test_talking_pauses_the_index():
    file_index._mark_hook("end")
    assert not file_index.held()
    file_index._mark_hook("wake")
    assert file_index.held()


def test_marks_reach_the_index(monkeypatch):
    seen = []
    monkeypatch.setattr(timing, "MARK_HOOKS", [seen.append])
    timing.mark("speech")
    assert seen == ["speech"]


def test_a_search_pauses_it_only_while_it_runs(pc):  # noqa: F811
    with file_index._searching():
        assert file_index.held()
    assert not file_index.held()
    file_index.hold(60)
    first("anjali")
    assert file_index.held()  # the voice turn it's part of isn't over


@windows
def test_the_search_really_goes_first():
    """The first version of this set nothing at all: Windows refused the cut-off thread handle, silently."""
    assert priority.set_thread(0) == 0
    with file_index._searching():
        assert priority.set_thread(priority.HIGHEST) == priority.HIGHEST
    assert priority.set_thread(0) == 0
    file_index._low_priority()
    assert priority.set_thread(0) == priority.BELOW_NORMAL


# ---------------------------------------------------------------- the last 50 searches
@pytest.fixture
def looked(pc, monkeypatch):  # noqa: F811
    first("anjali")
    file_index.forget_searches()
    asked, real = [], file_index._search
    monkeypatch.setattr(file_index, "_search", lambda query, said, *rest: asked.append(said) or real(query, said, *rest))
    return asked


def test_the_same_search_again_is_remembered(looked):
    assert first("anjali") == first("Anjali ") == "ANJALI"
    assert looked == ["anjali"]


def test_a_change_forgets_it(pc, looked):  # noqa: F811
    first("anjali")
    files.add_to_index(build(pc["root"], "Desktop/banana.txt") or pc["Desktop"] / "banana.txt")
    first("anjali")
    file_index.get().note_opened(str(pc["Desktop"] / "ANJALI"))
    first("anjali")
    assert len(looked) == 3


def test_a_deleted_result_isnt_offered_again(pc, looked):  # noqa: F811
    build(pc["root"], "Desktop/lonely cactus.txt")
    files.add_to_index(pc["Desktop"] / "lonely cactus.txt")
    assert first("lonely cactus") == "lonely cactus.txt"
    (pc["Desktop"] / "lonely cactus.txt").unlink()
    assert first("lonely cactus") is None


def test_only_fifty_and_only_good_ones(pc, looked):  # noqa: F811
    first("no such thing at all")
    assert not file_index._searches
    for i in range(60):
        file_index.search("anjali" + " " * i + ("folder" if i % 2 else "")), file_index.search(f"anjali {i}")
    assert len(file_index._searches) <= file_index.REMEMBERED


def test_during_the_first_crawl_results_stay_good_for_a_minute(looked, monkeypatch):
    first("anjali")
    file_index._set("phase", "crawl")
    file_index.changed()
    first("anjali")
    assert len(looked) == 1
    file_index._set("phase", "")
    first("anjali")
    assert len(looked) == 2
