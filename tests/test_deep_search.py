"""Find anything by name: how spoken names are matched, ranking, the index, live changes, asking when it's unclear."""
import os
import time
from pathlib import Path

import pytest

import config
from jarvis import actions, file_index, names, setup_logic
from jarvis.skills import app_index, files
from test_laptop_control import as_if_on_d_drive, desk, handle, make_ctx  # noqa: F401  (desk is a fixture)


def build(root, *paths, days=100):
    """Make files (and folders, ending in /) under root, all last changed `days` ago."""
    stamp = time.time() - days * 86400
    for rel in paths:
        path = root / rel
        if rel.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("never read", encoding="utf-8")
        os.utime(path, (stamp, stamp))


@pytest.fixture
def pc(monkeypatch, tmp_path, desk):  # noqa: F811
    as_if_on_d_drive(monkeypatch, tmp_path)
    root = tmp_path / "pc"
    folders = {name: root / name for name in ("Desktop", "Documents", "Downloads")}
    for path in folders.values():
        path.mkdir(parents=True)
    build(root, "Desktop/ANJALI/jarvis/main.py", "Desktop/hamarabookbank/hbb-web/package.json",
          "Desktop/gogoo/pitch/Bogie_Pitch_Deck_v2.pptx", "Desktop/gogoo/pitch/old/Bogie_Pitch_Deck_v1.pptx",
          "Documents/Work/2026/Anjali_Resume_2026.pdf", "Downloads/invoice-nov-01.pdf",
          "Downloads/a/b/c/d/e/f/g/h/i/j/k/deepest treasure map.txt", "Desktop/site/dist/bogie.js",
          "Desktop/site/node_modules/bogie/index.js", "Desktop/New folder/")
    monkeypatch.setattr(config, "LANGUAGE", "english")
    monkeypatch.setattr(files, "known_folders", lambda: folders)
    monkeypatch.setattr(files, "index_roots", lambda: list(folders.values()))
    monkeypatch.setattr(Path, "home", lambda: root)
    opened, shown = [], []
    monkeypatch.setattr(files, "open_path", lambda p: opened.append(Path(p).name))
    monkeypatch.setattr(files, "reveal", lambda p: shown.append(Path(p).name))
    files.reset_index()
    return {"root": root, "opened": opened, "shown": shown, **folders}


def first(said):
    ranked = files.rank(said)
    return ranked[0][1].name if ranked else None


# ---------------------------------------------------------------- normalising
@pytest.mark.parametrize("name, words", [
    ("Bogie_Pitch-Deck.final", "bogie pitch deck final"), ("BogiePitchDeck", "bogie pitch deck"),
    ("PDFReport", "pdf report"), ("v2final", "v 2 final"), ("report_01", "report 1"), ("बोगी पिच", "bogi pich"),
    ("final final", "final final"), ("IMG_20261217", "img 20261217"),
])
def test_split_name(name, words):
    assert names.split_name(name) == words.split()


def test_machine_made_names_stay_one_word():
    assert len(names.split_name("452101c8-35ed-4f98-8064-44c44fb6e724")) == 1


@pytest.mark.parametrize("said, digits", [
    ("v two", "v 2"), ("twenty twenty six", "2026"), ("nineteen ninety nine", "1999"), ("twenty six", "26"),
    ("two thousand twenty six", "2026"), ("two thousand and five", "2005"), ("three hundred", "300"),
    ("one two three", "1 2 3"), ("plan nine final", "plan 9 final"),
])
def test_number_words(said, digits):
    assert names.numbers(said.split()) == digits.split()


def test_transliteration():
    assert names.romanize("बोगी") == "bogi"
    assert names.romanize("रिज्यूमे") == "resume"
    assert names.similarity(names.split_name("अंजलि")[0], "anjali") >= 0.9


@pytest.mark.parametrize("said, real", [("pich", "pitch"), ("bogi", "bogie"), ("bogey", "bogie"), ("dek", "deck"),
                                        ("kitaab", "kitab"), ("telly", "tally"), ("projects", "project")])
def test_words_that_sound_alike(said, real):
    assert names.similarity(said, real) >= 0.88


@pytest.mark.parametrize("said, real", [("cat", "car"), ("deck", "dog"), ("resume", "summer"), ("2026", "2025"),
                                        ("anjali", "angular")])
def test_words_that_dont(said, real):
    assert names.similarity(said, real) < 0.7


@pytest.mark.parametrize("hindi, real", [
    ("प्राइवेसी", "privacy"), ("कैंसिलेशन", "cancellation"), ("कवर", "cover"), ("टेंप्लेट", "template"),
    ("बैलून", "balloon"), ("इनवॉइस", "invoice"), ("प्लेटफॉर्म", "platform"), ("एक्सट्रैक्टर", "extractor"),
])
def test_english_words_in_hindi_script(hindi, real):
    """The Hindi recogniser gets the consonants right, not the vowels."""
    assert names.similarity(names.split_name(hindi)[0], real) >= 0.84


def test_spelled_out_letters():
    assert names.romanize("जीएसटी-9 नोटिस") == "gst 9 notis" and names.romanize("जी एस टी") == "gst"
    assert names.romanize("पीडीएफ") == "pdf" and names.romanize("राम के नोट") .split()[1] == "ke"


def test_shortened_and_swapped_words():
    assert names.similarity("balance", "bal") >= 0.7 and names.similarity("rait", "ride") >= 0.7
    assert names.similarity("android", "and") < 0.7


def test_extension_without_its_dot_and_misheard_zip():
    assert ".py" in names.parse("generate privacy pdfs py").exts
    assert ".zip" in names.parse("platform tools ship").exts
    assert not names.parse("ship").exts
    query = names.parse("driver app folder")  # the app may be part of the folder's name
    assert query.folder and not query.app and query.hard == ["driver"] and "app" in query.words


def test_type_words_and_extensions():
    query = names.parse("meri bogie pitch deck ppt")
    assert query.hard == ["bogie", "pitch"] and ".pptx" in query.exts and query.file and not query.folder
    assert names.parse("anjali fold").folder and names.parse("bogie directory").folder
    assert names.parse("main dot py").exts == {".py"} and names.parse("p d f invoice").exts == {".pdf"}
    assert names.parse("obs software").app
    assert names.parse("new folder").words == ["new"]


# ---------------------------------------------------------------- finding
@pytest.mark.parametrize("said, found", [
    ("bogi pich deck", "Bogie_Pitch_Deck_v2.pptx"), ("bogie pitch deck v one", "Bogie_Pitch_Deck_v1.pptx"),
    ("bogie pitch deck version two", "Bogie_Pitch_Deck_v2.pptx"), ("anjali", "ANJALI"), ("anjali folder", "ANJALI"),
    ("resume", "Anjali_Resume_2026.pdf"), ("meri resume", "Anjali_Resume_2026.pdf"),
    ("resume twenty twenty six", "Anjali_Resume_2026.pdf"), ("hamara book bank", "hamarabookbank"),
    ("humara book bank folder", "hamarabookbank"), ("बोगी पिच डेक", "Bogie_Pitch_Deck_v2.pptx"),
    ("अंजलि फोल्डर", "ANJALI"), ("treasure map", "deepest treasure map.txt"), ("invoice nov", "invoice-nov-01.pdf"),
    ("new folder", "New folder"), ("main dot py", "main.py"), ("jarvis fold", "jarvis"),
])
def test_finds_by_name(pc, said, found):
    assert first(said) == found


def test_one_word_heard_wrong(pc):
    build(pc["root"], "Desktop/app/test_model_recovery.py", "Desktop/app/PrivacyNote.tsx", "Desktop/app/app_index.py",
          "Desktop/driver/", "Desktop/driver-app/", "Desktop/app/You Tube links.txt")
    files.reset_index()
    assert first("best model recovery file") == "test_model_recovery.py"
    assert first("privacy note 5") == "PrivacyNote.tsx"
    assert first("अपेंडिक्स फाइल") == "app_index.py"
    assert first("driver app folder") == "driver-app"
    assert first("youtube links") == "You Tube links.txt"
    assert first("banana holiday folder") is None  # nothing like it: nothing, not the nearest thing


def test_jarvis_folder_opens_but_is_never_changed(pc, monkeypatch):
    """Seen live: "open jarvis folder" was refused as a system folder, and asked about jarvis\\jarvis."""
    own = pc["Desktop"] / "ANJALI" / "jarvis"
    build(pc["root"], "Desktop/ANJALI/jarvis/jarvis/app.py")
    files.reset_index()
    monkeypatch.setattr(config, "BASE_DIR", Path(r"D:\testhome\pc\Desktop\ANJALI\jarvis"))  # own, as the guard sees it
    shown = []
    monkeypatch.setattr(files, "open_path", lambda p: shown.append(Path(p)))
    handle(make_ctx(), "open jarvis folder")
    assert shown == [own]
    for verb in ("delete", "rename", "move"):
        with pytest.raises(Exception, match="off limits"):
            actions.guard(own, verb)
    with pytest.raises(Exception, match="off limits"):
        actions.guard(Path(r"C:\Windows\System32"), "open")


def test_a_weak_match_is_asked_about_not_opened(pc, monkeypatch):
    entry = file_index.Entry(str(pc["Desktop"] / "ANJALI"), time.time(), True)
    monkeypatch.setattr(files, "rank", lambda *args, **kwargs: [(0.6, entry)])
    ctx = make_ctx(answers=["no"])
    handle(ctx, "open anjuman folder")
    assert pc["opened"] == [] and any("ANJALI" in line for line in ctx.voice.said)
    handle(make_ctx(answers=["yes"]), "open anjuman folder")
    assert pc["opened"] == ["ANJALI"]


def test_a_new_matcher_redoes_the_words_without_a_crawl(pc, monkeypatch):
    first("anjali")
    index = file_index.get()
    index.rebuild_words()
    assert index.get("matcher") == str(names.VERSION) and first("bogi pich deck") == "Bogie_Pitch_Deck_v2.pptx"
    index.remove(pc["Desktop"] / "gogoo")
    assert first("bogi pich deck") is None
    left = index.db.execute("SELECT COUNT(*) FROM has WHERE file NOT IN (SELECT id FROM files)").fetchone()[0]
    assert left == 0


def test_type_words_steer(pc):
    build(pc["root"], "Desktop/reports/budget/", "Documents/budget.pdf", "Documents/budget.xlsx", "Documents/budget.png")
    files.reset_index()
    assert first("budget folder") == "budget"
    assert first("budget pdf") == "budget.pdf"
    assert first("budget excel") == "budget.xlsx"
    assert first("budget photo") == "budget.png"
    ranked = files.rank("budget file")
    assert not ranked[0][1].is_dir


def test_ranking_order(pc):
    build(pc["root"], "Documents/tax.pdf", "Documents/tax 2025 final.pdf", "Documents/taxi.pdf")
    build(pc["root"], "Documents/tax notes.pdf", days=1)
    files.reset_index()
    order = [e.name for _, e in files.rank("tax")]
    assert order[0] == "tax.pdf"                                         # the exact name
    assert order.index("tax notes.pdf") < order.index("tax 2025 final.pdf")  # recent before old
    assert order.index("tax 2025 final.pdf") < order.index("taxi.pdf")   # the whole word before a similar one


def test_what_you_open_often_comes_first(pc):
    build(pc["root"], "Documents/plan a.txt", "Documents/plan b.txt")
    files.reset_index()
    files.rank("plan")
    for _ in range(4):
        file_index.get().note_opened(str(pc["Documents"] / "plan b.txt"))
    assert first("plan") == "plan b.txt"


def test_shallow_first_your_folders_first_and_build_output_last(pc):
    build(pc["root"], "Documents/x/y/z/ledger.txt", "Documents/ledger.txt", "Documents/build/ledger.txt")
    build(pc["root"].parent / "other", "ledger.txt")
    files.reset_index()
    file_index.get().scan([pc["Documents"], pc["root"].parent / "other"])
    file_index.get().put("quick", 1)
    paths = [Path(e.path).parent.name for _, e in files.rank("ledger")]
    assert paths[0] == "Documents" and paths[-1] == "build"
    assert paths.index("Documents") < paths.index("other")


# ---------------------------------------------------------------- the index
def test_any_depth_and_never_reads_a_file(pc, monkeypatch):
    def no_reading(*args, **kwargs):
        raise AssertionError("the index must never open files")

    monkeypatch.setattr("builtins.open", no_reading)
    assert first("deepest treasure map") == "deepest treasure map.txt"


def test_exclusions(pc, monkeypatch):
    found = {r[0] for r in (files.rank("bogie"), file_index.get().db.execute("SELECT name FROM files"))[1]}
    assert "node_modules" not in found and "index.js" not in found and "bogie.js" in found  # dist is only ranked low
    skip = file_index.Skipper(["node_modules", "*_cache", r"?:\Windows", r"go\pkg\mod"])
    assert skip(r"D:\x\node_modules") and skip(r"D:\x\tts_cache") and skip(r"D:\Windows") and skip(r"D:\me\go\pkg\mod")
    assert not skip(r"D:\flutter\windows") and not skip(r"D:\me\go\pkg") and not skip(r"D:\node_modules_notes")


def test_changed_exclusions_apply_on_the_next_crawl(pc, monkeypatch):
    monkeypatch.setattr(file_index, "crawl_roots", lambda: [(pc["root"], 1.0)])
    assert file_index.crawl(rest=None)
    assert file_index.ready() and first("hamara book bank") == "hamarabookbank"
    monkeypatch.setattr(config, "INDEX_EXCLUDE", config.INDEX_EXCLUDE + ";hamarabookbank")
    file_index.crawl(rest=None)
    assert first("hamara book bank") is None and first("anjali") == "ANJALI"
    monkeypatch.setattr(config, "INDEX_EXCLUDE", config.DEFAULT_INDEX_EXCLUDE)
    file_index.crawl(rest=None)
    assert first("hamara book bank") == "hamarabookbank"


def test_exclusion_settings():
    clean, errors = setup_logic.validate_exclusions('node_modules\n "D:\\Backups"\n\nnode_modules')
    assert clean == {"INDEX_EXCLUDE": "node_modules;D:\\Backups"} and not errors
    for bad in ("*", "C:\\", "?:\\*", "a|b"):
        assert setup_logic.validate_exclusions(bad)[1], bad
    assert setup_logic.validate_exclusions("")[0]["INDEX_EXCLUDE"] == config.DEFAULT_INDEX_EXCLUDE


def test_rescan_only_relists_changed_folders(pc, monkeypatch):
    monkeypatch.setattr(file_index, "crawl_roots", lambda: [(pc["root"], 1.0)])
    file_index.crawl(rest=None)
    listed, real = [], file_index.listing
    monkeypatch.setattr(file_index, "listing", lambda path: listed.append(Path(path).name) or real(path))
    file_index.crawl(rest=None)
    assert listed == []
    (pc["Documents"] / "Work" / "brand new idea.txt").write_text("x")
    file_index.crawl(rest=None)
    assert listed == ["Work"] and first("brand new idea") == "brand new idea.txt"


def test_an_interrupted_crawl_carries_on(pc, monkeypatch):
    monkeypatch.setattr(file_index, "crawl_roots", lambda: [(pc["root"], 1.0)])
    steps = []

    def rest(worked):
        steps.append(worked)
        if len(steps) == 4:
            file_index._stop.set()

    try:
        assert not file_index.crawl(rest=rest) and not file_index.ready()
    finally:
        file_index._stop.clear()
    assert file_index.crawl(rest=None) and file_index.ready()
    assert first("treasure map") == "deepest treasure map.txt"


def test_progress_note_and_waiting_while_you_talk(monkeypatch):
    file_index._state.update(phase="crawl", progress=0.402)
    assert file_index.progress_note() == "Indexing your files… 40%"
    file_index._turn_hook("begin", None, None)
    assert file_index._state["hold"] > time.monotonic() + 60
    file_index._turn_hook("end", None, None)
    assert file_index._state["hold"] < time.monotonic() + 10
    file_index._state["hold"] = time.monotonic() + 0.4
    started = time.monotonic()
    file_index._rest(0.0)
    assert time.monotonic() - started >= 0.35


def test_nightly():
    from datetime import datetime

    night, noon = datetime(2026, 12, 22, 3), datetime(2026, 12, 22, 12)
    assert file_index.nightly_due(night.timestamp() - 13 * 3600, night)
    assert not file_index.nightly_due(noon.timestamp() - 13 * 3600, noon)
    assert file_index.nightly_due(noon.timestamp() - 25 * 3600, noon) and file_index.nightly_due(None, noon)


def test_a_damaged_index_is_rebuilt(pc):
    config.FILE_INDEX_DB.parent.mkdir(parents=True, exist_ok=True)
    config.FILE_INDEX_DB.write_bytes(b"not a database at all, sorry" * 100)
    assert first("anjali") == "ANJALI"


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_live_create_rename_delete(pc):
    assert first("anjali") == "ANJALI"
    watcher = file_index.Watcher(roots=[(pc["root"], True)])
    watcher.start()
    assert watcher.watching.wait(5)

    def wait_for(said, name):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if first(said) == name:
                return True
            time.sleep(0.2)
        return False

    try:
        made = pc["Desktop"] / "ANJALI" / "zebra crossing plan.txt"
        made.write_text("x")
        assert wait_for("zebra crossing plan", made.name)
        made.rename(made.with_name("giraffe tower plan.txt"))
        assert wait_for("giraffe tower", "giraffe tower plan.txt")
        assert first("zebra crossing") != made.name
        made.with_name("giraffe tower plan.txt").unlink()
        assert wait_for("giraffe tower", None)
        build(pc["root"], "Desktop/yellow submarine/inside/periscope.txt")  # a whole new folder
        assert wait_for("periscope", "periscope.txt")
    finally:
        watcher.join(5)
    assert not watcher.is_alive()


# ---------------------------------------------------------------- the other sources
def test_everything_adds_what_the_index_misses(pc, monkeypatch, tmp_path):
    extra = tmp_path / "other drive" / "Quarterly Unicorn.txt"
    build(tmp_path, "other drive/Quarterly Unicorn.txt")
    asked = []
    monkeypatch.setattr(file_index, "es_path", lambda: "es.exe")
    monkeypatch.setattr(file_index, "_run_es", lambda exe, args: asked.append(args) or [str(extra)])
    monkeypatch.setattr(file_index.Skipper, "inside", lambda self, path, root: False)
    assert first("quarterly unicorn") == "Quarterly Unicorn.txt"
    assert any("unicorn" in part for part in asked[0])
    monkeypatch.setattr(file_index, "_run_es", lambda exe, args: None)  # Everything isn't running
    assert first("anjali") == "ANJALI"


def test_windows_recent_list_counts_as_opened(pc, monkeypatch):
    build(pc["root"], "Documents/draft one.txt", "Documents/draft two.txt")
    files.reset_index()
    target = str(pc["Documents"] / "draft two.txt")
    monkeypatch.setattr(file_index, "recent_items", lambda since=0.0: [(target, time.time())])
    files.rank("draft")
    file_index.learn_recent(file_index.get())
    assert first("draft") == "draft two.txt"
    assert any("Windows Search: off" in s for s in file_index.sources())


# ---------------------------------------------------------------- talking about them
def test_a_clear_winner_opens_without_asking(pc):
    ctx = make_ctx()
    assert handle(ctx, "open hamara book bank folder") == "open file"
    assert pc["opened"] == ["hamarabookbank"] and len(ctx.voice.said) == 1


@pytest.fixture
def twins(pc):
    build(pc["root"], "Desktop/ANJALI/spec sheet.txt", "Documents/Work/spec sheet.txt")
    files.reset_index()
    return pc


@pytest.mark.parametrize("answer, folder", [("pehla", 0), ("the second one", 1), ("work wala", "Work"),
                                            ("anjali wala", "ANJALI"), ("desktop pe jo hai", "ANJALI"), ("दूसरा", 1)])
def test_close_matches_ask_with_the_place(twins, answer, folder, monkeypatch):
    shown = []
    monkeypatch.setattr(files, "open_path", lambda p: shown.append(Path(p).parent.name))
    ranked = [Path(e.path).parent.name for _, e in files.rank("spec sheet")][:2]
    ctx = make_ctx([answer])
    handle(ctx, "open spec sheet file")
    assert "in the ANJALI folder in Desktop" in ctx.voice.said[0] and "in the Work folder in Documents" in ctx.voice.said[0]
    assert shown == [ranked[folder] if isinstance(folder, int) else folder]
    handle(make_ctx(), "open spec sheet file")  # said again: the one you picked, without asking
    assert shown[1] == shown[0]


def test_asked_in_hinglish(twins, monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    ctx = make_ctx(["pehla"])
    handle(ctx, "spec sheet file kholo")
    assert "Desktop pe ANJALI mein" in ctx.voice.said[0] and "Documents ke Work folder mein" in ctx.voice.said[0]
    assert twins["opened"] == ["spec sheet.txt"]


def test_saying_none_opens_nothing(twins):
    handle(make_ctx(["koi nahi"]), "open spec sheet file")
    assert twins["opened"] == []


def test_pick_by_drive():
    options = [files.Entry(r"C:\a\plan.txt", 0), files.Entry(r"D:\b\plan.txt", 0)]
    assert files.pick_place("D drive wala", options) is options[1]
    assert files.pick_place("c drive", options) is options[0]
    assert files.where_hi(options[1]) == "D drive pe b mein" and files.where(options[1]) == "in the b folder on the D drive"


def test_where_is_it_shows_it_in_explorer(pc):
    ctx = make_ctx()
    assert handle(ctx, "meri resume kahan hai") == "find file"
    assert pc["shown"] == ["Anjali_Resume_2026.pdf"] and pc["opened"] == []
    assert "in the 2026 folder in Documents" in ctx.voice.last
    assert handle(make_ctx(), "open the folder of bogie pitch deck v2") == "open file"
    assert pc["shown"][-1] == "Bogie_Pitch_Deck_v2.pptx"


def test_an_app_and_a_folder_with_the_same_name_ask_once(pc, monkeypatch):
    build(pc["root"], "Desktop/Figma/")
    files.reset_index()
    apps = [{"name": "Figma", "kind": "store", "target": "figma!app", "exe": ""}]
    monkeypatch.setattr(app_index, "load", lambda refresh=False: apps)
    launched = []
    monkeypatch.setattr(app_index, "launch", lambda entry: launched.append(entry["name"]))
    ctx = make_ctx(["folder"])
    assert handle(ctx, "open figma") == "open file"
    assert "app" in ctx.voice.said[0] and pc["opened"] == ["Figma"]
    ctx = make_ctx()
    handle(ctx, "open figma")  # remembered
    assert pc["opened"] == ["Figma", "Figma"] and len(ctx.voice.said) == 1
    handle(make_ctx(), "open figma app")  # the type word always wins
    assert launched == ["Figma"]


def test_an_app_wins_over_deep_or_similar_files(pc, monkeypatch):
    build(pc["root"], "Desktop/a/b/c/d/Figma/", "Documents/figma notes.txt")
    files.reset_index()
    monkeypatch.setattr(app_index, "load", lambda refresh=False: [
        {"name": "Figma", "kind": "store", "target": "figma!app", "exe": ""}])
    launched = []
    monkeypatch.setattr(app_index, "launch", lambda entry: launched.append(entry["name"]))
    handle(make_ctx(), "open figma")
    assert launched == ["Figma"] and pc["opened"] == []


def test_portable_programs_ask_before_running(pc):
    build(pc["root"], "Downloads/tools/PixelPainter.exe")
    files.reset_index()
    ctx = make_ctx(["yes"])
    handle(ctx, "open pixel painter app")
    assert "program" in ctx.voice.said[0] and pc["opened"] == ["PixelPainter.exe"]


def test_apps_are_found_by_sound():
    apps = [{"name": "Tally", "kind": "shortcut", "target": "t", "exe": ""},
            {"name": "Figma", "kind": "shortcut", "target": "f", "exe": ""}]
    assert app_index.candidates("telly", apps, sounds=True)[0]["name"] == "Tally"
    assert app_index.candidates("figmaa", apps, sounds=True)[0]["name"] == "Figma"


def test_still_indexing_is_said(pc):
    files.rank("anjali")
    file_index._state.update(phase="crawl", progress=0.4)
    ctx = make_ctx()
    handle(ctx, "open unicorn budget file")
    assert "Indexing your files… 40%" in ctx.voice.last
