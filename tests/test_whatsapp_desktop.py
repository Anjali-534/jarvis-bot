"""WhatsApp to anyone: the WhatsApp Desktop search path (UI Automation faked), calls and reading messages."""
import json

import pytest
from helpers import FakeWhatsApp as FakeSession
from helpers import make_ctx

import config
from jarvis import uia, wa_desktop
from jarvis.router import handle
from jarvis.skills import whatsapp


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
    ctx = make_ctx(["haan", "nahi"])  # nahi: the one-time offer to save the number
    assert handle(ctx, "riya ko whatsapp kar ki main late hoon") == "whatsapp message"
    assert session.log == [("search", "riya"), ("open", "Riya Sharma"), ("paste", "Main late hoon"), ("enter",)]
    assert ctx.voice.said[0] == "Riya Sharma ko bhejun: 'Main late hoon'?"
    assert "Bhej diya ✓" in ctx.voice.said


def test_no_at_the_confirm_sends_nothing_and_clears_the_box(desktop):
    session = desktop["session"]
    ctx = make_ctx(["nahi", "nahi"])
    handle(ctx, "open whatsapp and message riya that i'm late")
    assert ("enter",) not in session.log and session.log[-1] == ("clear",)
    assert "Theek hai, nahi bheja. Message box saaf kar diya." in ctx.voice.said


def test_several_matches_asks_which_of_the_top_three(desktop):
    desktop["session"] = session = FakeSession(["Riya Sharma", "Riya Gupta", "Riya K", "Riyaaz"])
    ctx = make_ctx(["doosra", "nahi", "haan"])  # nahi: the one-time "'riya' matlab Riya Gupta?" (learning)
    handle(ctx, "riya ko msg bhej khana kha liya")
    assert ctx.voice.said[0] == "Mujhe Riya Sharma, Riya Gupta ya Riya K mile. Kaunsa?"
    assert ctx.voice.said[1].startswith("'riya' matlab Riya Gupta hai na?")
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
    ctx = make_ctx(["nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert ("enter",) not in session.log and any("nahi bheja" in s for s in ctx.voice.said)


def test_send_is_verified_in_the_chat(desktop):
    desktop["session"] = FakeSession(["Riya"], echo=False)
    ctx = make_ctx(["haan", "nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert any("nahi dikh raha" in s for s in ctx.voice.said)


def test_known_number_opens_the_chat_by_number_not_search(desktop):
    """A saved number always opens the chat through whatsapp://send?phone= (session.open_number): no UI search."""
    config.CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CONTACTS_FILE.write_text(json.dumps({"riya": "919811112222"}), encoding="utf-8")
    ctx = make_ctx(["haan"])
    handle(ctx, "riya ko whatsapp kar ki main late hoon")
    assert desktop["session"].log == [("number", "919811112222"), ("paste", "Main late hoon"), ("enter",)]
    assert ctx.voice.said[0] == "Riya ko bhejun: 'Main late hoon'?" and ctx.voice.last == "Bhej diya ✓"


def test_known_number_opens_the_chat_for_search_requests_too(desktop):
    config.CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CONTACTS_FILE.write_text(json.dumps({"riya": "919811112222"}), encoding="utf-8")
    handle(make_ctx(), "WhatsApp pe Riya search karo")
    assert desktop["session"].log == [("number", "919811112222")]


def test_after_a_search_jarvis_offers_once_to_save_the_number(desktop):
    desktop["session"] = FakeSession(["Riya Sharma"], number="919811112222")
    ctx = make_ctx(["haan", "haan"])
    handle(ctx, "riya ko msg bhej hi")
    assert "Bhej diya ✓" in ctx.voice.said
    assert ctx.voice.said[-2].startswith("Riya Sharma ka number +91 98111 12222 save kar doon?")
    assert whatsapp.load_contacts() == {"riya": "919811112222"}
    desktop["session"] = FakeSession(["Riya Sharma"], number="919811112222")  # next time: the number path
    handle(make_ctx(["haan"]), "riya ko msg bhej hi")
    assert desktop["session"].log[0] == ("number", "919811112222")


def test_the_save_offer_is_made_only_once(desktop):
    desktop["session"] = FakeSession(["Riya Sharma"], number="919811112222")
    handle(make_ctx(["haan", "nahi"]), "riya ko msg bhej hi")  # declined
    desktop["session"] = FakeSession(["Riya Sharma"], number="919811112222")
    ctx = make_ctx(["haan"])
    handle(ctx, "riya ko msg bhej hi")
    assert not any("save kar doon" in s for s in ctx.voice.said) and whatsapp.load_contacts() == {}


def test_without_a_visible_number_the_offer_asks_for_it_once(desktop):
    """A saved phone contact shows only its name in WhatsApp: the one-time save offer asks for the number."""
    ctx = make_ctx(["haan", "haan", "98111 12222"])
    handle(ctx, "riya ko msg bhej hi")
    assert "Bhej diya ✓" in ctx.voice.said
    assert ctx.voice.said[-3].startswith("Agli baar search na karna pade, iske liye Riya Sharma ka number save kar doon?")
    assert ctx.voice.last == "Riya Sharma ka number save kar diya."
    assert whatsapp.load_contacts() == {"riya": "919811112222"}


def test_a_number_that_cant_be_understood_is_not_saved(desktop):
    ctx = make_ctx(["haan", "haan", "pata nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert ctx.voice.last == "Number samajh nahi aaya, save nahi kiya." and whatsapp.load_contacts() == {}


def test_laptop_in_use_stops_and_asks_to_try_again(desktop):
    """The focus lock (wa_desktop.Busy) stops before Enter; "Phir bolun?" -> yes runs it once more."""
    desktop["session"] = session = FakeSession(["Riya Sharma"], busy="send")
    ctx = make_ctx(["haan", "haan", "haan", "nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert "Tu laptop use kar rahi thi, maine roka. Phir bolun?" in ctx.voice.said
    assert session.log.count(("enter",)) == 1 and session.sent == ["Hi"] and "Bhej diya ✓" in ctx.voice.said


def test_laptop_in_use_and_no_retry_sends_nothing(desktop):
    desktop["session"] = session = FakeSession(["Riya Sharma"], busy="send")
    ctx = make_ctx(["haan", "nahi"])
    handle(ctx, "riya ko msg bhej hi")
    assert ("enter",) not in session.log and "kuch nahi bheja" in ctx.voice.last.lower()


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
REAL_FIND_WINDOW = uia.find_window


@pytest.fixture
def real_find(monkeypatch):
    """The real uia.find and open_session, walking fake elements (nothing on the desktop is touched)."""
    monkeypatch.setattr(uia, "find", REAL_FIND)
    monkeypatch.setattr(uia, "focus", lambda w: None)
    monkeypatch.setattr(uia, "is_foreground", lambda w: True)
    monkeypatch.setattr(wa_desktop, "is_installed", lambda: True)
    monkeypatch.setattr(wa_desktop.time, "sleep", lambda s: None)


def test_open_session_detects_logged_out(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Text", "Welcome to WhatsApp"), El("Button", "Log in")])
    monkeypatch.setattr(uia, "find_window", lambda **kw: window)
    with pytest.raises(wa_desktop.NotLoggedIn):
        REAL_OPEN_SESSION(timeout=0)


def test_open_session_unknown_layout(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Text", "Something new")])
    monkeypatch.setattr(uia, "find_window", lambda **kw: window)
    monkeypatch.setattr(uia, "snapshot", lambda w, limit=60: [])
    with pytest.raises(wa_desktop.LayoutUnknown):
        REAL_OPEN_SESSION(timeout=0)


def test_open_session_ready(real_find, monkeypatch):
    window = El("Window", "WhatsApp", children=[El("Edit", "Search or start a new chat")])
    monkeypatch.setattr(uia, "find_window", lambda **kw: window)
    assert REAL_OPEN_SESSION(timeout=0).window is window


def test_open_session_shows_whatsapp_hidden_in_the_tray(real_find, monkeypatch):
    """Live: WhatsApp closed with X runs hidden, "whatsapp:" never shows it, and Jarvis said "didn't open in time"."""
    window = El("Window", "WhatsApp", children=[El("Edit", "Search or start a new chat")])
    shown = []
    monkeypatch.setattr(uia, "find_window", lambda **kw: window if shown else None)
    monkeypatch.setattr(wa_desktop, "_show_hidden", lambda: shown.append(1) or True)
    assert REAL_OPEN_SESSION(timeout=0).window is window  # _start_app (forbidden here) was never needed


def result_row(title, when, preview):
    """A search result as WhatsApp Desktop 2.26 exposes it: the row's name is title + time + preview, and an
    inner item holds title + time (seen live, data/logs/whatsapp_uia.txt)."""
    return El("DataItem", f"{title} {when} {preview}", children=[
        El("DataItem", f"{title} {when} {preview}", children=[El("DataItem", f"{title} {when}"), El("DataItem", "")])])


def test_session_reads_the_real_layout(real_find):
    results = El("DataGrid", "Search results.", children=[
        El("DataItem", "Chats"), result_row("Riya Sharma 👻", "Friday", "java assignment"),
        result_row("1 unread message Riya Gupta", "10:42 am", "see you"), result_row("Riya K", "12/11/2026", "ok")])
    chat = El("Group", "", children=[
        El("DataItem", "", children=[El("Group", "Riya Sharma 👻:"), El("Text", "kal milte hain"), El("Text", "9:01 pm")]),
        El("DataItem", "", children=[El("Text", "aur suna")]),  # same sender: no label
        El("DataItem", "", children=[El("Group", "You:"), El("Text", "ok"), El("Group", " Delivered ")]),
        El("DataItem", "", children=[El("Text", "done"), El("Group", " Read ")])])
    header = El("Button", "Contact info Riya Sharma 👻")
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[
        El("Edit", ""), results, header, chat, El("Edit", "Type a message to Riya Sharma 👻")]))
    assert [t for t, _ in session._result_rows()] == ["Riya Sharma 👻", "Riya Gupta", "Riya K"]
    assert session.messages() == [("in", "kal milte hain"), ("in", "aur suna"), ("out", "ok"), ("out", "done")]
    assert session.chat_name() == "Riya Sharma 👻"
    assert wa_desktop._name(session._search_box()) == ""  # the unnamed Edit that isn't the message box
    assert wa_desktop._name(session._composer()) == "Type a message to Riya Sharma 👻"


def test_no_message_box_means_no_typing(real_find, monkeypatch):
    monkeypatch.setattr(uia, "bring_to_front", lambda w: True)
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[El("Edit", "Search or start a new chat")]))
    with pytest.raises(wa_desktop.LayoutUnknown):
        session.paste_message("hi")  # never types blindly
    with pytest.raises(wa_desktop.LayoutUnknown):
        session.call()


def test_finds_whatsapp_desktop_not_windows_that_mention_it(monkeypatch):
    """Live, the search once went to WhatsApp Web in Chrome: "(80) WhatsApp - Google Chrome" contains "WhatsApp"."""
    shown =[("WhatsApp Image 2026-11-30 at 8.12.01", "photos.exe", "PHOTOS"),
             ("(80) WhatsApp - Google Chrome", "chrome.exe", "CHROME"), ("(21) WhatsApp", "whatsapp.root.exe", "APP")]
    monkeypatch.setattr(uia, "windows", lambda: shown)
    monkeypatch.setattr(uia, "find_window", REAL_FIND_WINDOW)
    assert wa_desktop.find_app_window() == "APP"
    monkeypatch.setattr(uia, "windows", lambda: shown[:2] + [("(3) WhatsApp", "someother.exe", "BY_TITLE")])
    assert wa_desktop.find_app_window() == "BY_TITLE"
    monkeypatch.setattr(uia, "windows", lambda: shown[:2])
    assert wa_desktop.find_app_window() is None


class TypedEdit(El):
    """An Edit whose value is what was typed into it (search verification)."""

    def __init__(self, name="", lag=0):
        super().__init__("Edit", name)
        self.value, self.lag = "", lag


@pytest.fixture
def driver(real_find, monkeypatch):
    """The real Session.search on fake elements: typing goes to the clicked box (minus `lag` characters)."""
    state = {"focused": None, "pressed": []}
    monkeypatch.setattr(uia, "bring_to_front", lambda w: True)
    monkeypatch.setattr(uia, "click_real", lambda box: state.update(focused=box))
    monkeypatch.setattr(uia, "press", lambda key: state["pressed"].append(key) or (
        state["focused"].__setattr__("value", "") if key == "backspace" and state["focused"] else None))
    monkeypatch.setattr(uia, "type_text", lambda text: state["focused"].__setattr__(
        "value", text[:len(text) - state["focused"].lag] if state["focused"].lag else text))
    monkeypatch.setattr(uia, "_value", lambda box: getattr(box, "value", ""))
    monkeypatch.setattr(wa_desktop, "RESULT_SECONDS", 0.5)
    return state


def test_search_never_uses_a_side_panels_box(driver):
    """Live, the name once went into the New chat panel's own search box."""
    panel = TypedEdit("Search name, number or @username")
    main = TypedEdit("")
    results = El("DataGrid", "Search results.", children=[result_row("Riya Didi", "Friday", "hi")])
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[panel, main, results]))
    assert session.search("riya didi") == ["Riya Didi"]
    assert main.value == "riya didi" and panel.value == ""
    assert "esc" in driver["pressed"]  # the panel was asked to close first


def test_search_stops_if_the_box_does_not_show_the_name(driver):
    main = TypedEdit("", lag=3)  # the box never catches up
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[main]))
    with pytest.raises(wa_desktop.LayoutUnknown, match="search box didn't take the name"):
        session.search("riya didi")


def test_an_empty_message_box_is_not_text(real_find, monkeypatch):
    monkeypatch.setattr(uia, "_value", lambda box: "\n")  # what WhatsApp's empty box reports
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[El("Edit", "Type a message to Riya")]))
    assert session.draft() == ""


@pytest.mark.parametrize("kind, name, in_row, shown", [
    ("Button", "New chat", False, '"New chat"'),
    ("Edit", "Type a message to +91 98765 43210", False, '"Type a message to <name>"'),  # seen live: a number
    ("Button", "Contact info Riya Didi", False, '"Contact info <name>"'),
    ("Button", "PDF java assignment 2.pdf 5 pages • PDF • 1 MB 12:07 pm", False, "<label, 55 chars>"),
    ("Button", "Unread 21", False, '"Unread ##"'),
    ("Button", "View", True, "<text, 4 chars>"),  # inside a message bubble
    ("Text", "see you at 5", False, "<text, 12 chars>"),
])
def test_layout_dump_shows_ui_labels_only(kind, name, in_row, shown):
    assert wa_desktop.safe_label(kind, name, in_row) == shown


def test_whatsapp_steps_show_in_the_timing_report(monkeypatch):
    from jarvis import timing

    monkeypatch.setattr(timing, "ENABLED", True)
    timing.begin()
    with wa_desktop.step("type the name"):
        pass
    assert "wa:type the name " in timing.finish()


def test_message_yourself_is_found_by_searching_you(driver):
    """Live, WhatsApp 2.26: New chat is a number dial pad with no "Message yourself", so Jarvis said it couldn't
    find your own chat. Searching "you" lists "<name> (You)"."""
    main = TypedEdit("")
    results = El("DataGrid", "Search results.", children=[
        result_row("Riya You", "Friday", "see you"), result_row("Anjali (You)", "9:01 pm", "test")])
    session = wa_desktop.Session(El("Window", "WhatsApp", children=[
        El("Button", "New chat"), main, results, El("Edit", "Type a message to Anjali (You)")]))
    assert session.open_self() == "Anjali (You)"
    assert main.value == "you"
    assert driver["focused"] is results.children()[1]  # the "(You)" row was clicked, not "Riya You"


def chat_window(header, composer="Type a message", rows=(), chat_list=()):
    """A WhatsApp window with a chat list, an open chat (header button) and its message box."""
    return El("Window", "WhatsApp", children=[
        El("Edit", ""), El("DataGrid", "Chat list", children=list(chat_list)),
        El("Button", f"Contact info {header}"), El("Group", "", children=list(rows)), TypedEdit(composer)])


def test_open_waits_for_the_chosen_chat_not_any_message_box(driver, monkeypatch):
    """Live: the "(You)" row was clicked but the previous chat (with its message box) stayed open, and Jarvis went
    on as if the right chat had opened."""
    monkeypatch.setattr(wa_desktop, "OPEN_SECONDS", 0.2)
    session = wa_desktop.Session(chat_window("Riya Didi 👻"))
    session._rows = [("Me (You)", El("DataItem", "Me (You)"))]
    with pytest.raises(wa_desktop.LayoutUnknown, match="Riya Didi"):
        session.open(0)


def test_enter_is_never_pressed_in_another_chat(driver):
    session = wa_desktop.Session(chat_window("Dhruv"))
    session.target = wa_desktop.Target(title="Riya Didi 👻")
    with pytest.raises(wa_desktop.Busy):
        session.send()
    assert "enter" not in driver["pressed"]


def test_enter_is_never_pressed_while_another_window_is_in_front(driver, monkeypatch):
    fronts = []
    monkeypatch.setattr(uia, "is_foreground", lambda w: False)
    monkeypatch.setattr(uia, "bring_to_front", lambda w: fronts.append(1) or False)
    session = wa_desktop.Session(chat_window("Riya Didi 👻"))
    session.target = wa_desktop.Target(title="Riya Didi 👻")
    with pytest.raises(wa_desktop.Busy):
        session.send()
    assert "enter" not in driver["pressed"] and fronts == [1]  # brought back once, then stopped


def test_the_message_is_pasted_into_the_right_chat(driver, monkeypatch):
    pasted = []
    monkeypatch.setattr(wa_desktop, "paste", pasted.append)
    session = wa_desktop.Session(chat_window("Riya Didi 👻"))
    session.target = wa_desktop.Target(title="Riya Didi 👻")
    session.paste_message("Main aa rahi hoon")
    assert pasted == ["Main aa rahi hoon"] and wa_desktop._name(driver["focused"]) == "Type a message"


def test_paste_puts_the_clipboard_back(monkeypatch):
    from jarvis import desktop

    clipboard = {"now": [(13, "my own copied text")]}
    pressed = []
    monkeypatch.setattr(desktop, "save_clipboard", lambda: list(clipboard["now"]))
    monkeypatch.setattr(desktop, "set_clipboard", lambda text: clipboard.update(now=[(13, text)]))
    monkeypatch.setattr(desktop, "restore_clipboard", lambda saved: clipboard.update(now=saved))
    monkeypatch.setattr(uia, "press", lambda key: pressed.append((key, clipboard["now"][0][1])))
    monkeypatch.setattr(wa_desktop.time, "sleep", lambda s: None)
    wa_desktop.paste("hi")
    assert pressed == [("ctrl+v", "hi")] and clipboard["now"] == [(13, "my own copied text")]


def test_messages_are_read_from_the_open_chat_only(real_find):
    """Live, messages() read the chat list's rows as messages. And an outgoing message's status was a button
    ("12:48 pm Delivered"), not a group."""
    session = wa_desktop.Session(chat_window(
        "Riya Didi 👻",
        chat_list=[El("DataItem", "Dhruv 9:00 pm see you", children=[El("Text", "see you")])],
        rows=[El("DataItem", "", children=[El("Text", "kal milte hain"), El("Text", "9:01 pm")]),
              El("DataItem", "", children=[El("Text", "Main aa rahi hoon"), El("Button", "12:48 pm Delivered ")])]))
    assert session.messages() == [("in", "kal milte hain"), ("out", "Main aa rahi hoon")]


def test_a_message_that_is_only_a_link_is_read(real_find):
    """Live: a bubble holding just a link has no Text, only a Hyperlink."""
    session = wa_desktop.Session(chat_window(
        "Riya Didi 👻",
        rows=[El("DataItem", "", children=[El("Group", "You:"), El("Hyperlink", "https://example.com/a"),
                                           El("Button", "12:48 pm Delivered ")])]))
    assert session.messages() == [("out", "https://example.com/a")]


@pytest.mark.parametrize("target, header, composer, ok", [
    (wa_desktop.Target(title="Riya Didi 👻"), "Riya Didi 👻", "Type a message", True),
    (wa_desktop.Target(title="Riya Didi 👻"), "Riya", "Type a message", False),
    (wa_desktop.Target(number="919876543210", name="riya didi"), "Riya Didi 👻", "Type a message to +91 98765 43210",
     True),  # seen live: the box names the number
    (wa_desktop.Target(number="919876543210", name="mom"), "Mummy", "Type a message to Mummy", False),
    (wa_desktop.Target(number="919876543210", name="mom"), "Mom ❤️", "Type a message", True),
    (wa_desktop.Target(title="@riya (You)", me=True), "@riya (You)", "Type a message", True),
])
def test_target_chat_matching(target, header, composer, ok):
    assert target.matches(header, composer) is ok


def test_a_locked_chat_is_never_unlocked(driver, monkeypatch):
    """Live: the "(You)" chat is a locked chat; clicking it asks "Enter your secret code". Jarvis presses Cancel
    and stops; it never types into the secret code box."""
    clicked = []
    monkeypatch.setattr(uia, "click", clicked.append)
    window = chat_window("Riya Didi 👻")
    window.children().extend([El("Text", "Enter your secret code"), TypedEdit("Secret code"), El("Button", "Cancel")])
    session = wa_desktop.Session(window)
    session._rows = [("Me (You)", El("DataItem", "Me (You)"))]
    with pytest.raises(wa_desktop.Locked):
        session.open(0)
    assert [wa_desktop._name(b) for b in clicked] == ["Cancel"]
    assert all(getattr(e, "value", "") == "" for e in window.children() if isinstance(e, TypedEdit))


def test_locked_chat_reply(desktop, monkeypatch):
    session = desktop["session"]
    monkeypatch.setattr(session, "open_self", lambda: (_ for _ in ()).throw(wa_desktop.Locked("locked")))
    ctx = make_ctx(["haan"])
    handle(ctx, "khud ko message bhej test")
    assert "locked" in ctx.voice.last and ("enter",) not in session.log
