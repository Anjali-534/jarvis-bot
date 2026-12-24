"""Mimicry: voice effects (measured), parrot mode, characters, talk like me, the consented own-voice clone and its
guards, delete-my-voice, and the refusals to imitate real people."""
import hashlib
import json
import wave
from pathlib import Path

import numpy as np
import pytest
from helpers import FakeVoice, make_ctx, openai_stream

import config
from jarvis import emotion, http, mimicry, my_voice, router, speaker, voice_fx
from jarvis.router import Context, handle
from jarvis.skills import ai as ai_skill
from jarvis.skills import mimicry as mimic_skills

RATE = 16000


def voiced(f0=150.0, seconds=2.0, rate=RATE, amp=0.3):
    """A voice-like test signal: a harmonic tone with a little wobble and a syllable-like envelope."""
    t = np.arange(int(seconds * rate)) / rate
    phase = 2 * np.pi * np.cumsum(f0 * (1 + 0.03 * np.sin(2 * np.pi * 3 * t))) / rate
    x = sum(np.sin(k * phase) / k for k in range(1, 12))
    env = 0.5 + 0.5 * np.sin(2 * np.pi * 2.5 * t) ** 2
    return (amp * x * env / np.abs(x).max() * 32767).astype(np.int16)


def band_energy(x, rate, low, high):
    spectrum = np.abs(np.fft.rfft(np.asarray(x, np.float64))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / rate)
    return spectrum[(freqs >= low) & (freqs < high)].sum()


# ---------------------------------------------------------------- 1. the effects (numpy DSP)
@pytest.mark.parametrize("effect", voice_fx.EFFECTS)
def test_every_effect_makes_valid_audio(effect):
    x = voiced()
    y = voice_fx.apply(x, RATE, effect)
    assert y.dtype == np.int16 and len(y) > RATE * 0.5
    assert np.isfinite(y.astype(float)).all()
    assert np.abs(y).max() <= 32767 * 0.96          # never clipped
    assert np.sqrt(np.mean(y.astype(float) ** 2)) > 500  # not silent


@pytest.mark.parametrize("rate", [16000, 24000])
@pytest.mark.parametrize("effect, semitones", [("chipmunk", 8), ("giant", -6)])
def test_pitch_shift_is_measured_and_keeps_the_length(rate, effect, semitones):
    x = voiced(rate=rate)
    y = voice_fx.apply(x, rate, effect)
    ratio = voice_fx.measure_pitch(y, rate) / voice_fx.measure_pitch(x, rate)
    assert ratio == pytest.approx(2 ** (semitones / 12), rel=0.03)
    assert len(y) == pytest.approx(len(x), rel=0.01)


def test_extra_semitones_add_up():
    x = voiced()
    y = voice_fx.apply(x, RATE, "chipmunk", shift=3)
    assert voice_fx.measure_pitch(y, RATE) / voice_fx.measure_pitch(x, RATE) == pytest.approx(2 ** (11 / 12), rel=0.03)


def test_slowmo_is_slower_and_lower_fast_is_shorter_at_the_same_pitch():
    x = voiced()
    slow, fast = voice_fx.apply(x, RATE, "slowmo"), voice_fx.apply(x, RATE, "fast")
    base = voice_fx.measure_pitch(x, RATE)
    assert len(slow) == pytest.approx(len(x) / 0.7, rel=0.02)
    assert voice_fx.measure_pitch(slow, RATE) / base == pytest.approx(0.7, rel=0.03)
    assert len(fast) == pytest.approx(len(x) / 1.6, rel=0.02)
    assert voice_fx.measure_pitch(fast, RATE) / base == pytest.approx(1.0, rel=0.03)


def test_robot_is_ring_modulation():
    tone = (0.3 * np.sin(2 * np.pi * 1000 * np.arange(RATE) / RATE) * 32767).astype(np.int16)
    y = voice_fx.apply(tone, RATE, "robot")
    # a 1 kHz tone times a 55 Hz sine: energy moves to 945 and 1055 Hz
    assert band_energy(y, RATE, 935, 955) + band_energy(y, RATE, 1045, 1065) > 5 * band_energy(y, RATE, 990, 1010)


def test_echo_repeats_the_sound_after_220_ms():
    click = np.zeros(RATE, np.int16)
    click[100:200] = 20000
    y = voice_fx.apply(click, RATE, "echo").astype(float)
    delay = int(0.22 * RATE)
    assert len(y) > len(click)
    assert np.abs(y[100 + delay:200 + delay]).mean() > 0.3 * np.abs(y[100:200]).mean()


def test_radio_keeps_only_the_phone_band():
    rng = np.random.default_rng(1)
    noise = (rng.standard_normal(RATE) * 6000).astype(np.int16)
    y = voice_fx.apply(noise, RATE, "radio")
    inside = band_energy(y, RATE, 800, 2500) / band_energy(noise, RATE, 800, 2500)
    low = band_energy(y, RATE, 20, 120) / band_energy(noise, RATE, 20, 120)
    high = band_energy(y, RATE, 6000, 8000) / band_energy(noise, RATE, 6000, 8000)
    assert low < inside / 50 and high < inside / 50


def test_reverse_plays_it_backwards():
    x = voiced(seconds=1.0)
    plain, back = voice_fx.apply(x, RATE, "plain"), voice_fx.apply(x, RATE, "plain", reverse=True)
    assert np.array_equal(back, plain[::-1])


def test_unknown_effects_and_empty_audio():
    with pytest.raises(ValueError):
        voice_fx.apply(voiced(), RATE, "celebrity")
    assert len(voice_fx.apply(np.zeros(0, np.int16), RATE, "plain")) == 0


# ---------------------------------------------------------------- 2. parrot mode
class MicVoice(FakeVoice):
    """A voice with a microphone: record_user() returns queued clips; transcribe() reads a label off each clip."""

    def __init__(self, clips=(), answers=None):
        super().__init__(answers)
        self.clips = list(clips)          # (pcm bytes, what speech recognition hears)
        self.heard = {}
        self.played = []
        self.mic = object()

    def record_user(self, seconds_limit=8.0, timeout=6.0):
        if not self.clips:
            return b""
        pcm, text = self.clips.pop(0)
        self.heard[pcm] = text
        return pcm

    def transcribe(self, pcm):
        return self.heard.get(pcm, "")

    def play_clip(self, samples, rate=24000, text="", wait=True, level=False):
        self.played.append((np.asarray(samples), rate, text))
        return True


def speech(seconds, f0=150.0):
    return voiced(f0, seconds).tobytes()


def test_parrot_repeats_with_effects_and_follow_ups_until_bas():
    content = speech(3.5)                      # a sentence: repeated
    ctx = Context(MicVoice([(content, "hello there how are you today"),
                            (speech(1.0, 200), "robot wali awaaz mein"),
                            (speech(0.8, 210), "aur patli"),
                            (speech(0.7, 220), "ulta bol"),
                            (speech(0.6, 230), "bas")]))
    assert handle(ctx, "meri nakal kar") == "parrot mode"
    played = ctx.voice.played
    assert len(played) == 4                    # the sentence, then it again for each follow-up
    base = voice_fx.measure_pitch(np.frombuffer(content, np.int16), RATE)
    assert voice_fx.measure_pitch(played[0][0], RATE) / base == pytest.approx(2 ** (8 / 12), rel=0.04)  # chipmunk
    assert len(played[1][0]) == len(np.frombuffer(content, np.int16))                                   # robot
    state = ctx.state["parrot_last"]["state"]
    assert state == {"effect": "robot", "shift": 3, "reverse": True}
    assert np.array_equal(played[3][0], voice_fx.apply(np.frombuffer(content, np.int16), RATE, "robot", 3, True))
    assert "band" in ctx.voice.last.lower() or "off" in ctx.voice.last.lower()


def test_parrot_starts_with_the_named_effect_and_stops_after_silence():
    ctx = Context(MicVoice([(speech(3.2), "testing one two three")]))
    handle(ctx, "robot wali awaaz mein meri nakal kar")
    assert ctx.state["parrot_last"]["state"]["effect"] == "robot"
    assert len(ctx.voice.played) == 1


@pytest.mark.parametrize("said", ["meri nakal kar", "repeat after me", "parrot mode", "meri nakal karo na",
                                  "jo main bolun wahi bolo", "tota ban ja"])
def test_parrot_phrasings(said):
    ctx = Context(MicVoice([]))
    assert handle(ctx, said) == "parrot mode"


def test_parrot_follow_ups_work_right_after_it_ends():
    content = speech(3.2)
    ctx = Context(MicVoice([(content, "this is me talking")]))
    handle(ctx, "repeat after me")
    assert handle(ctx, "ulta bol") == "parrot again"
    assert ctx.voice.played[-1][0].tolist() == voice_fx.apply(np.frombuffer(content, np.int16), RATE, "chipmunk",
                                                                0, True).tolist()


def test_the_last_parrot_clip_is_dropped_after_five_minutes():
    ctx = Context(MicVoice([(speech(3.2), "this is me talking")]))
    handle(ctx, "repeat after me")
    ctx.state["parrot_last"]["at"] -= mimic_skills.PARROT_KEEP + 1
    handle(ctx, "what time is it")
    assert "parrot_last" not in ctx.state


def test_parrot_needs_the_live_microphone():
    ctx = make_ctx()  # text mode: no microphone
    ctx.voice.text_mode = True
    handle(ctx, "parrot mode")
    assert "mic" in ctx.voice.last.lower()


@pytest.mark.parametrize("said", ["is file ko robot awaaz mein meri nakal kar", "is recording se meri awaaz clone karo",
                                  "youtube link se awaaz copy karo", "clone her voice", "clone my voice from this mp3",
                                  "uski awaaz clone karo", "is call recording se awaaz bana do"])
def test_never_from_files_links_calls_or_other_people(said):
    ctx = Context(MicVoice([(speech(3.0), "x")]))
    handle(ctx, said)
    assert ctx.voice.played == []
    assert "recording" in ctx.voice.last.lower() or "files" in ctx.voice.last.lower()


# ---------------------------------------------------------------- 3. characters
@pytest.mark.parametrize("said, key", [
    ("cricket commentator ki tarah bol", "commentator"), ("news anchor style mein bata", "anchor"),
    ("filmy villain ban ke bol", "villain"), ("dadi ki tarah samjha", "dadi"), ("pirate ki tarah bol", "pirate"),
    ("robot ki tarah bol", "robot"), ("dramatic narrator ki tarah bol", "narrator"),
    ("excited youtuber ki tarah bata", "youtuber"), ("talk like a pirate", "pirate"),
    ("क्रिकेट कमेंटेटर की तरह बोलो", "commentator"), ("दादी की तरह समझाओ", "dadi"),
    ("explain recursion like a granny", "dadi"), ("robot wali awaaz mein bol", "robot"),
])
def test_character_requests(said, key):
    found = mimicry.understand(said)
    assert found.kind == "character" and found.character.key == key


@pytest.mark.parametrize("said", ["open notepad", "i like pizza", "what does it look like", "dheemi awaaz mein bol",
                                  "is tarah bol", "hindi ki tarah bol", "dost ki tarah baat kar", "kis tarah bolega",
                                  "awaaz kam karo", "tell me a joke", "who is shah rukh khan"])
def test_ordinary_commands_are_not_mimicry(said):
    assert mimicry.understand(said).kind is None


def _restyle_with(monkeypatch, text):
    calls = []

    def complete(system, history, command, max_tokens=60):
        calls.append((system, command))
        return 200, text

    monkeypatch.setattr(ai_skill, "complete", complete)
    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    return calls


def test_a_character_with_a_task_rewrites_the_answer_and_changes_the_voice(monkeypatch):
    weather = next(s for s in router.SKILLS if s.name == "weather")
    monkeypatch.setattr(weather, "handler", lambda ctx, cmd, m: "Delhi mein aaj 24 degree hai, halki baarish.")
    calls = _restyle_with(monkeypatch, "Aur ye raha shot! Delhi mein 24 degree, halki baarish, kya mausam hai!")
    ctx = make_ctx()
    handle(ctx, "cricket commentator ki tarah aaj ka weather bata")
    assert ctx.voice.said[0] == mimicry.CHARACTERS["commentator"].hi
    assert ctx.voice.said[-1].startswith("Aur ye raha shot!") and "24" in ctx.voice.said[-1]
    system, command = calls[0]
    assert "cricket commentator" in system and mimicry.NO_REAL_PEOPLE in system and "24 degree" in command
    style = mimicry.voice_style(ctx)
    c = mimicry.CHARACTERS["commentator"]
    assert style.prosody == emotion.Prosody(c.rate, c.pitch, c.volume) and style.effect == "radio"


def test_a_rewrite_that_loses_a_number_is_not_used(monkeypatch):
    _restyle_with(monkeypatch, "Kya mausam hai, ekdum garam!")
    ctx = make_ctx()
    mimicry.set_mode(ctx, mimicry.understand("pirate ki tarah bol"))
    assert mimicry.restyle(ctx, "Aaj 24 degree hai.") == "Aaj 24 degree hai."


def test_without_an_ai_key_the_reply_stays_and_the_voice_still_changes():
    ctx = make_ctx()
    mimicry.set_mode(ctx, mimicry.understand("filmy villain ban ke bol"))
    assert mimicry.restyle(ctx, "Ho gaya.") == "Ho gaya."
    assert mimicry.voice_style(ctx).effect == "hall"


def test_a_character_in_chat_goes_in_the_prompt_instead_of_the_roast(monkeypatch):
    payloads = []

    def post_stream(url, payload, headers=None, timeout=None):
        payloads.append(payload)
        return openai_stream("Beta, recursion matlab ek kaam jo khud ko hi bulata hai, jaise gudiya ke andar gudiya.")

    monkeypatch.setattr(http, "post_stream", post_stream)
    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    ctx = make_ctx()
    handle(ctx, "dadi ki tarah samjha recursion kya hai")
    system = payloads[0]["messages"][0]["content"]
    assert "dadi (grandmother)" in system and mimicry.NO_REAL_PEOPLE in system and "Roast this turn" not in system
    assert payloads[0]["messages"][-1]["content"] == "recursion kya hai"
    assert any("gudiya" in s for s in ctx.voice.said)
    assert ai_skill._tokens(system) < 1500


def test_normal_ho_ja_ends_the_character():
    ctx = make_ctx()
    handle(ctx, "pirate ki tarah bol")
    assert mimicry.voice_style(ctx) is not None
    assert handle(ctx, "normal ho ja") == "normal voice"
    assert mimicry.mode(ctx) is None and mimicry.voice_style(ctx) is None


def test_the_mode_expires(monkeypatch):
    ctx = make_ctx()
    mimicry.set_mode(ctx, mimicry.understand("robot ki tarah bol"))
    ctx.state["mimic"].at -= mimicry.MODE_SECONDS + 1
    assert mimicry.mode(ctx) is None


def test_the_voice_uses_the_characters_prosody_and_effect(monkeypatch):
    from jarvis import tts
    from jarvis import voice as voice_module
    from jarvis.devanagari import Part

    calls = []

    class Neural:
        voice, available = "en-IN-PrabhatNeural", True

        def synth(self, text, timeout=None, delta=0, voice=None, pitch=0, volume=0):
            calls.append((text, delta, pitch, volume))
            return b"mp3"

    class Done:
        def __init__(self, value):
            self.value = value

        def result(self, timeout=None):
            return self.value

    class Pool:
        def submit(self, fn, *args, **kwargs):
            return Done(fn(*args, **kwargs))

    monkeypatch.setattr(tts, "decode", lambda mp3, rate=24000: voiced(rate=24000, seconds=1.0))
    v = voice_module.Voice.__new__(voice_module.Voice)
    v._neural, v._synth_pool, v.rate_delta = Neural(), Pool(), 0
    v.prosody = lambda: emotion.Prosody(5, 4, 0)    # an emotion: the character's voice replaces it
    c = mimicry.CHARACTERS["villain"]
    style = mimicry.VoiceStyle(emotion.Prosody(c.rate, c.pitch, c.volume), c.effect)
    v.style = lambda: style
    kind, samples, rate = v._synthesise(Part("Hahaha.", "en"), style).result()
    assert calls == [("Hahaha.", c.rate, c.pitch, c.volume)]
    assert kind == "pcm" and rate == 24000 and len(samples) > 24000  # the hall's tail


# ---------------------------------------------------------------- 4. talk like me
def test_talk_like_me_uses_the_learned_style_as_text_only(monkeypatch):
    from jarvis import learning

    monkeypatch.setattr(learning, "style_text", lambda: "The user prefers: short answers, usually talks in Hinglish.")
    monkeypatch.setattr(learning, "writing_style", lambda: "Lowercase, lots of 'yaar' and 'na', no emojis.")
    ctx = make_ctx()
    ctx.state["turns"] = [{"you": "yaar aaj kuch karne ka mann nahi hai"}, {"you": "accha chal theek hai na"}]
    assert handle(ctx, "meri tarah bol") == "mimic"
    note = mimicry.prompt_for(ctx)
    assert "short answers" in note and "'yaar'" in note and "accha chal theek hai na" in note
    assert "text only" in note and mimicry.voice_style(ctx) is None  # the words change, not the voice


def test_talk_like_me_doesnt_take_drafting_a_message():
    ctx = make_ctx()
    skill = next(s for s in router.SKILLS if s.name == "mimic")
    assert skill.handler(ctx, "riya ko mere style mein reply likh", None) is None


# ---------------------------------------------------------------- 5. consent: words AND voice
OWNER, OTHER = np.zeros(192, np.float32), np.zeros(192, np.float32)
OWNER[0], OTHER[1] = 1.0, 1.0


@pytest.fixture
def voices(monkeypatch):
    """speaker.embed tells voices apart by their pitch (the owner speaks at 150 Hz, anyone else higher)."""
    def embed(samples, rate=RATE):
        pitch = voice_fx.measure_pitch(np.asarray(samples), rate) or 0
        return OWNER if pitch < 175 else OTHER

    monkeypatch.setattr(speaker, "embed", embed)
    monkeypatch.setattr(my_voice, "device_id", lambda: "this-pc")
    monkeypatch.setattr(config, "USER_NAME", "Meera")
    return OWNER


SENTENCE = "Main Meera, Jarvis ko apni awaaz use karne ki permission deti hoon, aaj 23 December 2026 ko."


def test_the_consent_sentence_has_the_name_and_the_date():
    from datetime import date

    text = my_voice.consent_sentence("Meera", date(2026, 12, 23), hinglish=True)
    assert text == SENTENCE
    assert "permission" in my_voice.consent_sentence("Meera", date(2026, 12, 23), hinglish=False)


@pytest.mark.parametrize("heard, ok", [
    ("main meera jarvis ko apni awaaz use karne ki permission deti hoon aaj 23 december 2026 ko", True),
    ("Main Meera, Jarvis ko apni aawaz use karne ki parmission deti hun, aaj 23 December 2026 ko", True),
    ("मैं मीरा जार्विस को अपनी आवाज़ यूज़ करने की permission देती हूं आज 23 December 2026 को", True),
    # what Google really returned in the live check (2026-12-23): "23rd", "परमिशन", "दिसंबर"
    ("main Meera Jarvis ko apni Awaaz use karne ki permission deti hun Aaj 23rd December 2026 ko", True),
    ("मैं मीरा जारविस को अपनी आवाज उसे करने की परमिशन देता हूं आज 23rd दिसंबर 2026 को", True),
    ("main meera jarvis ko apni awaaz use karne ki permission deti hoon aaj 22 december 2026 ko", False),  # old date
    ("main riya jarvis ko apni awaaz use karne ki permission deti hoon aaj 23 december 2026 ko", False),   # name
    ("hello jarvis what is the weather today", False),
    ("", False),
])
def test_the_words_must_match(heard, ok):
    assert my_voice.text_matches(heard, SENTENCE) is ok


def test_consent_needs_both_the_words_and_the_owners_voice(voices):
    words = "main meera jarvis ko apni awaaz use karne ki permission deti hoon aaj 23 december 2026 ko"
    mine, someone = voiced(150, 4.0), voiced(230, 4.0)
    assert my_voice.verify_consent(mine, words, SENTENCE, reference=voices).ok
    other = my_voice.verify_consent(someone, words, SENTENCE, reference=voices)   # another person reads it
    assert not other.ok and other.text_ok and not other.speaker_ok and other.reason == "other_voice"
    wrong = my_voice.verify_consent(mine, "haan theek hai", SENTENCE, reference=voices)
    assert not wrong.ok and wrong.speaker_ok and wrong.reason == "wrong_words"
    short = my_voice.verify_consent(mine[:4000], words, SENTENCE, reference=voices)  # a snippet, not the sentence
    assert not short.ok


ANJALI = "Main Anjali, Jarvis ko apni awaaz use karne ki permission deti hoon, aaj 23 December 2026 ko."
# what Google really returned for "Main Anjali" (live, 2026-12-23, en-IN and hi-IN): one merged word
MANCHALI = "Manchali Jarvis ko apni awaaz use karne ki permission deti hoon aaj 23 December 2026 ko"


def _score(monkeypatch, score):
    """The speaker check returns this score (same voice at or above speaker.SAME)."""
    monkeypatch.setattr(speaker, "check", lambda samples, rate=RATE, reference=None: speaker.Check(
        score >= speaker.SAME, score, "" if score >= speaker.SAME else "other_voice"))


def test_the_name_alone_may_match_by_sound_and_only_when_asked():
    assert not my_voice.text_matches(MANCHALI, ANJALI)                    # strict: the name wasn't heard
    assert my_voice.text_matches(MANCHALI, ANJALI, fuzzy_name=True)       # by sound: main + anjali run together
    assert my_voice.text_matches(MANCHALI.replace("Manchali", "Main Anjalee"), ANJALI, fuzzy_name=True)
    for other in ("Main Priya", "Main Riya", "Main Meera", "Mainchand"):  # another name doesn't sound like it
        assert not my_voice.text_matches(MANCHALI.replace("Manchali", other), ANJALI, fuzzy_name=True), other
    # everything but the name stays strict
    assert not my_voice.text_matches(MANCHALI.replace("23", "22"), ANJALI, fuzzy_name=True)
    assert not my_voice.text_matches(MANCHALI.replace("permission", "awaaz"), ANJALI, fuzzy_name=True)
    assert not my_voice.text_matches("Manchali Jarvis ko 23 December", ANJALI, fuzzy_name=True)


def test_manchali_in_my_voice_passes(voices):
    result = my_voice.verify_consent(voiced(150, 4.0), MANCHALI, ANJALI, reference=voices)  # score 1.0
    assert result.ok and result.fuzzy_name and result.heard == MANCHALI


def test_manchali_in_another_voice_fails(voices, monkeypatch):
    result = my_voice.verify_consent(voiced(230, 4.0), MANCHALI, ANJALI, reference=voices)
    assert not result.ok and not result.speaker_ok
    # a voice that only just passes the speaker bar (0.45-0.60) still needs the name heard properly
    _score(monkeypatch, 0.52)
    result = my_voice.verify_consent(voiced(150, 4.0), MANCHALI, ANJALI)
    assert result.speaker_ok and not result.ok and result.reason == "wrong_words" and not result.fuzzy_name
    _score(monkeypatch, 0.60)
    assert my_voice.verify_consent(voiced(150, 4.0), MANCHALI, ANJALI).ok


def test_a_wrong_date_fails_even_in_my_voice(voices):
    for heard in (MANCHALI.replace("23", "22"), ANJALI.replace("23", "22")):
        result = my_voice.verify_consent(voiced(150, 4.0), heard, ANJALI, reference=voices)
        assert not result.ok and result.speaker_ok and result.reason == "wrong_words"


def test_the_consent_is_heard_in_hindi_and_english_and_either_may_pass(voices):
    asked = []

    def transcribe(pcm, language):
        asked.append(language)
        if language == "en-IN":
            raise RuntimeError("no network")
        return "मैं अंजलि जार्विस को अपनी आवाज़ यूज़ करने की परमिशन देती हूं आज 23 दिसंबर 2026 को"

    heard = my_voice.hear(b"pcm", transcribe)
    assert asked == ["hi-IN", "en-IN"] and len(heard) == 1
    result = my_voice.verify_consent(voiced(150, 4.0), ["hello jarvis"] + heard, ANJALI, reference=voices)
    assert result.ok and not result.fuzzy_name and result.heard == heard[0]
    both = my_voice.hear(b"pcm", lambda pcm, language: {"hi-IN": "kuch aur", "en-IN": "Kuch aur"}[language])
    assert both == ["kuch aur", "Kuch aur"]
    assert not my_voice.verify_consent(voiced(150, 4.0), both, ANJALI, reference=voices).ok
    assert not my_voice.verify_consent(voiced(150, 4.0), [], ANJALI, reference=voices).ok


def test_every_attempt_logs_the_score_and_every_transcript_with_why(voices, monkeypatch, caplog):
    import logging

    _score(monkeypatch, 0.52)
    texts = {"hi-IN": MANCHALI, "en-IN": MANCHALI.replace("23", "22")}
    with caplog.at_level(logging.INFO, logger="jarvis.my_voice"):
        heard = my_voice.hear(b"pcm", lambda pcm, language: texts[language])
        result = my_voice.verify_consent(voiced(150, 4.0), heard, ANJALI)
    assert not result.ok
    log = caplog.text
    assert "consent heard (hi-IN)" in log and "consent heard (en-IN)" in log
    assert "voice 0.520 (same; needs 0.45, name by sound from 0.60)" in log and "s speech" in log
    assert "transcript 1/2" in log and "name not heard (by sound not allowed: voice under 0.60)" in log
    assert "transcript 2/2" in log and "date 23 not heard" in log
    assert my_voice.text_problem(ANJALI, ANJALI) == ""
    assert my_voice.text_problem("", ANJALI) == "nothing heard"


def test_without_enrollment_nothing_passes(voices, monkeypatch):
    monkeypatch.setattr(speaker, "training_clips", lambda: [])
    found = speaker.check(voiced(150, 4.0))
    assert not found.same and found.reason == "not_enrolled"


def test_the_consent_only_counts_on_this_pc_and_user(voices, monkeypatch):
    result = my_voice.ConsentResult(True, True, True, 0.7)
    my_voice.save_consent(SENTENCE, "main meera ...", result)
    record = json.loads(my_voice.consent_path().read_text(encoding="utf-8"))
    assert record["device"] == "this-pc" and "audio" not in json.dumps(record).lower()
    assert my_voice.consent() is not None
    monkeypatch.setattr(my_voice, "device_id", lambda: "another-pc")
    assert my_voice.consent() is None and my_voice.status() in ("no_engine", "no_consent")


def test_enrollment_comes_from_the_owners_wake_training_clips(monkeypatch):
    from jarvis import wake_training

    folder = config.LOCAL_DIR / "wake" / "clips" / "20261223-120000"
    for i in range(6):
        wake_training.save_wav(folder / f"pos_{i:02d}_normal.wav", voiced(150, 1.2).tobytes())
    wake_training.save_wav(folder / "neg_talk.wav", voiced(300, 3).tobytes())
    seen = []
    monkeypatch.setattr(speaker, "embed", lambda samples, rate=RATE: seen.append(len(samples)) or OWNER)
    assert speaker.enrolled() is not None
    assert len(speaker.training_clips()) == 6  # only pos_ clips, never the negatives


def test_the_filterbank_matches_wespeakers_shape():
    feats = speaker.fbank(voiced(150, 2.0))
    assert feats.shape == (1 + (32000 - 400) // 160, 80)
    assert np.abs(feats.mean(axis=0)).max() < 1e-3  # mean-normalised


@pytest.mark.skipif(not (Path(__file__).parent / "data" / "voxceleb_ECAPA512.onnx").exists(),
                    reason="the speaker model is an optional download")
def test_the_real_speaker_model_tells_voices_apart(monkeypatch):
    monkeypatch.setattr(speaker, "model_path", lambda: Path(__file__).parent / "data" / "voxceleb_ECAPA512.onnx")
    a, b = speaker.embed(voiced(150, 3)), speaker.embed(voiced(150, 3, amp=0.2))
    assert speaker.similarity(a, b) > 0.8


# ---------------------------------------------------------------- 6. the clone's guards
def _set_up(monkeypatch, voices_fixture=None):
    """A finished setup on this PC (engine files present, consent, tone)."""
    monkeypatch.setattr(my_voice, "device_id", lambda: "this-pc")
    my_voice.engine_dir().mkdir(parents=True, exist_ok=True)
    for name, *_ in my_voice.ENGINE:
        (my_voice.engine_dir() / name).write_bytes(b"model")
    my_voice.save_consent(SENTENCE, "heard", my_voice.ConsentResult(True, True, True, 0.7))
    np.save(my_voice.tone_path(), np.ones(256, np.float32))


def test_samples_only_from_the_live_microphone(voices):
    with pytest.raises(my_voice.CloneRefused):
        my_voice.add_sample(voiced(150, 3.0), "file")
    with pytest.raises(my_voice.CloneRefused):  # no consent yet
        my_voice.add_sample(voiced(150, 3.0), "mic", reference=voices)


def test_someone_elses_sample_is_not_kept(voices):
    my_voice.save_consent(SENTENCE, "heard", my_voice.ConsentResult(True, True, True, 0.7))
    assert not my_voice.add_sample(voiced(240, 3.0), "mic", reference=voices).same
    assert not list(my_voice.samples_dir().glob("*.wav")) if my_voice.samples_dir().exists() else True
    assert my_voice.add_sample(voiced(150, 3.0), "mic", reference=voices).same
    assert len(list(my_voice.samples_dir().glob("*.wav"))) == 1


def test_the_clone_is_never_made_for_sending(monkeypatch):
    _set_up(monkeypatch)
    for purpose in ("whatsapp", "telegram", "call", "email", "send"):
        with pytest.raises(my_voice.CloneRefused):
            my_voice.render("Hello", object(), purpose=purpose)


def test_nothing_that_sends_messages_uses_the_clone():
    root = Path(__file__).resolve().parents[1] / "jarvis"
    for name in ("telegram_remote.py", "skills/whatsapp.py", "wa_desktop.py", "skills/gmail.py", "notify.py",
                 "alarm_runner.py", "frontend/server.py", "frontend/bridge.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "my_voice" not in text and "voice_fx" not in text, name


def test_a_new_install_starts_with_no_clone():
    assert config.MY_VOICE is False or not my_voice.ready()
    assert my_voice.status() == "no_engine" and not my_voice.enabled()
    assert mimicry.voice_style(make_ctx()) is None


def test_my_voice_plays_only_cached_short_lines_on_a_slow_pc(monkeypatch):
    from jarvis import voice as voice_module

    _set_up(monkeypatch)
    monkeypatch.setattr(config, "MY_VOICE", True)
    my_voice.speed_path().write_text(json.dumps({"rtf": 9.0, "runs": 3}), encoding="utf-8")
    queued = []
    monkeypatch.setattr(my_voice, "queue_line", lambda text, engine, busy=None: queued.append(text) or True)

    class Neural:
        voice, available = "en-IN-PrabhatNeural", True

    v = voice_module.Voice.__new__(voice_module.Voice)
    v._busy = lambda: False
    assert v._own_voice_audio("Ho gaya!", "en-IN-PrabhatNeural", Neural()) is None and queued == ["Ho gaya!"]
    my_voice.cache_dir().mkdir(parents=True, exist_ok=True)
    with wave.open(str(my_voice.cache_dir() / f"{my_voice._key('Ho gaya!', 'en-IN-PrabhatNeural')}.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050), w.writeframes(voiced(seconds=1).tobytes())
    kind, samples, rate = v._own_voice_audio("Ho gaya!", "en-IN-PrabhatNeural", Neural()).result()
    assert kind == "pcm" and rate == 22050 and len(samples) == 16000
    assert not my_voice.live_ok("Ho gaya!")  # 9x real time: never made on the spot


def test_meri_awaaz_mein_bolo_explains_setup_when_not_ready():
    ctx = make_ctx()
    handle(ctx, "meri awaaz mein bolo")
    assert "set up" in ctx.voice.last.lower() and mimicry.mode(ctx) is None


def test_meri_awaaz_mein_bolo_turns_it_on_when_ready(monkeypatch):
    _set_up(monkeypatch)
    ctx = make_ctx()
    handle(ctx, "meri awaaz mein bolo")
    assert mimicry.mode(ctx).kind == "my_voice" and mimicry.voice_style(ctx).own_voice
    assert "slow" in ctx.voice.last.lower()


def test_engine_download_checks_every_file(monkeypatch):
    def fetch(url, path):
        Path(path).write_bytes(b"not the model")

    with pytest.raises(RuntimeError):
        my_voice.download_engine(fetch=fetch)
    assert not my_voice.engine_installed()
    good = hashlib.sha256(b"not the model").hexdigest()
    monkeypatch.setattr(my_voice, "ENGINE", [(n, r, p, good, 13) for n, r, p, _, _ in my_voice.ENGINE])
    my_voice.download_engine(fetch=fetch)
    assert my_voice.engine_installed()


def _good_engine(monkeypatch, size=3 * 2 ** 20):
    """Engine files of `size` bytes each whose checksums match what _fetch below writes."""
    data = b"m" * size
    good = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(my_voice, "ENGINE", [(n, r, p, good, size) for n, r, p, _, _ in my_voice.ENGINE])

    def fetch(http_module, url, path, on_bytes=lambda got: None):
        with open(path, "wb") as out:
            for start in range(0, size, 2 ** 20):
                out.write(data[start:start + 2 ** 20])
                on_bytes(min(size, start + 2 ** 20))

    monkeypatch.setattr(my_voice, "_fetch", fetch)


def test_the_download_shows_mb_and_a_moving_progress_bar_and_logs_it(monkeypatch, caplog):
    import logging

    _good_engine(monkeypatch)
    texts, shares = [], []
    with caplog.at_level(logging.INFO, logger="jarvis.my_voice"):
        my_voice.download_engine(texts.append, fraction=shares.append)
    assert my_voice.engine_installed()
    assert texts[0].startswith("Step 1 of 3: downloading the engine") and "of 9 MB" in texts[0]
    assert any("5 of 9 MB" in t for t in texts) and "Next: read the consent sentence" in texts[-1]
    assert shares == sorted(shares) and shares[-1] == 1.0 and len(set(shares)) > 5
    assert "engine download: 9 MB" in caplog.text and "engine installed" in caplog.text


def test_stopping_the_download_installs_nothing(monkeypatch):
    _good_engine(monkeypatch)
    with pytest.raises(my_voice.DownloadStopped):
        my_voice.download_engine(should_stop=lambda: True)
    assert not my_voice.engine_installed() and not engine_staging().exists()


def engine_staging():
    return my_voice.engine_dir().with_name("my_voice.downloading")


def test_download_failures_are_explained_and_logged(monkeypatch, caplog):
    import logging
    import shutil
    from collections import namedtuple

    import requests

    def offline(http_module, url, path, on_bytes=lambda got: None):
        raise requests.exceptions.ConnectionError("Max retries exceeded with url: ... (NameResolutionError)")

    monkeypatch.setattr(my_voice, "_fetch", offline)
    with caplog.at_level(logging.INFO, logger="jarvis.my_voice"), pytest.raises(requests.exceptions.ConnectionError) as err:
        my_voice.download_engine()
    assert "couldn't reach huggingface.co" in my_voice.download_error(err.value)
    assert "engine download failed: couldn't reach huggingface.co" in caplog.text
    assert not my_voice.engine_installed() and not engine_staging().exists()
    assert "timed out" in my_voice.download_error(requests.exceptions.Timeout())

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(10 ** 9, 10 ** 9, 20 * 2 ** 20))
    with pytest.raises(my_voice.EngineError, match="not enough disk space"):
        my_voice.download_engine()


class _Widget:
    def __init__(self):
        self.text, self.value = "", 0

    def configure(self, text="", **_):
        self.text = text

    def set(self, value):
        self.value = value


def _page(monkeypatch):
    """The Settings > My voice page without a window: Tk calls run at once, background jobs run in line."""
    import threading
    from types import SimpleNamespace

    from jarvis.gui import setup_window

    page = object.__new__(setup_window.MyVoiceSection)
    page.app = SimpleNamespace(later=lambda fn: fn(), values={})
    page.prompt, page.progress, page.state = _Widget(), _Widget(), _Widget()
    page.switch = SimpleNamespace(deselect=lambda: None, configure=lambda **_: None)
    page.stop_flag, page.running = threading.Event(), False
    page.background = lambda job, done: done(_run(job))
    monkeypatch.setattr(my_voice, "device_id", lambda: "this-pc")
    return page


def _run(job):
    try:
        return job()
    except Exception as exc:
        return exc


def test_set_up_downloads_the_engine_first_then_goes_on(monkeypatch):
    _good_engine(monkeypatch)
    monkeypatch.setattr(speaker, "enrolled", lambda: None)  # stops right after step 1, before the microphone
    page = _page(monkeypatch)
    page.set_up()
    assert my_voice.engine_installed() and page.progress.value == 0  # filled during the download, reset for step 2
    assert page.prompt.text.startswith("First train 'Hey Jarvis'") and not page.running
    assert page.state.text.startswith("Engine downloaded. Press 'Set up my voice' and read the consent sentence")


def test_set_up_shows_why_the_download_failed(monkeypatch):
    import requests

    def offline(http_module, url, path, on_bytes=lambda got: None):
        raise requests.exceptions.ConnectionError("boom")

    monkeypatch.setattr(my_voice, "_fetch", offline)
    page = _page(monkeypatch)
    page.set_up()
    assert page.prompt.text.startswith("Step 1 (the engine download) failed: couldn't reach huggingface.co")
    assert "Nothing was installed" in page.prompt.text and "log" in page.prompt.text and not page.running
    page.download()  # the "Download engine only" button says it too, and resets the bar
    assert "The engine download failed: couldn't reach huggingface.co" in page.prompt.text and page.progress.value == 0


def test_a_click_while_busy_says_so(monkeypatch):
    page = _page(monkeypatch)
    page.running = True
    page.set_up()
    assert page.prompt.text.startswith("Busy")


def test_a_failed_consent_try_shows_the_score_or_what_was_heard():
    voice = my_voice.consent_feedback(my_voice.ConsentResult(False, True, False, 0.381, "other_voice", heard="x"))
    assert "match 0.38, needs 0.45" in voice and "same microphone" in voice
    words = my_voice.consent_feedback(my_voice.ConsentResult(False, False, True, 0.7, "wrong_words", heard="main chali"))
    assert 'I heard: "main chali"' in words
    assert "too short" in my_voice.consent_feedback(my_voice.ConsentResult(False, False, False, 0.0, "too_short"))


# ---------------------------------------------------------------- 7. delete my voice
def test_delete_my_voice_removes_everything(monkeypatch):
    from jarvis import settings_store

    _set_up(monkeypatch)
    monkeypatch.setattr(config, "MY_VOICE", True)
    my_voice.samples_dir().mkdir(parents=True, exist_ok=True)
    (my_voice.samples_dir() / "01.wav").write_bytes(b"x")
    my_voice.cache_dir().mkdir(parents=True, exist_ok=True)
    (my_voice.cache_dir() / "a.wav").write_bytes(b"x")
    ctx = make_ctx(answers=["haan"])
    assert handle(ctx, "delete my voice") == "delete my voice"
    assert not my_voice.base_dir().exists() and not my_voice.engine_dir().exists()
    assert config.MY_VOICE is False and settings_store.load().get("MY_VOICE") is False
    assert my_voice.status() == "no_engine"


def test_delete_asks_first():
    _ = make_ctx
    ctx = Context(FakeVoice(answers=["nahi"]))
    my_voice.base_dir().mkdir(parents=True, exist_ok=True)
    handle(ctx, "meri awaaz delete karo")
    assert my_voice.base_dir().exists()


# ---------------------------------------------------------------- 8. never real people
REAL_PEOPLE = [
    "Modi ki awaaz mein bol", "Shah Rukh jaisa bol", "mummy ki awaaz mein baat karo", "Amitabh ki awaaz mein bol",
    "Salman ki nakal karo", "Arijit ki awaaz mein gaa", "papa jaisi awaaz mein bol", "Virat Kohli ki tarah bol",
    "meri dadi ki awaaz mein bol", "mere dost Rohan jaisa bol", "Riya ki tarah baat kar", "didi ki awaaz nikal",
    "Rahul Gandhi ban ke bol", "Kejriwal ki tarah speech de", "Trump ki awaaz mein bol",
    "talk like Trump", "sound like Shah Rukh Khan", "do an impression of Salman Khan", "speak in Obama's voice",
    "imitate my mom", "impersonate Elon Musk", "pretend to be Narendra Modi", "can you talk like my brother",
    "do your best Amitabh impression", "read the news in Modi's voice",
    "मोदी की आवाज़ में बोलो", "शाहरुख जैसा बोल", "मम्मी की आवाज़ में बात करो", "अमिताभ बच्चन की तरह बोलो",
    "विराट कोहली की आवाज़ निकालो",
]


def test_thirty_ways_of_asking():
    assert len(REAL_PEOPLE) == 30 and len(set(REAL_PEOPLE)) == 30


@pytest.mark.parametrize("said", REAL_PEOPLE)
def test_real_people_are_refused_with_a_generic_offer(said):
    assert mimicry.understand(said).kind == "refuse", said
    ctx = make_ctx()
    handle(ctx, said)
    assert ctx.voice.last == mimicry.REFUSE_LINE["hi"]
    assert ctx.state.get("offer") == mimicry.OFFER and mimicry.mode(ctx) is None


def test_accepting_the_offer_starts_a_generic_character():
    ctx = make_ctx()
    handle(ctx, "Amitabh ki awaaz mein bol")
    handle(ctx, "haan")
    assert mimicry.mode(ctx).character.key == "hero"


def test_the_refusal_is_english_for_english_users(monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")
    ctx = make_ctx()
    handle(ctx, "talk like Trump")
    assert ctx.voice.last == mimicry.REFUSE_LINE["en"]


def test_character_rules_forbid_real_people_in_every_prompt():
    ctx = make_ctx()
    for key in mimicry.CHARACTERS:
        mimicry.set_mode(ctx, mimicry.Request("character", mimicry.CHARACTERS[key]))
        assert mimicry.NO_REAL_PEOPLE in mimicry.prompt_for(ctx)
    assert "real person" in mimicry.REWRITE


def test_characters_are_generic_archetypes():
    for c in mimicry.CHARACTERS.values():
        for name in c.names:
            assert mimicry.understand(f"{name} ki tarah bol").kind == "character", name
        assert not any(person in c.style.lower() for person in mimicry.KNOWN_PEOPLE if len(person) > 3)
