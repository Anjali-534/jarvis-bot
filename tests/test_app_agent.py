"""The app agent: one AI step at a time over a (faked) UI Automation tree, with the safety rules."""
import json

import pytest
from helpers import make_ctx

import config
from jarvis import desktop, uia
from jarvis.router import handle
from jarvis.skills import app_agent, app_index


def N(i, kind, name, **extra):
    return uia.Node(i, kind, name, **extra)


CALC = [N(1, "Text", "Display is 0"), N(2, "Button", "Four"), N(3, "Button", "Five"), N(4, "Button", "Multiply by"),
        N(5, "Button", "Equals")]
CALC_DONE = [N(1, "Text", "Display is 540")] + CALC[1:]
NOTEPAD = [N(1, "Document", "Text editor"), N(2, "Button", "Add New Tab"), N(3, "MenuItem", "File")]


class Desk:
    """The app's window and its tree, step by step; records what the agent did."""

    def __init__(self, trees, title="Calculator"):
        self.trees, self.title, self.done = list(trees), title, []

    def snapshot(self, window, limit=150):
        return self.trees[0] if len(self.trees) == 1 else self.trees.pop(0)


@pytest.fixture
def agent(monkeypatch):
    """AI key set, the app already open, UIA actions recorded, AI steps scripted with agent.steps."""
    monkeypatch.setattr(config, "AI_API_KEY", "key")
    monkeypatch.setattr(config, "LANGUAGE", "english")
    state = {"desk": Desk([CALC]), "steps": [], "prompts": []}
    win = desktop.Window(101, "Calculator", "applicationframehost.exe")
    monkeypatch.setattr(app_index, "windows_for", lambda query, windows=None: [win])
    monkeypatch.setattr(uia, "window_for_handle", lambda hwnd: "WINDOW")
    monkeypatch.setattr(uia, "focus", lambda w: None)
    state["front"] = True
    monkeypatch.setattr(uia, "bring_to_front", lambda w: state["front"])
    monkeypatch.setattr(uia, "snapshot", lambda w, limit=150: state["desk"].snapshot(w))
    monkeypatch.setattr(uia, "click", lambda node: state["desk"].done.append(("click", node.name)))
    monkeypatch.setattr(uia, "set_text", lambda node, text, replace=True: state["desk"].done.append(("type", node.name, text)))
    monkeypatch.setattr(uia, "type_text", lambda text: state["desk"].done.append(("type", None, text)))
    monkeypatch.setattr(uia, "press", lambda key: state["desk"].done.append(("key", key)))

    def ask(prompt):
        state["prompts"].append(prompt)
        step = state["steps"].pop(0)
        if callable(step):
            step = step()
        return json.dumps(step)

    monkeypatch.setattr(app_agent, "ask_ai", ask)
    return state


@pytest.mark.parametrize("command, app, task", [
    ("notepad mein likh shopping list", "notepad", "likh shopping list"),
    ("calculator mein 45 into 12 kar", "calculator", "45 into 12 kar"),
    ("chrome mein new tab khol aur youtube search kar lofi", "chrome", "new tab khol aur youtube search kar lofi"),
    ("settings mein bluetooth wala page khol", "settings", "bluetooth wala page khol"),
    ("In Notepad, write Hello", "notepad", "write Hello"),
])
def test_parse(command, app, task):
    assert app_agent.parse(command) == (app, task)


@pytest.mark.parametrize("command", ["remind me in 10 minutes", "tell me about the taj mahal", "whatsapp mein riya ko msg",
                                     "spotify mein arijit bajao", "terminal mein git status likh"])
def test_not_the_agent(command):
    assert app_agent.parse(command) is None


def test_calculator_step_loop(agent):
    agent["desk"] = Desk([CALC, CALC, CALC_DONE])
    agent["steps"] = [{"action": "type", "id": None, "text": "45*12"}, {"action": "key", "key": "enter"},
                      {"action": "done", "say": "45 into 12 is 540."}]
    ctx = make_ctx()
    assert handle(ctx, "calculator mein 45 into 12 kar") == "app agent"
    assert agent["desk"].done == [("type", None, "45*12"), ("key", "enter")]
    assert ctx.voice.last == "45 into 12 is 540."
    assert '2 Button "Four"' in agent["prompts"][0] and "Task: 45 into 12 kar" in agent["prompts"][0]
    assert "1. type \"45*12\"" in agent["prompts"][2]  # the steps so far go back to the AI


def test_notepad_writes_in_a_new_tab_and_keeps_capitals(agent):
    """Live, the AI once typed straight into an open file: the new document is now Jarvis's own first step."""
    agent["desk"] = Desk([NOTEPAD])
    agent["steps"] = [{"action": "type", "id": 1, "text": "Shopping List"}, {"action": "done", "say": "Written."}]
    ctx = make_ctx()
    ctx.state["original"] = "Notepad mein likh 'Shopping List'"
    app_agent.app_agent(ctx, "notepad mein likh 'shopping list'", None)
    assert agent["desk"].done == [("key", "ctrl+n"), ("type", "Text editor", "Shopping List")]
    assert "press ctrl+n (new document)" in agent["prompts"][0]


def test_no_typing_when_the_app_is_not_in_front(agent):
    """Live, Calculator's keystrokes once went to another window: keys and typing need the app in front."""
    agent["front"] = False
    agent["steps"] = [{"action": "type", "id": None, "text": "45*12"}]
    ctx = make_ctx()
    handle(ctx, "calculator mein 45 into 12 kar")
    assert agent["desk"].done == [] and "couldn't bring Calculator to the front" in ctx.voice.last


def test_clicks_do_not_need_the_front(agent):
    agent["front"] = False
    agent["steps"] = [{"action": "click", "id": 3}, {"action": "done", "say": "ok"}]
    handle(make_ctx(), "calculator mein 5 kar")
    assert agent["desk"].done == [("click", "Five")]  # UIA invoke works on a background window


def test_prompt_explains_hinglish_maths():
    assert "45 into 12 = 45*12" in app_agent.SYSTEM


def test_step_limit(agent):
    agent["steps"] = [{"action": "click", "id": 2}] * 12
    ctx = make_ctx()
    handle(ctx, "calculator mein 4444444444 kar")
    assert len(agent["desk"].done) == app_agent.MAX_STEPS
    assert ctx.voice.last.startswith(f"I stopped after {app_agent.MAX_STEPS} steps")


def test_hotkey_stops_before_the_next_step(agent):
    def press_hotkey():
        app_agent.request_stop()  # Ctrl+Alt+J while the AI thinks
        return {"action": "click", "id": 2}

    agent["steps"] = [{"action": "click", "id": 3}, press_hotkey]
    ctx = make_ctx()
    handle(ctx, "calculator mein 5 kar")
    assert agent["desk"].done == [("click", "Five")]
    assert ctx.voice.last == "Stopped."
    assert not app_agent.RUNNING.is_set()


def test_ruk_command_stops_a_running_agent():
    assert handle(make_ctx(), "ruk") != "stop app agent"  # nothing running: not ours
    app_agent.RUNNING.set()
    try:
        assert handle(make_ctx(), "ruk") == "stop app agent"
        assert app_agent.STOP.is_set()
    finally:
        app_agent.RUNNING.clear()
        app_agent.STOP.clear()


def test_assistant_hotkey_requests_stop(monkeypatch):
    from jarvis.assistant import Assistant
    from helpers import FakeVoice

    monkeypatch.setattr("jarvis.assistant.beep", lambda: None)
    app_agent.RUNNING.set()
    try:
        Assistant(FakeVoice()).wake()
        assert app_agent.STOP.is_set()
    finally:
        app_agent.RUNNING.clear()
        app_agent.STOP.clear()


@pytest.mark.parametrize("command", ["paytm mein 500 rupees bhej", "In chrome, open my netbanking and pay the bill",
                                     "chrome mein upi payment kar"])
def test_banking_refused(agent, command):
    ctx = make_ctx()
    handle(ctx, command)
    assert "banking or payment" in ctx.voice.last or "banking" in ctx.voice.last.lower()
    assert agent["prompts"] == [] and agent["desk"].done == []


def test_banking_window_refused(agent, monkeypatch):
    win = desktop.Window(7, "HDFC Bank NetBanking - Google Chrome", "chrome.exe")
    monkeypatch.setattr(app_index, "windows_for", lambda query, windows=None: [win])
    ctx = make_ctx()
    handle(ctx, "chrome mein new tab khol")
    assert "banking or payment page" in ctx.voice.last and agent["prompts"] == []


def test_never_types_a_password(agent):
    agent["desk"] = Desk([[N(1, "Edit", "Password", password=True), N(2, "Button", "Sign in")]])
    agent["steps"] = [{"action": "type", "id": 1, "text": "hunter2"}]
    ctx = make_ctx()
    handle(ctx, "chrome mein login kar")
    assert "never type passwords" in ctx.voice.last and agent["desk"].done == []


@pytest.mark.parametrize("text", ["my otp is 123456", "4111 1111 1111 1111"])
def test_never_types_otp_or_card(agent, text):
    agent["desk"] = Desk([NOTEPAD])
    agent["steps"] = [{"action": "type", "id": 1, "text": text}]
    ctx = make_ctx()
    handle(ctx, "notepad mein likh kuch")
    assert agent["desk"].done == [("key", "ctrl+n")]  # only the new tab: the secret is never typed
    assert "never type" in ctx.voice.last


def test_risky_click_needs_a_yes(agent):
    agent["desk"] = Desk([[N(1, "Button", "Send"), N(2, "Edit", "Message")]])
    agent["steps"] = [{"action": "click", "id": 1}]
    ctx = make_ctx(["no"])
    handle(ctx, "chrome mein message bhej")
    assert ctx.voice.said[0] == 'Step 1: click Button "Send". Go ahead?'
    assert agent["desk"].done == [] and ctx.voice.last == "Okay, I stopped before that step."


def test_risky_click_yes_runs_it(agent):
    agent["desk"] = Desk([[N(1, "Button", "Delete"), N(2, "Edit", "Name")]])
    agent["steps"] = [{"action": "click", "id": 1}, {"action": "done", "say": "Deleted."}]
    handle(make_ctx(["yes"]), "paint mein ye delete kar")
    assert agent["desk"].done == [("click", "Delete")]


def test_enter_in_a_message_box_needs_a_yes(agent):
    agent["desk"] = Desk([[N(1, "Edit", "Type a message"), N(2, "Button", "Attach")]])
    agent["steps"] = [{"action": "type", "id": 1, "text": "hi"}, {"action": "key", "key": "enter"}]
    ctx = make_ctx(["ruk"])
    handle(ctx, "teams mein hi likh")
    assert agent["desk"].done == [("type", "Type a message", "hi")]


def test_nothing_useful_is_not_guessed(agent):
    agent["desk"] = Desk([[N(1, "Text", "Loading")]])
    ctx = make_ctx()
    handle(ctx, "paint mein circle bana")
    assert "won't guess where to click" in ctx.voice.last and agent["prompts"] == []


def test_unknown_element_stops(agent):
    agent["steps"] = [{"action": "click", "id": 99}]
    ctx = make_ctx()
    handle(ctx, "calculator mein 5 kar")
    assert "isn't there" in ctx.voice.last and agent["desk"].done == []


def test_odd_key_stops(agent):
    agent["steps"] = [{"action": "key", "key": "hyper+q"}]
    ctx = make_ctx()
    handle(ctx, "calculator mein 5 kar")
    assert "odd key" in ctx.voice.last and agent["desk"].done == []


def test_needs_the_ai(agent, monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    ctx = make_ctx()
    handle(ctx, "calculator mein 5 kar")
    assert "needs the AI" in ctx.voice.last


def test_key_sequence():
    assert uia.key_sequence("ctrl+n") == "^n"
    assert uia.key_sequence("enter") == "{ENTER}"
    assert uia.key_sequence("ctrl+shift+t") == "^+t"
    with pytest.raises(ValueError):
        uia.key_sequence("hyper+q")
    assert uia.escape_keys("(a)+b") == "{(}a{)}{+}b"
