"""WhatsApp to anyone: the WhatsApp Desktop search path (UI Automation faked), calls and reading messages."""
import json

import pytest
from helpers import make_ctx

import config
from jarvis import uia, wa_desktop
from jarvis.router import handle
from jarvis.skills import whatsapp


class FakeSession:
    """A logged-in WhatsApp Desktop. results: what the search shows; echo: whether a sent message shows up."""

    def __init__(self, results=(), echo=True, draft_shows=None, incoming=()):
        self.results, self.echo, self.draft_shows = list(results), echo, draft_shows
        self.log, self.typed, self.chat, self.sent = [], "", None, []
        self.incoming = list(incoming)

    def search(self, name):
        self.log.append(("search", name))
        return list(self.results)

    def open(self, index):
        self.chat = self.results[index]
        self.log.append(("open", self.chat))

    def type_message(self, text):
        self.typed = text
        self.log.append(("type", text))

    def draft(self):
        return self.typed if self.draft_shows is None else self.draft_shows

    def clear_draft(self):
        self.typed = ""
        self.log.append(("clear",))

    def send(self):
        self.log.append(("enter",))
        if self.echo:
            self.sent.append(self.typed)

    def messages(self):
        return [("in", t) for t in self.incoming] + [("out", t) for t in self.sent]

    def call(self, video=False):
        self.log.append(("call", "video" if video else "voice"))


@pytest.fixture
def desktop(monkeypatch):
    """WhatsApp Desktop installed; no saved contacts; open_session returns the session set on the fixture."""
    state = {"session": FakeSession(["Riya Sharma"])}
    monkeypatch.setattr(whatsapp, "whatsapp_installed", lambda: True)
    monkeypatch.setattr(wa_desktop, "open_session", lambda: state["session"])
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    return state


def test_one_clear_match_types_reads_back_and_sends_on_yes(desktop):
    session = desktop["session"]
    ctx = make_ctx(["haan"])
    assert handle(ctx, "riya ko whatsapp kar ki main late hoon") == "whatsapp message"
    assert session.log == [("search", "riya"), ("open", "Riya Sharma"), ("type", "Main late hoon"), ("enter",)]
    assert ctx.voice.said[0] == "Riya Sharma ko bhejun: 'Main late hoon'?"
    assert ctx.voice.last == "Riya Sharma ko bhej diya."


def test_no_at_the_confirm_sends_nothing_and_clears_the_box(desktop):
    session = desktop["session"]
    ctx = make_ctx(["nahi"])
    handle(ctx, "open whatsapp and message riya that i'm late")
    assert ("enter",) not in session.log and session.log[-1] == ("clear",)
    assert ctx.voice.last == "Theek hai, nahi bheja."


def test_several_matches_asks_which_of_the_top_three(desktop):
    desktop["session"] = session = FakeSession(["Riya Sharma", "Riya Gupta", "Riya K", "Riyaaz"])
    ctx = make_ctx(["doosra", "haan"])
    handle(ctx, "riya ko msg bhej khana kha liya")
    assert ctx.voice.said[0] == "Mujhe Riya Sharma, Riya Gupta ya Riya K mile. Kaunsa?"
    assert ("open", "Riya Gupta") in session.log and ("enter",) in session.log


def test_an_exact_name_among_several_opens_directly(desktop):
    desktop["session"] = session = FakeSession(["Riya Sharma", "Riya", "Riya K"])
    handle(make_ctx(["haan"]), "riya ko msg bhej hi")
    assert ("open", "Riya") in session.log


def test_unclear_choice_opens_nothing(desktop):
    desktop["session"] = session = FakeSession(["Riya Sharma", "Riya Gupta"])
    ctx = make_ctx(["pata nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert [e for e in session.log if e[0] in ("open", "type", "enter")] == []


def test_no_match_says_so(desktop):
    desktop["session"] = session = FakeSession([])
    ctx = make_ctx()
    handle(ctx, "santa ko whatsapp kar ki hi")
    assert ctx.voice.last == "WhatsApp mein Santa naam ka koi chat nahi mila."
    assert session.log == [("search", "santa")]


def test_unknown_layout_stops_without_typing(desktop, monkeypatch):
    def unknown():
        raise wa_desktop.LayoutUnknown("I don't recognise WhatsApp's layout, so I stopped instead of typing blindly.")

    monkeypatch.setattr(wa_desktop, "open_session", unknown)
    ctx = make_ctx()
    handle(ctx, "riya ko whatsapp kar ki main late hoon")
    assert "stopped instead of typing blindly" in ctx.voice.last


def test_not_logged_in(desktop, monkeypatch):
    def logged_out():
        raise wa_desktop.NotLoggedIn("WhatsApp Desktop isn't logged in on this laptop. Link it with your phone first.")

    monkeypatch.setattr(wa_desktop, "open_session", logged_out)
    ctx = make_ctx()
    handle(ctx, "riya ko msg bhej hi")
    assert "isn't logged in" in ctx.voice.last


def test_box_shows_something_else_so_nothing_is_sent(desktop):
    desktop["session"] = session = FakeSession(["Riya"], draft_shows="something else entirely")
    ctx = make_ctx(["haan"])
    handle(ctx, "riya ko msg bhej hi")
    assert ("enter",) not in session.log and "nahi bheja" in ctx.voice.last


def test_send_is_verified_in_the_chat(desktop):
    desktop["session"] = FakeSession(["Riya"], echo=False)
    ctx = make_ctx(["haan"])
    handle(ctx, "riya ko msg bhej hi")
    assert "dikh nahi raha" in ctx.voice.last


def test_known_number_uses_whatsapp_send_not_search(desktop, monkeypatch):
    config.CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CONTACTS_FILE.write_text(json.dumps({"riya": "919811112222"}), encoding="utf-8")
    opened = []
    monkeypatch.setattr(whatsapp, "open_uri", opened.append)
    monkeypatch.setattr(whatsapp, "press_enter", lambda: opened.append("enter"))
    handle(make_ctx(["haan"]), "riya ko whatsapp kar ki main late hoon")
    assert opened == ["whatsapp://send?phone=919811112222&text=Main%20late%20hoon", "enter"]
    assert desktop["session"].log == []


def test_call_by_search_confirms_then_clicks(desktop):
    session = desktop["session"]
    ctx = make_ctx(["haan"])
    assert handle(ctx, "call riya on whatsapp") == "whatsapp call"
    assert ctx.voice.said[0] == "Riya Sharma ko WhatsApp voice call karun?"
    assert session.log[-1] == ("call", "voice")


def test_call_no_does_not_click(desktop):
    session = desktop["session"]
    handle(make_ctx(["nahi"]), "riya ko whatsapp video call karo")
    assert not any(e[0] == "call" for e in session.log)


def test_read_last_incoming_message(desktop):
    desktop["session"] = FakeSession(["Riya"], incoming=["hi", "kal milte hain"])
    ctx = make_ctx()
    assert handle(ctx, "read my last whatsapp message from riya") == "whatsapp read"
    assert ctx.voice.last == "Riya ka last message: kal milte hain"


# ---------------------------------------------------------------- the driver itself, on fake UIA elements
class Info:
    def __init__(self, kind, name="", cls=""):
        self.control_type, self.name, self.class_name = kind, name, cls


class El:
    def __init__(self, kind, name="", cls="", children=()):
        self.element_info, self._children = Info(kind, name, cls), list(children)

    def children(self):
        return self._children

    def descendants(self, control_type=None):
        found = []
        for child in self._children:
            if control_type is None or child.element_info.control_type == control_type:
                found.append(child)
            found += child.descendants(control_type)
        return found


REAL_FIND, REAL_OPEN_SESSION = uia.find, wa_desktop.open_session  # captured before conftest fakes them


@pytest.fixture
def real_find(monkeypatch):
    """The real uia.find and open_session, walking fake elements (nothing on the desktop is touched)."""
    monkeypatch.setattr(uia, "find", REAL_FIND)
    monkeypatch.setattr(uia, "focus", lambda w: None)
    monkeypatch.setattr(wa_desktop, "is_installed", lambda: True)
    monkeypatch.setattr(wa_desktop.time, "sleep", lambda s: None)


def test_open_session_detects_logged_out(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Text", "Welcome to WhatsApp"), El("Button", "Log in")])
    monkeypatch.setattr(uia, "find_window", lambda title=None, exe=None, timeout=0: window)
    with pytest.raises(wa_desktop.NotLoggedIn):
        REAL_OPEN_SESSION(timeout=0)


def test_open_session_unknown_layout(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Text", "Something new")])
    monkeypatch.setattr(uia, "find_window", lambda title=None, exe=None, timeout=0: window)
    monkeypatch.setattr(uia, "snapshot", lambda w, limit=60: [])
    with pytest.raises(wa_desktop.LayoutUnknown):
        REAL_OPEN_SESSION(timeout=0)


def test_open_session_ready(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Edit", "Search or start a new chat")])
    monkeypatch.setattr(uia, "find_window", lambda title=None, exe=None, timeout=0: window)
    assert REAL_OPEN_SESSION(timeout=0).window is window


def test_session_reads_results_and_messages(real_find):
    rows = El("Group", "Chat list", children=[
        El("ListItem", children=[El("Text", "Riya Sharma"), El("Text", "10:42 am"), El("Text", "see you")]),
        El("ListItem", children=[El("Text", "Riya Gupta")])])
    messages = El("Group", "", children=[
        El("Group", "", "focusable-list-item message-in x1", children=[El("Text", "kal milte hain"), El("Text", "9:01 pm")]),
        El("Group", "", "focusable-list-item message-out x1", children=[El("Text", "ok")])])
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[rows, messages]))
    assert [t for t, _ in session._result_rows()] == ["Riya Sharma", "Riya Gupta"]
    assert session.messages() == [("in", "kal milte hain"), ("out", "ok")]
    with pytest.raises(wa_desktop.LayoutUnknown):
        session.type_message("hi")  # no message box: never types blindly
    with pytest.raises(wa_desktop.LayoutUnknown):
        session.call()
