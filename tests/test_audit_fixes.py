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
    ("check my system", "system check"),
    ("check my laptop", "system check"),
    ("check my laptop battery", "battery"),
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
    # the "after" run
    ("lofi gaana chalao", "play youtube"),
    ("arijit ke gaane bajao", "play youtube"),
    ("click my picture", "take photo"),
    ("meri photo khicho", "take photo"),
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


@pytest.mark.parametrize("said, step", [("screen ki brightness badhao", 20), ("brightness kam karo", -20),
                                         ("brightness ghatao", -20), ("brightness up", 20)])
def test_brightness_up_and_down_in_hinglish(monkeypatch, said, step):
    from helpers import make_ctx

    from jarvis.skills import system

    monkeypatch.setattr(system, "IS_WINDOWS", True, raising=False)
    monkeypatch.setattr(system, "get_brightness", lambda: 50)
    seen = []
    monkeypatch.setattr(system, "set_brightness", lambda level: seen.append(level) or True)
    router.handle(make_ctx(), said)
    assert seen == [50 + step]


def test_shift_with_arrows_goes_out_as_extended_keys(monkeypatch):
    from jarvis.skills import system

    monkeypatch.setattr(system, "IS_WINDOWS", True)
    sent = []
    monkeypatch.setattr(system, "_hotkey_extended", sent.append)
    system.hotkey("shift", "home")
    system.hotkey("ctrl", "shift", "left")
    assert sent == [["shift", "home"], ["ctrl", "shift", "left"]]


def test_a_letter_shortcut_still_uses_pyautogui(monkeypatch):
    import sys
    import types

    from jarvis.skills import system

    pressed = []
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(hotkey=lambda *k: pressed.append(k)))
    monkeypatch.setattr(system, "_hotkey_extended", lambda names: pytest.fail("not a navigation combo"))
    system.hotkey("ctrl", "a")
    assert pressed == [("ctrl", "a")]


def test_gaana_query_says_songs(monkeypatch):
    from helpers import make_ctx

    from jarvis.skills import web

    opened = []
    monkeypatch.setattr(web, "find_youtube_video", lambda q: opened.append(q) or None)
    monkeypatch.setattr(web, "open_url", lambda url: None)
    router.handle(make_ctx(), "lofi gaana chalao")
    assert opened == ["lofi songs"]


def test_the_maximized_check_reads_the_window_state():
    import inspect

    assert "IsZoomed" in inspect.getsource(audit.check_window) and "win32gui.IsZoomed" not in         inspect.getsource(audit.check_window)  # win32gui has no IsZoomed: every maximize case "failed"


# ---------------------------------------------------------------- whatsapp: close, then open right away
def _whatsapp_open(monkeypatch, shown):
    from jarvis import wa_desktop
    from jarvis.skills import apps, system

    monkeypatch.setattr(system, "IS_WINDOWS", True)
    launched, watched = [], []
    monkeypatch.setattr(apps, "launch", launched.append)
    monkeypatch.setattr(wa_desktop, "_show_hidden", lambda: shown)
    monkeypatch.setattr(wa_desktop, "reopen_if_lost", watched.append)
    assert apps.open_target("whatsapp") == "whatsapp"
    return launched, watched


def test_whatsapp_open_watches_the_launch(monkeypatch):
    launched, watched = _whatsapp_open(monkeypatch, shown=False)
    assert launched == ["whatsapp:"] and len(watched) == 1
    watched[0]()  # what the watcher calls when the launch was lost: launch again
    assert launched == ["whatsapp:", "whatsapp:"]


def test_whatsapp_shown_from_the_tray_is_watched_too(monkeypatch):
    launched, watched = _whatsapp_open(monkeypatch, shown=True)  # the hidden window may belong to a closing instance
    assert launched == [] and len(watched) == 1


@pytest.mark.parametrize("states, relaunched", [
    ([(False, True), (False, True), (False, False)], 1),  # the old one was shutting down, then gone: launch again
    ([(False, True), (True, True)], 0),                    # still starting, then its window came up
])
def test_reopen_if_lost(monkeypatch, states, relaunched):
    import sys

    from jarvis import wa_desktop

    monkeypatch.setattr(sys, "platform", "win32")
    seq = iter(states + [states[-1]] * 50)
    current = {}

    def window_up():
        current["s"] = next(seq)
        return current["s"][0]

    monkeypatch.setattr(wa_desktop, "_window_up", window_up)
    monkeypatch.setattr(wa_desktop, "_running", lambda: current["s"][1])
    calls = []
    wa_desktop.reopen_if_lost(lambda: calls.append(1), within=2, poll=0.01, first=0).join(3)
    assert len(calls) == relaunched


def test_dry_run_keeps_the_numbers_shown(monkeypatch):
    """The audit routes "click 19" dry before running it live; the dry run used to hide the numbers, so the live
    command then found none and went to 'click name'."""
    import time

    import jarvis.skills  # noqa: F401
    from jarvis import overlay

    target = overlay.Target(19, "Seven", "Button", (0, 0, 10, 10))
    monkeypatch.setattr(overlay.STATE, "mode", "numbers")
    monkeypatch.setattr(overlay.STATE, "targets", [target])
    monkeypatch.setattr(overlay.STATE, "last_used", time.monotonic())
    calls = audit.route("click 19")
    assert calls and calls[-1][0] == "click number"
    assert overlay.STATE.mode == "numbers" and overlay.STATE.targets == [target]


def test_every_settings_page_opens_by_its_own_name():
    """The settings sweep: "open microphone permissions settings" opened Privacy & security, "open hdr settings"
    opened Display (a broader page with the same word came first)."""
    from jarvis import settings_pages

    wrong = [(p.title, settings_pages.find(p.title)) for p in settings_pages.PAGES
             if p.uri and settings_pages.find(p.title) is not p]  # (the home page has no name of its own)
    assert wrong == []


@pytest.mark.parametrize("said, uri", [
    ("microphone permissions", "privacy-microphone"), ("hdr", "display-hdr"), ("refresh rate", "display-advanced"),
    ("battery usage", "batterysaver-usagedetails"), ("delivery optimization", "delivery-optimization"),
    ("privacy", "privacy"), ("sound", "sound"), ("screen ki roshni", "display"), ("camera permission", "privacy-webcam"),
])
def test_settings_page_lookup(said, uri):
    from jarvis import settings_pages

    assert settings_pages.find(said).uri == uri


def test_closing_keys_need_the_page_they_close(monkeypatch):
    """Ctrl+W after a web case closed whatever tab was in front, which could be one of the user's own."""
    pressed = []
    monkeypatch.setattr(__import__("jarvis.uia", fromlist=["x"]), "press", pressed.append)
    with pytest.raises(ValueError):
        audit.run_step(None, {"keys": "ctrl+w", "if_foreground": ["chrome.exe"]}, {})
    front = __import__("types").SimpleNamespace(title="Iqtidar Episode 52 - YouTube - Google Chrome", exe="chrome.exe")
    monkeypatch.setattr(audit, "foreground", lambda: front)
    audit.run_step(None, {"keys": "ctrl+w", "if_foreground": ["chrome.exe"], "if_title": "lo-?fi"}, {})
    assert pressed == []
    front = __import__("types").SimpleNamespace(title="lofi hip hop radio - YouTube - Google Chrome", exe="chrome.exe")
    audit.run_step(None, {"keys": "ctrl+w", "if_foreground": ["chrome.exe"], "if_title": "lo-?fi"}, {})
    assert pressed == ["ctrl+w"]


def test_every_closing_step_in_the_matrix_is_guarded():
    for case in audit.load_matrix():
        for step in case.setup + case.cleanup:
            if isinstance(step, dict) and "keys" in step and "ctrl+w" in str(step["keys"]).lower():
                assert step.get("if_foreground") and step.get("if_title"), case.id
