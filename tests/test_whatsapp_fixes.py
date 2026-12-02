"""Regression tests from a real log (WhatsApp Desktop logged in):

    Opened whatsapp
    You said: now search Anjali Didi
    [intent] app_agent{'app': 'whatsapp', 'task': 'search for contact named Anjali didi'} didn't produce a command
             its skill accepts ('in whatsapp, search for contact named anjali didi'); ignoring it
    Jarvis: Main yahan se internet par search nahi kar sakta, ...
    You said: WhatsApp per Anjali Didi search karo aur unhen message likho hay
    Jarvis: Kya bolna hai?
    Jarvis: Theek hai, cancel.
"""
import logging

import pytest
from helpers import FakeWhatsApp, make_ctx

import config
from jarvis import desktop, intent, router, wa_desktop, wa_parse
from jarvis.router import handle
from jarvis.skills import whatsapp


class Session(FakeWhatsApp):
    def __init__(self, results=None, echo=True):
        super().__init__({"anjali didi": ["Anjali Didi 👻"]} if results is None else results, echo=echo)


class Voice:
    """Records what was asked and how long Jarvis listened."""
    text_mode = False

    def __init__(self, answers=()):
        self.answers, self.said, self.listens = list(answers), [], []

    def speak(self, text, wait=True):
        self.said.append(text)

    def listen(self, timeout=None, phrase_time_limit=None, **kwargs):
        self.listens.append(phrase_time_limit)
        return self.answers.pop(0) if self.answers else ""

    @property
    def last(self):
        return self.said[-1] if self.said else ""


@pytest.fixture
def wa(monkeypatch):
    """WhatsApp Desktop installed and logged in; no saved contacts (so the Desktop search path runs)."""
    state = {"session": Session()}
    monkeypatch.setattr(whatsapp, "whatsapp_installed", lambda: True)
    monkeypatch.setattr(wa_desktop, "open_session", lambda: state["session"])
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    return state


def ctx_with(answers=()):
    return router.Context(Voice(answers))


# ---------------------------------------------------------------- the log, line by line
def test_now_search_after_opening_whatsapp_goes_to_whatsapp(wa, monkeypatch):
    """'Opened whatsapp' then 'now search Anjali Didi' -> WhatsApp search (not web search, not chat)."""
    opener = next(sk for sk in router.SKILLS if sk.name == "open")
    monkeypatch.setattr(opener, "handler", lambda ctx, cmd, m: "Opening whatsapp.")
    ctx = ctx_with()
    assert handle(ctx, "open whatsapp") == "open"
    assert handle(ctx, "now search Anjali Didi") == "whatsapp open"
    assert wa["session"].log == [("search", "anjali didi"), ("open", "Anjali Didi 👻")]
    assert any("Anjali Didi ki chat khol di" in s for s in ctx.voice.said)


@pytest.mark.parametrize("follow_up", ["now search Anjali Didi", "Anjali Didi ko search karo", "Anjali Didi ka chat khol",
                                       "search Anjali Didi"])
def test_follow_ups_while_whatsapp_is_in_front(wa, monkeypatch, follow_up):
    """No 'open whatsapp' needed: WhatsApp is the foreground window."""
    monkeypatch.setattr(desktop, "active_window", lambda: desktop.Window(9, "(21) WhatsApp", "whatsapp.root.exe"))
    assert handle(ctx_with(), follow_up) == "whatsapp open"


def test_web_search_is_not_hijacked_by_whatsapp(wa, monkeypatch):
    monkeypatch.setattr(desktop, "active_window", lambda: desktop.Window(9, "WhatsApp", "whatsapp.root.exe"))
    assert router.app_context(make_ctx(), "search the web for petrol price") == "search the web for petrol price"
    assert router.app_context(make_ctx(), "what's the weather") == "what's the weather"


def test_without_whatsapp_search_is_still_a_web_search():
    assert router.app_context(make_ctx(), "search lofi music") == "search lofi music"


def test_ai_app_agent_with_whatsapp_reaches_the_whatsapp_skill(wa, monkeypatch):
    """The AI's exact call from the log is no longer dropped."""
    monkeypatch.setattr(config, "AI_ROUTING", True)
    monkeypatch.setattr(config, "AI_API_KEY", "key")
    monkeypatch.setattr(intent, "decide", lambda ctx, command, **kw: (
        "tool", "app_agent", {"app": "whatsapp", "task": "search for contact named Anjali didi"}))
    ctx = ctx_with()
    assert intent.resolve(ctx, "dhoondho anjali didi ko") == "app agent"
    assert wa["session"].log == [("search", "anjali didi"), ("open", "Anjali Didi 👻")]


def test_no_internet_reply_is_rerouted_to_web_search(monkeypatch):
    """'Main yahan se internet par search nahi kar sakta' never reaches the user: the web is searched."""
    monkeypatch.setattr(config, "AI_ROUTING", True)
    monkeypatch.setattr(config, "AI_API_KEY", "key")
    reply = "Main yahan se internet par search nahi kar sakta, isliye Anjali didi ke baare mein info nahi de sakta."
    monkeypatch.setattr(intent, "decide", lambda ctx, command, **kw: ("text", reply))
    searched = []
    web = next(sk for sk in router.SKILLS if sk.name == "web search")
    monkeypatch.setattr(web, "handler", lambda ctx, cmd, m: searched.append(cmd) or "Here's what I found.")
    ctx = make_ctx()
    handle(ctx, "anjali didi ke baare mein batao")
    assert searched == ["search the web for anjali didi ke baare mein batao"]
    assert not any("internet par search nahi" in s for s in ctx.voice.said)


@pytest.mark.parametrize("text", ["Main internet par search nahi kar sakta", "I can't browse the internet",
                                  "I don't have internet access", "I cannot access the internet", "no internet access",
                                  "sorry, I can't look that up"])
def test_no_internet_phrasings(text):
    assert intent.says_no_internet(text)


@pytest.mark.parametrize("text", ["Delhi ka AQI 180 hai", "I can't do that", "internet slow hai kya?"])
def test_normal_replies_are_not_rerouted(text):
    assert not intent.says_no_internet(text)


def test_the_chat_prompt_never_says_it_cannot_browse():
    from jarvis.skills import ai

    prompt = ai.system_prompt().lower()
    assert "can't browse" not in prompt and "cannot browse" not in prompt
    assert "never say you can't search" in prompt


def test_search_and_message_unhen_hay_in_one_go(wa, caplog):
    """'... search karo aur unhen message likho hay' -> message 'hi', no 'Kya bolna hai?', no cancel."""
    ctx = ctx_with(["haan"])
    with caplog.at_level(logging.INFO):
        assert handle(ctx, "WhatsApp per Anjali Didi search karo aur unhen message likho hay") == "whatsapp message"
    assert "(understood message: hi)" in caplog.text
    assert ctx.voice.said[0] == "Anjali Didi ko bhejun: 'Hi'?"  # spoken without the emoji
    assert "Kya bolna hai?" not in ctx.voice.said and "Theek hai, cancel." not in ctx.voice.said
    assert wa["session"].sent == ["Hi"]


# ---------------------------------------------------------------- 4. parsing
@pytest.mark.parametrize("command, contact, message, action", [
    ("WhatsApp per Anjali Didi search karo aur unhen message likho hi", "anjali didi", "hi", "send"),
    ("Anjali Didi ko message likho hi", "anjali didi", "hi", "send"),
    ("Anjali Didi ko hi bhej", "anjali didi", "hi", "send"),
    ("Anjali Didi ko bol ki main aa rahi hoon", "anjali didi", "main aa rahi hoon", "send"),
    ("message Anjali Didi saying hi", "anjali didi", "hi", "send"),
    ("search Anjali Didi on WhatsApp", "anjali didi", None, "open"),
    ("Anjali Didi ka chat khol", "anjali didi", None, "open"),
    ("WhatsApp pe Anjali Didi search karo", "anjali didi", None, "open"),
    ("khud ko message bhej test from jarvis", wa_parse.SELF, "test from jarvis", "send"),
    ("riya ko whatsapp kar ki main late hoon", "riya", "main late hoon", "send"),
    ("mummy ko msg bhej khana kha liya", "mummy", "khana kha liya", "send"),
    ("open whatsapp and message riya that i'm late", "riya", "i'm late", "send"),
    ("Anjali Didi ko message likho hay", "anjali didi", "hi", "send"),
    ("Anjali Didi ko message bhejo hai", "anjali didi", "hi", "send"),
    ("search for contact named Anjali didi on whatsapp", "anjali didi", None, "open"),
])
def test_parse(command, contact, message, action):
    request = wa_parse.parse(command)
    assert (request.contact, request.message, request.action) == (contact, message, action)


def test_hay_is_only_hi_after_a_send_verb():
    assert wa_parse.parse("Anjali Didi ko bol ki main yahan hai").message == "main yahan hai"


@pytest.mark.parametrize("pronoun", ["unhen", "unko", "usko", "isko"])
def test_pronouns_mean_the_last_contact(pronoun):
    assert wa_parse.parse(f"{pronoun} hi bhej", previous="Anjali Didi 👻").contact == "Anjali Didi 👻"


def test_pronoun_uses_the_chat_just_opened(wa):
    ctx = ctx_with(["nahi", "haan"])  # nahi: the one-time offer to save the number
    handle(ctx, "WhatsApp pe Anjali Didi search karo")
    handle(ctx, "unko hi bhej")
    assert wa["session"].sent == ["Hi"]


@pytest.mark.parametrize("command", ["Dhruv ko mail bhej", "open whatsapp", "what's the weather", "tell me a joke"])
def test_not_whatsapp_messages(command):
    assert wa_parse.parse(command) is None or command in ("tell me a joke",)


def test_mail_is_not_whatsapp():
    assert wa_parse.parse("Dhruv ko mail bhej ki demo 5 baje hai") is None


def test_relation_suffix_is_tried_without_it(wa):
    wa["session"] = Session({"anjali didi": [], "anjali": ["Anjali Didi 👻"]})
    handle(ctx_with(), "WhatsApp pe Anjali Didi search karo")
    assert [e for e in wa["session"].log if e[0] == "search"] == [("search", "anjali didi"), ("search", "anjali")]
    assert ("open", "Anjali Didi 👻") in wa["session"].log


@pytest.mark.parametrize("name, shorter", [("anjali didi", "anjali"), ("rohit bhaiya", "rohit"), ("riya", None),
                                           ("sharma ji", "sharma"), ("mama", None)])
def test_without_relation(name, shorter):
    assert wa_parse.without_relation(name) == shorter


# ---------------------------------------------------------------- 5. ask again, don't cancel
def test_nothing_heard_asks_again_with_a_longer_listen(wa):
    ctx = ctx_with(["", "main aa rahi hoon", "haan"])
    handle(ctx, "Anjali Didi ko message bhejo")
    assert ctx.voice.said[:2] == ["Kya bolna hai?", "Sunai nahi diya. Kya bolna hai? Aaram se boliye."]
    assert ctx.voice.listens[:2] == [15, 15]  # dictation: up to 15 seconds
    assert wa["session"].sent == ["Main aa rahi hoon"]


@pytest.mark.parametrize("answer", ["cancel", "rehne de", "nahi"])
def test_explicit_cancel_cancels_at_once(wa, answer):
    ctx = ctx_with([answer])
    handle(ctx, "Anjali Didi ko message bhejo")
    assert ctx.voice.said == ["Kya bolna hai?", "Theek hai, cancel."]
    assert wa["session"].log == []


def test_silence_twice_cancels(wa):
    ctx = ctx_with(["", ""])
    handle(ctx, "Anjali Didi ko message bhejo")
    assert len(ctx.voice.said) == 3 and ctx.voice.last == "Theek hai, cancel."


# ---------------------------------------------------------------- 7. the live checks, as tests
def test_open_chat_only_sends_nothing(wa):
    handle(ctx_with(), "WhatsApp pe Anjali Didi search karo")
    assert [e[0] for e in wa["session"].log] == ["search", "open"]


def test_message_yourself(wa):
    ctx = ctx_with(["haan"])
    assert handle(ctx, "khud ko message bhej test from jarvis") == "whatsapp message"
    assert wa["session"].log[0] == ("open", "Message yourself")
    assert ctx.voice.said[0] == "Khud ko bhejun: 'Test from jarvis'?"
    assert wa["session"].sent == ["Test from jarvis"] and ctx.voice.last == "Bhej diya ✓"


def test_no_at_the_confirm_sends_nothing(wa):
    ctx = ctx_with(["nahi", "nahi"])
    handle(ctx, "Anjali Didi ko message likho hi")
    assert ("enter",) not in wa["session"].log and wa["session"].log[-1] == ("clear",)
    assert "Theek hai, nahi bheja. Message box saaf kar diya." in ctx.voice.said


def test_chat_names_are_spoken_without_emoji():
    """Live: "Anjali Didi 👻 ki chat khol di" (TTS reads the ghost out)."""
    from jarvis.skills.whatsapp import speakable

    assert speakable("Anjali Didi 👻") == "Anjali Didi"
    assert speakable("Mom ❤️") == "Mom"
    assert speakable("Dr. Rao & Co") == "Dr. Rao & Co"
    assert speakable("🎉") == "🎉"  # nothing left: keep what WhatsApp shows


def test_message_yourself_is_verified_though_it_reads_as_incoming(wa, monkeypatch):
    """Live: in your own chat there is no "You:" label or tick, so the sent message read as incoming and Jarvis
    said it couldn't see it."""
    session = wa["session"]
    monkeypatch.setattr(session, "messages", lambda: [("in", text) for text in session.sent])
    ctx = ctx_with(["haan"])
    handle(ctx, "khud ko message bhej test from jarvis")
    assert ctx.voice.last == "Bhej diya ✓"


def test_the_tick_is_shown_not_spoken():
    from jarvis.voice import speakable

    assert speakable("Bhej diya ✓") == "Bhej diya"
