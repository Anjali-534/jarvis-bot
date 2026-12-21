"""This PC's files (index, caches, logs, voice clips) leave the synced data folder, once, without losing anything."""
import os
import sqlite3

import pytest

from jarvis import local_data


@pytest.fixture
def places(tmp_path):
    source, target = tmp_path / "OneDrive" / "data", tmp_path / "local" / "Jarvis"
    for rel in ("cache.json", "logs/jarvis.log", "logs/old/a.log", "wake/clips/1/yes.wav", "tts_cache/hi.mp3",
                "settings.json", "memory.json", "chats/c1.json", "file_index.json"):
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rel)
    return source, target


def test_moves_this_pcs_files_and_leaves_yours(places):
    source, target = places
    moved = local_data.move(source, target)
    assert set(moved) == {"cache.json", "logs", "tts_cache", "wake"}
    assert sorted(p.name for p in source.iterdir()) == ["chats", "memory.json", "settings.json"]
    assert (target / "logs" / "old" / "a.log").read_text() == "logs/old/a.log"
    assert (target / "wake" / "clips" / "1" / "yes.wav").exists() and not (target / "file_index.json").exists()
    assert local_data.move(source, target) == []  # nothing left to do


def test_the_newer_copy_wins(places):
    source, target = places
    target.mkdir(parents=True)
    (target / "cache.json").write_text("newer")
    os.utime(source / "cache.json", (1, 1))
    local_data.move(source, target)
    assert (target / "cache.json").read_text() == "newer" and not (source / "cache.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows locks open files")
def test_a_database_in_use_stays_whole_until_the_next_start(places):
    source, target = places
    db = sqlite3.connect(source / "file_index.db")
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("CREATE TABLE t(x)")
    db.execute("INSERT INTO t VALUES(7)")
    db.commit()
    assert "file_index.db" not in local_data.move(source, target)
    assert (source / "file_index.db").exists() and (source / "file_index.db-wal").exists()
    assert not (target / "file_index.db").exists()
    db.close()
    assert "file_index.db" in local_data.move(source, target)
    moved = sqlite3.connect(target / "file_index.db")
    assert moved.execute("SELECT x FROM t").fetchone() == (7,)
    moved.close()


def test_one_folder_for_everything_moves_nothing(places):
    source, _ = places
    assert local_data.move(source, source) == [] and (source / "cache.json").exists()
    assert local_data.move(source / "missing", source) == []
