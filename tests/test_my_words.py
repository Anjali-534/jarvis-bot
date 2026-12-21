"""Your own words: learned from a correction, used by the file search before anything else, listed in Settings."""
import pytest

import config
from jarvis import learning, my_words
from jarvis.skills import files
from test_deep_search import build, pc  # noqa: F401  (pc is a fixture)
from test_laptop_control import desk, handle, make_ctx  # noqa: F401


@pytest.fixture
def world(pc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    build(pc["root"], "Desktop/google/logo.png", "Documents/Work/taxes/2026.txt", "Desktop/gogoo/plan.txt")
    files.reset_index()
    learning.reset()
    files._last_opened["path"] = None
    return pc


def open_google(world):
    handle(make_ctx(), "open google folder")
    return world["opened"][-1]


def test_a_correction_teaches_both_what_you_say_and_what_was_heard(world):
    assert open_google(world) == "google"  # what was heard
    ctx = make_ctx(["haan"])
    assert handle(ctx, "galat, gogoo matlab mera project folder") == "teach word"
    assert "'gogoo' aur 'google' matlab gogoo folder, Desktop pe, hai na?" in ctx.voice.said[0]
    assert world["opened"][-1] == "gogoo"  # and it does what you wanted
    assert {w["said"] for w in my_words.listed()} == {"gogoo", "google"}
    assert open_google(world) == "gogoo"
    handle(make_ctx(), "google folder kholo")
    assert world["opened"][-1] == "gogoo"


def test_heard_wrong_in_the_correction_too(world):
    open_google(world)
    handle(make_ctx(["haan"]), "galat google matlab mera project folder")  # not the one that was just opened
    assert open_google(world) == "gogoo"


def test_nothing_sounds_like_it_so_it_asks(world):
    ctx = make_ctx(["gogoo", "haan"])
    assert my_words.teach(ctx, "zzz", "mera project folder")[0].endswith("gogoo") and len(ctx.voice.said) == 2


@pytest.mark.parametrize("said, phrase, value", [
    ("galat, gogoo matlab mera project folder", "gogoo", "mera project folder"),
    ("nahi gogoo ka matlab mera project folder hai", "gogoo", "mera project folder"),
    ("wrong, by gogoo I mean my project folder", "gogoo", "my project folder"),
    ("no, gogoo means the hamara book bank folder.", "gogoo", "the hamara book bank folder"),
    ("nahi, mera matlab tha open notepad", None, None), ("galat", None, None), ("gogoo matlab kya hai", None, None),
    ("nahi, iska matlab kya hai", None, None),
])
def test_what_counts_as_teaching_a_word(said, phrase, value):
    assert my_words.correction(said) == ((phrase, value) if phrase else None)


def test_just_talking_isnt_teaching(world):
    ctx = make_ctx()
    assert my_words.handle_correction(ctx, "no, love means trust") is None and ctx.voice.said == []


def test_a_named_folder(world):
    ctx = make_ctx(["yes"])
    handle(ctx, "galat, office matlab taxes folder")
    assert world["opened"] == ["taxes"]
    handle(make_ctx(), "office folder kholo")
    assert world["opened"][-1] == "taxes"


def test_a_no_keeps_nothing(world):
    handle(make_ctx(["nahi"]), "galat, gogoo matlab mera project folder")
    assert my_words.listed() == [] and world["opened"] == []


def test_your_word_is_only_for_files(world, monkeypatch):
    learning.set_alias("path", "google", str(world["Desktop"] / "gogoo"))
    import re

    ctx = make_ctx()
    assert files.open_file(ctx, "open google", re.match(r"open (.+)", "open google")) is None  # the website
    assert learning.apply_aliases("search google for cats") == "search google for cats"
    assert open_google(world) == "gogoo"


def test_your_word_among_others(world):
    learning.set_alias("path", "google", str(world["Desktop"] / "gogoo"))
    assert my_words.in_index_words("google pitch deck") == "gogoo pitch deck"
    assert my_words.in_index_words("googled things") == "googled things"
    assert my_words.place_for("the google folder") and my_words.place_for("google pitch deck") is None


def test_something_in_the_folder_you_have_a_word_for(world):
    build(world["root"], "Downloads/pitch deck.pptx")
    files.reset_index()
    learning.set_alias("path", "google", str(world["Desktop"] / "gogoo"))
    assert "gogoo" in files.rank("google pitch deck")[0][1].path
    assert files.rank("google folder mein bogie pitch deck v2")[0][1].name == "Bogie_Pitch_Deck_v2.pptx"
    assert files.rank("pitch deck")[0][1].name == "pitch deck.pptx"


def test_google_folder_isnt_a_web_search(world, monkeypatch):
    from jarvis.skills import browse

    monkeypatch.setattr(browse, "look_up", lambda ctx, query, **k: f"searched {query}")
    assert handle(make_ctx(), "google folder kholo") == "open file" and world["opened"] == ["google"]
    assert handle(make_ctx(), "google cat videos") == "web search"
    assert handle(make_ctx(), "google how to open a folder in linux") == "web search"


def test_a_place_that_is_gone_is_ignored(world):
    learning.set_alias("path", "google", str(world["Desktop"] / "moved away"))
    assert open_google(world) == "google" and my_words.listed()[0]["missing"]


def test_teaching_again_replaces_the_old_meaning(world):
    learning.set_alias("path", "office", str(world["Desktop"] / "gogoo"))
    handle(make_ctx(["haan"]), "office matlab taxes folder")
    assert [w["meaning"].endswith("taxes") for w in my_words.listed()] == [True]


def test_paused_learning_uses_none(world):
    learning.set_alias("path", "google", str(world["Desktop"] / "gogoo"))
    learning.set_paused(True)
    try:
        assert open_google(world) == "google"
    finally:
        learning.set_paused(False)


def test_adding_in_settings(world):
    assert my_words.add("google", str(world["Desktop"] / "gogoo")) == ""
    assert my_words.add("mera kaam", "taxes folder") == ""
    assert my_words.add("mummy", "Mummy Ji") == ""
    kinds = {w["said"]: w["kind"] for w in my_words.listed()}
    assert kinds == {"google": "path", "mera kaam": "path", "mummy": "thing"}
    for bad in (("", "x"), ("the folder", "x"), ("x y", ""), ("nope", "D:\\not\\there"), ("nope", "unicorn budget folder")):
        assert my_words.add(*bad), bad
    learning.delete_item(next(w["id"] for w in my_words.listed() if w["said"] == "mummy"))
    assert len(my_words.listed()) == 2
