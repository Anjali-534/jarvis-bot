"""Voice stop for long actions: "Hey Jarvis, ruk", with simulated microphone audio.

The simulated mic plays scripted 20 ms frames: silence, a frame the fake wake word model fires on, and loud
"speech" frames; the real audio.record_phrase cuts the phrase out and a fake STT turns it into the scripted words.
"""
import json
import math
import struct
import threading
import time

import pytest
from helpers import make_ctx

import config
from jarvis import audio, desktop, stop_listener, uia
from jarvis.router import Context, handle
from jarvis.skills import app_agent, routines

REAL_TYPE_TEXT, REAL_DESKTOP_TYPE = uia.type_text, desktop.type_text  # before conftest fakes them

SILENCE = b"\x00\x00" * 320
WAKE = b"\x01\x00" * 320  # the frame "hey jarvis" ends on (quiet, so it isn't speech)
SPEECH = struct.pack("<320h", *(int(9000 * math.sin(2 * math.pi * 300 * i / 16000)) for i in range(320)))


def said(*words):
    """Frames for 'Hey Jarvis, <words>': the wake frame, 0.3 s of speech, then silence."""
    return [WAKE] + [SPEECH] * 15 + [SILENCE] * 40, list(words)


class SimMic:
    def __init__(self, frames=()):
        self.frames, self.lock = list(frames), threading.Lock()

    def add(self, frames):
        with self.lock:
            self.frames.extend(frames)

    def read(self):
        with self.lock:
            if self.frames:
                return self.frames.pop(0)
        time.sleep(0.001)
        return SILENCE

    def flush(self):
        pass  # keep the scripted frames


class SimWake:
    def feed(self, frame):
        return frame == WAKE


class Loudness:
    def is_speech(self, frame):
        return audio.rms(frame) > 1000


class SimVoice:
    """A voice with a mic and the offline wake word (so the stop listener can run), plus scripted answers."""
    text_mode = False

    def __init__(self, frames=(), heard=(), answers=()):
        self.mic, self.wake, self.detector = SimMic(frames), SimWake(), Loudness()
        self.stt, self.language = None, "en-IN"
        self.heard, self.answers, self.said, self.listened = list(heard), list(answers), [], []
        self.transcribed = 0

    def transcribe(self, pcm):
        self.transcribed += 1
        assert pcm  # a phrase was cut out of the simulated audio
        return self.heard.pop(0) if self.heard else ""

    def speak(self, text, wait=True):
        self.said.append(text)

    def listen(self, *a, **k):
        listener = getattr(self, "ctx", None) and self.ctx.state.get("stop_listener")
        self.listened.append(bool(listener) and listener._pause.is_set())
        return self.answers.pop(0) if self.answers else ""


@pytest.fixture
def sim(monkeypatch):
    """SimVoice-backed contexts whose listener uses the voice's fake STT."""
    monkeypatch.setattr(stop_listener, "transcriber", lambda voice: voice.transcribe)
    monkeypatch.setattr(audio, "timing", type("T", (), {"mark": staticmethod(lambda *a: None)}))

    def make(frames=(), heard=(), answers=()):
        voice = SimVoice(frames, heard, answers)
        ctx = Context(voice)
        voice.ctx = ctx
        return ctx

    yield make
    stop_listener.clear()
    stop_listener.ACTIVE.clear()


def wait_for(condition, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------- the listener on its own
@pytest.mark.parametrize("words", ["ruk", "ruko", "stop", "bas", "cancel", "rehne de", "jarvis ruk ja", "bas karo"])
def test_stop_words(sim, words):
    frames, heard = said(words)
    ctx = sim(frames, heard)
    with stop_listener.listening(ctx):
        assert wait_for(stop_listener.requested)
    assert ctx.voice.transcribed == 1


@pytest.mark.parametrize("text", ["open chrome", "rukmini ko call karo", "stopwatch", "", "basically yes"])
def test_other_words_do_not_stop(text):
    assert not stop_listener.is_stop(text)


def test_other_phrase_after_the_wake_word_does_not_stop(sim):
    frames, heard = said("open chrome")
    ctx = sim(frames, heard)
    with stop_listener.listening(ctx) as listener:
        assert wait_for(lambda: listener.heard == ["open chrome"])
        assert not stop_listener.requested()


def test_no_wake_word_means_no_speech_recognition(sim):
    """Only the offline wake word runs all the time; nothing is sent for STT without it."""
    ctx = sim([SPEECH] * 50 + [SILENCE] * 20, ["ruk"])
    with stop_listener.listening(ctx):
        time.sleep(0.3)
    assert ctx.voice.transcribed == 0 and not stop_listener.requested()


def test_no_listener_without_a_mic_or_wake_word():
    ctx = make_ctx()  # text voice: nothing to listen with
    with stop_listener.listening(ctx) as listener:
        assert listener is None
        assert stop_listener.ACTIVE.is_set()  # Ctrl+Alt+J still works
    assert not stop_listener.ACTIVE.is_set()


def test_the_flag_is_cleared_after_the_action(sim):
    frames, heard = said("ruk")
    ctx = sim(frames, heard)
    with stop_listener.listening(ctx):
        wait_for(stop_listener.requested)
    assert not stop_listener.requested()  # never leaks into the next command


def test_ask_pauses_the_listener(sim):
    ctx = sim(answers=["yes"])
    with stop_listener.listening(ctx):
        assert ctx.ask("Go ahead?") == "yes"
    assert ctx.voice.listened == [True]  # the listener let go of the mic while the answer was heard


# ---------------------------------------------------------------- the app agent
@pytest.fixture
def agent(monkeypatch):
    from jarvis import desktop as desk
    from jarvis.skills import app_index

    monkeypatch.setattr(config, "AI_API_KEY", "key")
    monkeypatch.setattr(config, "LANGUAGE", "english")
    win = desk.Window(1, "Calculator", "applicationframehost.exe")
    monkeypatch.setattr(app_index, "windows_for", lambda q, windows=None: [win])
    monkeypatch.setattr(uia, "window_for_handle", lambda hwnd: "WINDOW")
    monkeypatch.setattr(uia, "focus", lambda w: None)
    monkeypatch.setattr(uia, "bring_to_front", lambda w: True)
    nodes = [uia.Node(1, "Text", "Display is 0"), uia.Node(2, "Button", "Four"), uia.Node(3, "Button", "Five")]
    monkeypatch.setattr(uia, "snapshot", lambda w, limit=150: nodes)
    done = []
    monkeypatch.setattr(uia, "click", lambda node: done.append(node.name))
    return done


def test_hey_jarvis_ruk_stops_the_agent_between_steps(sim, agent, monkeypatch):
    frames, heard = said("ruk")
    ctx = sim(heard=heard)
    steps = []

    def ask(prompt):
        steps.append(prompt)
        if len(steps) == 2:  # while the AI works out step 2, the user says "Hey Jarvis, ruk"
            ctx.voice.mic.add(frames)
            assert wait_for(stop_listener.requested)
        return json.dumps({"action": "click", "id": 2})

    monkeypatch.setattr(app_agent, "ask_ai", ask)
    assert app_agent.app_agent(ctx, "calculator mein 4444 kar", None) == "Stopped."
    assert agent == ["Four"]  # step 1 ran, step 2 never did
    assert not stop_listener.ACTIVE.is_set() and not app_agent.RUNNING.is_set()


def test_ruk_stops_typing_mid_text(sim, agent, monkeypatch):
    from pywinauto import keyboard

    typed = []

    def send_keys(keys, **kwargs):
        typed.append(keys)
        if len(typed) == 2:
            stop_listener.request()  # heard "Hey Jarvis, ruk" while typing

    monkeypatch.setattr(keyboard, "send_keys", send_keys)
    monkeypatch.setattr(uia, "type_text", REAL_TYPE_TEXT)
    monkeypatch.setattr(app_agent, "ask_ai", lambda prompt: json.dumps(
        {"action": "type", "id": None, "text": "a long line of text that should not all be typed"}))
    ctx = sim()
    assert app_agent.app_agent(ctx, "calculator mein ye type kar", None) == "Stopped."
    assert typed == ["a lo", "ng l"]  # two chunks of 4 characters, then it stopped


def test_desktop_typing_checks_the_flag(monkeypatch):
    sent = []
    monkeypatch.setattr(desktop.ctypes.windll.user32, "SendInput", lambda *a: sent.append(a), raising=False)
    stop_listener.request()
    try:
        with pytest.raises(stop_listener.Aborted):
            REAL_DESKTOP_TYPE("hello world")
    finally:
        stop_listener.clear()
    assert sent == []


def test_aborted_skill_says_stopped(monkeypatch):
    from jarvis import router

    sk = next(s for s in router.SKILLS if s.name == "type text")

    def typing(ctx, command, match):
        raise stop_listener.Aborted()

    monkeypatch.setattr(sk, "handler", typing)
    ctx = make_ctx()
    handle(ctx, "type hello world")
    assert ctx.voice.last == "Theek hai, ruk gaya."


# ---------------------------------------------------------------- routines and the hotkey
@pytest.fixture
def routine_file():
    config.ROUTINES_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.ROUTINES_FILE.write_text(json.dumps({"routines": {"focus mode": {"steps": [
        "volume 30", {"wait": 300}, "open notepad"]}}}), encoding="utf-8")


def test_hey_jarvis_ruk_ends_a_routine_wait(sim, routine_file, monkeypatch):
    from jarvis import router

    ran = []
    for sk in router.SKILLS:
        if sk.name in ("volume set", "volume up", "open", "set volume"):
            monkeypatch.setattr(sk, "handler", lambda ctx, cmd, m, name=sk.name: ran.append(cmd) or "")
    frames, heard = said("bas")
    ctx = sim(heard=heard)
    naps = []

    def nap(seconds):
        naps.append(seconds)
        if len(naps) == 3:  # 1.5 s into the 5 minute wait
            ctx.voice.mic.add(frames)
            assert wait_for(stop_listener.requested)

    monkeypatch.setattr(routines, "sleep", nap)
    assert routines.run(ctx, "focus mode") == "Stopped focus mode."
    assert len(naps) == 3 and "open notepad" not in ran


def test_hotkey_stops_a_routine(routine_file, monkeypatch):
    from helpers import FakeVoice
    from jarvis.assistant import Assistant

    monkeypatch.setattr("jarvis.assistant.beep", lambda: None)
    ctx = make_ctx()
    pressed = []

    def nap(seconds):
        pressed.append(seconds)
        Assistant(FakeVoice()).wake()  # Ctrl+Alt+J

    monkeypatch.setattr(routines, "sleep", nap)
    assert routines.run(ctx, "focus mode") == "Stopped focus mode."
    assert pressed == [0.5]


def test_hotkey_without_a_long_action_changes_nothing():
    assert stop_listener.request_if_active() is False and not stop_listener.requested()
