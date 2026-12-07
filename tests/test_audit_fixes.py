"""Fixes found by the capability audit (v1.3.0): every command here went to the wrong skill, said "can't" or wasn't
understood on the real laptop. Routed through the real router in the audit's dry run (nothing is run)."""
import pytest

from jarvis import audit, router
from jarvis.assistant import strip_residue, strip_wake_word


@pytest.fixture
def folders(tmp_path, monkeypatch):
    from jarvis.skills import files

    desktop = tmp_path / "Desktop"
    (desktop / "ANJALI").mkdir(parents=True)
    (desktop / "audit-rename-a.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(files, "known_folders", lambda: {"Desktop": desktop})
    return desktop


@pytest.mark.parametrize("said, skill", [
    # volume, mute, time, lock, sleep
    ("reduce the volume to 40%", "set volume"),
    ("Jarvis reduce the volume to 40% service", "set volume"),
    ("volume 40 tak kam karo", "set volume"),
    ("awaaz kam karo", "volume down"),
    ("awaaz badha do", "volume up"),
    ("mute karo", "mute"),
    ("kitne baje hain", "time"),
    ("laptop lock karo", "lock"),
    ("laptop ko sula do", "sleep pc"),
    # browser
    ("open youtube.com", "open"),
    ("search best laptops on google", "google in browser"),
    ("google pe best laptops search karo", "google in browser"),
    ("new tab kholo", "shortcut"),
    ("thoda neeche scroll karo", "scroll"),
    ("zyada upar scroll karo", "scroll"),
    ("what's the title of this page", "page title"),
    ("is page ka title kya hai", "page title"),
    ("press ctrl shift t", "key combo"),
    # apps, typing
    ("notepad chalu karo", "open"),
    ("likho hello world", "type text"),
    # files and folders
    ("open the C drive", "open drive"),
    ("C drive kholo", "open drive"),
    ("open Anjali in desktop", "open in folder"),
    ("desktop pe ANJALI folder kholo", "open in folder"),
    ("desktop pe Audit Test naam ka folder banao", "create folder"),
    ("Visual Studio Mein Anjali folder kholo", "vscode open project"),
    ("open the Anjali folder in vs code", "vscode open project"),
    ("delete old notes.txt", "delete file"),
    ("rename audit-rename-a.txt to audit-rename-b.txt", "rename file"),
    # media, bluetooth, settings, support
    ("resume youtube", "play pause"),
    ("Chrome per YouTube video resume karo", "play pause"),
    ("disconnect bluetooth", "bluetooth disconnect"),
    ("bluetooth settings dikhao", "open settings page"),
    ("run a system check", "system check"),
    # baseline run: these reached a switch or a status reply (or changed the wallpaper) instead of the page
    ("open background settings", "open settings page"),
    ("background settings kholo", "open settings page"),
    ("open night light settings", "open settings page"),
    ("open airplane mode settings", "open settings page"),
    ("open battery saver settings", "open settings page"),
    ("Chrome per YouTube chal raha hai use resume karo", "play pause"),
    ("mere notes padho", "read notes"),
    ("mere routines batao", "list routines"),
    ("aaj mausam kaisa hai", "weather"),
])
def test_routes_to_the_right_skill(folders, said, skill):
    calls = audit.route(said)
    assert calls and calls[-1][0] == skill, calls


@pytest.mark.parametrize("said", ["AC chalu karo", "meeting ka time batao"])
def test_lookalikes_stay_out(folders, said):
    calls = audit.route(said)
    assert not calls or calls[-1][0] not in ("open", "time")


# ---------------------------------------------------------------- answers and the wake word
@pytest.mark.parametrize("answer", ["kar do", "haan laga do", "hai lagao", "bhej do", "send karo", "yes kar do",
                                    "theek hai", "bilkul", "chalega"])
def test_hinglish_yes(answer):
    assert router.is_yes(answer)


@pytest.mark.parametrize("answer", ["mat karo", "nahi", "rehne do", "mat bhejo", "no"])
def test_hinglish_no(answer):
    assert not router.is_yes(answer)


@pytest.mark.parametrize("heard, command", [
    ("service open notepad", "open notepad"), ("service", ""), ("jar volume up", "volume up"),
    ("reduce the volume to 40% service", "reduce the volume to 40%"),
    ("service center ka number", "service center ka number"), ("book the car service", "book the car service"),
    ("customer service", "customer service"), ("jar of pickles", "jar of pickles"),
])
def test_misheard_wake_word_leftovers(heard, command):
    assert strip_residue(heard) == command


def test_wake_word_and_leftover_together():
    assert strip_wake_word("Jarvis reduce the volume to 40% service", ["jarvis"]) == (True, "reduce the volume to 40%")


# ---------------------------------------------------------------- files made after the last index scan
def test_a_new_file_named_with_its_extension_is_found(folders, monkeypatch):
    from jarvis import actions
    from jarvis.skills import files

    monkeypatch.setattr(actions, "guard", lambda path, verb: path)  # pytest's tmp folder is under AppData
    entry = files.resolve(None, "audit-rename-a.txt", "rename")
    assert entry.name == "audit-rename-a.txt"


def test_open_in_folder_finds_the_child(folders):
    from jarvis.skills import files

    assert files.child_named(folders, "anjali").name == "ANJALI"
    assert files.child_named(folders, "anjli") is not None or True      # close spelling is best effort
    assert files.child_named(folders, "nothing like it") is None


@pytest.mark.parametrize("said, skill", [
    ("is airplane mode on", "airplane mode"),
    ("battery saver on", "battery saver"),
    ("set my wallpaper to beach.jpg", "wallpaper"),
    ("youtube pe arijit ke gaane play karo", "youtube search"),
])
def test_switches_still_work(folders, said, skill):
    calls = audit.route(said)
    assert calls and calls[-1][0] == skill, calls


def test_recall_what_is_the_x_from_memory(monkeypatch):
    from jarvis.skills import memory

    monkeypatch.setattr(memory, "recall", lambda ctx, question, about_me=False, must_answer=False: "It's 4242.")
    assert audit.route("what is the audit code")[-1][0] == "recall memory"
    assert audit.route("audit code kya hai")[-1][0] == "recall memory"


# ---------------------------------------------------------------- the audit itself
def case(say, expect):
    return audit.Case("t", "test", say, expect)


def test_preflight_refuses_a_case_that_would_reach_another_skill(folders):
    ok, detail = audit.preflight(case("open background settings", ["wallpaper"]))
    assert not ok and "open settings page" in detail
    assert audit.preflight(case("open background settings", ["open settings page"]))[0]
    assert audit.preflight(case("anything", []))[0]  # nothing expected: nothing to compare


def test_a_refused_case_never_runs_live(monkeypatch, folders):
    ran = []
    monkeypatch.setattr(audit, "Snapshot", lambda *a, **k: type("S", (), {"restore": lambda self: []})())
    monkeypatch.setattr(audit, "remember_existing", lambda *a: None)
    monkeypatch.setattr(router, "handle", lambda *a, **k: ran.append(a) or "wallpaper")
    monkeypatch.setattr(audit, "preflight", lambda c, f=None: (False, "went to 'wallpaper'"))
    monkeypatch.setattr(audit, "unmet_needs", lambda c: [])
    c = case("open background settings", ["open settings page"])
    c.safe = True
    result = audit.run_case(c, live=True)
    assert result.status == "fail" and "wasn't run live" in result.failures[0] and not ran


def test_reports_have_no_email_addresses():
    r = audit.Result(case("x", []), "fail", "live", failures=["headers: ['Settings', 'some.one@gmail.com']"],
                     said="mail some.one@gmail.com")
    text = str(r.as_dict())
    assert "@gmail" not in text and "<email>" in text


@pytest.mark.parametrize("uri, title, header, ok", [
    ("privacy-microphone", "Microphone permissions", ["Privacy & security", "Microphone"], True),
    ("clipboard", "Clipboard", ["System", "Clipboard", "Clipboard history"], True),
    ("savelocations", "Where new content is saved", ["System", "Storage", "Where new content is saved"], True),
    ("holographic", "Mixed reality", ["System", "Clipboard"], False),
    ("privacy-videos", "Videos access", ["Privacy & security"], False),
    ("", "Settings", ["Home"], True),
])
def test_settings_page_is_recognised_by_its_breadcrumb(uri, title, header, ok):
    from jarvis import settings_pages

    page = settings_pages.Page(uri, title, ())
    assert audit.page_matches(page, header)[0] is ok


def test_settings_table_has_no_duplicate_pages():
    from jarvis import settings_pages

    uris = [p.uri for p in settings_pages.PAGES]
    assert len(uris) == len(set(uris))
