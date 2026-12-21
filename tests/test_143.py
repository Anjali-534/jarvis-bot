"""1.4.3: no bracketed file labels in replies, phone messages in the chat window, one clean tray status."""
import pytest
from helpers import FakeVoice, openai_stream

import config
from jarvis import router, telegram_remote as tg
from jarvis.frontend import bridge as bridge_mod
from jarvis.skills import ai
from test_ai import groq  # noqa: F401
from test_background import fake_pystray  # noqa: F401
from test_laptop_control import handle, make_ctx
from test_telegram_remote import ME, FakeTelegram, send


# ---------------------------------------------------------------- "[notes.pdf]" in replies
@pytest.mark.parametrize("reply, clean", [
    ("[water-cycle-notes.pdf] The water cycle has four steps.", "The water cycle has four steps."),
    ("The water cycle has four steps [water-cycle-notes.pdf].", "The water cycle has four steps."),
    ("[shared water cycle.pdf] Paani upar jaata hai.", "Paani upar jaata hai."),
    ("[shared a.pdf, map.png] Dono dekh liye.", "Dono dekh liye."),
    ("[notes.pdf, page 3] Evaporation comes first.", "Evaporation comes first."),
    ("\u3010notes.pdf\u3011 Evaporation comes first.", "Evaporation comes first."),
    ("According to [notes.pdf], evaporation comes first.", "According to notes.pdf, evaporation comes first."),
    ("[notes.pdf] mein char steps hain.", "notes.pdf mein char steps hain."),
    ("[water-cycle-notes.pdf]", ""),
    ("The list is [1, 2, 3] and x[0.5] stays.", "The list is [1, 2, 3] and x[0.5] stays."),
    ("notes.pdf is short.", "notes.pdf is short."), ("", ""),
])
def test_labels_are_taken_out(reply, clean):
    assert ai.strip_labels(reply) == clean


def test_the_window_never_shows_a_label():
    chat = bridge_mod.Bridge(router.Context(FakeVoice()))
    try:
        q = chat.subscribe()
        chat.said("[notes.pdf] Four steps.", "voice")
        chat.said("[notes.pdf]", "voice")
        events = [q.get_nowait() for _ in range(q.qsize())]
        assert [e["text"] for e in events if e["type"] == "say"] == ["Four steps."]
        assert [m["text"] for m in chat.chats.current()["messages"]] == ["Four steps."]
    finally:
        chat.close()


def test_a_streamed_reply_loses_its_label(groq):  # noqa: F811
    calls, responses = groq
    responses.append(openai_stream("[water-cycle-notes.pdf] The water cycle has four steps. It starts with evaporation."))
    ctx = make_ctx()
    handle(ctx, "tell me about the water cycle in detail please")
    assert ctx.voice.said == ["The water cycle has four steps.", "It starts with evaporation."]
    assert "[" not in ctx.state["ai_history"][-1]["content"]


# ---------------------------------------------------------------- one download link
def test_the_release_has_an_installer_name_that_never_changes():
    workflow = (config.BASE_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert '"dist/JarvisSetup.exe"' in workflow and "            dist/JarvisSetup.exe\n" in workflow
    link = "https://github.com/Anjali-534/jarvis-bot/releases/latest/download/JarvisSetup.exe"
    for name in ("README.md", "packaging/RELEASE_NOTES.md"):
        assert link in (config.BASE_DIR / name).read_text(encoding="utf-8"), name


# ---------------------------------------------------------------- Telegram in the chat window
@pytest.fixture
def both():
    """The chat window's bridge and a paired phone, on one laptop."""
    laptop = router.Context(FakeVoice())
    chat = bridge_mod.Bridge(laptop)
    remote = tg.Remote(FakeTelegram(), laptop)
    tg.save_state({"chat_id": ME})
    yield chat, remote, laptop
    chat.close()


def shown(q):
    events = [q.get_nowait() for _ in range(q.qsize())]
    return [(e["type"], e.get("source"), e.get("text", "")) for e in events if e["type"] in ("user", "say")]


def test_phone_messages_show_in_the_window(both):
    chat, remote, laptop = both
    q = chat.subscribe()
    send(remote, "what's 2 plus 2")
    said = shown(q)
    assert said[0] == ("user", "telegram", "what's 2 plus 2")
    assert said[1][:2] == ("say", "telegram") and "4" in said[1][2] and len(said) == 2
    assert [m["source"] for m in chat.chats.current()["messages"]] == ["telegram", "telegram"]
    assert "4" in remote.transport.texts()[-1] and laptop.voice.said == []  # still answered there, and only there


def test_out_loud_isnt_shown_twice(both):
    chat, remote, laptop = both
    q = chat.subscribe()
    send(remote, "what's 2 plus 2 out loud")
    assert [kind for kind, *_ in shown(q)] == ["user", "say"] and laptop.voice.said


def test_the_phone_stays_its_own_conversation(both):
    chat, remote, laptop = both
    router.handle(laptop, "what's 3 plus 3")
    send(remote, "what's 2 plus 2")
    chat.open_chat(chat.chats.current()["id"])
    assert "2 plus 2" not in str(laptop.state["ai_history"]) and "3 plus 3" in str(laptop.state["ai_history"])
    assert chat.turn is None and remote.voice.mirror is None


def test_a_broken_window_never_breaks_the_phone(both):
    chat, remote, _ = both
    chat.chats.add = lambda *a, **k: 1 / 0
    send(remote, "what's 2 plus 2")
    assert "4" in remote.transport.texts()[-1]


def test_the_page_marks_where_a_message_came_from():
    page = (config.BASE_DIR / "jarvis" / "frontend" / "static" / "app.js").read_text(encoding="utf-8")
    assert "\\u{1F3A4}" in page and "\\u{1F4F1}" in page and "MIC_ICON" not in page


# ---------------------------------------------------------------- the tray tooltip
def test_the_tooltip_is_one_short_line():
    from jarvis import tray

    name = config.ASSISTANT_NAME
    assert tray.TrayApp.tooltip("Listening...") == f"{name}: Listening..."
    assert tray.TrayApp.tooltip("Muted\nSleeping\nListening...") == f"{name}: Muted"
    assert tray.TrayApp.tooltip("  In   conversation ") == f"{name}: In conversation"
    assert tray.TrayApp.tooltip("") == tray.TrayApp.tooltip(None) == f"{name}: Running"
    assert len(tray.TrayApp.tooltip("very " * 40)) <= 64


def test_the_same_status_isnt_set_again(fake_pystray, monkeypatch):  # noqa: F811
    from jarvis import tray

    drawn = []
    app = tray.TrayApp()
    monkeypatch.setattr(tray, "make_icon", lambda status: drawn.append(status) or status)
    for status in ("Muted", "Muted", "Sleeping", "Sleeping", "Muted"):
        app.set_status(status)
        assert app.icon.title == f"{config.ASSISTANT_NAME}: {status}"
    assert drawn == ["Muted", "Sleeping", "Muted"]
