"""Turns that can be stopped: Stop in every phase (AI stream, web search, a skill's steps, speech), a new message
while busy, "ruk" and new requests by voice, actions that never stop half-way, and "(stopped)" replies."""
import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from helpers import FakeVoice, FakeWhatsApp

import config
from jarvis import http, router, turns, voice as voice_module, wa_desktop
from jarvis.frontend import bridge as bridge_mod
from jarvis.skills import ai, browse, files, whatsapp

REAL = {name: getattr(http, name) for name in ("get_json", "get_text", "post_json", "post_stream")}
REAL_DOWNLOAD = browse.download
FAST = 1.0  # a stop must be through well within this (the PC may be busy with other tests)


def until(check, seconds=8, what="it to happen"):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.01)
    pytest.fail(f"waited {seconds} s for {what}")


# ---------------------------------------------------------------- a real, slow server
class Slow(BaseHTTPRequestHandler):
    """/v1/chat/completions: one sentence, then silence until the client hangs up. /page: headers, then nothing.
    /wait: doesn't even answer."""

    def log_message(self, *args):
        pass

    def _until_gone(self, data):
        self.server.reached.set()
        try:
            for _ in range(400):
                if data:
                    self.wfile.write(data)
                    self.wfile.flush()
                elif self.connection.recv(1) == b"":
                    break
                time.sleep(0.02)
            else:
                return
        except OSError:
            pass
        self.server.hung_up.set()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        asked = body["messages"][-1]["content"]
        self.server.asked.append(body["messages"])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(text):
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": text}}]}).encode() + b"\n\n")
            self.wfile.flush()

        if "slow" in asked:
            send("Here is the first part. ")
            send("And here ")
            self._until_gone(b": still thinking\n\n")
        else:
            send("A quick answer.")
            self.wfile.write(b"data: [DONE]\n\n")

    def do_GET(self):
        if self.path.startswith("/page"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.flush()
        self._until_gone(b"")


@pytest.fixture
def slow(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    server.daemon_threads = True
    server.reached, server.hung_up, server.asked = threading.Event(), threading.Event(), []
    server.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name, fn in REAL.items():
        monkeypatch.setattr(http, name, fn)
    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", server.url + "/v1")
    monkeypatch.setattr(config, "AI_MODEL", "some-model")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def chat():
    """The chat window's bridge on a voice loop's conversation, and its live events."""
    voice = FakeVoice()
    ctx = router.Context(voice)
    bridge = bridge_mod.Bridge(ctx)
    bridge.events = bridge.subscribe()
    bridge.ctx = ctx
    yield bridge
    bridge.stop()
    bridge.join(5)
    bridge.close()


def events(bridge, kind=None):
    out = []
    while True:
        try:
            event = bridge.events.get_nowait()
        except queue.Empty:
            break
        if kind is None or event["type"] == kind:
            out.append(event)
    return out


def messages(bridge):
    return bridge.chats.current()["messages"]


def replies(bridge):
    return [m for m in messages(bridge) if m["role"] == "jarvis"]


def fake_skill(monkeypatch, run, name="roast me"):
    """Every command is handled by run(ctx, command)."""
    monkeypatch.setattr(router, "_handle", lambda ctx, command: (run(ctx, command), name)[1])


# ---------------------------------------------------------------- the token
def test_a_new_turn_cancels_the_running_one():
    control = turns.Control()
    first = control.open("web")
    second = control.open("voice")
    assert first.cancelled and not second.cancelled and control.running() is second and second.previous is first
    first.end()
    assert control.wait_for_previous(second) is True


def test_a_stop_is_not_swallowed_by_except_exception():
    token = turns.Token()
    token.cancel()
    with turns.using(token), pytest.raises(turns.Cancelled):
        try:
            turns.check()
        except Exception:
            pytest.fail("a skill's own error handling caught the stop")


def test_waits_and_blocking_calls_end_at_once():
    for wait in (lambda: turns.sleep(20), lambda: turns.run(lambda: time.sleep(20)),
                 lambda: list(turns.iterate(iter(lambda: time.sleep(20), 1)))):
        token = turns.Token()
        threading.Timer(0.1, token.cancel).start()
        started = time.monotonic()
        with turns.using(token), pytest.raises(turns.Cancelled):
            wait()
        assert time.monotonic() - started < FAST


def test_a_late_result_is_tidied_up():
    token, closed = turns.Token(), []
    threading.Timer(0.05, token.cancel).start()
    with turns.using(token), pytest.raises(turns.Cancelled):
        turns.run(lambda: time.sleep(0.3) or "response", late=closed.append)
    until(lambda: closed == ["response"], what="the response that came too late to be closed")


def test_an_action_already_started_finishes_and_one_not_started_never_starts():
    token, done = turns.Token(), []
    with turns.using(token):
        with turns.finish("Message bhej diya tha", "The message had already been sent"):
            token.cancel()
            turns.check()       # nothing stops in here
            turns.sleep(0.01)
            done.append("sent")
        with pytest.raises(turns.Cancelled):
            turns.check()
        with pytest.raises(turns.Cancelled):
            with turns.finish("x", "x"):
                done.append("second")
    assert done == ["sent"]
    assert turns.note_text(token.note, True) == "Message bhej diya tha, uske baad roka."


# ---------------------------------------------------------------- phase 1: the AI's stream
def test_stop_closes_the_ai_stream_and_keeps_the_partial_reply(chat, slow):
    chat.submit("tell me a slow story about rivers")
    until(lambda: replies(chat), what="the first sentence")
    started = time.monotonic()
    chat.stop()
    chat.join()
    assert time.monotonic() - started < FAST
    assert slow.hung_up.wait(3), "the connection to the AI was left open"
    assert [(m["text"], m.get("stopped")) for m in replies(chat)][0] == ("Here is the first part.", True)
    assert events(chat, "turn_end")[-1]["stopped"] is True
    history = chat.state["ai_history"]
    assert history[-1]["role"] == "assistant" and "first part" in history[-1]["content"]
    assert history[-1]["content"].endswith(ai.INTERRUPTED)


def test_stop_before_the_first_word(chat, slow):
    token_seen = []
    chat.submit("say something slow")
    until(lambda: chat.control.running() is not None)
    token_seen.append(chat.control.running())
    chat.stop()
    chat.join()
    assert token_seen[0].ended.is_set() and chat.control.running() is None


def test_a_new_message_while_busy_stops_the_old_one_and_is_answered(chat, slow):
    chat.submit("tell me a slow story about rivers")
    until(lambda: replies(chat), what="the first sentence")
    started = time.monotonic()
    assert chat.submit("now tell me something nice about mondays") == {"ok": True}
    assert time.monotonic() - started < FAST  # not queued behind the old one
    chat.join()
    assert slow.hung_up.wait(3)
    got = replies(chat)
    assert got[0]["stopped"] is True and got[-1]["text"] == "A quick answer." and not got[-1].get("stopped")
    ends = events(chat, "turn_end")
    assert [e["stopped"] for e in ends] == [True, False]
    before = [m["content"] for m in slow.asked[-1]]  # the AI knows its last answer was cut off
    assert any(ai.INTERRUPTED.strip() in c for c in before)


# ---------------------------------------------------------------- phase 2: the web
def test_stop_cuts_off_page_downloads(slow, monkeypatch):
    monkeypatch.setattr(browse, "download", REAL_DOWNLOAD)
    token = turns.Token()
    threading.Thread(target=lambda: (slow.reached.wait(5), token.cancel()), daemon=True).start()
    with turns.using(token), pytest.raises(turns.Cancelled):
        browse.read_pages([slow.url + "/page1", slow.url + "/page2"], time.monotonic() + 20)
    assert slow.hung_up.wait(3), "a page was still being downloaded"


def test_stop_doesnt_wait_for_a_server_that_never_answers(slow):
    token = turns.Token()
    threading.Thread(target=lambda: (slow.reached.wait(5), token.cancel()), daemon=True).start()
    started = time.monotonic()
    with turns.using(token), pytest.raises(turns.Cancelled):
        http.get_json(slow.url + "/wait", timeout=20)
    assert time.monotonic() - started < 3 and slow.hung_up.wait(3)


def test_the_next_request_works_after_a_stop(chat, slow):
    for _ in range(3):
        chat.submit("a slow one please about rivers")
        until(lambda: any("first part" in r["text"] for r in replies(chat)[-1:]), what="the first sentence")
        chat.stop()
        chat.chat("tell me something nice about mondays")
        assert replies(chat)[-1]["text"] == "A quick answer."


# ---------------------------------------------------------------- phase 3: a skill's steps
def test_stop_between_the_steps_of_a_skill(chat, monkeypatch):
    steps = []

    def run(ctx, command):
        for i in range(200):
            steps.append(i)
            turns.sleep(0.05)

    fake_skill(monkeypatch, run)
    chat.submit("do the long thing")
    until(lambda: len(steps) > 2)
    chat.stop()
    chat.join()
    count = len(steps)
    time.sleep(0.15)
    assert len(steps) == count < 100


def test_a_question_is_dropped_by_stop(chat, monkeypatch):
    answers = []
    fake_skill(monkeypatch, lambda ctx, command: answers.append(ctx.confirm("Delete it?")))
    chat.submit("delete the thing")
    until(lambda: chat._asking)
    chat.stop()
    chat.join()
    assert answers == []  # neither yes nor no: the turn just ended
    fake_skill(monkeypatch, lambda ctx, command: ctx.say("Hello."))
    chat.chat("hi there")  # a new message, not a late answer to that question
    assert replies(chat)[-1]["text"] == "Hello."


# ---------------------------------------------------------------- phase 4: speech
class SlowSapi:
    """The Windows voice, speaking a sentence that takes 10 seconds."""

    Rate = 0

    def __init__(self):
        self.said, self.purged = [], None

    def Speak(self, text, flags):
        if flags == 3:
            self.purged = time.monotonic()
        else:
            self.said.append(text)
            self.end = time.monotonic() + 10

    def WaitUntilDone(self, ms):
        time.sleep(ms / 1000)
        return time.monotonic() > self.end


@pytest.fixture
def real_voice(monkeypatch):
    monkeypatch.setattr(config, "TTS_ENGINE", "sapi")
    v = voice_module.Voice.__new__(voice_module.Voice)
    sapi = SlowSapi()
    v.sapi = sapi
    v._queue, v._pending, v._clips, v._played = queue.Queue(), {}, {}, []
    v._stop_speech, v._playing, v._hushed, v._tts_ok = threading.Event(), threading.Event(), False, False
    v._neural = v._player = v._control = None
    v.mute = v.text_mode = False
    v._start_sapi = lambda: (None, sapi)
    v._speak_sapi_rendered = lambda *a, **k: False
    v._watch = lambda: None
    v._style = lambda: None
    v._synthesise = lambda *a, **k: None
    ready = threading.Event()
    threading.Thread(target=v._tts_worker, args=(ready,), daemon=True).start()
    assert ready.wait(5)
    yield v
    v._queue.put(None)


def test_speech_stops_within_200_ms_and_drops_the_queue(real_voice):
    ctx = router.Context(real_voice)
    times = []
    for _ in range(3):  # the best of three: other tests may be hogging the PC
        real_voice.sapi.said.clear()
        real_voice.sapi.purged = None

        def run(c, command):
            c.say("This is a long sentence.", wait=False)
            c.say("This one is still in the queue.", wait=False)
            turns.sleep(20)

        worker = threading.Thread(target=router.turn, args=(ctx, "talk", run))
        worker.start()
        until(lambda: real_voice.sapi.said)
        pressed = time.monotonic()
        turns.control(ctx.state).cancel()
        until(lambda: real_voice.sapi.purged)
        times.append(real_voice.sapi.purged - pressed)
        worker.join(5)
        assert not worker.is_alive() and real_voice.sapi.said == ["This is a long sentence."]
        until(lambda: not real_voice._playing.is_set())
    assert min(times) < 0.2, times


def test_the_reply_after_a_stop_is_spoken(real_voice):
    ctx = router.Context(real_voice)
    first = threading.Thread(target=router.turn, args=(ctx, "a", lambda c, _: c.say("The old reply.")))
    first.start()
    until(lambda: real_voice.sapi.said)
    router.turn(ctx, "b", lambda c, _: c.say("The new reply.", wait=False))
    until(lambda: real_voice.sapi.said[-1:] == ["The new reply."], what="the new reply")
    first.join(5)
    real_voice.stop_speaking()


# ---------------------------------------------------------------- by voice
def test_speaking_while_it_thinks_cancels_it_and_answers_the_new_request(chat, monkeypatch):
    started = threading.Event()

    def run(ctx, command):
        if command == "the long question":
            started.set()
            turns.sleep(20)
        ctx.say(f"Answer to {command}.")

    fake_skill(monkeypatch, run)
    chat.submit("the long question")
    assert started.wait(5)
    begin = time.monotonic()
    router.handle(chat.ctx, "the new one")  # what the voice loop does with what it heard
    assert time.monotonic() - begin < 2
    chat.join()
    assert [m["text"] for m in replies(chat)] == ["Answer to the new one."]


@pytest.mark.parametrize("word", ["ruk", "stop", "ruk ja"])
def test_ruk_by_voice_stops_a_typed_turn(chat, monkeypatch, word):
    from jarvis.assistant import Assistant

    started = threading.Event()
    fake_skill(monkeypatch, lambda ctx, command: (started.set(), turns.sleep(20)))
    chat.submit("the long question")
    assert started.wait(5)
    assistant = Assistant.__new__(Assistant)
    assistant.ctx = chat.ctx
    assert assistant._stops_other_turn("what's the weather") is False
    assert assistant._stops_other_turn(word) is True
    chat.join(3)
    assert chat.control.running() is None and "stopped" in [e["value"] for e in events(chat, "state")]


def test_the_hotkey_stops_the_turn(chat, monkeypatch):
    from jarvis.assistant import Assistant

    started = threading.Event()
    fake_skill(monkeypatch, lambda ctx, command: (started.set(), turns.sleep(20)))
    chat.submit("the long question")
    assert started.wait(5)
    token = chat.control.running()
    assistant = Assistant.__new__(Assistant)
    assistant.ctx, assistant.voice = chat.ctx, chat.ctx.voice
    try:
        assistant.wake(chime=False)
    except AttributeError:
        pass  # the bare assistant has no microphone; the turn is cancelled first of all
    assert token.cancelled
    chat.join(3)


# ---------------------------------------------------------------- never half-done
@pytest.fixture
def desktop_whatsapp(monkeypatch):
    session = FakeWhatsApp(["Riya Sharma"])
    monkeypatch.setattr(whatsapp, "whatsapp_installed", lambda: True)
    monkeypatch.setattr(wa_desktop, "open_session", lambda: session)
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    return session


def test_a_whatsapp_message_being_sent_is_finished_and_reported(chat, desktop_whatsapp):
    session, send = desktop_whatsapp, desktop_whatsapp.send
    sending = threading.Event()

    def slow_send():
        sending.set()
        time.sleep(0.4)
        send()

    session.send = slow_send
    chat.submit("riya ko whatsapp kar ki main late hoon")
    until(lambda: chat._asking)
    chat.submit("haan")
    assert sending.wait(5)
    chat.stop()
    assert chat.current_state() == "finishing"
    chat.join()
    assert session.sent == ["Main late hoon"]  # whole, once
    assert replies(chat)[-1]["text"] == "Message bhej diya tha, uske baad roka."


def test_a_whatsapp_message_not_sent_yet_is_taken_back(chat, desktop_whatsapp):
    chat.submit("riya ko whatsapp kar ki main late hoon")
    until(lambda: chat._asking)
    chat.stop()
    chat.join()
    assert desktop_whatsapp.sent == [] and desktop_whatsapp.typed == ""
    assert "nahi bheja" in replies(chat)[-1]["text"]


def test_a_new_message_during_a_send_is_answered_and_the_send_reported(chat, desktop_whatsapp):
    sending, send = threading.Event(), desktop_whatsapp.send
    desktop_whatsapp.send = lambda: (sending.set(), time.sleep(0.4), send())
    chat.submit("riya ko whatsapp kar ki main late hoon")
    until(lambda: chat._asking)
    chat.submit("haan")
    assert sending.wait(5)
    chat.submit("what's 17 times 23")
    chat.join()
    said = [m["text"] for m in replies(chat)]
    assert desktop_whatsapp.sent == ["Main late hoon"]
    assert "Message bhej diya tha, uske baad roka." in said and any("391" in s for s in said)


def test_a_file_delete_is_finished_or_never_begun(chat, monkeypatch, tmp_path):
    path = tmp_path / "old notes.txt"
    path.write_text("x")
    entry = type("Entry", (), {"path": str(path), "is_dir": False})
    binned, moving = [], threading.Event()

    def trash(p):
        moving.set()
        time.sleep(0.3)
        binned.append(p)

    monkeypatch.setattr(files, "resolve", lambda *a, **k: entry)
    monkeypatch.setattr(files, "trash", trash)
    monkeypatch.setattr(files, "drop_from_index", lambda p: None)
    monkeypatch.setattr(config, "LANGUAGE", "english")
    chat.submit("delete old notes.txt")
    until(lambda: chat._asking)
    chat.stop()  # before the yes: nothing happens
    chat.join()
    assert binned == [] and not moving.is_set()
    chat.submit("delete old notes.txt")
    until(lambda: chat._asking)
    chat.submit("yes")
    assert moving.wait(5)
    chat.stop()
    chat.join()
    assert binned == [path]
    assert replies(chat)[-1]["text"] == "old notes.txt had already gone to the Recycle Bin. I stopped after that."


def test_two_actions_never_overlap():
    control = turns.Control()
    first = control.open()
    with turns.using(first):
        first.begin_action()
    second = control.open()
    threading.Timer(0.3, lambda: (first.end_action(), first.end())).start()
    begin = time.monotonic()
    control.wait_for_actions(second)
    assert time.monotonic() - begin >= 0.25 and not first.finishing


# ---------------------------------------------------------------- the chat: edit, regenerate, status
def say_it(ctx, command):
    ctx.say(f"About {command}.")
    ctx.state["ai_history"] = (ctx.state.get("ai_history") or []) + [
        {"role": "user", "content": command}, {"role": "assistant", "content": f"About {command}."}]


def test_editing_the_last_message_replaces_it_and_its_answer(chat, monkeypatch):
    fake_skill(monkeypatch, say_it, "ai")
    chat.chat("cats")
    chat.chat("dgos")
    chat.chat("dogs", edit=True)
    assert [m["text"] for m in messages(chat)] == ["cats", "About cats.", "dogs", "About dogs."]
    assert "dgos" not in json.dumps(chat.state["ai_history"])
    kinds = [e["type"] for e in events(chat)]
    assert kinds.index("edited") < len(kinds) - 1 - kinds[::-1].index("user")


def test_editing_stops_the_running_answer(chat, monkeypatch):
    def run(ctx, command):
        ctx.say(f"About {command}.")
        if command == "dgos":
            turns.sleep(20)

    fake_skill(monkeypatch, run, "ai")
    chat.submit("dgos")
    until(lambda: replies(chat))
    chat.submit("dogs", edit=True)
    chat.join()
    assert [m["text"] for m in messages(chat)] == ["dogs", "About dogs."]


def test_editing_a_message_that_did_something_keeps_it(chat, monkeypatch):
    def run(ctx, command):
        with turns.finish("Ho gaya tha", "It was done"):
            pass
        ctx.say("Done.")

    fake_skill(monkeypatch, run, "whatsapp message")
    chat.chat("message riya hi")
    chat.chat("message riya hello", edit=True)
    assert [m["text"] for m in messages(chat)] == ["message riya hi", "Done.", "message riya hello", "Done."]


def test_regenerate_while_the_answer_is_still_coming(chat, slow):
    chat.submit("tell me a slow story about rivers")
    until(lambda: replies(chat), what="the first sentence")
    assert chat.regenerate(wait=False) == {"ok": True}
    until(lambda: len(slow.asked) == 2, what="the second request")
    until(lambda: replies(chat), what="the new reply")
    chat.stop()
    chat.join()
    assert len([m for m in messages(chat) if m["role"] == "user"]) == 1
    assert len(replies(chat)) == 1


def test_stopped_shows_briefly_and_goes_back(chat, monkeypatch):
    started = threading.Event()
    fake_skill(monkeypatch, lambda ctx, command: (started.set(), turns.sleep(20)))
    chat.submit("the long question")
    assert started.wait(5)
    assert chat.current_state() == "thinking"
    chat.stop()
    chat.join()
    assert chat.current_state() == "stopped"
    until(lambda: chat.current_state() == "idle", 5, "the status to go back")


def test_a_stopped_reply_stays_marked_after_opening_the_chat_again(chat, slow):
    chat.submit("tell me a slow story about rivers")
    until(lambda: replies(chat))
    chat.stop()
    chat.join()
    chat_id = chat.chats.current()["id"]
    chat.new_chat()
    opened = chat.open_chat(chat_id)
    assert [m.get("stopped") for m in opened["messages"] if m["role"] == "jarvis"][-1] is True
    assert chat.state["ai_history"][-1]["content"].endswith(ai.INTERRUPTED)


def test_stop_with_nothing_running_is_harmless(chat, monkeypatch):
    chat.stop()
    fake_skill(monkeypatch, lambda ctx, command: ctx.say("Hello."))
    chat.chat("hi there")
    assert replies(chat)[-1]["text"] == "Hello." and not replies(chat)[-1].get("stopped")


def test_the_server_answers_while_a_turn_runs(chat, monkeypatch):
    """The window never freezes: sending returns at once, and everything else is served meanwhile."""
    from http.client import HTTPConnection

    from jarvis.frontend import server

    started = threading.Event()
    fake_skill(monkeypatch, lambda ctx, command: (started.set(), turns.sleep(20)))
    httpd, _ = server.serve(chat, port=0, token="t")

    def request(method, path, body=None):
        begin = time.monotonic()  # http.client: urllib loads Windows' certificates first, which can take seconds
        connection = HTTPConnection("127.0.0.1", httpd.server_port, timeout=10)
        connection.request(method, path, json.dumps(body or {}) if method == "POST" else None,
                           {"X-Jarvis-Token": "t", "Content-Type": "application/json"})
        response = connection.getresponse()
        response.read()
        connection.close()
        return response.status, time.monotonic() - begin

    try:
        status, took = request("POST", "/api/chat", {"text": "the long question"})
        assert status == 200 and took < 2 and started.wait(5)
        assert request("GET", "/api/chats")[1] < 2
        assert request("POST", "/api/stop")[1] < 2
        chat.join(3)
        assert chat.control.running() is None
    finally:
        httpd.shutdown()
        httpd.server_close()
