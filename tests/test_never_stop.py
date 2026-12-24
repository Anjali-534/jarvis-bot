"""Never stop listening: the loop survives errors, the mic stream reopens itself, a supervisor restarts a dead or
stuck loop, the state is obvious (tones, tray, heartbeat), conversation mode, and the wake word's second chance.

Diagnosis (2026-12-02): over 230 s of real idle the loop did not die and audio kept flowing; after FOLLOW_UP_SECONDS
(then 20 s) Jarvis silently went back to waiting for the wake word with the status still "Listening", and a played
"Hey Jarvis" scored 0.23-0.33 against a 0.5 threshold, so it felt dead. The log also showed the loop stuck inside one
command for 26 minutes. Assistant.run caught only Ctrl+C, and the microphone read could block forever.
"""
import logging
import threading
import time
import types

import pytest
from helpers import FakeVoice, make_ctx

import config
from jarvis import assistant as loop
from jarvis import audio, stop_listener
from jarvis.assistant import Assistant, Supervisor
from jarvis.router import handle
from test_speed import QUIET, SPEECH, FakeSTT, make_voice


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(loop.time, "monotonic", c)
    monkeypatch.setattr(loop.time, "sleep", lambda s: c.advance(s))
    return c


@pytest.fixture
def tones(monkeypatch):
    played = {"standby": 0, "beep": 0}
    monkeypatch.setattr(loop, "standby_tone", lambda: played.__setitem__("standby", played["standby"] + 1))
    monkeypatch.setattr(loop, "beep", lambda: played.__setitem__("beep", played["beep"] + 1))
    return played


class IdleVoice(FakeVoice):
    """The offline wake word is on. While waiting for it, each listen is a 1-second poll that hears nothing, until
    `wake_after` seconds have passed: then "Hey Jarvis, time kya hai" (the wake word fired)."""
    offline_wake = True

    def __init__(self, clock, wake_after, then="what time is it", answers=None):
        super().__init__(answers)
        self.clock, self.wake_at, self.then = clock, clock() + wake_after, then
        self.last_wake, self.waits = False, 0
        self.mic = types.SimpleNamespace(frames=0, restarts=0, last_restart=None)

    def listen(self, timeout=8, phrase_time_limit=12, wake=False):
        self.last_wake = False
        if wake:
            self.waits += 1
            self.clock.advance(1.0)
            self.mic.frames += 50
            if self.clock() >= self.wake_at and self.then:
                self.last_wake, text, self.then = True, self.then, None
                return text
            return ""
        if self.answers:
            return self.answers.pop(0)
        self.clock.advance(8.0)  # a follow-up listen that times out
        return ""


# ---------------------------------------------------------------- 10 minutes of silence, then "Hey Jarvis"
def test_ten_minutes_of_silence_then_the_wake_word_still_works(clock, tones, caplog):
    caplog.set_level(logging.INFO)
    voice = IdleVoice(clock, wake_after=600)
    statuses = []
    bot = Assistant(voice, wake_enabled=True, on_status=statuses.append)
    bot.greet()
    handled = None
    for _ in range(2000):
        bot.tick = clock()
        bot.heartbeat()
        handled = bot.listen_once()
        if handled:
            break
    assert handled == "time"
    assert voice.waits >= 550                    # it kept waiting, poll after poll, for the whole 10 minutes
    assert statuses[:2] == [Assistant.LISTENING, Assistant.WAITING]
    assert tones["standby"] == 1                 # one soft tone going back to the wake word, not every poll
    assert statuses[-1] == Assistant.LISTENING   # the reply opens the follow-up window again
    beats = [r.message for r in caplog.records if r.message.startswith("[heartbeat]")]
    assert 8 <= len(beats) <= 11 and "Waiting for 'Hey Jarvis'" in beats[-1] and "50 frames/s" in beats[-1]


def test_follow_up_window_is_45_seconds_by_default():
    import importlib

    assert importlib.reload(config).FOLLOW_UP_SECONDS == 45 or config.FOLLOW_UP_SECONDS == 45


def test_an_error_while_listening_never_ends_the_loop(clock, tones, caplog):
    class Flaky(FakeVoice):
        def __init__(self):
            super().__init__(["exit"])
            self.calls = 0

        def listen(self, *a, **k):
            self.calls += 1
            if self.calls <= 3:
                raise RuntimeError("PortAudio: Unanticipated host error")
            return super().listen()

    voice = Flaky()
    bot = Assistant(voice, wake_enabled=False)
    bot.run()
    assert voice.calls == 4 and not bot.crashed
    assert sum("error while listening" in r.message for r in caplog.records) == 3


def test_an_error_inside_a_command_is_spoken_and_listening_goes_on(clock, tones, monkeypatch):
    calls = []

    def broken(ctx, command):
        calls.append(command)
        if len(calls) == 1:
            raise ValueError("boom")
        return "exit" if command == "exit" else None

    monkeypatch.setattr(loop, "handle", broken)
    voice = FakeVoice(["do something", "exit"])
    bot = Assistant(voice, wake_enabled=False)
    real_step = bot.step

    def step(heard, detected=False):
        result = real_step(heard, detected)
        if heard == "exit":
            bot.stop()
        return result

    bot.step = step
    bot.run()
    assert calls == ["do something", "exit"]


# ---------------------------------------------------------------- the microphone stream reopens itself
class FakeStream:
    """A PortAudio stream stand-in for the reader thread: endless frames, or a script of frames / errors / "block"
    (a dead device: read never returns until the stream is closed)."""

    def __init__(self, script=(), endless=True, frame=b"\x01" * audio.FRAME_BYTES):
        self.script, self.endless, self.frame = list(script), endless, frame
        self.closed = threading.Event()
        self.count = 0

    def read(self, n, exception_on_overflow=False):
        item = self.script.pop(0) if self.script else (self.frame if self.endless else "block")
        if isinstance(item, Exception):
            raise item
        if item == "block":
            self.closed.wait(10)
            raise OSError("stream closed")
        self.count += 1
        time.sleep(0.001)
        return item

    def stop_stream(self):
        pass

    def close(self):
        self.closed.set()


class FakePyAudio:
    """pyaudio stand-in: each PyAudio().open() hands out the next scripted stream (or raises)."""
    paInt16 = 8

    def __init__(self, streams):
        self.streams, self.opened = list(streams), 0
        module = self

        class PA:
            def open(self, **kw):
                module.opened += 1
                nxt = module.streams.pop(0)
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

            def terminate(self):
                pass

        self.PyAudio = PA


@pytest.fixture
def mic_env(monkeypatch):
    monkeypatch.setattr(audio, "input_device_index", lambda pa=None: None)
    monkeypatch.setattr(audio, "STALL_SECONDS", 0.3)
    devices = {"count": 2}
    monkeypatch.setattr(audio, "input_device_count", lambda: devices["count"])
    return devices


def make_mic(streams):
    c = Clock()
    states = []
    mic = audio.MicStream(on_state=states.append, pyaudio_module=FakePyAudio(streams), clock=c,
                          sleep=lambda s: c.advance(s))
    return mic, states, c


def read_until_sound(mic, tries=200):
    for _ in range(tries):
        frame = mic.read()
        if frame != audio.SILENCE:
            return frame
    return audio.SILENCE


def test_a_stream_error_reopens_the_mic(mic_env, caplog):
    caplog.set_level(logging.INFO)
    mic, _, _ = make_mic([FakeStream([OSError(-9999, "Unanticipated host error")]), FakeStream()])
    assert mic.read() == audio.SILENCE                 # the broken read gives silence, not an exception
    assert read_until_sound(mic) != audio.SILENCE and mic.restarts == 1
    assert "mic restarted (stream error" in caplog.text
    mic.close()


def test_no_audio_for_a_while_reopens_the_mic(mic_env, caplog):
    caplog.set_level(logging.INFO)
    dead = FakeStream(endless=False)                    # a device that went to sleep: read never returns
    mic, _, _ = make_mic([dead, FakeStream()])
    started = time.monotonic()
    assert mic.read() == audio.SILENCE
    assert 0.25 <= time.monotonic() - started < 2       # waited STALL_SECONDS, never forever
    assert mic.restarts == 1 and "no audio for" in caplog.text
    assert read_until_sound(mic) != audio.SILENCE
    assert dead.closed.wait(2)                          # the stuck stream was closed in the background
    mic.close()


def test_a_device_change_reopens_the_mic(mic_env, caplog):
    caplog.set_level(logging.INFO)
    mic, _, c = make_mic([FakeStream(), FakeStream()])
    read_until_sound(mic)
    mic_env["count"] = 3          # a headset was plugged in
    c.advance(audio.DEVICE_CHECK_SECONDS + 0.1)
    mic.read()
    assert mic.restarts == 1 and "microphones changed: 2 -> 3" in caplog.text
    mic.close()


def test_a_mic_that_cant_be_opened_reports_a_problem_then_recovers(mic_env):
    mic, states, c = make_mic([FakeStream([OSError("unplugged")]), OSError("no device"), FakeStream()])
    assert mic.read() == audio.SILENCE and mic.broken and states == ["problem"]
    assert mic.read() == audio.SILENCE                     # waits before trying again
    c.advance(audio.RETRY_SECONDS + 0.1)
    assert read_until_sound(mic) != audio.SILENCE and not mic.broken
    assert states == ["problem", "ok"]
    mic.close()


def test_a_busy_moment_in_the_loop_loses_no_audio(mic_env):
    """Live: the loop was busy for a second (checking a near miss online) and the old reader lost audio and then
    stalled. Now frames wait in the buffer, in order."""
    frames = [bytes([i]) * audio.FRAME_BYTES for i in range(1, 101)]
    mic, _, _ = make_mic([FakeStream(frames, endless=False)])
    time.sleep(0.5)                                        # the loop is busy elsewhere
    got = [mic.read() for _ in range(100)]
    assert got == frames and mic.frames == 100
    mic.close()


def test_mic_problem_is_the_status():
    voice = FakeVoice()
    voice.mic_state = "problem"
    assert Assistant(voice).status == Assistant.MIC_PROBLEM


def test_the_stop_listener_survives_errors(monkeypatch):
    class Mic:
        def __init__(self):
            self.reads = 0

        def read(self):
            self.reads += 1
            if self.reads < 4:
                raise OSError("glitch")
            listener.close_soon()
            return QUIET

        def flush(self):
            pass

    voice = types.SimpleNamespace(mic=Mic(), wake=types.SimpleNamespace(feed=lambda f: False), detector=None,
                                  stt=None, language="en-IN", text_mode=False)
    listener = stop_listener.StopListener(voice, transcribe=lambda pcm: "")
    listener.close_soon = listener._quit.set
    monkeypatch.setattr(stop_listener.time, "sleep", lambda s: None)
    listener.run()
    assert voice.mic.reads == 4  # kept going after three errors


# ---------------------------------------------------------------- the supervisor
class Script(Assistant):
    """An Assistant whose loop does what the test says: crash, get stuck, or end normally."""

    def __init__(self, behaviour, gate):
        super().__init__(FakeVoice(), wake_enabled=False)
        self.behaviour, self.gate = behaviour, gate

    def run(self):
        if self.behaviour == "crash":
            raise SystemExit("the loop thread died")
        if self.behaviour == "stuck":
            self.tick = -10 ** 6  # inside one command for ages
            self.gate.wait(5)
            return self.ctx
        self.stop()
        return self.ctx


def test_a_dead_loop_is_restarted(tones):
    gate = threading.Event()
    plan = ["crash", "normal"]
    made = []

    def make():
        made.append(Script(plan.pop(0), gate))
        return made[-1]

    ended = []
    sup = Supervisor(make, on_exit=lambda: ended.append(1), stuck_seconds=0)
    sup.CHECK_SECONDS = 0.01
    sup.run_forever()
    assert len(made) == 2 and len(sup.restarts) == 1 and ended == [1]


def test_restarts_stop_after_five_in_ten_minutes_with_a_toast(tones):
    gate = threading.Event()
    given_up = []
    sup = Supervisor(lambda: Script("crash", gate), on_give_up=given_up.append, stuck_seconds=0)
    sup.CHECK_SECONDS = 0.01
    sup.run_forever()
    assert len(sup.restarts) == 5 and len(given_up) == 1 and "died" in given_up[0]


def test_a_loop_stuck_in_one_command_gets_a_fresh_loop(tones, caplog):
    gate = threading.Event()
    plan = ["stuck", "normal"]
    made = []

    def make():
        made.append(Script(plan.pop(0), gate))
        return made[-1]

    sup = Supervisor(make, stuck_seconds=300)
    sup._start()
    sup.thread.join(0.05)
    assert sup.check() == "restarted"
    assert made[0].ctx.running is False and "running for" in caplog.text  # where it was stuck is logged
    gate.set()


def test_a_normal_goodbye_is_not_restarted(tones):
    sup = Supervisor(lambda: Script("normal", threading.Event()), stuck_seconds=0)
    sup.CHECK_SECONDS = 0.01
    sup.run_forever()
    assert sup.restarts == []


def test_main_run_goes_through_the_supervisor():
    from main import run

    voice = FakeVoice(["exit"], stop_when_empty=True)
    ctx = run(wake_enabled=False, voice=voice)
    assert ctx is not None and ctx.running is False


# ---------------------------------------------------------------- conversation mode
def test_conversation_mode_by_voice_then_bas(clock, tones):
    voice = IdleVoice(clock, wake_after=10 ** 9, answers=[])
    bot = Assistant(voice, wake_enabled=True)
    assert handle(bot.ctx, "baat karte raho") == "conversation on"
    assert bot.conversation and not bot.needs_wake_word()
    clock.advance(100)                                   # no wake word needed, well past the follow-up window
    assert not bot.needs_wake_word() and bot.status == Assistant.IN_CONVERSATION  # the tray: "In conversation"
    assert bot.step("what time is it") == "time"         # no "Hey Jarvis" needed
    assert bot.step("bas") == "conversation"
    assert not bot.conversation and bot.needs_wake_word() and tones["standby"] == 1
    bot.start_conversation()
    assert bot.step("stop listening") == "conversation" and not bot.conversation  # not "sleep", while it's on


def test_conversation_mode_ends_after_two_minutes_of_quiet(clock, tones, caplog):
    caplog.set_level(logging.INFO)
    bot = Assistant(IdleVoice(clock, wake_after=10 ** 9), wake_enabled=True)
    bot.start_conversation()
    clock.advance(config.CONVERSATION_SILENCE_SECONDS - 1)
    bot._notify_status()
    assert bot.conversation
    clock.advance(2)
    bot._notify_status()
    assert not bot.conversation and bot.status == Assistant.WAITING and tones["standby"] == 1
    assert "s of quiet" in caplog.text


@pytest.mark.parametrize("command, skill", [("conversation mode on", "conversation on"),
                                            ("conversation mode off", "conversation off"),
                                            ("conversation mode band kar", "conversation off")])
def test_conversation_commands(clock, tones, command, skill):
    bot = Assistant(IdleVoice(clock, wake_after=10 ** 9), wake_enabled=True)
    assert handle(bot.ctx, command) == skill


def test_conversation_mode_setting_starts_in_it(monkeypatch, clock, tones):
    monkeypatch.setattr(config, "CONVERSATION_MODE", True)
    assert Assistant(IdleVoice(clock, wake_after=10 ** 9), wake_enabled=True).conversation


def test_the_setting_is_saved_from_the_window():
    from jarvis import setup_logic

    clean, errors = setup_logic.validate_assistant({"ASSISTANT_NAME": "Jarvis", "TTS_VOICE": "en-IN-PrabhatNeural",
                                                    "PERSONALITY": "friend", "CONVERSATION_MODE": True})
    assert clean["CONVERSATION_MODE"] is True and not errors


# ---------------------------------------------------------------- states and tones
def test_states_and_tones(clock, tones):
    statuses = []
    bot = Assistant(IdleVoice(clock, wake_after=10 ** 9), wake_enabled=True, on_status=statuses.append)
    bot.greet()
    clock.advance(config.FOLLOW_UP_SECONDS + 1)
    bot._notify_status()
    bot._notify_status()
    bot.wake()
    bot.sleep()
    bot.set_muted(True)
    assert statuses == [Assistant.LISTENING, Assistant.WAITING, Assistant.LISTENING, Assistant.SLEEPING,
                        Assistant.MUTED]
    assert tones == {"standby": 1, "beep": 1}  # standby going to the wake word; the beep on waking


def test_the_tray_shows_each_state():
    from jarvis import tray

    for status in (Assistant.LISTENING, Assistant.WAITING, Assistant.MIC_PROBLEM, Assistant.SLEEPING,
                   Assistant.MUTED):
        assert status in tray.STATUS_COLOURS
    assert len({tray.STATUS_COLOURS[s] for s in (Assistant.LISTENING, Assistant.WAITING, Assistant.MIC_PROBLEM)}) == 3


def test_the_standby_tone_is_soft_and_low():
    import io
    import wave

    import numpy as np

    data = loop.tone_wav([(392, 110), (294, 170)])
    with wave.open(io.BytesIO(data)) as w:
        samples = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    assert np.abs(samples).max() < 32767 * 0.2  # quiet: well under full volume


# ---------------------------------------------------------------- wake word: near misses get a second chance
class NearWake:
    """Scores for each 20 ms frame: `peak` for frames 25-29 (a near miss at the end of the phrase), else 0.
    Never fires."""
    sensitivity = 0.5

    def __init__(self, peak):
        self.peak, self.count, self.last_score = peak, 0, 0.0

    def feed(self, frame):
        self.count += 1
        self.last_score = self.peak if 25 <= self.count < 30 else 0.0
        return False

    def reset(self):
        pass


def near_voice(monkeypatch, transcript, peak=0.42):
    from jarvis import voice

    clock = Clock()
    monkeypatch.setattr(voice.time, "monotonic", clock)
    monkeypatch.setattr(voice, "beep", lambda: None)
    v = make_voice([SPEECH] * 30 + [QUIET] * 100, wake=NearWake(peak), stt_engine=FakeSTT(transcript))
    real_read = v.mic.read

    def read():
        clock.advance(0.02)
        return real_read()

    v.mic.read = read
    return v


def test_a_near_miss_that_was_hey_jarvis_is_accepted(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    v = near_voice(monkeypatch, "Hey Jarvis time kya hai")
    assert v.listen(wake=True) == "hey jarvis time kya hai" and v.last_wake
    assert "near miss: score 0.42" in caplog.text


def test_a_near_miss_that_wasnt_the_wake_word_is_dropped(monkeypatch):
    v = near_voice(monkeypatch, "the weather is nice")
    assert v.listen(wake=True) == "" and not v.last_wake


def test_low_scores_are_never_transcribed(monkeypatch):
    v = near_voice(monkeypatch, "Hey Jarvis", peak=0.05)
    assert v.listen(wake=True) == "" and v.stt.calls == []


def test_scores_below_the_narrow_band_are_never_transcribed(monkeypatch):
    v = near_voice(monkeypatch, "Hey Jarvis", peak=0.3)   # threshold 0.5, band 0.35-0.5 (it used to be 0.2 and up)
    assert v.listen(wake=True) == "" and v.stt.calls == []


def test_wake_scores_for_the_test_command(monkeypatch):
    from jarvis import voice

    clock = Clock()
    monkeypatch.setattr(voice.time, "monotonic", clock)
    v = make_voice(wake=NearWake(0.7))
    real_read = v.mic.read
    v.mic.read = lambda: (clock.advance(0.02), real_read())[1]
    seen = []
    assert v.wake_scores(2, lambda s, p: seen.append(p)) == 0.7 and max(seen) == 0.7 and len(seen) == 4


def test_test_wake_word_reports_the_scores():
    voice = FakeVoice()
    voice.wake = types.SimpleNamespace(sensitivity=0.5)
    voice.wake_scores = lambda seconds, on_score: (on_score(0.5, 0.62), 0.62)[1]
    ctx = make_ctx()
    ctx.voice = voice
    handle(ctx, "test wake word")
    assert "0.62" in voice.said[-1] and ("Sun liya" in voice.said[-1] or "Heard it" in voice.said[-1])


def test_waiting_for_the_wake_word_never_throws_audio_away():
    """Live: listen(wake=True) flushed the stream every second, dropping whatever audio was waiting (49 -> 38
    frames/s). Now audio is only dropped after Jarvis has spoken (its own voice)."""
    v = make_voice([QUIET] * 200, wake=NearWake(0.0))
    v.listen(wake=True)
    first = v.mic.flushes          # the first listen: drop anything from before
    v.listen(wake=True)
    v.listen(wake=True)
    assert v.mic.flushes == first  # no flushes between wake polls
    v._spoke = True                # Jarvis said something
    v.listen(wake=True)
    assert v.mic.flushes == first + 1
