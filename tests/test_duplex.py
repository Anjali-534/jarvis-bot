"""ChatGPT-style voice: talking over Jarvis (barge-in), echo cancellation wiring, the self-voice guard, stop words,
turn-taking (end of turn, "umm", carried-over speech), the follow-up loop, chat mode and the filler. Simulated audio
only: no microphone, speaker or network."""
import collections
import threading
import time

import numpy as np
import pytest
from helpers import FakeVoice, make_ctx

import config
from jarvis import audio, duplex, tts
from jarvis.assistant import Assistant
from jarvis.router import handle

FB = audio.FRAME_BYTES
rng = np.random.default_rng(7)


def speech_frame(level=3000):
    """Noise bursts with a changing envelope: what the fake detector below calls speech."""
    return (rng.normal(0, level, audio.FRAME) * (0.6 + 0.4 * rng.random())).astype(np.int16).tobytes()


QUIET = np.zeros(audio.FRAME, dtype=np.int16).tobytes()


class LevelDetector:
    """Speech = loud enough (stands in for webrtcvad + the energy gate)."""
    threshold = 800

    def is_speech(self, frame):
        return duplex.rms(np.frombuffer(frame, dtype=np.int16)) > self.threshold

    def maybe_recalibrate(self):
        pass


class ScriptMic:
    """20 ms frames from a script, then quiet. A fake clock moves 20 ms per frame read."""

    def __init__(self, frames, clock=None):
        self.frames = collections.deque(frames)
        self.clock = clock
        self.read_count = 0
        self.flushes = 0

    def read(self):
        self.read_count += 1
        if self.clock is not None:
            self.clock.advance(0.02)
        return self.frames.popleft() if self.frames else QUIET

    def pending(self):
        return 0

    def flush(self):
        self.flushes += 1


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class SpeakingVoice:
    """The Voice side the watcher talks to: speaking until stopped, records pause / resume / stop."""

    def __init__(self, heard="", spoken=("Photosynthesis woh process hai jisme paudhe khana banate hain.",),
                 clock=time.monotonic):
        self.heard, self.spoken, self.clock = heard, list(spoken), clock
        self.speaking, self.events = True, []

    def is_speaking(self):
        return self.speaking

    def pause_speaking(self):
        self.events.append(("pause", self.clock()))

    def resume_speaking(self):
        self.events.append(("resume", self.clock()))

    def stop_speaking(self, interrupted=False):
        self.speaking = False
        self.events.append(("stop", interrupted))

    def spoken_texts(self):
        return self.spoken

    def transcribe(self, pcm):
        heard = self.heard.pop(0) if isinstance(self.heard, list) else self.heard
        return heard


def watch(voice, frames, sensitivity="medium", monkeypatch=None, clock=None):
    if monkeypatch is not None:
        monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", sensitivity)
    mic = ScriptMic(frames, clock)
    reference = duplex.Reference(clock or time.monotonic)
    reference.start(np.zeros(16000 * 30, dtype=np.int16))
    processor = duplex.Processor(reference)
    for _ in range(30):  # as if Jarvis had been talking a moment: the echo floor is known (faint)
        processor.floor_raw.learn(100.0)
        processor.floor_out.learn(100.0)
    watcher = duplex.Watcher(voice, mic, LevelDetector(), processor, clock=clock or time.monotonic)
    return watcher, mic


def run_watch(watcher, voice, seconds=3.0):
    watcher.start()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and watcher.result is None and not any(e[0] == "resume" for e in voice.events):
        time.sleep(0.01)
    voice.speaking = False
    watcher.stop(timeout=2)


# ---------------------------------------------------------------- stop words and the self-voice guard
@pytest.mark.parametrize("said", ["ruk", "ruko", "ruk ja", "stop", "bas", "bas karo", "bus", "bus karo", "रुक जाओ", "chup", "chup ho jao", "ek sec",
                                  "ek second", "wait", "hold on", "arre ruk yaar", "jarvis stop", "bas bas", "रुको"])
def test_stop_words_just_stop(said):
    assert duplex.is_stop(said)


@pytest.mark.parametrize("said", ["chhota bata", "ruk ke bata kal ka mausam", "stop the music on spotify",
                                  "bas itna batao ki kitne baje hain", "aur detail mein batao", "wait karna padega kya", "bus stop kahan hai"])
def test_anything_else_is_the_next_command(said):
    assert not duplex.is_stop(said)


def test_self_voice_guard_matches_misheard_echo():
    spoken = ["Arre yaar, face par fitkari lagane ke kaafi fayde hote hain yaar, jaise yeh dead cells ko hatati "
              "hai, daag-dhabbe halka karti hai aur khule pores ko kasne mein madad karti hai."]
    assert duplex.self_voice("Daag dhabbe hatane ke liye post ko katne Mein madad Karta Hai", spoken)  # live log
    assert not duplex.self_voice("ruk ruk", spoken)
    assert not duplex.self_voice("mujhe cricket score batao", spoken)
    assert not duplex.self_voice("hai", spoken)  # one word is never enough to call it an echo


# ---------------------------------------------------------------- the watcher
def test_three_hundred_ms_of_her_voice_pauses_within_200_ms(monkeypatch):
    voice = SpeakingVoice(heard="ruk")
    frames = [QUIET] * 10 + [speech_frame() for _ in range(25)] + [QUIET] * 50
    watcher, mic = watch(voice, frames, "medium", monkeypatch)
    started = time.monotonic()
    run_watch(watcher, voice)
    paused = [t for kind, t in voice.events if kind == "pause"]
    assert paused, voice.events
    # the 15th frame of her speech (300 ms, medium) is frame 25; nothing else reads in between
    assert mic.read_count >= 25
    assert watcher.result is not None and watcher.result.kind == "stop"
    assert watcher.result.paused_at - watcher.result.at < 0.2
    assert ("stop", True) in voice.events
    assert time.monotonic() - started < 3


def test_a_cough_does_not_interrupt(monkeypatch):
    voice = SpeakingVoice(heard="ruk")
    frames = [QUIET] * 5 + [speech_frame() for _ in range(5)] + [QUIET] * 100  # 100 ms
    watcher, _ = watch(voice, frames, "low", monkeypatch)
    watcher.start()
    time.sleep(0.4)
    voice.speaking = False
    watcher.stop()
    assert not any(kind == "pause" for kind, _ in voice.events)
    assert watcher.result is None


@pytest.mark.parametrize("level, need_ms", [("low", 240), ("medium", 200), ("high", 160)])
def test_sensitivity_levels(monkeypatch, level, need_ms):
    for frames_of_speech, expect in ((need_ms // 20 - 3, False), (need_ms // 20 + 1, True)):
        voice = SpeakingVoice(heard="ruk")
        frames = [speech_frame() for _ in range(frames_of_speech)] + [QUIET] * 60
        watcher, _ = watch(voice, frames, level, monkeypatch)
        watcher.start()
        time.sleep(0.5)
        voice.speaking = False
        watcher.stop()
        assert any(kind == "pause" for kind, _ in voice.events) is expect, (level, frames_of_speech)


def test_sensitivity_auto_is_low_on_speakers_and_medium_on_headphones(monkeypatch):
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "auto")
    assert duplex.sensitivity() == "low"
    monkeypatch.setattr(duplex, "headphones", lambda now=None: True)
    assert duplex.sensitivity() == "medium"


def test_anything_else_becomes_the_next_command(monkeypatch):
    voice = SpeakingVoice(heard="chhota bata")
    watcher, _ = watch(voice, [speech_frame() for _ in range(30)] + [QUIET] * 60, "medium", monkeypatch)
    run_watch(watcher, voice)
    assert watcher.result.kind == "command" and watcher.result.text == "chhota bata"
    assert ("stop", True) in voice.events


def test_its_own_voice_coming_back_resumes_the_reply(monkeypatch):
    voice = SpeakingVoice(heard="photosynthesis wo process hai jisme paude khana banate")
    watcher, _ = watch(voice, [speech_frame() for _ in range(30)] + [QUIET] * 60, "medium", monkeypatch)
    run_watch(watcher, voice)
    kinds = [kind for kind, _ in voice.events]
    assert kinds[:2] == ["pause", "resume"] and "stop" not in kinds
    assert watcher.result is None and watcher.false_alarms == 1


def test_nothing_understood_resumes_too(monkeypatch):
    voice = SpeakingVoice(heard="")
    watcher, _ = watch(voice, [speech_frame() for _ in range(30)] + [QUIET] * 60, "medium", monkeypatch)
    run_watch(watcher, voice)
    assert [kind for kind, _ in voice.events][:2] == ["pause", "resume"]


def test_no_self_trigger_during_thirty_seconds_of_echo(monkeypatch):
    """Echo suppression (no canceller): Jarvis's own voice comes back 12 dB down; 30 s of it never interrupts."""
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "low")
    clock = Clock()
    far = (rng.normal(0, 6000, 16000 * 31) * np.repeat(rng.random(31 * 5), 3200)).astype(np.int16)
    reference = duplex.Reference(clock)
    reference.start(far)
    processor = duplex.Processor(reference)  # no canceller: suppression
    frames = []
    for i in range(30 * 50):
        played = far[i * 320:(i + 1) * 320].astype(np.float64)
        frames.append((played * 0.25 + rng.normal(0, 20, 320)).astype(np.int16).tobytes())

    class Mic(ScriptMic):
        def read(self):  # what the mic reader thread does: the processor sees each frame first
            frame = super().read()
            processor(frame)
            return frame

    voice = SpeakingVoice(heard="ruk", clock=clock)
    mic = Mic(frames, clock)
    watcher = duplex.Watcher(voice, mic, LevelDetector(), processor, clock=clock)
    thread = threading.Thread(target=watcher.run)
    thread.start()
    deadline = time.monotonic() + 20
    while mic.frames and time.monotonic() < deadline:
        time.sleep(0.02)
    voice.speaking = False
    watcher.stop()
    thread.join(5)
    assert not any(kind == "pause" for kind, _ in voice.events)
    assert processor.suppressor.coupling is not None


def test_she_is_heard_over_the_echo_with_suppression(monkeypatch):
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "low")
    clock = Clock()
    far = rng.normal(0, 5000, 16000 * 10).astype(np.int16)
    reference = duplex.Reference(clock)
    reference.start(far)
    processor = duplex.Processor(reference)
    frames = []
    for i in range(300):
        echo = far[i * 320:(i + 1) * 320].astype(np.float64) * 0.2
        hers = rng.normal(0, 9000, 320) if i >= 150 else 0
        frames.append(np.clip(echo + hers, -32768, 32767).astype(np.int16).tobytes())

    class Mic(ScriptMic):
        def read(self):
            frame = super().read()
            processor(frame)
            return frame

    voice = SpeakingVoice(heard="ruk", clock=clock)
    watcher = duplex.Watcher(voice, Mic(frames, clock), LevelDetector(), processor, clock=clock)
    watcher.start()
    deadline = time.monotonic() + 10
    while watcher.result is None and time.monotonic() < deadline:
        time.sleep(0.02)
    voice.speaking = False
    watcher.stop()
    assert watcher.result is not None and watcher.result.kind == "stop"


def test_what_she_said_while_a_skill_was_busy_is_kept():
    voice = SpeakingVoice()
    waiting = [speech_frame() for _ in range(20)]

    class BusyMic(ScriptMic):
        def pending(self):
            return len(waiting)

        def read(self):
            return waiting.pop(0) if waiting else super().read()

    watcher = duplex.Watcher(voice, BusyMic([]), LevelDetector(), None)
    watcher._drain_typeahead()
    assert len(watcher.typeahead) == 20
    assert len(watcher.stop()) == 20


def test_speech_started_just_before_the_reply_ended_is_carried_over():
    voice = SpeakingVoice()
    watcher = duplex.Watcher(voice, ScriptMic([]), LevelDetector(), None)
    for frame in [QUIET] * 10 + [speech_frame() for _ in range(8)]:
        watcher.ring.append(frame)
    carry = watcher.stop()
    assert len(carry) == 8 + 5  # her words and a little before them


# ---------------------------------------------------------------- echo cancellation wiring
class RecordingCanceller:
    name = "fake"

    def __init__(self):
        self.calls = []

    def process(self, frame, far):
        self.calls.append(far.copy())
        return QUIET


def test_processor_feeds_the_played_samples_to_the_canceller():
    clock = Clock()
    reference = duplex.Reference(clock)
    canceller = RecordingCanceller()
    processor = duplex.Processor(reference, canceller)
    loud = speech_frame()
    assert processor(loud) == loud and not canceller.calls  # nothing playing: untouched, no CPU spent
    far = np.arange(16000, dtype=np.int16)
    reference.start(far)
    clock.advance(0.1)
    assert processor(loud) == QUIET
    assert np.array_equal(canceller.calls[-1], far[1280:1600])  # the 20 ms that just played
    reference.pause()
    clock.advance(0.1)
    processor(loud)
    assert len(canceller.calls) == 2 and not canceller.calls[-1].any()  # paused: silence, but its echo still dies out
    clock.advance(1.0)
    processor(loud)
    assert len(canceller.calls) == 2  # long paused: off
    reference.resume()
    clock.advance(0.02)
    processor(loud)
    assert np.array_equal(canceller.calls[-1], far[1600:1920])  # resumes where it paused
    reference.stop()
    clock.advance(0.3)
    processor(loud)
    assert len(canceller.calls) == 4  # the echo tail still gets cancelled
    clock.advance(1.0)
    processor(loud)
    assert len(canceller.calls) == 4  # then it's off


def test_headphones_skip_the_canceller(monkeypatch):
    monkeypatch.setattr(duplex, "headphones", lambda now=None: True)
    clock = Clock()
    reference = duplex.Reference(clock)
    canceller = RecordingCanceller()
    processor = duplex.Processor(reference, canceller)
    reference.start(np.ones(16000, dtype=np.int16))
    loud = speech_frame()
    assert processor(loud) == loud and not canceller.calls and processor.mode == "off"


def test_a_broken_canceller_falls_back_to_suppression():
    class Broken:
        def process(self, frame, far):
            raise RuntimeError("dll gone")

    reference = duplex.Reference()
    reference.start(np.ones(16000, dtype=np.int16))
    processor = duplex.Processor(reference, Broken())
    frame = speech_frame()
    assert processor(frame) == frame and processor.canceller is None and processor.mode == "suppress"


def test_the_mic_reader_runs_every_frame_through_the_processor(monkeypatch):
    from test_never_stop import FakePyAudio, FakeStream

    monkeypatch.setattr(audio, "input_device_index", lambda pa=None: None)
    monkeypatch.setattr(audio, "input_device_count", lambda: 1)
    seen = []
    mic = audio.MicStream(pyaudio_module=FakePyAudio([FakeStream(frame=b"\x02" * FB)]))
    mic.processor = lambda frame: seen.append(frame) or QUIET
    try:
        frames = [mic.read() for _ in range(30)]
    finally:
        mic.close()
    assert seen and frames[-1] == QUIET


def test_the_real_webrtc_canceller_removes_echo():
    pytest.importorskip("livekit")
    canceller = duplex.EchoCanceller()
    far = (rng.normal(0, 4000, 16000 * 4) * np.repeat(rng.random(4 * 20), 800)).astype(np.int16)
    echo = np.concatenate([np.zeros(480), far[:-480]]) * 0.5  # 30 ms late, 6 dB down
    out = []
    for i in range(0, len(far), 320):
        frame = echo[i:i + 320].astype(np.int16).tobytes()
        out.append(np.frombuffer(canceller.process(frame, far[i:i + 320]), dtype=np.int16))
    cleaned = np.concatenate(out)[16000 * 2:].astype(np.float64)
    before = echo[16000 * 2:]
    erle = 10 * np.log10(np.mean(before ** 2) / (np.mean(cleaned ** 2) + 1e-9))
    assert erle > 20, erle


# ---------------------------------------------------------------- the player pauses and resumes in place
class FakeChannel:
    def __init__(self, length_polls=30):
        self.left, self.paused, self.stopped, self.log = length_polls, False, False, []

    def get_busy(self):
        if not self.paused and not self.stopped:
            self.left -= 1
        return self.left > 0 and not self.stopped

    def pause(self):
        self.paused = True
        self.log.append("pause")

    def unpause(self):
        self.paused = False
        self.log.append("unpause")

    def stop(self):
        self.stopped = True
        self.log.append("stop")


def make_player():
    player = tts.Player.__new__(tts.Player)
    player.rate, player.channels = 24000, 2
    player.reference_samples = lambda sound: np.ones(1600, dtype=np.int16)
    return player


def test_player_pauses_resumes_and_feeds_the_reference():
    channel = FakeChannel()
    sound = type("S", (), {"play": lambda self: channel})()
    reference = duplex.Reference()
    control = tts.Control(reference)
    stop = threading.Event()
    player = make_player()
    done = []
    thread = threading.Thread(target=lambda: done.append(player.play_sound(sound, stop, control, "Hello there.")))
    thread.start()
    time.sleep(0.05)
    assert reference.playing and reference.text == "Hello there."
    control.pause.set()
    time.sleep(0.05)
    assert channel.paused and not reference.playing
    control.pause.clear()
    thread.join(3)
    assert channel.log[:2] == ["pause", "unpause"] and done == [True]
    assert not reference.playing


def test_stop_within_200_ms():
    channel = FakeChannel(length_polls=10 ** 6)
    sound = type("S", (), {"play": lambda self: channel})()
    stop = threading.Event()
    thread = threading.Thread(target=make_player().play_sound, args=(sound, stop, tts.Control(duplex.Reference())))
    thread.start()
    time.sleep(0.1)
    asked = time.monotonic()
    stop.set()
    while "stop" not in channel.log and time.monotonic() - asked < 1:
        time.sleep(0.001)
    assert time.monotonic() - asked < 0.2
    thread.join(1)


# ---------------------------------------------------------------- turn taking
def frames_of(*parts):
    out = []
    for kind, ms in parts:
        n = ms // 20
        if kind == "speech":
            out += [speech_frame() for _ in range(n)]
        elif kind == "hum":  # "ummm": one steady low note
            t = np.arange(audio.FRAME * n) / 16000
            hum = (4000 * np.sin(2 * np.pi * 140 * t)).astype(np.int16)
            out += [hum[i * audio.FRAME:(i + 1) * audio.FRAME].tobytes() for i in range(n)]
        else:
            out += [QUIET] * n
    return out


def record(frames, **kw):
    mic = ScriptMic(frames)
    pcm = audio.record_phrase(mic.read, LevelDetector(), timeout=2, phrase_limit=20, **kw)
    return len(pcm) // FB


def test_a_thinking_pause_under_700_ms_does_not_end_the_turn(monkeypatch):
    monkeypatch.setattr(config, "END_SILENCE_MS", 700)
    got = record(frames_of(("quiet", 100), ("speech", 1500), ("quiet", 600), ("speech", 1200), ("quiet", 2000)))
    assert got >= (1500 + 600 + 1200) // 20  # both halves: "mujhe ek series batao ... jo campus diaries jaisi ho"


def test_700_ms_of_quiet_ends_the_turn(monkeypatch):
    monkeypatch.setattr(config, "END_SILENCE_MS", 700)
    got = record(frames_of(("speech", 1500), ("quiet", 800), ("speech", 1200)))
    assert got < (1500 + 800) // 20


def test_umm_gets_more_time(monkeypatch):
    monkeypatch.setattr(config, "END_SILENCE_MS", 700)
    monkeypatch.setattr(config, "HESITATION_SILENCE_MS", 1200)
    got = record(frames_of(("speech", 1000), ("hum", 500), ("quiet", 1000), ("speech", 800), ("quiet", 2000)))
    assert got >= (1000 + 500 + 1000 + 800) // 20


def test_a_quick_haan_to_a_question_ends_sooner(monkeypatch):
    monkeypatch.setattr(config, "SHORT_END_SILENCE_MS", 450)
    plain = record(frames_of(("speech", 300), ("quiet", 2000)))
    short = record(frames_of(("speech", 300), ("quiet", 2000)), short_answer=True)
    assert short < plain


def test_hesitation_detector():
    hum = frames_of(("hum", 400))
    words = frames_of(("speech", 400))
    assert audio.is_hesitation(hum) and not audio.is_hesitation(words)


def test_long_requests_are_not_cut_at_seven_seconds():
    assert config.PHRASE_LIMIT >= 15
    got = record(frames_of(("speech", 12000), ("quiet", 1500)))
    assert got >= 12000 // 20


def test_carried_frames_come_first_and_count_as_speech_start():
    mic = ScriptMic(frames_of(("speech", 600), ("quiet", 1000)))
    carry = frames_of(("speech", 200))
    pcm = audio.record_phrase(mic.read, LevelDetector(), timeout=1, carry=carry)
    assert pcm.startswith(b"".join(carry))


# ---------------------------------------------------------------- the voice: pending command, no flush, history
def make_listening_voice(stt_text="aur batao"):
    from test_speed import FakeSTT, make_voice

    v = make_voice(frames=[])
    v.stt = FakeSTT(stt_text)
    v.detector = LevelDetector()
    v.mic = ScriptMic(frames_of(("speech", 600), ("quiet", 1500)))
    return v


def test_the_interruption_is_the_next_thing_heard():
    v = make_listening_voice()
    v.pending_command = "chhota bata"
    assert v.listen() == "chhota bata"
    assert v.listen() == "aur batao"


def test_no_flush_after_a_watched_reply_but_flush_without_one():
    v = make_listening_voice()
    v._spoke, v._watched = True, True
    v.listen()
    assert v.mic.flushes == 0
    v = make_listening_voice()
    v._spoke, v._watched = True, False
    v.listen()
    assert v.mic.flushes == 1


def test_interrupted_reply_is_marked_in_the_chat_history(monkeypatch):
    from helpers import openai_stream

    from jarvis import http

    monkeypatch.setattr(config, "AI_API_KEY", "gsk-test")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(config, "AI_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(config, "AI_ROUTING", False)
    monkeypatch.setattr(http, "post_stream", lambda *a, **k: openai_stream(
        "Pehli baat ye hai. Doosri baat ye hai. Teesri baat bhi hai."))
    ctx = make_ctx()
    voice = ctx.voice
    voice._played = []

    def speak(text, wait=True):
        voice.said.append(text)
        if len(voice.said) == 1:
            voice._played.append(text)
        elif len(voice.said) == 2:  # she talks over the second sentence
            voice.interrupted, voice._hushed, voice._cut = True, True, text

    voice.speak = speak
    voice.interrupted = False
    voice.reply_cut = lambda: (list(voice._played), voice._cut)
    from jarvis.skills import ai

    ai.ai(ctx, "explain something")
    last = ctx.state["ai_history"][-1]["content"]
    assert last.startswith("Pehli baat ye hai.") and "Doosri baat ye hai...." in last
    assert "[the user interrupted here]" in last and "Teesri" not in last


# ---------------------------------------------------------------- continuous conversation
class LoopVoice(FakeVoice):
    offline_wake = True

    def __init__(self, clock, answers):
        super().__init__(answers)
        self.clock = clock
        self.last_wake = False

    def listen(self, timeout=None, phrase_time_limit=None, wake=False):
        if wake:
            self.clock.advance(1)
            return ""
        self.clock.advance(4)  # she talks, it's transcribed
        return self.answers.pop(0) if self.answers else ""


@pytest.fixture
def clock(monkeypatch):
    from jarvis import assistant as loop

    c = Clock()
    monkeypatch.setattr(loop.time, "monotonic", c)
    monkeypatch.setattr(loop, "standby_tone", lambda: None)
    monkeypatch.setattr(loop, "beep", lambda: None)
    return c


def test_a_hundred_turns_without_the_wake_word(clock, monkeypatch):
    from jarvis import assistant as loop

    ticks = []
    monkeypatch.setattr(config, "TURN_TICK", True)
    monkeypatch.setattr(loop, "turn_tick", lambda voice=None: ticks.append(clock()))
    voice = LoopVoice(clock, ["what time is it"] * 100)
    bot = Assistant(voice, wake_enabled=True)
    handled = []
    for _ in range(100):
        handled.append(bot.listen_once())
        clock.advance(20)  # thinking for a while before the next thing: inside the 45 s window
    assert handled == ["time"] * 100
    assert len(ticks) == 99  # a "your turn" tick before every follow-up


def test_speech_started_inside_the_window_counts_even_if_it_ends_after(clock):
    voice = LoopVoice(clock, [])
    bot = Assistant(voice, wake_enabled=True)
    bot._last_reply = clock()
    clock.advance(config.FOLLOW_UP_SECONDS - 2)
    bot._listen_started = clock()
    clock.advance(6)  # a long sentence, then speech-to-text
    assert bot.step("what time is it") == "time"


def test_after_the_window_the_wake_word_is_needed_again(clock):
    bot = Assistant(LoopVoice(clock, []), wake_enabled=True)
    bot._last_reply = clock()
    clock.advance(config.FOLLOW_UP_SECONDS + 1)
    assert bot.needs_wake_word()
    assert bot.step("what time is it") is None


@pytest.mark.parametrize("start", ["chat mode on", "baat karte hain", "chalo baat karte hain", "let's chat"])
def test_chat_mode_on_off_and_timeout(clock, start):
    bot = Assistant(LoopVoice(clock, []), wake_enabled=True)
    assert handle(bot.ctx, start) == "conversation on"
    assert bot.status == Assistant.IN_CONVERSATION
    clock.advance(100)
    assert not bot.needs_wake_word() and bot.step("what time is it") == "time"
    assert bot.step("bas, bye") == "conversation" and not bot.conversation
    assert bot.status == Assistant.WAITING
    bot.start_conversation()
    clock.advance(config.CONVERSATION_SILENCE_SECONDS + 1)
    bot._notify_status()
    assert not bot.conversation and bot.status == Assistant.WAITING


def test_command_mode_is_still_the_default():
    assert config.CONVERSATION_MODE is False


def test_no_tick_after_an_interruption_or_when_she_is_already_talking(clock, monkeypatch):
    from jarvis import assistant as loop

    monkeypatch.setattr(config, "TURN_TICK", True)
    voice = LoopVoice(clock, ["what time is it"])
    voice.interrupted = True
    bot = Assistant(voice, wake_enabled=True)
    bot.listen_once()
    assert bot._tick_due is False
    played = []
    monkeypatch.setattr(loop.sys, "platform", "win32")

    class Busy:
        def pending(self):
            return 40  # she's already talking

        def flush(self):
            played.append("flush")

    loop.turn_tick(type("V", (), {"mic": Busy()})())
    assert played == []


# ---------------------------------------------------------------- the filler
def test_a_filler_after_1_2_seconds_for_a_slow_chat_reply(monkeypatch):
    from jarvis import persona, router

    monkeypatch.setattr(config, "ONE_SEC_AFTER", 0.05)
    monkeypatch.setattr(persona, "mode", lambda: persona.FRIEND)
    router.skill("slow answer", r"^slow answer$", category="general")(lambda ctx, c, m: time.sleep(0.3) or "Haan.")
    added = router.SKILLS.pop()
    router.SKILLS.insert(0, added)
    try:
        ctx = make_ctx()
        handle(ctx, "slow answer")
        assert persona.is_line("thinking", ctx.voice.said[0]) and ctx.voice.said[1] == "Haan."
    finally:
        router.SKILLS.remove(added)


def test_fillers_are_cached_and_come_after_1_2_seconds(monkeypatch):
    from jarvis import persona

    monkeypatch.setattr(persona, "mode", lambda: persona.FRIEND)
    cached = set(tts.common_phrases())
    assert {"Hmm...", "Acha..."} <= cached  # pre-generated: played instantly, no network wait
    source = open(config.__file__, encoding="utf-8").read()
    assert 'ONE_SEC_AFTER = _float("ONE_SEC_AFTER", 1.2)' in source


# ---------------------------------------------------------------- live findings (v1.3.2): the canceller's first
# seconds, quick resume after a false alarm, and talking while Jarvis is quiet
def test_processed_frames_remember_the_raw_mic_and_what_played():
    clock = Clock()
    reference = duplex.Reference(clock)
    reference.start(rng.normal(0, 3000, 16000 * 20).astype(np.int16))
    processor = duplex.Processor(reference, RecordingCanceller())
    loud = speech_frame()
    clock.advance(0.02)
    out = processor(loud)
    assert out == QUIET and out.raw == loud and len(out.far) == duplex.FRAME
    assert not processor.converged
    for _ in range(int(duplex.CONVERGE_SECONDS * 50)):
        clock.advance(0.02)
        processor(loud)
    assert processor.converged


def _echo_and_her(far, her_from, frames=300):
    out = []
    for i in range(frames):
        echo = far[i * 320:(i + 1) * 320].astype(np.float64) * 0.2
        hers = rng.normal(0, 9000, 320) if i >= her_from else 0
        out.append(np.clip(echo + hers, -32768, 32767).astype(np.int16).tobytes())
    return out


@pytest.mark.parametrize("converged, heard", [(False, True), (True, False)])
def test_while_the_canceller_adapts_the_raw_mic_is_checked(monkeypatch, converged, heard):
    """Live: WebRTC AEC3 mutes everything for its first seconds, the user too, so "ruk" in the first reply was lost.
    Until it has heard enough of Jarvis, the raw mic (with echo suppression) decides; after that, its output."""
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "low")
    clock = Clock()
    far = rng.normal(0, 5000, 16000 * 10).astype(np.int16)
    reference = duplex.Reference(clock)
    reference.start(far)
    processor = duplex.Processor(reference, RecordingCanceller())  # a canceller that mutes everything
    if converged:
        processor.talked = 10 ** 6

    class Mic(ScriptMic):
        def read(self):  # the mic reader thread: the watcher gets the processed frame
            return processor(super().read())

    voice = SpeakingVoice(heard="ruk", clock=clock)
    watcher = duplex.Watcher(voice, Mic(_echo_and_her(far, 150), clock), LevelDetector(), processor, clock=clock)
    watcher.start()
    deadline = time.monotonic() + 5
    while watcher.result is None and time.monotonic() < deadline:
        time.sleep(0.02)
    voice.speaking = False
    watcher.stop()
    assert (watcher.result is not None and watcher.result.kind == "stop") is heard


def test_quiet_right_after_the_pause_carries_on_at_once(monkeypatch):
    """Its own echo stops the moment it pauses: back to talking after the 300 ms check, not after a whole phrase
    and a transcription (live: false alarms held the reply for 2 to 6 s)."""
    clock = Clock()
    voice = SpeakingVoice(heard="", clock=clock)
    frames = [speech_frame() for _ in range(16)] + [QUIET] * 200
    watcher, _ = watch(voice, frames, "medium", monkeypatch, clock=clock)
    run_watch(watcher, voice)
    (pause, at), (resume, back) = voice.events[:2]
    assert (pause, resume) == ("pause", "resume")
    assert back - at <= duplex.PROBE_FRAMES * 0.02 + 0.001
    assert watcher.result is None and watcher.false_alarms == 1


def test_a_short_ruk_is_still_caught_after_carrying_on(monkeypatch):
    clock = Clock()
    voice = SpeakingVoice(heard="ruk", clock=clock)
    watcher, _ = watch(voice, [speech_frame() for _ in range(16)] + [QUIET] * 200, "medium", monkeypatch, clock=clock)
    run_watch(watcher, voice)
    assert [e[0] for e in voice.events][:3] == ["pause", "resume", "stop"]
    assert watcher.result.kind == "stop" and ("stop", True) in voice.events


def test_someone_still_talking_after_the_pause_is_heard_out_first(monkeypatch):
    clock = Clock()
    voice = SpeakingVoice(heard="chhota bata ke batao", clock=clock)
    frames = [speech_frame() for _ in range(60)] + [QUIET] * 200
    watcher, _ = watch(voice, frames, "medium", monkeypatch, clock=clock)
    run_watch(watcher, voice)
    kinds = [e[0] for e in voice.events]
    assert kinds[:2] == ["pause", "stop"] and "resume" not in kinds
    assert watcher.result.kind == "command" and len(watcher.result.frames) >= 60


@pytest.mark.parametrize("heard, kind", [("carbon dioxide", "echo"), ("ruk", "stop"), ("chhota bata", "command"),
                                         ("", "nothing"), ("glucose banta", "echo")])
def test_a_word_or_two_of_its_own_reply_is_echo(heard, kind):
    spoken = ["Phir Calvin cycle, jahan carbon dioxide se glucose banta hai."]
    assert duplex.classify(heard, spoken) == kind


class ThinkingVoice(SpeakingVoice):
    """Jarvis is working on the reply (or done with it) and not playing anything."""

    def __init__(self, heard, replying=True, clock=time.monotonic):
        super().__init__(heard=heard, clock=clock)
        self.speaking, self.replying = False, replying

    def reply_pending(self):
        return self.replying


def quiet_watch(voice, frames, monkeypatch, clock=None, hold=True):
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "low")
    mic = ScriptMic(frames, clock)
    processor = duplex.Processor(duplex.Reference(clock or time.monotonic))  # nothing playing
    return duplex.Watcher(voice, mic, LevelDetector(), processor, clock=clock or time.monotonic, hold=hold), mic


def test_ruk_while_it_is_thinking_cancels_the_reply(monkeypatch):
    """Live: "ruk" said while the answer was being prepared was lost, and the whole answer played."""
    voice = ThinkingVoice("ruk")
    watcher, _ = quiet_watch(voice, [QUIET] * 20 + [speech_frame() for _ in range(20)] + [QUIET] * 60, monkeypatch)
    watcher.start()
    deadline = time.monotonic() + 3
    while watcher.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    watcher.stop()
    assert watcher.result is not None and watcher.result.kind == "stop"
    assert [e[0] for e in voice.events][:2] == ["pause", "stop"] and ("stop", True) in voice.events


def test_a_new_command_while_it_is_thinking_replaces_the_reply(monkeypatch):
    voice = ThinkingVoice("chhota bata")
    watcher, _ = quiet_watch(voice, [speech_frame() for _ in range(40)] + [QUIET] * 60, monkeypatch)
    watcher.start()
    watcher.join(3)
    assert watcher.result.kind == "command" and watcher.result.text == "chhota bata"
    assert ("stop", True) in voice.events


def test_talking_after_the_reply_ended_is_just_the_next_command(monkeypatch):
    voice = ThinkingVoice("aur batao", replying=False)
    watcher, _ = quiet_watch(voice, [speech_frame() for _ in range(40)] + [QUIET] * 60, monkeypatch)
    watcher.start()
    watcher.join(3)
    assert watcher.result.kind == "command"
    assert not any(e[0] == "stop" for e in voice.events)  # nothing to cut off: not marked as an interruption


def test_noise_while_it_is_thinking_changes_nothing(monkeypatch):
    voice = ThinkingVoice("")
    watcher, mic = quiet_watch(voice, [speech_frame() for _ in range(20)] + [QUIET] * 300, monkeypatch)
    watcher.start()
    deadline = time.monotonic() + 3
    while mic.frames and time.monotonic() < deadline:
        time.sleep(0.01)
    assert watcher.is_alive()  # still watching the rest of the turn
    watcher.stop()
    assert watcher.result is None and [e[0] for e in voice.events] == ["pause", "resume"]


def test_without_hold_it_lets_go_once_quiet(monkeypatch):
    voice = ThinkingVoice("ruk")
    watcher, _ = quiet_watch(voice, [QUIET] * 300, monkeypatch, hold=False)
    watcher.start()
    watcher.join(3)
    assert not watcher.is_alive() and watcher.result is None


def test_stop_waits_for_a_sentence_being_heard(monkeypatch):
    """A skill's question: the answer is being recorded by the watcher when listen() takes over."""
    voice = ThinkingVoice("kal subah")
    slow = voice.transcribe

    def transcribe(pcm):
        time.sleep(1.2)
        return slow(pcm)

    voice.transcribe = transcribe
    watcher, _ = quiet_watch(voice, [speech_frame() for _ in range(20)] + [QUIET] * 60, monkeypatch)
    watcher.start()
    deadline = time.monotonic() + 3
    while not watcher.capturing and time.monotonic() < deadline:
        time.sleep(0.005)
    watcher.stop(timeout=0.1)
    assert not watcher.is_alive() and watcher.result.text == "kal subah"


def test_the_long_action_stop_listener_keeps_the_mic(monkeypatch):
    from jarvis import stop_listener

    voice = ThinkingVoice("ruk")
    watcher, mic = quiet_watch(voice, [speech_frame() for _ in range(40)], monkeypatch)
    stop_listener.ACTIVE.set()
    try:
        watcher.start()
        time.sleep(0.2)
        assert mic.read_count == 0
    finally:
        stop_listener.ACTIVE.clear()
        watcher.stop()


def test_the_voice_watches_the_whole_turn():
    v = make_listening_voice()
    v._playing, v._watcher, v._watched, v.text_mode = threading.Event(), None, False, False
    v._busy = lambda: False
    v.duplex = duplex.Processor(duplex.Reference())
    assert not v.reply_pending()
    v.begin_reply()
    try:
        assert v.reply_pending() and v._watcher is not None and v._watcher.hold
    finally:
        v.end_reply()
        v._release_watcher()
    assert not v.reply_pending()


def test_the_assistant_opens_and_closes_the_turn():
    calls = []
    voice = FakeVoice()
    voice.begin_reply = lambda: calls.append("begin")
    voice.end_reply = lambda: calls.append("end")
    bot = Assistant(voice, wake_enabled=False)
    bot.step("what time is it")
    assert calls == ["begin", "end"]


def test_closing_turns_echo_processing_off_first():
    v = make_listening_voice()
    v._watcher, v._thread, v._tts_ok = None, None, False
    v.duplex = duplex.Processor(duplex.Reference())
    v.mic.processor = v.duplex
    v.mic.close = lambda: None
    v.close()
    assert v.mic.processor is None and not v.duplex.enabled


def test_what_was_said_while_the_last_phrase_was_transcribed_is_kept():
    """Live: a noise was being transcribed when "accha, aur kitne baje hain" started; the next listen flushed the
    mic and lost "accha, aur". Only Jarvis's own voice is thrown away."""
    v = make_listening_voice()
    v._spoke, v._watched = False, False
    v.listen()
    assert v.mic.flushes == 0


# ---------------------------------------------------------------- her usual level: other people in the room
def phrase(level, frames=40):
    return b"".join(speech_frame(level) for _ in range(frames))


def known_level(level=3000, path=None):
    voice_level = duplex.VoiceLevel(path)
    for _ in range(duplex.LEVEL_SAMPLES):
        voice_level.learn(phrase(level), LevelDetector.threshold)
    return voice_level


def test_her_level_is_learned_from_a_few_phrases(tmp_path):
    level = duplex.VoiceLevel(tmp_path / "voice_level.json")
    level.learn(phrase(3000), 800)
    level.learn(phrase(3000, frames=5), 800)  # 100 ms: too short to go by
    assert level.level_db is None  # not enough yet: the gate stays open
    assert level.near([200.0], 10.0)
    for _ in range(2):
        level.learn(phrase(3000), 800)
    assert 66 < level.level_db < 71  # ~3000 rms
    assert level.near([2500.0], 10.0) and not level.near([600.0], 10.0)  # 14 dB quieter: someone across the room
    again = duplex.VoiceLevel(tmp_path / "voice_level.json")  # kept for the next start
    assert again.level_db == pytest.approx(level.level_db, abs=0.2)


def test_someone_across_the_room_does_not_interrupt(monkeypatch):
    """Live: people talking in the room cut Jarvis off and their words became commands."""
    voice = SpeakingVoice(heard="mummy ke saath gaye the")
    voice.voice_level = known_level(6000)
    frames = [QUIET] * 5 + [speech_frame(1300) for _ in range(60)] + [QUIET] * 50  # ~13 dB quieter than her
    watcher, _ = watch(voice, frames, "low", monkeypatch)
    watcher.start()
    time.sleep(0.6)
    voice.speaking = False
    watcher.stop()
    assert not any(kind == "pause" for kind, _ in voice.events) and watcher.result is None


def test_she_still_interrupts_at_her_usual_level(monkeypatch):
    voice = SpeakingVoice(heard="ruk")
    voice.voice_level = known_level(3000)
    watcher, _ = watch(voice, [QUIET] * 5 + [speech_frame(2500) for _ in range(30)] + [QUIET] * 50, "low", monkeypatch)
    run_watch(watcher, voice)
    assert watcher.result is not None and watcher.result.kind == "stop"


def test_a_distant_voice_while_it_thinks_is_ignored_too(monkeypatch):
    voice = ThinkingVoice("unke bacche lekar gaye the")
    voice.voice_level = known_level(6000)
    watcher, mic = quiet_watch(voice, [speech_frame(1300) for _ in range(40)] + [QUIET] * 100, monkeypatch)
    watcher.start()
    deadline = time.monotonic() + 3
    while mic.frames and time.monotonic() < deadline:
        time.sleep(0.01)
    watcher.stop()
    assert watcher.result is None and voice.events == []


def test_the_level_is_learned_only_after_the_wake_word(tmp_path):
    v = make_listening_voice()
    v.voice_level = duplex.VoiceLevel(tmp_path / "level.json")
    v.mic = ScriptMic(frames_of(("speech", 600), ("quiet", 1500)) * 4)
    v.listen()  # follow-up: could be anyone in the room
    assert len(v.voice_level._levels) == 0
    v._wait_for_wake = lambda: True
    v.listen(wake=True)
    assert len(v.voice_level._levels) == 1


def test_a_distant_voice_in_the_follow_up_window_is_not_a_command(tmp_path):
    def far_phrase():
        return [speech_frame(1300) for _ in range(30)] + [QUIET] * 75

    v = make_listening_voice("pachra kahan rakhi hai")
    v.voice_level = known_level(6000)
    v.mic = ScriptMic(far_phrase())
    assert v.listen() == "" and v.stt.calls == []  # nothing even sent for transcription
    v.mic = ScriptMic(far_phrase())
    v._cancel_wait.set()  # the hotkey: whoever it is, they asked
    assert v.listen() == "pachra kahan rakhi hai"


# ---------------------------------------------------------------- short stop words and the echo floor
def test_a_single_short_ruk_interrupts_on_low(monkeypatch):
    """Live: a spoken "ruk" holds only 200-280 ms of speech; the old 400 ms rule never caught it."""
    voice = SpeakingVoice(heard="ruk")
    watcher, _ = watch(voice, [QUIET] * 5 + [speech_frame() for _ in range(13)] + [QUIET] * 80, "low", monkeypatch)
    run_watch(watcher, voice)
    assert watcher.result is not None and watcher.result.kind == "stop"


def test_a_short_ruk_while_it_waits_for_its_voice(monkeypatch):
    """Live: "ruk" said while the neural voice was timing out was lost (300 ms were needed while quiet)."""
    voice = ThinkingVoice("ruk")
    watcher, _ = quiet_watch(voice, [QUIET] * 5 + [speech_frame() for _ in range(11)] + [QUIET] * 80, monkeypatch)
    watcher.start()
    watcher.join(3)
    assert watcher.result is not None and watcher.result.kind == "stop"


class PassCanceller:
    name = "pass"

    def process(self, frame, far):
        return frame


def converged_watch(frames, heard, monkeypatch):
    monkeypatch.setattr(config, "BARGE_IN_SENSITIVITY", "medium")
    reference = duplex.Reference()
    reference.start(np.full(16000 * 30, 3000, dtype=np.int16))
    processor = duplex.Processor(reference, PassCanceller())
    processor.talked = 10 ** 6
    mic = ScriptMic([processor(f) for f in frames])
    voice = SpeakingVoice(heard=heard)
    return duplex.Watcher(voice, mic, LevelDetector(), processor), voice


def test_what_the_canceller_leaves_of_its_echo_does_not_interrupt(monkeypatch):
    """Live replay: the canceller's leftovers (well under the user's voice) still passed the speech detector."""
    residue = [speech_frame(900) for _ in range(300)]  # above the detector's threshold, steady: the echo floor
    watcher, voice = converged_watch(residue, "carbon dioxide", monkeypatch)
    watcher.start()
    time.sleep(1.0)
    voice.speaking = False
    watcher.stop()
    assert not any(kind == "pause" for kind, _ in voice.events)


def test_her_voice_over_the_leftovers_still_interrupts(monkeypatch):
    frames = [speech_frame(900) for _ in range(60)] + [speech_frame(4000) for _ in range(14)] + [QUIET] * 80
    watcher, voice = converged_watch(frames, "ruk", monkeypatch)
    run_watch(watcher, voice)
    assert watcher.result is not None and watcher.result.kind == "stop"


def test_no_interruption_before_the_echo_floor_is_measured():
    floor = duplex.EchoFloor()
    for _ in range(duplex.FLOOR_MIN_FRAMES - 1):
        floor.learn(100.0)
    assert not floor.above(10000.0, 2.0)
    floor.learn(100.0)
    assert floor.above(10000.0, 2.0) and not floor.above(150.0, 2.0)


def test_endless_sound_without_words_lets_the_reply_carry_on(monkeypatch):
    """Live: chatter in the room after a pause held the reply for 7 s until it stopped. After 2 s without words it
    carries on."""
    voice = SpeakingVoice(heard="")
    watcher, mic = watch(voice, [speech_frame() for _ in range(750)] + [QUIET] * 50, "medium", monkeypatch)
    run_watch(watcher, voice)
    assert [e[0] for e in voice.events][:2] == ["pause", "resume"]
    assert watcher.result is None and watcher.false_alarms == 1
    assert mic.read_count >= duplex.EARLY_CHECK_FRAMES  # (it kept reading: the backoff ignores the rest)


def test_a_long_interruption_with_words_is_heard_to_the_end(monkeypatch):
    voice = SpeakingVoice(heard="nahi yaar, kal ka mausam batao aur parso ka bhi")
    watcher, _ = watch(voice, [speech_frame() for _ in range(200)] + [QUIET] * 60, "medium", monkeypatch)
    run_watch(watcher, voice, seconds=5)
    assert watcher.result is not None and watcher.result.kind == "command"
    assert len(watcher.result.frames) >= 200


def test_chatter_pauses_once_then_ruk_after_it_still_works(monkeypatch):
    clock = Clock()
    voice = SpeakingVoice(heard=["", "ruk"], clock=clock)
    frames = [speech_frame() for _ in range(250)] + [QUIET] * 30 + [speech_frame() for _ in range(13)] + [QUIET] * 80
    watcher, _ = watch(voice, frames, "medium", monkeypatch, clock=clock)
    watcher.start()
    deadline = time.monotonic() + 5
    while watcher.result is None and time.monotonic() < deadline:
        time.sleep(0.01)
    voice.speaking = False
    watcher.stop()
    kinds = [e[0] for e in voice.events]
    assert kinds.count("pause") == 2 and kinds[:2] == ["pause", "resume"]  # one for the chatter, one for "ruk"
    assert watcher.result is not None and watcher.result.kind == "stop"


class LanguageSTT:
    def __init__(self, by_language):
        self.by_language, self.calls = by_language, []

    def transcribe(self, pcm, language):
        self.calls.append(language)
        return self.by_language.get(language, "")


@pytest.mark.parametrize("hindi, expected", [("रुको", "रुको"), ("बस करो", "बस करो"), ("फोटोसिंथेसिस होता है", ""),
                                             ("", "")])
def test_a_lone_hindi_stop_word_gets_a_second_try(hindi, expected):
    """Live: a lone "ruk" came back empty from English recognition. Hindi is asked too, but only a stop word counts
    (anything else could be Jarvis's own voice in Devanagari)."""
    v = make_listening_voice()
    v.stt = LanguageSTT({"hi-IN": hindi})
    v.language = "en-IN"
    assert v.transcribe(b"\x00\x00" * 8000) == expected
    assert v.stt.calls == ["en-IN", "hi-IN"]
    if expected:
        assert duplex.classify(expected, ["Photosynthesis do stages mein hota hai."]) == "stop"


def test_words_in_english_need_no_second_try():
    v = make_listening_voice()
    v.stt = LanguageSTT({"en-IN": "chhota bata"})
    v.language = "en-IN"
    assert v.transcribe(b"\x00\x00" * 8000) == "chhota bata" and v.stt.calls == ["en-IN"]


def test_a_bit_of_its_own_voice_before_ruk_is_still_a_stop():
    spoken = ["Phir Calvin cycle, jahan carbon dioxide se glucose banta hai."]
    assert duplex.classify("glucose banta ruk", spoken) == "stop"
    assert duplex.classify("glucose chhota bata", spoken) == "command"


def test_until_the_canceller_adapts_the_raw_mic_is_transcribed():
    """Live: the "ruk" sent for transcription was the canceller's muted output (loudest frame 462)."""
    reference = duplex.Reference()
    reference.start(np.full(16000 * 30, 3000, dtype=np.int16))

    class Muting:
        name = "mute"

        def process(self, frame, far):
            return bytes(len(frame))

    processor = duplex.Processor(reference, Muting())
    loud = speech_frame(5000)
    frames = [processor(QUIET) for _ in range(40)] + [processor(loud) for _ in range(10)]
    watcher = duplex.Watcher(SpeakingVoice(), ScriptMic([]), LevelDetector(), processor)
    hit = duplex.Interruption(frames, 0.0)
    pcm = watcher._pcm(hit)
    assert len(pcm) == duplex.RAW_PREROLL_FRAMES * FB and pcm.endswith(loud)  # raw, only the last 600 ms
    processor.talked = 10 ** 6  # adapted: its output is clean enough
    assert watcher._pcm(hit) == b"".join(frames) and not watcher._pcm(hit).endswith(loud)


def test_google_gets_at_least_3_5_s_of_audio():
    from jarvis import stt

    class Recognizer:
        def recognize_google(self, audio, language):
            self.length = len(audio.get_raw_data())
            return "ruk"

    google = stt.GoogleSTT.__new__(stt.GoogleSTT)
    import speech_recognition

    google._sr, google.recognizer = speech_recognition, Recognizer()
    assert google.transcribe(b"\x01\x00" * 8000) == "ruk"
    assert google.recognizer.length >= int(stt.GOOGLE_MIN_SECONDS * 16000) * 2
    google.transcribe(b"\x01\x00" * 16000 * 5)
    assert google.recognizer.length == 16000 * 5 * 2  # long enough: untouched


def test_its_own_ruk_filler_coming_back_is_not_a_stop():
    spoken = ["Ruk, online dekhta hoon"]
    assert duplex.classify("ruk", spoken) == "echo"
    assert duplex.classify("dekhta ruk", spoken) == "echo"
    assert duplex.classify("ruk", ["Photosynthesis do stages mein hota hai."]) == "stop"


def test_words_it_just_said_still_count_when_she_kept_talking(monkeypatch):
    """Live: "chhota bata" was thrown away as echo because the reply had just said "chota" and "bata". The voice
    was paused and the speech went on: that's a person."""
    voice = SpeakingVoice(heard="chhota bata", spoken=["Main tujhe chota sa example deke bata deta hoon."])
    watcher, _ = watch(voice, [speech_frame() for _ in range(40)] + [QUIET] * 60, "medium", monkeypatch)
    run_watch(watcher, voice)
    assert watcher.result is not None and watcher.result.kind == "command"
    assert duplex.classify("chhota bata", voice.spoken) == "echo"  # (heard only while it talked: could be its echo)
