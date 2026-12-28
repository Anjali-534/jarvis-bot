"""The chat window as Jarvis's main window: talking with the mic button, live words, voice chat, Stop, the buttons on a
reply, formatted answers, chat search and pins, the settings inside it, and restarting with it open."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from helpers import openai_stream
from test_frontend_chat import backends, call, drain, live, png_bytes, upload  # noqa: F401  (fixtures)

import config
from jarvis import audio, guided, live_transcript, router, settings_store, setup_logic
from jarvis.frontend import server
from jarvis.frontend.chats import Chats
from jarvis.frontend.settings_panel import Panel
from jarvis.skills import ai

STATIC = server.STATIC


def until(check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class Assistant:
    """The voice loop's controls, recorded."""

    LISTENING, IN_CONVERSATION, WAITING, SLEEPING, MUTED, MIC_PROBLEM = "l", "c", "w", "s", "m", "p"

    def __init__(self):
        self.calls, self.conversation, self.status = [], False, "w"

    def wake(self, chime=True):
        self.calls.append("wake")

    def hold(self, down):
        self.calls.append(f"hold {down}")

    def start_conversation(self):
        self.conversation = True

    def end_conversation(self, why=""):
        self.conversation = False
        self.calls.append("end")

    def cancel_listening(self):
        self.calls.append("cancel")

    def run_command(self, text):
        self.calls.append(text)


@pytest.fixture
def loop(live):  # noqa: F811
    live["ctx"].state["assistant"] = Assistant()
    return live["ctx"].state["assistant"]


# ---------------------------------------------------------------- the mic button
def test_hold_and_release(live, loop):  # noqa: F811
    assert call(live, "POST", "/api/mic", {"action": "hold"})[0] == 200
    assert call(live, "POST", "/api/mic", {"action": "release"})[0] == 200
    assert loop.calls == ["hold True", "hold False"]


def test_voice_chat_starts_and_the_x_ends_it(live, loop):  # noqa: F811
    call(live, "POST", "/api/mic", {"action": "voice_chat"})
    assert loop.conversation and live["bridge"].settings()["voice_chat"]
    call(live, "POST", "/api/mic", {"action": "end"})
    assert not loop.conversation and "cancel" in loop.calls and not live["bridge"].settings()["voice_chat"]


def test_the_x_keeps_always_listening_on(live, loop):  # noqa: F811
    loop.conversation = True
    call(live, "POST", "/api/mic", {"action": "voice_chat"})
    call(live, "POST", "/api/mic", {"action": "end"})
    assert loop.conversation


def test_the_window_hears_when_voice_chat_ends_by_itself(live, loop):  # noqa: F811
    call(live, "POST", "/api/mic", {"action": "voice_chat"})
    q = live["bridge"].subscribe()
    loop.conversation = False  # "bas", or a long silence
    live["bridge"]._push_state()
    assert {"type": "voice_chat", "on": False}.items() <= next(e for e in drain(q) if e["type"] == "voice_chat").items()


def test_a_chip_that_needs_the_mic_runs_in_the_voice_loop(live, loop):  # noqa: F811
    assert call(live, "POST", "/api/run", {"text": "parrot mode"})[0] == 200 and loop.calls == ["parrot mode"]


def test_without_a_microphone_the_buttons_say_so(live):  # noqa: F811
    for body in ({"action": "hold"}, {"action": "voice_chat"}, {}):
        assert call(live, "POST", "/api/mic", body)[0] == 409
    assert call(live, "POST", "/api/run", {"text": "parrot mode"})[0] == 409


SPEECH, QUIET = b"\x10\x20" * 320, b"\x00\x00" * 320


class Loud:
    def is_speech(self, frame):
        return frame == SPEECH


def record(frames, down, **more):
    """Record from these frames with the button held for the first `down` of them."""
    read = iter(frames + [QUIET] * 4000)
    count = {"n": 0}

    def next_frame():
        count["n"] += 1
        return next(read)

    return audio.record_phrase(next_frame, Loud(), timeout=2, hold=lambda: count["n"] < down, **more)


def test_holding_ignores_silence_until_let_go():
    frames = [SPEECH] * 10 + [QUIET] * 300 + [SPEECH] * 10  # six seconds of thinking in the middle
    assert record(frames, down=320).count(SPEECH) == 20


def test_held_with_nothing_said_is_nothing():
    assert record([QUIET] * 100, down=100) == b""


def test_not_held_ends_on_silence_as_before():
    assert record([SPEECH] * 20 + [QUIET] * 300 + [SPEECH] * 10, down=0).count(SPEECH) == 20


# ---------------------------------------------------------------- live words
def test_live_words_then_nothing_after_the_end():
    events, voice = [], SimpleNamespace(stt=SimpleNamespace(transcribe=lambda pcm, lang: "open note"), language="en-IN")
    phrase = live_transcript.Live(voice, events.append)
    frame, frames = b"\x10\x10" * 320, []
    for _ in range(50):
        frames.append(frame)
        phrase.frame(frame, frames)
    assert until(lambda: any(e["type"] == "partial" for e in events))
    assert next(e for e in events if e["type"] == "partial")["text"] == "open note"
    assert any(e["type"] == "level" and 0 <= e["value"] <= 1 for e in events)
    phrase.stop()
    count = len(events)
    phrase._guess(b"")  # a late guess
    assert len(events) == count


@pytest.mark.parametrize("engine, wanted, on, sends", [("google", True, True, True), ("whisper", True, True, False),
                                                       ("google", True, False, False)])
def test_when_live_words_are_made(monkeypatch, engine, wanted, on, sends):
    monkeypatch.setattr(config, "CHAT_LIVE_TRANSCRIPT", on)
    voice = SimpleNamespace(live=lambda e: None, live_wanted=lambda: wanted, stt=SimpleNamespace(name=engine))
    assert bool(live_transcript.start(voice, sure=True).allowed) is sends


def test_no_window_no_live_words_and_strangers_arent_sent():
    voice = SimpleNamespace(live=lambda e: None, live_wanted=lambda: False, stt=SimpleNamespace(name="google"))
    assert live_transcript.start(voice, sure=True) is None
    voice.live_wanted = lambda: True
    assert live_transcript.start(voice, sure=False).allowed is False  # it can't tell whose voice it is


# ---------------------------------------------------------------- formatted answers
MD = "Here you go:\n\n```python\nprint('hi')\n\nprint('bye')\n```\nRun it.\n\n- one\n- two\n"


@pytest.mark.parametrize("size", [1, 3, 17, 500])
def test_rich_blocks_keep_code_whole(size):
    blocks = list(ai.rich_blocks(iter(MD[i:i + size] for i in range(0, len(MD), size))))
    assert blocks[1] == "```python\nprint('hi')\n\nprint('bye')\n```"
    assert "\n".join(blocks).count("```") == 2 and blocks[-1].startswith("- one")


def test_typed_code_is_shown_formatted_and_not_read_out(live, backends):  # noqa: F811
    backends["groq"].append(openai_stream(MD))
    assert call(live, "POST", "/api/chat", {"text": "write a python function to say hi"})[0] == 200
    messages = live["bridge"].chats.current()["messages"]
    assert any(m.get("md") and "```python" in m["text"] for m in messages)
    assert not any("print(" in s for s in live["voice"].said) and any("screen" in s for s in live["voice"].said)


# ---------------------------------------------------------------- the buttons on a reply
def talk(live, backends, text, reply):  # noqa: F811
    backends["groq"].append(openai_stream(reply))
    return call(live, "POST", "/api/chat", {"text": text})


def test_regenerate_replaces_the_reply(live, backends):  # noqa: F811
    talk(live, backends, "write a poem about rain with python code", "First one.")
    backends["groq"].append(openai_stream("Second one."))
    status, body, _ = call(live, "POST", "/api/regenerate")
    texts = [m["text"] for m in live["bridge"].chats.current()["messages"]]
    assert status == 200, body
    assert "First one." not in texts and "Second one." in texts and len(texts) == 2


def test_an_action_is_never_done_twice(live):  # noqa: F811
    call(live, "POST", "/api/chat", {"text": "what time is it"})
    assert call(live, "POST", "/api/regenerate")[0] == 400


def test_speak_again(live):  # noqa: F811
    live["voice"].said.clear()
    assert call(live, "POST", "/api/speak", {"text": "**Bold** words"})[0] == 200
    assert live["voice"].said == ["Bold words"]


def test_stop_silences_this_reply_but_not_the_next(live):  # noqa: F811
    stopped = []
    live["voice"].stop_speaking = lambda: stopped.append(1)
    assert call(live, "POST", "/api/stop")[0] == 200 and stopped and live["bridge"].web.voice._hushed
    live["voice"].said.clear()
    call(live, "POST", "/api/chat", {"text": "what time is it"})
    assert live["voice"].said


def test_a_follow_up_is_about_the_same_picture(live, monkeypatch):  # noqa: F811
    from jarvis.frontend import answer

    asked = []
    monkeypatch.setattr(answer, "reply", lambda ctx, text, metas: asked.append((text, [m["id"] for m in metas])))
    monkeypatch.setattr(config, "UPLOAD_SEND", "always")
    file_id = upload(live, "me.png", png_bytes())[1]["id"]
    call(live, "POST", "/api/chat", {"text": "what is this", "files": [file_id]})
    call(live, "POST", "/api/chat", {"text": "and the colour?", "files": [file_id], "followup": True})
    assert asked == [("what is this", [file_id]), ("and the colour?", [file_id])]
    messages = [m for m in live["bridge"].chats.current()["messages"] if m["role"] == "user"]
    assert messages[0]["files"] and "files" not in messages[1] and messages[1]["about"] == [file_id]
    call(live, "POST", "/api/chat", {"text": "what time is it", "files": [file_id], "followup": True})
    assert len(asked) == 2  # a command stays a command


# ---------------------------------------------------------------- the sidebar
def test_search_and_pins():
    store = Chats()
    store.add("user", "my trip to goa")
    store.add("jarvis", "Pack sunscreen for the beach.")
    first = store.current()["id"]
    store.new()
    store.add("user", "fix the printer")
    second = store.current()["id"]
    assert [c["id"] for c in store.list()] == [second, first]
    assert store.pin(first, True) and [c["id"] for c in store.list()] == [first, second]
    found = store.list("SUNSCREEN beach")
    assert [c["id"] for c in found] == [first] and "sunscreen" in found[0]["found"]
    assert store.list("nothing like this") == [] and not store.pin("0" * 12, True)


def test_pin_over_http_and_deleting_the_open_chat_starts_a_new_one(live):  # noqa: F811
    call(live, "POST", "/api/chat", {"text": "what time is it"})
    chat_id = live["bridge"].chats.current()["id"]
    assert call(live, "POST", f"/api/chats/{chat_id}/pin", {"on": True})[0] == 200
    assert call(live, "GET", "/api/chats?q=time")[1]["chats"][0]["pinned"]
    body = call(live, "DELETE", f"/api/chats/{chat_id}")[1]
    assert body["deleted"] and body["chat"]["id"] != chat_id and body["chat"]["messages"] == []


# ---------------------------------------------------------------- settings inside the window
@pytest.fixture
def panel():
    events = []
    made = Panel(events.append)
    made.events = events
    return made


def test_every_tab_is_there_and_drawable(live):  # noqa: F811
    status, body, _ = call(live, "GET", "/api/panel?tab=roast")
    assert status == 200 and body["tab"]["id"] == "roast"
    assert [t["id"] for t in body["tabs"]] == [
        "profile", "assistant", "voice", "wake", "my_voice", "roast", "ai", "connections", "learned", "words",
        "wellbeing", "files", "window", "check", "data"]
    drawn = Panel(lambda e: None).tabs()
    assert [(t["id"], t["title"]) for t in drawn] == [(t["id"], t["title"]) for t in body["tabs"]]
    assert all(isinstance(t["fields"], list) for t in drawn)


def test_every_button_the_page_can_press_exists(panel):
    names = {a["name"] for t in panel.tabs() for a in t.get("actions", [])}
    script = (STATIC / "settings.js").read_text(encoding="utf-8")
    names |= set(re.findall(r"""(?:run|act|action)\(\s*["']([a-z_]+)["']""", script)) | {"word_delete", "learn_item"}
    assert [n for n in sorted(names) if not hasattr(panel, f"do_{n}")] == []


def test_keys_never_reach_the_page(live, monkeypatch):  # noqa: F811
    from jarvis import vault

    vault.set("AI_API_KEY", "gsk_very_secret_key_12345")
    text = "".join(json.dumps(call(live, "GET", f"/api/panel?tab={tab}")[1]) for tab in ("ai", "connections"))
    assert "very_secret" not in text and "secret_key" not in text


def test_the_panel_needs_the_token(live):  # noqa: F811
    for method, path in (("GET", "/api/panel"), ("POST", "/api/panel/save"), ("POST", "/api/panel/action")):
        assert call(live, method, path, {} if method == "POST" else None, token="wrong")[0] == 401


def test_saving_applies_at_once_and_checks_values(panel, monkeypatch):
    assert panel.save("roast", {"ROAST_SPICE": "spicy"}) == {"saved": True, "restart": False}
    assert config.ROAST_SPICE == "spicy" and settings_store.load()["ROAST_SPICE"] == "spicy"
    assert "ROAST_SPICE" in panel.save("roast", {"ROAST_SPICE": "nuclear"})["errors"]
    assert panel.save("roast", {"AI_MODEL": "x"})["restart"] is False  # not on this tab: ignored
    assert "AI_MODEL" not in settings_store.load()
    assert "errors" in panel.save("nope", {}) and "errors" in panel.save("roast", None)


def test_buttons_that_need_care(panel, monkeypatch):
    monkeypatch.setattr(setup_logic, "reset_everything", lambda: pytest.fail("reset without RESET"))
    assert "error" in panel.action("reset", {"confirm": "yes"})
    assert "error" in panel.action("__init__", {}) and "error" in panel.action("nope", None)


def test_a_word_can_be_deleted(panel, monkeypatch):
    from jarvis import learning

    gone = []
    monkeypatch.setattr(learning, "delete_item", gone.append)
    assert panel.action("word_delete", {"id": "w1"})["refresh"] and gone == ["w1"]


def test_long_jobs_report_and_run_one_at_a_time(panel, monkeypatch):
    go = threading.Event()

    def train(say, progress, stopped):
        say("Say Hey Jarvis")
        progress(0.5)
        go.wait(5)
        return "stopped" if stopped() else "done"

    monkeypatch.setattr(guided, "train_wake", train)
    assert panel.action("train_wake", {})["job"] == "train_wake"
    assert "Busy" in panel.action("train_wake", {})["error"]
    panel.action("stop_job", {})
    go.set()
    assert until(lambda: any(e.get("done") for e in panel.events))
    assert [e.get("text") for e in panel.events if e.get("text")] == ["Say Hey Jarvis", "stopped"]
    assert panel.job is None


# ---------------------------------------------------------------- starting and restarting
def test_a_new_install_opens_the_window_but_an_old_one_is_left_alone(monkeypatch):
    saved = []
    monkeypatch.setattr(setup_logic, "save", lambda values: saved.append(values) or values)
    monkeypatch.setattr(settings_store, "mark_setup_done", lambda: None)
    monkeypatch.setattr(setup_logic, "needs_setup", lambda: True)
    setup_logic.finish({"USER_NAME": "Meera"})
    setup_logic.finish({"CHAT_OPEN_ON_START": False})
    monkeypatch.setattr(setup_logic, "needs_setup", lambda: False)
    setup_logic.finish({"USER_NAME": "Meera"})
    assert [s.get("CHAT_OPEN_ON_START") for s in saved] == [True, False, None]


def test_the_restarted_copy_keeps_the_open_windows_address(monkeypatch):
    monkeypatch.setitem(server._server, "httpd", SimpleNamespace(server_address=("127.0.0.1", 5151), token="t" * 24))
    monkeypatch.setitem(server._server, "bridge", SimpleNamespace(_subscribers=[1]))
    monkeypatch.setenv(server.HANDOVER, "")
    server.hand_over()
    assert server._handed_over() == (5151, "t" * 24)
    assert server.HANDOVER not in os.environ and server._handed_over() == (None, None)


# ---------------------------------------------------------------- the page
def test_the_page_has_no_inline_scripts_and_labels_every_control():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", page) and not re.search(r"\s(?:on\w+|style)=\"", page)
    for tag in re.findall(r"<button\b.*?</button>", page, re.DOTALL):
        words = re.sub(r"<svg.*?</svg>|<[^>]+>", "", tag, flags=re.DOTALL).strip()
        assert words or "aria-label=" in tag or " hidden" in tag, tag[:120]  # hidden: the script names it
    ids = re.findall(r'\bid="([^"]+)"', page)
    assert len(ids) == len(set(ids))
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css and ":focus-visible" in css


def test_a_settings_row_never_takes_a_controls_own_style():
    """Seen live: a row with the class "switch" was drawn as a second toggle, on top of Save."""
    script = (STATIC / "settings.js").read_text(encoding="utf-8")
    assert '"field is-" + f.type' in script and '"field " + f.type' not in script


NODE = shutil.which("node")
DOM = """
class Node { constructor(tag, text) { this.tag = tag; this.children = []; this.own = text || ""; this.attrs = {};
    this.dataset = {}; this.style = {}; this.classList = { add() {} }; }
  append(...c) { for (const x of c) this.children.push(typeof x === "string" ? new Node("#", x) : x); }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = []; this.append(...c); }
  setAttribute(k, v) { this.attrs[k] = v; } addEventListener() {}
  set textContent(t) { this.children = []; this.own = String(t); }
  get textContent() { return this.own + this.children.map(c => c.textContent).join(""); }
  set innerHTML(t) { throw new Error("innerHTML used"); } }
globalThis.document = { createElement: t => new Node(t), createTextNode: t => new Node("#", t),
  createElementNS: (n, t) => new Node(t), createDocumentFragment: () => new Node("frag") };
const M = require(process.argv[1]);
const flat = n => [{ tag: n.tag, text: n.textContent, href: n.href || n.attrs.href || "" }, ...n.children.flatMap(flat)];
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(t => flat(M.render(t)))));
"""


@pytest.mark.skipif(NODE is None, reason="needs Node.js")
def test_markdown_is_drawn_safely():
    samples = ["**bold** and `code`\n\n- a\n- b", "```js\nlet a = '<b>';\n```", "| a | b |\n|---|---|\n| 1 | 2 |",
               "<script>alert(1)</script><img src=x onerror=alert(1)>", "[click](javascript:alert(1)) [ok](https://x.in)"]
    out = subprocess.run([NODE, "-e", DOM, str(STATIC / "markdown.js"), json.dumps(samples)], capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    drawn = json.loads(out.stdout)
    tags = [{n["tag"] for n in d} for d in drawn]
    assert {"strong", "code", "li"} <= tags[0] and "pre" in tags[1] and {"table", "td"} <= tags[2]
    assert not tags[3] & {"script", "img"} and "<script>" in drawn[3][0]["text"]
    assert [n["href"] for n in drawn[4] if n["tag"] == "a"] == ["https://x.in"]
