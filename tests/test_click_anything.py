"""Click anything: overlay numbering, name matching, grid maths, the vision fallback (mocked) and the voice commands.
Nothing on the real desktop is touched: overlay drawing, mouse and keys are replaced."""
import pytest

import config
from helpers import make_ctx
from jarvis import overlay, router, vision
from jarvis.overlay import Target
from jarvis.skills import click_anything as ca


def T(name, rect, kind="Button", aid=""):
    return Target(0, name, kind, rect, aid, None)


@pytest.fixture
def screen(monkeypatch):
    """A fake front window with elements; clicks, keys and the overlay are recorded."""
    events = []
    elements = [T("Save", (100, 50, 160, 80)), T("Cancel", (170, 50, 240, 80)), T("File", (10, 10, 50, 30)),
                T("Search", (300, 10, 500, 30), kind="Edit"), T("Save as", (250, 50, 320, 80))]
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: overlay.order_targets([*elements]))
    monkeypatch.setattr(overlay, "foreground_hwnd", lambda: 42)
    monkeypatch.setattr(overlay, "monitor_rect_for", lambda hwnd=None: (0, 0, 900, 900))

    class Painter:
        def draw(self, fn):
            events.append(("draw",))

        def clear(self):
            events.append(("clear",))

    monkeypatch.setattr(overlay, "painter", lambda: Painter())
    monkeypatch.setattr(overlay, "_painter", Painter())
    monkeypatch.setattr(ca, "click_at", lambda x, y, how="left": events.append(("click", x, y, how)))
    monkeypatch.setattr(ca, "drag", lambda a, b: events.append(("drag", a, b)))
    monkeypatch.setattr(ca, "focus_target_window", lambda: None)
    monkeypatch.setattr(ca, "cursor", lambda: (400, 400))
    monkeypatch.setattr(ca, "move_cursor", lambda x, y: events.append(("move", x, y)))
    monkeypatch.setattr(vision, "available", lambda: None)
    yield events
    overlay.hide()


# ---------------------------------------------------------------- numbering
def test_numbers_follow_reading_order_and_drop_duplicates():
    items = [T("b", (200, 100, 250, 120)), T("a", (10, 102, 60, 122)), T("top", (500, 5, 560, 25)),
             T("dup", (10, 102, 60, 122)), T("tiny", (0, 0, 2, 2)), T("below", (0, 300, 50, 320))]
    ordered = overlay.order_targets(items)
    assert [t.name for t in ordered] == ["top", "a", "b", "below"]   # rows top-down, left-right; dup / tiny gone
    assert [t.number for t in ordered] == [1, 2, 3, 4]


def test_rows_tolerate_small_misalignment_and_limit():
    items = [T(str(i), (i * 10, 100 + (i % 3), i * 10 + 8, 110)) for i in range(30)]
    assert [t.name for t in overlay.order_targets(items, limit=5)] == ["0", "1", "2", "3", "4"]


def test_target_filters_and_clipping():
    assert overlay.is_target(overlay.BUTTON, False, True, False, "")
    assert not overlay.is_target(overlay.BUTTON, True, False, False, "x")          # disabled
    assert not overlay.is_target(overlay.HYPERLINK, True, True, True, "x")          # off screen
    assert overlay.is_target(overlay.CUSTOM, True, True, False, "Like")             # focusable custom control
    assert not overlay.is_target(overlay.CUSTOM, False, True, False, "Like")
    assert not overlay.is_target(overlay.TEXT, True, True, False, "")               # nameless text
    assert overlay.visible_in((-10, 5, 50, 40), (0, 0, 100, 100)) == (0, 5, 50, 40)
    assert overlay.visible_in((200, 200, 300, 300), (0, 0, 100, 100)) is None


def test_badge_sits_at_the_elements_corner_relative_to_the_overlay():
    target = T("x", (100, 50, 160, 80))
    assert overlay.badge_position(target, (0, 0)) == (101, 51)
    assert overlay.badge_position(target, (-1920, 0)) == (2021, 51)    # a monitor left of the primary


# ---------------------------------------------------------------- grid maths
def test_grid_cells_number_left_to_right_top_to_bottom():
    cells = overlay.grid_cells((0, 0, 900, 600))
    assert len(cells) == 9
    assert cells[0] == (0, 0, 300, 200) and cells[4] == (300, 200, 600, 400) and cells[8] == (600, 400, 900, 600)
    assert overlay.center(cells[4]) == (450, 300)
    with pytest.raises(ValueError):
        overlay.cell((0, 0, 900, 600), 10)


def test_grid_zooms_recursively_and_back(screen):
    overlay.show_grid((0, 0, 900, 900))
    assert overlay.zoom(5) == (300, 300, 600, 600)
    assert overlay.zoom(1) == (300, 300, 400, 400)
    assert overlay.cell_rect(9) == (366, 366, 400, 400)
    assert overlay.zoom_out() == (300, 300, 600, 600)


def test_grid_on_a_negative_monitor():
    cells = overlay.grid_cells((-1920, 0, 0, 1080))
    assert overlay.center(cells[0]) == (-1600, 180)


# ---------------------------------------------------------------- name matching
def test_name_matching_prefers_exact_then_prefix_then_fuzzy():
    items = overlay.order_targets([T("Save", (0, 0, 50, 20)), T("Save as", (60, 0, 120, 20)),
                                   T("Sign in", (130, 0, 190, 20)), T("Submit form", (200, 0, 260, 20))])
    assert [t.name for t in ca.best_matches("save", items)] == ["Save"]
    assert [t.name for t in ca.best_matches("the save button", items)] == ["Save"]
    assert [t.name for t in ca.best_matches("sign", items)] == ["Sign in"]
    assert [t.name for t in ca.best_matches("submit", items)] == ["Submit form"]
    assert [t.name for t in ca.best_matches("sine in", items)] == ["Sign in"]          # misheard
    assert ca.best_matches("delete", items) == []


def test_ties_return_every_candidate():
    items = overlay.order_targets([T("Reply", (0, 0, 50, 20)), T("Reply", (0, 100, 50, 120))])
    assert len(ca.best_matches("reply", items)) == 2


def test_automation_id_and_translated_names_match(monkeypatch):
    search = T("खोजें", (0, 0, 50, 20), kind="Edit", aid="SearchBox")
    items = overlay.order_targets([search, T("Other", (60, 0, 120, 20))])
    assert ca.best_matches("search", items) == [search]       # a Hindi Windows
    assert ca.name_score("searchbox", T("", (0, 0, 9, 9), aid="SearchBox")) >= 0.9


# ---------------------------------------------------------------- voice commands
def test_show_numbers_then_click_a_number(screen):
    ctx = make_ctx()
    assert router.handle(ctx, "show numbers") == "show numbers"
    assert overlay.mode() == "numbers" and "5 numbers" in ctx.voice.last
    save = next(t for t in overlay.targets() if t.name == "Save")
    assert router.handle(ctx, f"click {save.number}") == "click number"
    assert ("click", 130, 65, "left") in screen
    assert overlay.mode() is None                              # numbers go away after acting


@pytest.mark.parametrize("said, how", [("double click {n}", "double"), ("right click {n}", "right"),
                                       ("{n} dabao", "left"), ("{n}", "left"), ("{n} pe click karo", "left")])
def test_number_phrasings(screen, said, how):
    ctx = make_ctx()
    router.handle(ctx, "number dikhao")
    n = overlay.number_for("Cancel")
    assert router.handle(ctx, said.format(n=n)) == "click number"
    assert ("click", 205, 65, how) in screen


def test_spoken_number_words(screen):
    ctx = make_ctx()
    router.handle(ctx, "show numbers")
    target = overlay.get(3)
    assert router.handle(ctx, "click three") == "click number"
    assert ("click", *target.center, "left") in screen


def test_type_into_a_number(screen, monkeypatch):
    typed = []
    from jarvis.skills import keyboard_control

    monkeypatch.setattr(keyboard_control, "insert_text", typed.append)
    ctx = make_ctx()
    router.handle(ctx, "show numbers")
    n = overlay.number_for("Search")
    assert router.handle(ctx, f"type hello world in {n}") == "click number"
    assert typed == ["hello world"] and ("click", 400, 20, "left") in screen


def test_a_number_that_isnt_shown(screen):
    ctx = make_ctx()
    router.handle(ctx, "show numbers")
    router.handle(ctx, "click 99")
    assert "99" in ctx.voice.last and "5" in ctx.voice.last
    assert not any(e[0] == "click" for e in screen)


def test_bare_numbers_are_ignored_without_the_overlay(screen):
    ctx = make_ctx()
    assert router.handle(ctx, "click 7") != "click number"


def test_click_by_name(screen):
    ctx = make_ctx()
    assert router.handle(ctx, "click cancel") == "click name"
    assert ("click", 205, 65, "left") in screen


@pytest.mark.parametrize("said", ["Cancel pe click kar", "cancel button dabao", "click on the cancel button"])
def test_click_by_name_hinglish(screen, said):
    assert router.handle(make_ctx(), said) == "click name"
    assert ("click", 205, 65, "left") in screen


def test_ambiguous_name_shows_numbers_on_just_those(screen, monkeypatch):
    extra = [T("Reply", (10, 400, 60, 420)), T("Reply", (10, 500, 60, 520)), T("Other", (100, 100, 200, 120))]
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: overlay.order_targets([*extra]))
    ctx = make_ctx()
    router.handle(ctx, "click reply")
    assert "2" in ctx.voice.last and overlay.mode() == "numbers"
    assert [t.number for t in overlay.targets()] == [1, 2]
    router.handle(ctx, "2")
    assert ("click", 35, 510, "left") in screen


def test_take_a_picture_isnt_a_screen_click(screen):
    ctx = make_ctx()
    assert router.handle(ctx, "click my picture") != "click name"


def test_hide_numbers(screen):
    ctx = make_ctx()
    router.handle(ctx, "show numbers")
    assert router.handle(ctx, "numbers hatao") == "hide numbers"
    assert overlay.mode() is None


def test_grid_commands(screen):
    ctx = make_ctx()
    assert router.handle(ctx, "show grid") == "show grid"
    assert overlay.grid_region() == (0, 0, 900, 900)
    router.handle(ctx, "5")                      # zoom into the middle
    assert overlay.grid_region() == (300, 300, 600, 600)
    router.handle(ctx, "click 1")
    assert ("click", 350, 350, "left") in screen and overlay.mode() is None


def test_grid_click_centre_and_drag(screen):
    ctx = make_ctx()
    router.handle(ctx, "grid dikhao")
    router.handle(ctx, "click")
    assert ("click", 450, 450, "left") in screen
    router.handle(ctx, "show grid")
    router.handle(ctx, "drag from 1 to 9")
    assert ("drag", (150, 150), (750, 750)) in screen


def test_mouse_moves(screen):
    ctx = make_ctx()
    router.handle(ctx, "move mouse left")
    router.handle(ctx, "mouse thoda upar karo")
    router.handle(ctx, "move the mouse to the center")
    assert ("move", 300, 400) in screen and ("move", 400, 360) in screen and ("move", 450, 450) in screen


def test_key_combos(monkeypatch, screen):
    from jarvis.skills import system

    pressed = []
    monkeypatch.setattr(system, "hotkey", lambda *keys: pressed.append(keys))
    monkeypatch.setattr(ca.keyboard_control if hasattr(ca, "keyboard_control") else __import__(
        "jarvis.skills.keyboard_control", fromlist=["x"]), "front_window", lambda: None)
    ctx = make_ctx()
    assert router.handle(ctx, "press ctrl shift t") == "key combo"
    assert router.handle(ctx, "ctrl a dabao") == "key combo"
    router.handle(ctx, "press control plus s")
    router.handle(ctx, "press ctrl alt delete")
    assert pressed == [("ctrl", "shift", "t"), ("ctrl", "a"), ("ctrl", "s")]
    assert ca.combo_keys("ctrl shift ctrl", "f4") == ["ctrl", "shift", "f4"]


def test_hold_and_release(monkeypatch):
    keys = []
    monkeypatch.setattr(ca, "_key", lambda vk, up=False: keys.append((vk, up)))
    ctx = make_ctx()
    assert router.handle(ctx, "hold shift") == "hold key"
    assert router.handle(ctx, "shift chhodo") == "release key"
    assert keys == [(0x10, False), (0x10, True)] and not ca.HELD


def test_address_bar(monkeypatch, screen):
    from jarvis import desktop
    from jarvis.skills import system

    pressed = []
    monkeypatch.setattr(system, "hotkey", lambda *keys: pressed.append(keys))
    monkeypatch.setattr(desktop, "active_window", lambda: desktop.Window(1, "Google - Chrome", "chrome.exe"))
    assert router.handle(make_ctx(), "address bar pe jao") == "address bar"
    monkeypatch.setattr(desktop, "active_window", lambda: desktop.Window(1, "Downloads", "explorer.exe"))
    router.handle(make_ctx(), "go to the address bar")
    assert pressed == [("ctrl", "l"), ("alt", "d")]


# ---------------------------------------------------------------- vision fallback (mocked)
def test_parse_boxes_maps_to_the_screen():
    text = '```json\n[{"label": "Submit", "box_2d": [500, 250, 600, 750]}, {"label": "bad", "box_2d": [9, 9, 1, 1]}]\n```'
    boxes = vision.parse_boxes(text, (100, 200, 1100, 1200))
    assert len(boxes) == 1 and boxes[0].label == "Submit"
    assert boxes[0].rect == (350, 700, 850, 800) and boxes[0].center == (600, 750)
    assert vision.parse_boxes("no json here", (0, 0, 10, 10)) == []


def test_vision_available_only_with_a_key(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "AI_API_KEY", "")
    assert vision.available() is None
    monkeypatch.setattr(config, "AI_API_KEY", "gsk_x")
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.groq.com/openai/v1")
    assert vision.available() == "groq"
    monkeypatch.setattr(config, "GEMINI_API_KEY", "AIza-x")
    assert vision.available() == "gemini"
    monkeypatch.setattr(config, "VISION_CLICK", False, raising=False)
    assert vision.available() is None


def test_locate_with_gemini_sends_the_window_screenshot(monkeypatch):
    sent = {}

    class Response:
        status_code = 200

        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '[{"label": "Login", "box_2d": [0, 0, 100, 100]}]'}]}}]}

    def post_json(url, payload, headers=None, timeout=None):
        sent.update(url=url, payload=payload)
        return Response()

    monkeypatch.setattr(config, "GEMINI_API_KEY", "AIza-x")
    monkeypatch.setattr(vision, "screenshot", lambda rect: b"png")
    monkeypatch.setattr(vision, "window_rect", lambda hwnd=None: (0, 0, 1000, 500))
    monkeypatch.setattr(vision.http, "post_json", post_json)
    boxes = vision.locate("the login button")
    assert boxes[0].label == "Login" and boxes[0].rect == (0, 0, 100, 50)
    assert "generateContent" in sent["url"]
    assert sent["payload"]["contents"][0]["parts"][0]["inline_data"]["data"] == "cG5n"


def test_vision_click_asks_before_risky_ones(screen, monkeypatch):
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: [])
    monkeypatch.setattr(vision, "available", lambda: "gemini")
    monkeypatch.setattr(vision, "locate", lambda what, hwnd=None: [vision.Box("Send", (0, 0, 20, 20))])
    ctx = make_ctx(answers=["no"])
    assert router.handle(ctx, "click send") == "click name"
    assert not any(e[0] == "click" for e in screen)
    ctx = make_ctx(answers=["haan"])
    router.handle(ctx, "click send")
    assert ("click", 10, 10, "left") in screen


def test_vision_click_harmless_needs_no_question(screen, monkeypatch):
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: [])
    monkeypatch.setattr(vision, "available", lambda: "groq")
    monkeypatch.setattr(vision, "locate", lambda what, hwnd=None: [vision.Box("Play", (10, 10, 30, 30))])
    ctx = make_ctx()
    router.handle(ctx, "click play")
    assert ("click", 20, 20, "left") in screen and ctx.voice.answers == []


def test_no_vision_and_no_match_falls_through(screen, monkeypatch):
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: [])
    assert ca.click_name(make_ctx(), "click unicorn", ca.CLICK_NAME.match("click unicorn")) is None


def test_show_numbers_uses_vision_when_uia_sees_nothing(screen, monkeypatch):
    monkeypatch.setattr(overlay, "collect", lambda hwnd=None: [])
    monkeypatch.setattr(vision, "available", lambda: "gemini")
    monkeypatch.setattr(vision, "elements", lambda hwnd=None: [vision.Box("Start", (10, 10, 60, 30)),
                                                               vision.Box("Options", (10, 50, 60, 70))])
    ctx = make_ctx()
    router.handle(ctx, "show numbers")
    assert [t.label for t in overlay.targets()] == ["Start", "Options"]
