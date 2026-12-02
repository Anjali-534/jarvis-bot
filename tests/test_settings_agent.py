"""The settings agent (UI Automation, registry and powercfg mocked), app installs with winget (mocked), the Groq
token budget, and the "no more I can't" regression for settings.

Regression from a real log (2026-12-02):
    (ITPM): Limit 7000, Used 6707
    [ai] switching to the backup AI, Gemini (gemini-3.5-flash-lite)
    Jarvis: Arre Anjali, default browser set karna toh tere phone ya computer ki settings mein hota hai, main seedhe
            wahan change nahi kar sakta. Par tu bol toh main steps bata deta hoon...
"""
import json
import types

import pytest
from helpers import StreamResponse, gemini_stream, make_ctx, openai_stream

import config
from jarvis import actions, budget, http, intent, settings_pages
from jarvis.router import handle
from jarvis.skills import ai, settings_agent as sa, system, winget

GROQ = "https://api.groq.com/openai/v1"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(sa.time, "sleep", lambda s: None)
    opened = []
    monkeypatch.setattr(sa, "open_page", opened.append)
    return opened


class Toggle:
    def __init__(self, on, works=True):
        self.on, self.works, self.pressed = on, works, 0

    def get_toggle_state(self):
        return int(self.on)

    def press(self):
        self.pressed += 1
        if self.works:
            self.on = not self.on


@pytest.fixture
def page(monkeypatch, windows):
    """page_control returns the control set on the fixture; press() acts on it."""
    state = {"control": None, "asked": []}

    def page_control(uri, name, kind=None):
        state["asked"].append(uri)
        return object(), state["control"]

    monkeypatch.setattr(sa, "page_control", page_control)
    monkeypatch.setattr(sa, "press", lambda control: control.press())
    state["opened"] = windows
    return state


# ---------------------------------------------------------------- the Settings page table
def test_the_table_covers_every_page():
    assert len(settings_pages.PAGES) >= 150
    assert len({p.uri for p in settings_pages.PAGES}) >= 140


@pytest.mark.parametrize("said, uri", [
    ("display", "display"), ("night light", "nightlight"), ("default browser", "defaultapps"),
    ("screen ki roshni", "display"), ("startup apps", "startupapps"), ("wallpaper", "personalization-background"),
    ("taskbar", "taskbar"), ("mouse", "mousetouchpad"), ("hindi", "regionlanguage"), ("storage", "storagesense"),
    ("windows update", "windowsupdate"), ("vpn", "network-vpn"), ("microphone", "privacy-microphone"),
    ("bhasha", "regionlanguage"), ("focus", "quiethours"), ("sign in", "signinoptions"),
])
def test_page_lookup(said, uri):
    assert settings_pages.find(said).uri == uri


def test_unknown_pages_are_not_guessed():
    assert settings_pages.find("chrome") is None and settings_pages.find("") is None


@pytest.mark.parametrize("command, uri", [("display settings kholo", "display"), ("open vpn settings", "network-vpn"),
                                          ("startup apps settings khol", "startupapps"),
                                          ("open default apps settings", "defaultapps"),
                                          ("night light settings khol do", "nightlight")])
def test_x_settings_kholo_opens_the_right_page(monkeypatch, command, uri):
    from jarvis.skills import settings_control

    opened = []
    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(settings_control, "open_settings_page", opened.append)
    monkeypatch.setattr(sa, "open_page", opened.append)
    handle(make_ctx(), command)
    assert opened == [uri]


# ---------------------------------------------------------------- toggles, verified
def test_a_toggle_is_set_and_read_back(page):
    page["control"] = Toggle(on=False)
    ctx = make_ctx()
    handle(ctx, "night light on kar")
    assert page["control"].pressed == 1 and page["control"].on and "✓" in ctx.voice.last
    assert page["asked"] == ["display"]


def test_a_toggle_already_right_is_left_alone(page):
    page["control"] = Toggle(on=False)
    ctx = make_ctx()
    handle(ctx, "notifications band kar")
    assert page["control"].pressed == 0 and "pehle se off" in ctx.voice.last


def test_a_toggle_that_doesnt_change_leaves_the_page_open_with_what_to_press(page):
    page["control"] = Toggle(on=True, works=False)
    ctx = make_ctx()
    handle(ctx, "turn off notifications")
    assert "Bas 'Notifications' daba de" in ctx.voice.last


def test_no_control_found_opens_the_page_never_just_steps(page):
    ctx = make_ctx()
    handle(ctx, "night light on kar")
    assert "khol diya" in ctx.voice.last and "daba de" in ctx.voice.last


def test_mouse_speed_slider(page):
    class Range:
        CurrentValue, CurrentMinimum, CurrentMaximum = 10, 1, 20

        def SetValue(self, value):
            Range.CurrentValue = value

    slider = types.SimpleNamespace(iface_range_value=Range())
    page["control"] = slider
    ctx = make_ctx()
    handle(ctx, "mouse speed badha")
    assert Range.CurrentValue == 13 and "10 se 13" in ctx.voice.last


# ---------------------------------------------------------------- default browser
@pytest.fixture
def browser(monkeypatch, page):
    state = {"default": False}
    monkeypatch.setattr(sa, "is_default_browser", lambda progid: state["default"])

    class SetDefault:
        pressed = 0

        def press(self):
            SetDefault.pressed += 1
            state["default"] = True

    page["control"] = SetDefault()
    state["button"] = page["control"]
    state["page"] = page
    return state


@pytest.mark.parametrize("command", ["default browser set kar do chrome", "chrome ko default browser bana do",
                                     "make chrome my default browser"])
def test_regression_default_browser_is_done_not_explained(browser, command):
    """The real log: "main seedhe wahan change nahi kar sakta... steps bata deta hoon". Now: confirm, open Default
    apps on Chrome's entry, click Set default through UI Automation, read the default back."""
    ctx = make_ctx(["haan"])
    handle(ctx, command)
    assert ctx.voice.said[0] == "Google Chrome ko default browser bana doon?"
    assert browser["button"].pressed == 1 and ctx.voice.last == "Google Chrome ab default browser hai ✓"
    assert browser["page"]["asked"][0] == "defaultapps?registeredAppMachine=Google%20Chrome"
    assert not any("nahi kar sakta" in s for s in ctx.voice.said)


def test_default_browser_no_changes_nothing(browser):
    ctx = make_ctx(["nahi"])
    handle(ctx, "chrome ko default browser bana do")
    assert browser["button"].pressed == 0 and browser["page"]["asked"] == []


def test_already_default_says_so(browser):
    browser["default"] = True
    ctx = make_ctx()
    handle(ctx, "make chrome my default browser")
    assert "pehle se default" in ctx.voice.last and browser["button"].pressed == 0


def test_windows_blocking_it_leaves_default_apps_open(browser):
    browser["page"]["control"] = None
    ctx = make_ctx(["haan"])
    handle(ctx, "make edge my default browser")
    assert ctx.voice.last == "Default apps khol diya. Bas 'Microsoft Edge > Set default' daba de."


def test_the_flow_can_be_checked_without_changing_anything(browser):
    browser["default"] = True
    reply = sa.set_default_browser(make_ctx(), "chrome", check_only=True)
    assert "Set default" in reply and browser["button"].pressed == 0


@pytest.mark.parametrize("provider", ["groq", "gemini"])
def test_a_refusal_about_the_default_browser_is_rerouted(monkeypatch, browser, provider):
    """Same log, through chat: whichever AI wrote "nahi kar sakta", the guard re-routes to the default_browser tool."""
    monkeypatch.setattr(config, "AI_ROUTING", True)
    monkeypatch.setattr(config, "AI_API_KEY", "k")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", GROQ)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    refusal = ("Arre Anjali, default browser set karna toh settings mein hota hai, main seedhe wahan change nahi kar "
               "sakta. Par tu bol toh main steps bata deta hoon.")
    queues = {"groq": [], "gemini": []}
    if provider == "groq":
        queues["groq"].append(openai_stream(refusal))
    else:
        queues["groq"].append(StreamResponse(status_code=429, text='{"error":{"message":"(ITPM): Limit 7000"}}'))
        queues["gemini"].append(gemini_stream(refusal))
    queues["groq"].append(types.SimpleNamespace(status_code=200, headers={}, text="", json=lambda: {
        "choices": [{"message": {"tool_calls": [{"function": {"name": "default_browser",
                                                             "arguments": json.dumps({"browser": "chrome"})}}]}}]}))

    def post(url, payload, headers=None, timeout=None):
        return queues["gemini" if "googleapis" in url else "groq"].pop(0)

    monkeypatch.setattr(http, "post_json", post)
    monkeypatch.setattr(http, "post_stream", post)
    monkeypatch.setattr(http, "get_json", lambda *a, **k: {"data": []})
    ctx = make_ctx(["haan"])
    assert ai.ai(ctx, "mera default browser chrome hona chahiye yaar") == ""
    assert browser["button"].pressed == 1 and not any("steps bata" in s for s in ctx.voice.said)


# ---------------------------------------------------------------- the allow-list: direct and undoable
def test_taskbar_alignment(monkeypatch, windows):
    state = {"where": "center"}
    monkeypatch.setattr(sa, "taskbar_alignment", lambda: state["where"])
    monkeypatch.setattr(sa, "set_taskbar_alignment", lambda where: state.update(where=where))
    ctx = make_ctx()
    handle(ctx, "taskbar left mein kar")
    assert state["where"] == "left" and "✓" in ctx.voice.last
    handle(make_ctx(["haan"]), "undo that")
    assert state["where"] == "center"


def test_screen_timeout_asks_then_uses_powercfg(monkeypatch, windows):
    ran, state = [], {"ac": 5}
    monkeypatch.setattr(sa, "current_timeout", lambda kind: (state["ac"], state["ac"]))

    def set_timeout(kind, ac, dc=None):
        ran.append((kind, ac, dc))
        state["ac"] = ac

    monkeypatch.setattr(sa, "set_timeout", set_timeout)
    ctx = make_ctx(["haan"])
    handle(ctx, "screen timeout 10 minute kar")
    assert ran == [("screen", 10, None)] and "10 minute" in ctx.voice.said[0]
    handle(make_ctx(["haan"]), "undo that")
    assert ran[-1] == ("screen", 5, 5)


def test_set_timeout_runs_the_documented_powercfg_commands(monkeypatch):
    ran = []
    monkeypatch.setattr(system, "run", lambda args, timeout=20: ran.append(args))
    sa.set_timeout("screen", 10)
    assert ran == [["powercfg", "/change", "monitor-timeout-ac", "10"], ["powercfg", "/change", "monitor-timeout-dc", "10"]]


def test_startup_app_in_the_registry(monkeypatch, windows):
    from jarvis.skills import app_index

    store = {("Run", "Spotify"): bytes([2]) + bytes(11)}
    monkeypatch.setattr(sa, "startup_entries", lambda: [("Spotify", "Run", "Spotify"), ("OneDrive", "Run", "OneDrive")])
    monkeypatch.setattr(sa, "approved_state", lambda kind, value: store.get((kind, value)))
    monkeypatch.setattr(sa, "set_approved", lambda kind, value, data: store.__setitem__((kind, value), data))
    monkeypatch.setattr(app_index, "score", lambda a, b: 1.0 if a.lower() == b.lower() else 0.0)
    ctx = make_ctx(["haan"])
    handle(ctx, "startup se spotify hata do")
    assert store[("Run", "Spotify")][0] == 3 and "✓" in ctx.voice.last
    handle(make_ctx(["haan"]), "undo that")
    assert store[("Run", "Spotify")][0] == 2


def test_a_store_startup_app_uses_its_switch(monkeypatch, page):
    from jarvis.skills import app_index

    monkeypatch.setattr(sa, "startup_entries", lambda: [])
    monkeypatch.setattr(app_index, "score", lambda a, b: 0.0)
    page["control"] = Toggle(on=True)
    ctx = make_ctx(["haan"])
    handle(ctx, "remove spotify from startup")
    assert page["asked"] == ["startupapps"] and page["control"].on is False


def test_storage_left_is_read(monkeypatch):
    monkeypatch.setattr(sa.ctypes, "windll", types.SimpleNamespace(kernel32=types.SimpleNamespace(
        GetDriveTypeW=lambda root: 3 if root == "C:\\" else 1)))
    monkeypatch.setattr(sa.shutil, "disk_usage", lambda root: types.SimpleNamespace(free=50 * 1024 ** 3,
                                                                                   total=250 * 1024 ** 3))
    ctx = make_ctx()
    handle(ctx, "storage kitna bacha hai")
    assert "C drive 50 GB free of 250" in ctx.voice.last


def test_check_for_updates_presses_the_button(page):
    clicked = []
    page["control"] = types.SimpleNamespace(press=lambda: clicked.append(1))
    ctx = make_ctx()
    handle(ctx, "windows update check kar")
    assert clicked == [1] and page["asked"] == ["windowsupdate"]


def test_adding_a_language_asks_then_the_agent_does_it(monkeypatch, windows):
    from jarvis.skills import app_agent

    seen = []
    monkeypatch.setattr(sa, "settings_window", lambda timeout=0: object())
    monkeypatch.setattr(app_agent, "run", lambda ctx, app, task: seen.append((app, task)) or "Hindi add ho gayi.")
    ctx = make_ctx(["haan"])
    handle(ctx, "language hindi add kar")
    assert windows == ["regionlanguage"] and seen[0][0] == "settings" and "Hindi" in seen[0][1]


# ---------------------------------------------------------------- winget
SEARCH = """Name                       Id                         Version Source
----------------------------------------------------------------------
VLC                        XPDM1ZW6815MQM             Unknown msstore
VLC UWP                    9NBLGGH4VVNH               Unknown msstore
VLC media player           VideoLAN.VLC               3.0.24  winget
Jellyfin VLC Bridge        CrySer66.JellyfinVlcBridge 1.21.0  winget
VLC media player (Nightly) VideoLAN.VLC.Nightly       4.0.0   winget
"""
LIST = """Name             Id             Version Available Source
---------------------------------------------------------
VLC media player XPDM1ZW6815MQM 3.0.16  3.0.23    msstore
"""


def test_winget_tables_are_parsed():
    rows = winget.parse_table(SEARCH)
    assert [r["id"] for r in rows][:3] == ["XPDM1ZW6815MQM", "9NBLGGH4VVNH", "VideoLAN.VLC"]
    assert winget.parse_table(LIST)[0] == {"name": "VLC media player", "id": "XPDM1ZW6815MQM", "version": "3.0.16",
                                           "available": "3.0.23", "source": "msstore"}


def test_the_stable_package_from_winget_is_picked():
    assert winget.best_package("vlc media player", winget.parse_table(SEARCH))["id"] == "VideoLAN.VLC"
    assert winget.best_package("zzz", winget.parse_table(SEARCH)) is None


@pytest.fixture
def wg(monkeypatch):
    calls, background = [], []
    outputs = {"list": "", "search": SEARCH, "upgrade": ""}
    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(winget, "winget", lambda *args, timeout=60: calls.append(args) or outputs[args[0]])
    monkeypatch.setattr(winget, "in_background", lambda ctx, args, ok, bad: background.append(args))
    return types.SimpleNamespace(calls=calls, background=background, outputs=outputs)


def test_install_confirms_the_exact_package_then_installs_silently(wg):
    ctx = make_ctx(["haan"])
    handle(ctx, "install vlc media player")
    assert "VLC media player (VideoLAN.VLC, winget) install karun?" == ctx.voice.said[0]
    args = wg.background[0]
    assert args[:4] == ["install", "--id", "VideoLAN.VLC", "--exact"]
    assert {"--silent", "--accept-package-agreements", "--accept-source-agreements"} <= set(args)


def test_install_no_installs_nothing(wg):
    handle(make_ctx(["nahi"]), "spotify install kar")
    assert wg.background == []


def test_install_when_already_installed(wg):
    wg.outputs["list"] = LIST
    ctx = make_ctx()
    handle(ctx, "install vlc")
    assert "pehle se installed" in ctx.voice.last and wg.background == []


def test_is_it_installed(wg):
    wg.outputs["list"] = LIST
    ctx = make_ctx()
    handle(ctx, "is vlc installed?")
    assert ctx.voice.last.startswith("Haan, VLC media player 3.0.16 installed hai; 3.0.23 available")
    wg.outputs["list"] = ""
    handle(ctx, "kya zoom installed hai")
    assert "installed nahi" in ctx.voice.last


def test_uninstall_confirms(wg):
    wg.outputs["list"] = LIST
    ctx = make_ctx(["haan"])
    handle(ctx, "uninstall vlc media player")
    assert "uninstall kar doon" in ctx.voice.said[0] and wg.background[0][:3] == ["uninstall", "--id", "XPDM1ZW6815MQM"]


def test_update_all_confirms(wg):
    wg.outputs["upgrade"] = LIST
    ctx = make_ctx(["haan"])
    handle(ctx, "update all my apps")
    assert "1 apps ke update" in ctx.voice.said[0] and wg.background[0][:2] == ["upgrade", "--all"]


# ---------------------------------------------------------------- the Groq token budget
@pytest.mark.parametrize("text, seconds", [("7.66s", 7.66), ("1m2.5s", 62.5), ("120ms", 0.12), ("", None)])
def test_reset_times_are_read(text, seconds):
    assert budget.parse_reset(text) == (pytest.approx(seconds) if seconds is not None else None)


def test_headers_are_noted():
    budget.note(types.SimpleNamespace(headers={"x-ratelimit-remaining-tokens": "1500",
                                               "x-ratelimit-reset-tokens": "20s"}))
    assert budget.remaining() == 1500 and budget.low()
    budget.note(types.SimpleNamespace(headers={"x-ratelimit-remaining-tokens": "6000", "x-ratelimit-reset-tokens": "2s"}))
    assert not budget.low()


def test_low_budget_routes_obvious_commands_by_keywords(monkeypatch):
    monkeypatch.setattr(config, "AI_ROUTING", True)
    monkeypatch.setattr(config, "AI_API_KEY", "k")
    monkeypatch.setattr(config, "AI_BASE_URL", GROQ)
    monkeypatch.setattr(http, "post_json", lambda *a, **k: pytest.fail("no AI call when Groq is nearly out"))
    budget.note(types.SimpleNamespace(headers={"x-ratelimit-remaining-tokens": "900", "x-ratelimit-reset-tokens": "30s"}))
    assert intent.decide(make_ctx(), "iphone ka price google kar") == ("tool", "web_search",
                                                                       {"query": "iphone ka price google kar"})


def test_low_budget_sends_the_rest_to_gemini_first(monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "k")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "g")
    order = []
    budget.note(types.SimpleNamespace(headers={"x-ratelimit-remaining-tokens": "500", "x-ratelimit-reset-tokens": "30s"}))
    ai.failover(lambda: order.append("groq") or (200, "x"), lambda: order.append("gemini") or (200, "y"))
    assert order == ["gemini"]


def test_prompts_put_the_unchanging_part_first():
    first, second = ai.system_prompt(), ai.system_prompt()
    assert first.split(" Now: ")[0] == second.split(" Now: ")[0] and " Now: " in first
    assert intent.system_text(make_ctx()).startswith(intent._static_text())


def test_capability_list_is_one_short_line_per_category_and_knows_settings_and_apps():
    text = intent.capability_text()
    assert "default browser" in text and "install" in text and len(text) < 1100


def test_the_set_default_button_is_found_by_its_real_name():
    """Live (Win11): the button's name is "Make Google Chrome your default browser, Set default"."""
    assert sa.SET_DEFAULT.search("Make Google Chrome your default browser, Set default")
    assert sa.SET_DEFAULT.search("Set default") and not sa.SET_DEFAULT.search("Set default file types or link types")
