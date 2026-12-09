"""Emotional reactions (tone, Jarvis's emotion and its limits, scolding as feedback), voice variation, and songs."""
import io
import threading
import time
import wave

import numpy as np
import pytest
from helpers import FakeVoice, make_ctx

import config
from jarvis import emotion, learning, mood, persona, singing, sounds, tts
from jarvis.router import Context, handle
from jarvis.skills import songs


@pytest.fixture
def friend(monkeypatch):
    monkeypatch.setattr(config, "PERSONALITY", "friend")
    monkeypatch.setattr(config, "TTS_ENGINE", "edge")
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-PrabhatNeural")  # Jarvis is male
    monkeypatch.setattr(config, "USER_GENDER", "female")
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    monkeypatch.setattr(persona, "choose", lambda options: options[0])
    monkeypatch.setattr(persona, "AVOID_REPEAT", False)
    from jarvis import language

    language.reset()


@pytest.fixture
def learn_on(monkeypatch):
    for key in ("LEARN_CONVERSATIONS", "LEARN_CORRECTIONS", "LEARN_HABITS"):
        monkeypatch.setattr(config, key, True)
    monkeypatch.setattr(learning, "_extract_in_background", lambda: None)
    learning._state["last_action"] = None


class SoundVoice(FakeVoice):
    """A fake voice that also records the small human sounds and the emotion's prosody per sentence."""

    def __init__(self, answers=None):
        super().__init__(answers)
        self.sounds, self.shades = [], []

    def sound(self, kind):
        self.sounds.append(kind)

    def speak(self, text, wait=True):
        feel = self.prosody() if callable(getattr(self, "prosody", None)) else None
        self.shades.append((text, feel))
        super().speak(text, wait)


def sound_ctx(answers=None):
    return Context(SoundVoice(answers))


# ---------------------------------------------------------------- 1. the user's tone
@pytest.mark.parametrize("said, kind", [
    ("kya bakwas kar raha hai", "scold"),
    ("kya bakwas kar raha hai, ek kaam theek se nahi hota", "scold"),
    ("dimag kharab hai tera", "scold"),
    ("ek kaam theek se nahi hota tujhse", "scold"),
    ("useless", "scold"),
    ("you're so useless", "scold"),
    ("क्या बकवास कर रहा है", "scold"),             # Hindi speech recognition writes Devanagari
    ("waah, kya kaam kiya hai", "taunt"),
    ("waah kya kaam kiya hai", "taunt"),
    ("bahut smart ho tum", "taunt"),
    ("haan haan, tu toh genius hai", "taunt"),
    ("tumse na ho payega", "taunt"),
    ("वाह क्या काम किया है", "taunt"),
    ("thanks for nothing", "taunt"),
    ("tu bhi na", "tease"),
    ("sorry yaar", "apology"),
    ("sorry jarvis, gussa ho gaya", "apology"),
    ("maaf kar do", "apology"),
    ("you're the best", "praise"),
    ("shabaash jarvis", "praise"),
    ("bahut badhiya kiya", "praise"),
    ("do you really feel sad?", "feel_question"),
    ("tujhe bura laga?", "feel_question"),
])
def test_tone_of_hinglish_and_english(said, kind):
    assert emotion.tone(said).kind == kind


@pytest.mark.parametrize("said", [
    "notepad kholo", "thank you", "main bahut gussa hoon", "aaj ka din bekaar tha", "mera beta bahut smart hai",
    "haan haan, toh kal milte hain", "wow great", "sorry, kya kaha?", "sorry?", "kya baat hai",
])
def test_ordinary_messages_have_no_tone(said):
    assert emotion.tone(said).kind == "normal"


def test_a_task_inside_the_tone_is_kept():
    assert emotion.tone("useless, notepad khol do").rest == "notepad khol do"
    assert emotion.tone("sorry yaar, alarm laga do 7 baje").rest == "alarm laga do 7 baje"
    assert emotion.tone("kya bakwas kar raha hai yaar").rest == ""


def test_shouting_makes_a_scolding_stronger():
    ctx = make_ctx()
    calm = emotion.tone("useless", ctx).strength
    ctx.voice.last_shout = True
    assert emotion.tone("useless", ctx).strength > calm


def test_the_ai_tag_carries_the_tone():
    clean, found = mood.parse("[mood: angry 0.7 taunt] Haan haan, main hi genius hoon.")
    assert clean == "Haan haan, main hi genius hoon." and found.tag == "angry" and found.tone == "taunt"
    assert mood.parse("[mood: happy 0.8 sorry] Koi baat nahi!")[1].tone == "apology"
    assert mood.parse("[mood: tired 0.6] Thoda aaram kar.")[1].tone == ""


def test_the_ai_tag_sets_jarvis_emotion_and_its_sound_first():
    ctx = sound_ctx()
    assert mood.take_tag(ctx, "[mood: neutral 0.5 taunt] Haan haan, samajh gaya!") == "Haan haan, samajh gaya!"
    assert emotion.current(ctx).name == "playful" and ctx.voice.sounds == ["laugh"]


def test_the_prompts_ask_for_the_tone():
    assert "scold|taunt|tease|praise|apology" in mood.STATIC_RULES and "never thank a taunt" in mood.STATIC_RULES
    assert "scold/taunt/praise/sorry" in mood.ROUTING_RULES
    assert "honestly, you're an AI" in mood.STATIC_RULES


# ---------------------------------------------------------------- 2. Jarvis's emotion
def test_emotion_fades_within_three_turns():
    ctx = make_ctx()
    emotion.set_emotion(ctx, "hurt", 0.7)
    assert emotion.current(ctx).name == "hurt"
    levels = []
    for _ in range(3):
        emotion.new_turn(ctx)
        levels.append(emotion.current(ctx).intensity)
    assert levels[0] > levels[1] and levels[-1] == 0 and emotion.current(ctx).name == "normal"


def test_emotion_fades_within_five_minutes(monkeypatch):
    ctx = make_ctx()
    emotion.set_emotion(ctx, "excited", 0.8)
    now = time.monotonic()
    monkeypatch.setattr(emotion.time, "monotonic", lambda: now + emotion.DECAY_SECONDS + 1)
    assert emotion.current(ctx).name == "normal"


def test_scolded_after_a_mistake_owns_it_and_fixes_it(friend, learn_on, recorded_skills):
    ctx = sound_ctx(["notepad kholna tha"])
    learning._state["last_action"] = {"you": "wo likhne wala app kholo", "understood": "open wordpad",
                                      "skill": "open", "at": time.time()}
    assert handle(ctx, "kya bakwas kar raha hai, ek kaam theek se nahi hota") == "open"
    said = ctx.voice.said
    assert said[0].startswith("Sorry yaar... galti ho gayi. Ruk, abhi theek karta hoon.") and "kya karna tha" in said[0]
    assert said[-1] == "<open>" and ctx.voice.sounds == ["sigh"]


@pytest.mark.parametrize("answer, command", [
    ("notepad kholna tha", "notepad kholo"),
    ("nahi, notepad kholna tha", "notepad kholo"),          # live: the "nahi," was kept and learned
    ("arre nahi yaar, music chalana tha", "music chalao"),
    ("maine notepad bola tha", "notepad"),
    ("open notepad", "open notepad"),
])
def test_what_the_user_meant(answer, command):
    assert emotion._imperative(answer) == command


def test_scolding_is_feedback_for_next_time(friend, learn_on, recorded_skills):
    ctx = sound_ctx(["notepad kholna tha"])
    learning._state["last_action"] = {"you": "wo likhne wala app kholo", "understood": "open wordpad",
                                      "skill": "open", "at": time.time()}
    handle(ctx, "useless")
    assert [(c["phrase"], c["command"]) for c in learning.load()["corrections"]] == [
        ("wo likhne wala app kholo", "notepad kholo")]
    assert learning.shortcut("wo likhne wala app kholo") == "notepad kholo"


def test_an_unfair_scolding_gets_a_calm_answer(friend, learn_on, recorded_skills):
    ctx = sound_ctx([""])
    handle(ctx, "notepad kholo")  # done exactly as asked
    handle(ctx, "dimag kharab hai tera")
    assert "maine toh wahi kiya jo bola tha" in ctx.voice.said[1] and "'notepad kholo' wala kaam kiya" in ctx.voice.said[1]
    assert ctx.voice.said[-1] == emotion.LINES["fixed"]["hi"][0]
    assert learning.load()["corrections"] == []


def test_a_scolding_with_the_fix_in_it_does_it_now(friend, learn_on, recorded_skills):
    ctx = sound_ctx()
    learning._state["last_action"] = {"you": "calculator kholo", "understood": "open calculator", "skill": "open",
                                      "at": time.time()}
    assert handle(ctx, "useless, notepad khol do") == "open"
    assert ctx.voice.said == ["Sorry yaar, abhi karta hoon.", "<open>"]


def test_a_taunt_gets_the_sarcasm_and_helps(friend, learn_on, recorded_skills):
    ctx = sound_ctx(["open notepad"])
    learning._state["last_action"] = {"you": "notepad kholo", "understood": "open notepad", "skill": "open",
                                      "at": time.time()}
    handle(ctx, "waah, kya kaam kiya hai")
    assert ctx.voice.said[0].startswith("Haan haan, main hi genius hoon") and "thank" not in ctx.voice.said[0].lower()
    assert ctx.voice.said[-1] == "<open>" and ctx.voice.sounds == ["laugh"]


def test_a_taunt_out_of_the_blue_is_a_playful_comeback(friend):
    ctx = sound_ctx()
    learning._state["last_action"] = None
    assert handle(ctx, "haan haan, tu toh genius hai") == "reaction"
    assert ctx.voice.said == [emotion.LINES["taunt_no_action"]["hi"][0]] and emotion.current(ctx).name == "playful"


def test_praise_makes_jarvis_happy(friend):
    ctx = sound_ctx()
    assert handle(ctx, "you're the best") == "reaction"
    assert ctx.voice.said == ["Arre waah, thank you yaar! Bahut accha laga."]
    assert emotion.current(ctx).name == "excited"


def test_sorry_is_warm_and_back_to_normal(friend):
    ctx = sound_ctx()
    emotion.set_emotion(ctx, "hurt", 0.8)
    assert handle(ctx, "sorry yaar") == "reaction"
    assert ctx.voice.said == ["Koi baat nahi, chal kaam karte hain."] and emotion.current(ctx).name == "normal"


def test_sorry_with_a_task_does_the_task(friend, recorded_skills):
    ctx = sound_ctx()
    assert handle(ctx, "sorry yaar, alarm laga do 7 baje") != "reaction"
    assert ctx.voice.said[0] == "Koi baat nahi!" and ctx.voice.said[-1].startswith("<")


def test_asked_if_it_really_feels_it_is_honest(friend):
    ctx = make_ctx()
    assert handle(ctx, "do you really feel sad?") == "feelings"
    assert "main AI hoon, asli mein kuch feel nahi karta" in ctx.voice.last


def test_a_stressed_user_comes_first(friend, learn_on, recorded_skills):
    ctx = sound_ctx([""])
    mood.remember(ctx, mood.Mood("stressed", 0.8))
    learning._state["last_action"] = {"you": "notepad kholo", "understood": "open notepad", "skill": "open",
                                      "at": time.time()}
    handle(ctx, "kya bakwas kar raha hai")
    assert ctx.voice.said == [emotion.LINES["user_stressed"]["hi"][0]]
    assert emotion.current(ctx).name == "normal" and ctx.voice.sounds == []


def test_tasks_are_never_refused_or_slowed_when_hurt(friend, recorded_skills):
    ctx = sound_ctx()
    emotion.set_emotion(ctx, "hurt", 1.0)
    started = time.monotonic()
    assert handle(ctx, "notepad kholo") == "open"
    assert ctx.voice.said == ["<open>"] and time.monotonic() - started < 1


def test_no_line_guilt_trips_sulks_or_insults():
    for key, languages in emotion.LINES.items():
        for options in languages.values():
            for line in options:
                assert not emotion.NEVER.search(line.format(ta="ta", did="x")), (key, line)


# ---------------------------------------------------------------- 3. the voice
def test_prosody_follows_the_emotion_and_fades():
    ctx = make_ctx()
    assert emotion.prosody(ctx).plain
    emotion.set_emotion(ctx, "hurt", 0.7)
    assert emotion.prosody(ctx) == emotion.Prosody(-12, -6, -10)
    emotion.set_emotion(ctx, "excited", 0.7)
    assert emotion.prosody(ctx) == emotion.Prosody(10, 8, 0)
    emotion.set_emotion(ctx, "playful", 0.7)
    assert emotion.prosody(ctx) == emotion.Prosody(3, 4, 0)
    emotion.new_turn(ctx)
    faded = emotion.prosody(ctx)
    assert 0 < faded.pitch < 4


def test_every_emotion_is_subtle():
    for shade in emotion.PROSODY.values():
        assert abs(shade.rate) <= 12 and abs(shade.pitch) <= 8 and abs(shade.volume) <= 12


def test_the_voice_asks_the_neural_voice_for_the_emotion(monkeypatch):
    from jarvis import voice as voice_module

    calls = []

    class Neural:
        voice, available = "en-IN-PrabhatNeural", True

        def synth(self, text, timeout=None, delta=0, voice=None, pitch=0, volume=0):
            calls.append((text, delta, voice, pitch, volume))
            return b"mp3"

    class Pool:
        def submit(self, fn, *args, **kwargs):
            fn(*args, **kwargs)

    v = voice_module.Voice.__new__(voice_module.Voice)
    v._neural, v._synth_pool, v.rate_delta = Neural(), Pool(), 0
    v.prosody = lambda: emotion.Prosody(-12, -6, -10)
    from jarvis.devanagari import Part

    v._synthesise(Part("Sorry yaar.", "en"))
    assert calls == [("Sorry yaar.", -12, "en-IN-PrabhatNeural", -6, -10)]


def test_pitch_and_volume_get_their_own_cache_entry():
    plain = tts.cache_path("Haha!", "en-IN-PrabhatNeural", "+5%")
    assert tts.cache_path("Haha!", "en-IN-PrabhatNeural", "+5%", 0, 0) == plain
    assert tts.cache_path("Haha!", "en-IN-PrabhatNeural", "+5%", 4, 0) != plain


def test_one_human_sound_per_reply():
    ctx = sound_ctx()
    emotion.new_turn(ctx)
    assert emotion.sound(ctx, "sigh") is True
    assert emotion.sound(ctx, "laugh") is False
    assert ctx.voice.sounds == ["sigh"]
    emotion.new_turn(ctx)  # the next thing the user says
    assert emotion.sound(ctx, "laugh") is True


def test_the_thinking_hmm_is_the_replys_sound():
    ctx = sound_ctx()
    emotion.new_turn(ctx)
    emotion.used_sound(ctx)
    assert emotion.sound(ctx, "laugh") is False and ctx.voice.sounds == []


def test_the_sigh_is_soft_breath():
    sigh = sounds.sigh()
    assert sigh.dtype == np.int16 and 0.5 < len(sigh) / sounds.RATE < 1.2
    assert 1500 < np.abs(sigh).max() <= 2200  # quiet next to speech (peaks near 20000)


def test_sound_texts_are_cached_for_both_voices(friend):
    phrases = tts.common_phrases()
    assert "Haha!" in phrases and "Arre!" in phrases
    parts = tts.spoken_parts(["Haha!"], "en-IN-PrabhatNeural")
    assert ("Haha!", "en-IN-PrabhatNeural") in parts and ("Haha!", "hi-IN-MadhurNeural") in parts


# ---------------------------------------------------------------- 4. songs
@pytest.mark.parametrize("said, style, topic", [
    ("gaana suna", "happy", ""),
    ("mere liye ek chhota sa gaana gaa", "happy", ""),
    ("sing me a song", "happy", ""),
    ("ek lori suna", "lullaby", ""),
    ("monday pe gaana bana", "happy", "monday"),
    ("monday blues pe gaana", "happy", "monday blues"),
    ("mere liye ek song bana jo mood theek kar de", "happy", "something to lift my mood"),
    ("happy birthday gaa mere liye", "birthday", ""),
    ("sing a sad song about rain", "sad", "rain"),
])
def test_song_requests(said, style, topic, recorded_skills):
    assert handle(make_ctx(), said) == "sing"
    assert songs.style_of(said) == style and songs.topic_of(said) == topic and songs.named_song(said) == ""


@pytest.mark.parametrize("said, skill_name", [
    ("arijit ke gaane sunao", "play youtube"), ("lofi gaana chalao", "play youtube"), ("play kesariya", "play youtube"),
])
def test_playing_music_is_not_singing(said, skill_name, recorded_skills):
    assert handle(make_ctx(), said) == skill_name


@pytest.mark.parametrize("said, title", [("kesariya gaa", "kesariya"), ("sing tum hi ho", "tum hi ho"),
                                         ("tum hi ho gaa ke suna", "tum hi ho")])
def test_a_named_song_is_offered_on_youtube_not_sung(said, title, friend, monkeypatch):
    monkeypatch.setattr(songs, "write_lyrics", lambda *a, **k: pytest.fail("never write an existing song"))
    ctx = make_ctx()
    assert handle(ctx, said) == "sing"
    assert "baja doon?" in ctx.voice.last and ctx.state["offer"] == f"play {title}"


def test_yes_after_the_offer_plays_it(friend, recorded_skills):
    ctx = make_ctx()
    ctx.state["offer"] = "play kesariya"
    assert handle(ctx, "haan") == "play youtube"


def test_lyrics_are_asked_to_be_original(friend, monkeypatch):
    seen = {}

    def complete(system, history, command, max_tokens=0):
        seen["system"] = system
        return 200, "1. Somvaar ki subah hai\n2. Chal muskura le yaar\nVerse 2: Coffee haath mein le\n- Din bana le aaj"

    from jarvis.skills import ai

    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    monkeypatch.setattr(ai, "complete", complete)
    lines = songs.write_lyrics("happy", "monday")
    assert lines == ["Somvaar ki subah hai", "Chal muskura le yaar", "Coffee haath mein le", "Din bana le aaj"]
    assert "ORIGINAL" in seen["system"] and "never use, quote or adapt any line" in seen["system"]
    assert "about monday" in seen["system"] and "exactly 4 lines" in seen["system"]


def test_lyrics_follow_the_language_mode(friend, monkeypatch):
    from jarvis import language

    language.set_mode("hindi")
    assert "Devanagari" in songs.lyrics_prompt("happy", "x") and "natural spoken Hindi" in songs.lyrics_prompt("happy", "x")
    language.set_mode("english")
    assert "simple English" in songs.lyrics_prompt("happy", "x")
    assert songs.write_lyrics("sad", "") == songs.FALLBACK["sad"]["en"]  # no AI key: Jarvis's own lines


def test_birthday_is_the_traditional_tune_with_the_name():
    assert singing.birthday_lines("Anu")[2] == "Happy birthday dear Anu"
    style = singing.STYLES["birthday"]
    assert singing.notes_for(style, 0, 4) == [(-5, 1), (-3, 2), (0, 1), (-1, 2)]   # G G A G C B
    assert singing.notes_for(style, 1, 4) == [(-5, 1), (-3, 2), (2, 1), (0, 2)]    # ... D C
    assert singing.notes_for(style, 3, 4)[-1] == (0, 3)                            # ends on the key note
    assert style.beats == 3 and style.flow is False


def sine_synth(word, pitch, rate):
    """A stand-in for the neural voice: a tone at the asked pitch, as long as the word."""
    freq = singing.WORD_PITCH["male"] + pitch
    t = np.arange(int(singing.RATE * (0.15 + 0.06 * len(word)))) / singing.RATE
    return (6000 * np.sin(2 * np.pi * freq * t)).astype(np.int16)


def test_a_sung_line_hits_its_notes_and_mixes_to_a_valid_wav():
    singer = singing.Singer(sine_synth)
    audio, next_bar = singer.line("Happy birthday to you", singing.STYLES["birthday"], 0, 0, intro=True)
    assert audio.dtype == np.int16 and np.abs(audio).max() > 3000 and next_bar >= 3
    assert all(abs(c) <= 30 for c in singer.cents_off)  # every word on its note
    data = singing.to_wav(audio)
    with wave.open(io.BytesIO(data)) as clip:
        assert (clip.getnchannels(), clip.getsampwidth(), clip.getframerate()) == (1, 2, singing.RATE)
        assert clip.getnframes() == len(audio)


def test_a_word_the_voice_wont_say_doesnt_stop_the_song():
    def flaky(word, pitch, rate):
        if word == "mood" and pitch:
            raise tts.Unsayable("no audio")
        return sine_synth(word, pitch, rate)

    audio, _ = singing.Singer(flaky).line("chal mood bana le", singing.STYLES["happy"])
    assert len(audio) and np.abs(audio).max() > 3000
    audio, _ = singing.Singer(lambda w, p, r: (_ for _ in ()).throw(tts.Unsayable("x"))).line(
        "la la", singing.STYLES["happy"])
    assert len(audio)  # only rests and the backing: still a line, never a crash


def test_the_backing_follows_each_style():
    for style in singing.STYLES.values():
        music = singing.backing(style, 2, 0, 195.0)
        beat = 60 / style.bpm
        assert abs(len(music) / singing.RATE - 2 * style.beats * beat) < 0.01
        assert np.abs(music).max() == pytest.approx(1.0, abs=1e-3)


def test_mixing_keeps_the_voice_on_top():
    voice = 3000 * np.sin(np.arange(24000) / 10)
    music = singing.backing(singing.STYLES["happy"], 1, 0, 195.0)
    mixed = singing.mix(voice, music, -15)
    assert mixed.dtype == np.int16 and np.abs(mixed).max() < 28000
    together = mixed[:len(voice)].astype(np.float32)
    assert np.corrcoef(together, voice[:len(together)])[0, 1] > 0.9


def test_stretch_holds_a_note_at_the_same_pitch():
    tone = (6000 * np.sin(2 * np.pi * 200 * np.arange(6000) / singing.RATE)).astype(np.float32)
    held = singing.stretch(tone, 1.6)
    assert 1.5 < len(held) / len(tone) < 1.7
    assert singing.pitch_of(held) == pytest.approx(200, rel=0.03)


class SingingVoice(FakeVoice):
    """Plays clips (records them); can be interrupted after `stop_after` clips ("ruk")."""

    def __init__(self, stop_after=None):
        super().__init__()
        self.clips, self.stop_after, self._hushed = [], stop_after, False
        self._player = object()

        class Neural:
            voice, available = "en-IN-PrabhatNeural", True

            def synth(self, text, timeout=None, delta=0, voice=None, pitch=0, volume=0):
                return text

        self._neural = Neural()

    def play_clip(self, samples, rate=24000, text="", wait=True, level=False):
        self.clips.append(text)
        if self.stop_after is not None and len(self.clips) >= self.stop_after:
            self._hushed = True  # the user said "ruk" over it
        return True


@pytest.fixture
def fake_singing(monkeypatch):
    monkeypatch.setattr(tts, "decode", lambda audio, rate=24000: sine_synth(audio, 0, 0))


def test_a_song_is_sung_line_by_line_then_offers_a_real_one(friend, fake_singing):
    ctx = Context(SingingVoice())
    assert handle(ctx, "monday pe gaana bana") == "sing"
    said = ctx.voice.said
    assert said[0] == "Main singer toh nahi hoon, par try karta hoon!"
    assert ctx.voice.clips == [f"♪ {line}" for line in songs.FALLBACK["happy"]["hi"]]
    assert "robotic" in said[-1] and ctx.state["offer"] == "play monday songs"


def test_ek_aur_fast_wala_sad_wala(friend, fake_singing, monkeypatch):
    styles = []
    monkeypatch.setattr(songs, "write_lyrics", lambda style, topic, lines=4: styles.append((style, topic)) or ["la la"])
    ctx = Context(SingingVoice())
    handle(ctx, "monday pe gaana bana")
    for said in ("ek aur", "fast wala", "sad wala"):
        assert handle(ctx, said) == "song again"
    assert styles == [("happy", "monday"), ("happy", "monday"), ("fast", "monday"), ("sad", "monday")]


def test_ek_aur_without_a_song_is_not_a_song(friend):
    assert songs.song_again(make_ctx(), "ek aur", None) is None
    ctx = make_ctx()
    ctx.state["last_song"] = {"style": "happy", "topic": "", "at": time.monotonic() - songs.FOLLOW_UP_SECONDS - 1}
    assert songs.song_again(ctx, "ek aur", None) is None  # too long ago


def test_ruk_stops_the_song(friend, fake_singing):
    ctx = Context(SingingVoice(stop_after=1))
    assert handle(ctx, "gaana suna") == "sing"
    assert len(ctx.voice.clips) == 1 and not any("robotic" in s for s in ctx.voice.said)


def test_the_birthday_song_ends_with_a_wish(friend, fake_singing, monkeypatch):
    monkeypatch.setattr(config, "USER_NAME", "Anu")
    monkeypatch.setattr(persona, "nickname", lambda: "Anu")
    ctx = Context(SingingVoice())
    handle(ctx, "happy birthday gaa mere liye")
    assert ctx.voice.clips[2] == "♪ Happy birthday dear Anu" and ctx.voice.said[-1].startswith("Happy birthday, Anu!")


def test_without_the_singing_voice_it_says_the_words_honestly(friend):
    ctx = make_ctx()
    handle(ctx, "ek lori suna")
    assert "Abhi gaane wali awaaz nahi hai" in ctx.voice.said[0]
    assert songs.FALLBACK["lullaby"]["hi"][0] in ctx.voice.said[1]


def test_play_clip_goes_through_the_speech_queue():
    from jarvis import voice as voice_module

    v = voice_module.Voice.__new__(voice_module.Voice)
    v.mute, v._tts_ok, v._hushed, v._player = False, True, False, object()
    v._clips, v._queue = {}, __import__("queue").Queue()
    v._stop_speech = threading.Event()
    assert v.play_clip(np.zeros(10, dtype=np.int16), text="♪ la", wait=False) is True
    part, done = v._queue.get_nowait()
    assert part.lang == "clip" and part.text == "♪ la" and done in v._clips
    v._hushed = True
    assert v.play_clip(np.zeros(10, dtype=np.int16), wait=False) is False
