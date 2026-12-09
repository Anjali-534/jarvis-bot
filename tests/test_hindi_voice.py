"""Proper Hindi: Devanagari for the Hindi voice, a voice per sentence, the language the user asks for, a grammar fixer
that reads Devanagari, edge-tts retries, the offline Hindi voice, and the echo reference while the offline voice talks."""
import threading
import time

import numpy as np
import pytest
from helpers import make_ctx
from hinglish_lines import spoken_hinglish_lines

import config
from jarvis import devanagari, grammar, language, sapi_voices, settings_store, tts, voice
from jarvis.devanagari import Part
from jarvis.router import handle


@pytest.fixture
def friend(monkeypatch):
    monkeypatch.setattr(config, "PERSONALITY", "friend")
    monkeypatch.setattr(config, "TTS_ENGINE", "edge")
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-PrabhatNeural")  # Jarvis is male
    monkeypatch.setattr(config, "USER_GENDER", "female")


# ---------------------------------------------------------------- script detection
@pytest.mark.parametrize("text, hindi", [
    ("मैं ठीक हूँ", True),
    ("Main theek hoon, tu bata.", True),
    ("Meeting kal hai", True),                     # Hindi grammar, English nouns: the Hindi voice
    ("Notepad khol diya.", True),
    ("The meeting is tomorrow.", False),
    ("I opened Notepad for you.", False),
    ("Done!", False),
    ("Ok", False),
])
def test_script_detection(text, hindi):
    assert devanagari.is_hindi(text) is hindi


def test_single_letters_and_codes_stay_english():
    assert devanagari.to_devanagari("N95 mask pehen le") == "N95 mask पहन ले"
    assert devanagari.classify("a") == "E"


def test_names_are_written_in_devanagari_inside_hindi():
    assert devanagari.to_devanagari("Meera, khana kha le") == "मीरा, खाना खा ले"


# ---------------------------------------------------------------- Devanagari output
_WORDS = {
    "main": "मैं", "mujhe": "मुझे", "tujhe": "तुझे", "tu": "तू", "tum": "तुम", "aap": "आप", "hum": "हम", "kya": "क्या",
    "kyun": "क्यों", "kab": "कब", "kahan": "कहाँ", "kaise": "कैसे", "kaisi": "कैसी", "nahi": "नहीं", "haan": "हाँ",
    "theek": "ठीक", "accha": "अच्छा", "yaar": "यार", "bhai": "भाई", "abhi": "अभी", "kabhi": "कभी", "aaj": "आज",
    "kal": "कल", "subah": "सुबह", "raat": "रात", "din": "दिन", "khana": "खाना", "paani": "पानी", "chai": "चाय",
    "doodh": "दूध", "ghar": "घर", "kaam": "काम", "baat": "बात", "dost": "दोस्त", "pyaar": "प्यार", "dil": "दिल",
    "zindagi": "ज़िंदगी", "bahut": "बहुत", "thoda": "थोड़ा", "zyada": "ज़्यादा", "sab": "सब", "kuch": "कुछ",
    "koi": "कोई", "kaun": "कौन", "jo": "जो", "wo": "वो", "ye": "ये", "yahan": "यहाँ", "wahan": "वहाँ", "hai": "है",
    "hain": "हैं", "hoon": "हूँ", "tha": "था", "thi": "थी", "ho": "हो", "gaya": "गया", "raha": "रहा", "rahi": "रही",
    "kar": "कर", "karo": "करो", "karna": "करना", "kiya": "किया", "diya": "दिया", "liya": "लिया", "dekh": "देख",
    "dekho": "देखो", "bol": "बोल", "bolo": "बोलो", "bata": "बता", "batao": "बताओ", "sun": "सुन", "suno": "सुनो",
    "chal": "चल", "chalo": "चलो", "samajh": "समझ", "pata": "पता", "chahiye": "चाहिए", "sakta": "सकता",
    "sakti": "सकती", "milega": "मिलेगा", "lagta": "लगता", "jaldi": "जल्दी", "dheere": "धीरे", "sach": "सच",
    "galat": "ग़लत", "sahi": "सही", "mast": "मस्त", "badhiya": "बढ़िया", "bilkul": "बिल्कुल", "shayad": "शायद",
    "zaroor": "ज़रूर", "matlab": "मतलब", "madad": "मदद", "koshish": "कोशिश", "neend": "नींद", "bhookh": "भूख",
    "paise": "पैसे", "mausam": "मौसम", "baarish": "बारिश", "garmi": "गर्मी", "thand": "ठंड", "hawa": "हवा",
    "gaana": "गाना", "awaaz": "आवाज़", "naam": "नाम", "khabar": "ख़बर", "maza": "मज़ा", "shukriya": "शुक्रिया",
    "maaf": "माफ़", "arre": "अरे", "wah": "वाह",
}
_PHRASES = {
    "kya haal hai": "क्या हाल है", "theek hai": "ठीक है", "koi baat nahi": "कोई बात नहीं",
    "mujhe pata nahi": "मुझे पता नहीं", "tu kaisi hai": "तू कैसी है", "main kar dunga": "मैं कर दूँगा",
    "kal milte hain": "कल मिलते हैं", "ek minute ruk": "एक minute रुक", "bahut accha": "बहुत अच्छा",
    "sach mein": "सच में", "kya kar raha hai": "क्या कर रहा है", "khana kha liya": "खाना खा लिया",
    "pani pi le": "पानी पी ले", "thoda aaram kar": "थोड़ा आराम कर", "mujhe bhookh lagi hai": "मुझे भूख लगी है",
    "kitne baje hain": "कितने बजे हैं", "aaj mausam kaisa hai": "आज मौसम कैसा है", "tension mat le": "tension मत ले",
}


def test_100_common_hinglish_words():
    assert len(_WORDS) >= 100
    wrong = {w: devanagari.to_devanagari(w) for w, want in _WORDS.items() if devanagari.to_devanagari(w) != want}
    assert not wrong


@pytest.mark.parametrize("roman, dev", _PHRASES.items())
def test_common_phrases(roman, dev):
    assert devanagari.to_devanagari(roman) == dev


def test_ki_and_ke():
    assert devanagari.to_devanagari("usne kaha ki wo aayegi") == "उसने कहा कि वो आयेगी"
    assert devanagari.to_devanagari("meri dost ki shaadi") == "मेरी दोस्त की शादी"


def test_unknown_words_are_spelled_by_rules():
    assert devanagari.spell("patang") == "पतंग"
    assert devanagari.spell("samosa") == "समोसा"
    assert devanagari.spell("chamak") == "चमक"


def test_every_fixed_hinglish_line_has_known_words():
    """Each word of every Hinglish line Jarvis has (persona phrases and skill replies) is in the Hindi dictionary or
    known as English, so its Devanagari version comes from the dictionary, not a guess."""
    unknown = set()
    for line in spoken_hinglish_lines():
        for _, _, word in devanagari._words(line):
            w = word.lower()
            if w in devanagari.HINDI or w in devanagari.ENGLISH or w.rstrip("s") in devanagari.ENGLISH:
                continue
            if devanagari.classify(w) != "E":
                unknown.add(w)
    assert not unknown


def test_fixed_hinglish_lines_go_to_the_hindi_voice_in_devanagari(friend):
    from jarvis import persona

    for key in ("done", "yes", "one_sec"):
        for template in persona.variants(key):
            text = template.format(name="Meera", assistant="Jarvis", part_of_day="morning", **persona._verb_forms())
            for part in devanagari.plan(text):
                if part.lang == "hi":
                    assert devanagari._words(part.text) == [] or all(
                        devanagari.classify(w) == "E" for _, _, w in devanagari._words(part.text))


def test_display_script(monkeypatch):
    assert devanagari.display("main theek hoon.", "devanagari") == "मैं ठीक हूँ।"
    assert devanagari.display("मैं ठीक हूँ।", "roman") == "main theek hoon."
    assert devanagari.display("The file is saved.", "devanagari") == "The file is saved."
    monkeypatch.setattr(config, "DISPLAY_SCRIPT", "roman")
    assert language.display_script() == "roman"


# ---------------------------------------------------------------- a voice per sentence
def test_one_voice_per_sentence_by_its_main_script():
    plan = devanagari.plan("Theek hai, main notepad khol raha hoon. The file is saved.")
    assert plan == [Part("ठीक है, मैं notepad खोल रहा हूँ।", "hi"), Part("The file is saved.", "en")]


def test_symbols_only_is_not_sent_to_the_voice():
    assert devanagari.plan("!!! ...") == []
    assert devanagari.clean("— * —") is None


def test_long_sentences_are_split():
    long = ", ".join(["aaj bahut kaam hai yaar"] * 15) + "."
    parts = devanagari.plan(long)
    assert len(parts) > 1 and all(len(p.text) <= 200 for p in parts)


def test_hindi_voice_matches_the_assistant(monkeypatch, friend):
    assert tts.hindi_voice() == "hi-IN-MadhurNeural"
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-NeerjaNeural")
    assert tts.hindi_voice() == "hi-IN-SwaraNeural"
    monkeypatch.setattr(config, "TTS_VOICE_HINDI", "hi-IN-MadhurNeural")
    assert tts.hindi_voice() == "hi-IN-MadhurNeural"


def test_cache_has_devanagari_phrases_for_the_hindi_voice(friend):
    parts = tts.spoken_parts(["Ho gaya!", "Done."], "en-IN-PrabhatNeural")
    assert parts == [("हो गया!", "hi-IN-MadhurNeural"), ("Done.", "en-IN-PrabhatNeural")]


# ---------------------------------------------------------------- "Hmm..." in the reply's voice
@pytest.mark.parametrize("said", ["Hmm...", "Mm-hmm...", "Hmmmm.", "Oh wow!", "Hm"])
def test_sounds_are_no_language(said):
    assert devanagari.only_sounds(said)


@pytest.mark.parametrize("said", ["Hmm, haan...", "Acha...", "Oh no!", "Hmm, okay.", "हम्म", ""])
def test_words_are_not_only_sounds(said):
    assert not devanagari.only_sounds(said)


def test_hmm_alone_takes_the_reply_language():
    assert devanagari.plan("Hmm...", "hi") == [Part("Hmm...", "hi")]
    assert devanagari.plan("Mm-hmm...", "hi") == [Part("Mm-hmm...", "hi")]
    assert devanagari.plan("Hmm...") == [Part("Hmm...", "en")]


def test_hmm_goes_with_the_sentence_next_to_it():
    assert devanagari.plan("Hmm. Theek hai yaar, kal karte hain.")[0] == Part("Hmm.", "hi")
    assert devanagari.plan("Hmm. That is a good point.", "hi")[0] == Part("Hmm.", "en")
    assert devanagari.plan("Ho gaya! Hmm...", "en")[1] == Part("Hmm...", "hi")


def test_lean_follows_the_language_mode(friend):
    language.set_mode("hindi")
    assert language.lean() == "hi"
    language.set_mode("hinglish")
    assert language.lean() == "hi"
    language.set_mode("english")
    assert language.lean() == "en"


def test_thinking_filler_is_spoken_by_the_hindi_voice_in_hindi_mode(friend, monkeypatch):
    from jarvis import persona

    language.set_mode("hindi")
    said = []
    v = voice.Voice(text_mode=True)
    monkeypatch.setattr(v, "_tts_ok", True, raising=False)
    monkeypatch.setattr(v, "_hushed", False, raising=False)
    monkeypatch.setattr(v, "_synthesise", lambda part: said.append(part) or None)
    monkeypatch.setattr(v, "_queue", type("Q", (), {"put": lambda self, item: item[1].set()})())
    for line in persona.PHRASES["thinking"][persona.FRIEND] + persona.PHRASES["thinking"][persona.PROFESSIONAL]:
        v.speak(line)
    assert said and all(part.lang == "hi" for part in said)


def test_hmm_is_cached_for_both_voices(friend):
    parts = tts.spoken_parts(["Hmm..."], "en-IN-PrabhatNeural")
    assert parts == [("Hmm...", "en-IN-PrabhatNeural"), ("Hmm...", "hi-IN-MadhurNeural")]


# ---------------------------------------------------------------- language modes
@pytest.mark.parametrize("said, asked", [
    ("Hindi mein baat karo", ("mode", "hindi", False)),
    ("proper Hindi mein bolo", ("mode", "hindi", False)),
    ("pure hindi mein baat kar", ("mode", "hindi", False)),
    ("hamesha Hindi mein baat karna", ("mode", "hindi", True)),
    ("English mein bolo", ("mode", "english", False)),
    ("Hinglish mein baat karo", ("mode", "hinglish", False)),
    ("is baat ko Hindi mein bata", ("once", "hindi")),
    ("what's the time", None),
])
def test_language_requests(said, asked):
    assert language.request(said) == asked


def test_mode_switching_persists_for_the_session(friend):
    ctx = make_ctx()
    assert handle(ctx, "Hindi mein baat karo") == "reply language"
    assert language.mode() == "hindi" and ctx.voice.last == "ठीक है, अब से हिंदी में बात करूँगा।"
    assert "natural spoken Hindi" in language.ai_rule()
    assert config.LANGUAGE != "hindi" and "LANGUAGE" not in settings_store.load()  # this session only
    handle(ctx, "English mein bolo")
    assert language.mode() == "english" and "English only" in language.ai_rule()


def test_hamesha_saves_the_profile_language(friend):
    ctx = make_ctx()
    handle(ctx, "hamesha Hindi mein baat karna")
    assert config.LANGUAGE == "hindi" and settings_store.load().get("LANGUAGE") == "hindi"
    language.reset()  # a new session
    assert language.mode() == "hindi"


def test_one_off_re_says_the_last_answer(friend, monkeypatch):
    from jarvis.skills import ai

    monkeypatch.setattr(config, "AI_API_KEY", "test")
    sent = []
    monkeypatch.setattr(ai, "complete", lambda system, history, text, max_tokens=150: sent.append((system, text)) or (
        200, "पानी पीती रह और हर घंटे थोड़ा टहल ले।"))
    ctx = make_ctx()
    ctx.state["last_answer"] = "Drink water and take a short walk every hour."
    assert handle(ctx, "is baat ko Hindi mein bata") == "say again in"
    system, text = sent[0]
    assert text == "Drink water and take a short walk every hour."
    assert "Keep every point" in system and "don't summarise" in system
    assert ctx.voice.said == ["पानी पीती रह और हर घंटे थोड़ा टहल ले।"]
    assert language.mode() is None  # one answer only


def test_one_off_without_ai_writes_hinglish_in_devanagari(friend):
    ctx = make_ctx()
    ctx.state["last_answer"] = "Theek hai, kal subah yaad dila dunga."
    handle(ctx, "isko Hindi mein bata")
    assert ctx.voice.said == ["ठीक है, कल सुबह याद दिला दूँगा।"]


def test_learned_style_ignores_one_offs():
    from jarvis import learning

    learning.learn_style("isko Hindi mein bata")
    assert not learning.load()["style"].get("language")
    learning.learn_style("Hindi mein baat karo")
    assert learning.load()["style"]["language"] == "hindi"  # not "hinglish"


def test_fixed_skill_replies_are_said_in_hindi_in_hindi_mode(friend, monkeypatch):
    from datetime import datetime as real

    from jarvis.skills import general

    class Clock(real):
        @classmethod
        def now(cls, tz=None):
            return real(2026, 12, 9, 16, 8)

    monkeypatch.setattr(general, "datetime", Clock)
    ctx = make_ctx()
    handle(ctx, "kitne baje hain")
    assert ctx.voice.last == "It's 4:08 PM."  # no mode asked for: as before
    language.set_mode("hindi")
    handle(ctx, "kitne baje hain")
    assert ctx.voice.last == "अभी शाम के 4:08 बजे हैं।"
    handle(ctx, "what's the date today")
    assert ctx.voice.last == "आज बुधवार, 9 दिसंबर 2026 है।"
    assert language.localize("Opening Chrome and Spotify.") == "Chrome और Spotify खोल रहा हूँ।"
    assert language.localize("It's 9:00 AM.") == "अभी सुबह के 9 बजे हैं।"
    language.set_mode("english")
    assert language.localize("Opening Notepad.") == "Opening Notepad."


def test_jokes_in_hindi_mode(friend, monkeypatch):
    from jarvis.skills import ai

    language.set_mode("hindi")
    ctx = make_ctx()
    handle(ctx, "ek joke sunao")
    assert devanagari.is_hindi(ctx.voice.last)  # no AI: one of the Hindi ones
    monkeypatch.setattr(config, "AI_API_KEY", "test")
    monkeypatch.setattr(ai, "complete", lambda system, *a, **k: (200, "मैंने phone से कहा, थोड़ा space दे।"))
    handle(ctx, "ek joke sunao")
    assert ctx.voice.last == "मैंने phone से कहा, थोड़ा space दे।"


# ---------------------------------------------------------------- the grammar fixer on Devanagari
@pytest.mark.parametrize("before, after", [
    ("तू कैसा है?", "तू कैसी है?"),
    ("तू कर लेगा?", "तू कर लेगी?"),
    ("मैं कर दूँगी।", "मैं कर दूँगा।"),
    ("tu kaisa hai?", "tu kaisi hai?"),
    ("Kya aapko music sunna chahti ho?", "Kya tujhe music sunna chahti hai?"),
    ("Kya aapko chai chahiye, tu bata?", "Kya tujhe chai chahiye, tu bata?"),
    ("क्या आपको चाय चाहिए, तू बता?", "क्या तुझे चाय चाहिए, तू बता?"),
])
def test_grammar_fixer_reads_devanagari_and_keeps_one_you(friend, before, after):
    assert grammar.fix(before) == after


def test_one_form_of_you_is_left_alone(friend):
    assert grammar.fix("Aap kaisi hain?") == "Aap kaisi hain?"
    assert grammar.fix("Tum kaisi ho?") == "Tum kaisi ho?"


# ---------------------------------------------------------------- edge-tts: retries, backoff, no audio
class NoAudioReceived(Exception):
    pass


def engine_with(results, monkeypatch, tmp_path):
    """An EdgeTTS whose downloads return / raise `results` in turn."""
    monkeypatch.setattr(config, "TTS_CACHE_DIR", tmp_path / "tts")
    engine = tts.EdgeTTS.__new__(tts.EdgeTTS)
    engine.voice, engine.rate, engine._down_until = "en-IN-PrabhatNeural", "+0%", 0.0
    engine._lock, engine.stats, engine._last_contact, engine._loop = threading.Lock(), tts.Stats(), 0.0, None
    engine.calls = []

    def download(text, timeout, rate=None, voice=None):
        engine.calls.append((text, timeout, voice))
        result = results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    engine._download = download
    return engine


def test_tts_retries_with_backoff(monkeypatch, tmp_path):
    slept = []
    monkeypatch.setattr(tts.time, "sleep", slept.append)
    monkeypatch.setattr(tts, "BACKOFF", 0.5)
    engine = engine_with([TimeoutError(), TimeoutError(), b"mp3"], monkeypatch, tmp_path)
    long = "Aaj ka din bahut lamba tha, thoda aaram kar le aur paani peeti reh, theek hai?"
    assert engine.synth(long) == b"mp3"
    assert slept == [0.5, 1.0] and [c[1] for c in engine.calls] == [6.0] * 3
    assert engine.available and engine.stats.counts["timeouts"] == 2 and engine.stats.counts["retried"] == 1
    assert engine.stats.timeout_rate() == pytest.approx(2 / 3)


def test_tts_gives_up_after_the_retries(monkeypatch, tmp_path):
    monkeypatch.setattr(tts.time, "sleep", lambda s: None)
    engine = engine_with([TimeoutError()] * 3, monkeypatch, tmp_path)
    with pytest.raises(TimeoutError):
        engine.synth("x" * 80)
    assert len(engine.calls) == 3 and not engine.available and engine.stats.counts["fell_back"] == 1
    assert engine.stats.summary().startswith("3 requests, 3 timed out (100%)")


def test_no_audio_twice_is_the_texts_fault_not_the_services(monkeypatch, tmp_path):
    monkeypatch.setattr(tts.time, "sleep", lambda s: None)
    engine = engine_with([NoAudioReceived(), NoAudioReceived()], monkeypatch, tmp_path)
    with pytest.raises(tts.Unsayable):
        engine.synth("मैं ठीक हूँ", voice="hi-IN-MadhurNeural")
    assert len(engine.calls) == 2 and engine.available  # asked once more, not marked down
    assert engine.calls[0][2] == "hi-IN-MadhurNeural"


def test_no_audio_once_is_asked_again(monkeypatch, tmp_path):
    """Live: the service sometimes sends nothing for a fine sentence, and the next try works."""
    monkeypatch.setattr(tts.time, "sleep", lambda s: None)
    engine = engine_with([NoAudioReceived(), b"mp3"], monkeypatch, tmp_path)
    assert engine.synth("Sorry, that was my mistake.") == b"mp3" and len(engine.calls) == 2


def test_hindi_and_english_are_cached_apart(monkeypatch, tmp_path):
    engine = engine_with([b"en", b"hi"], monkeypatch, tmp_path)
    assert engine.synth("Ok.") == b"en" and engine.synth("Ok.", voice="hi-IN-MadhurNeural") == b"hi"
    assert engine.synth("Ok.") == b"en" and engine.synth("Ok.", voice="hi-IN-MadhurNeural") == b"hi"
    assert len(engine.calls) == 2


def test_stats_are_logged_per_hour(caplog):
    now = [3600 * 10 + 5]
    stats = tts.Stats(clock=lambda: now[0])
    for kind in ("requests", "requests", "timeouts"):
        stats.note(kind)
    assert stats.timeout_rate() == 0.5
    now[0] += 3600
    with caplog.at_level("INFO", logger="jarvis.tts"):
        stats.note("requests")
    assert "2 requests, 1 timed out (50%)" in caplog.text and stats.counts["requests"] == 1


# ---------------------------------------------------------------- the offline Hindi voice
def test_offline_voice_selection():
    voices = [sapi_voices.Voice("Microsoft Zira Desktop", {"409"}, "Female"),
              sapi_voices.Voice("Microsoft David Desktop", {"409"}, "Male"),
              sapi_voices.Voice("Microsoft Kalpana", {"439"}, "Female"),
              sapi_voices.Voice("Microsoft Hemant", {"439"}, "Male")]
    assert sapi_voices.pick(voices, "hi").name == "Microsoft Hemant"           # male, like Jarvis
    assert sapi_voices.pick(voices, "hi", male=False).name == "Microsoft Kalpana"
    assert sapi_voices.pick(voices, "hi", wanted="kalpana").name == "Microsoft Kalpana"
    assert sapi_voices.pick(voices[1:3], "hi").name == "Microsoft Kalpana"     # only a female one: still Hindi
    assert sapi_voices.pick(voices, "en").name == "Microsoft David Desktop"
    assert sapi_voices.pick(voices[:2], "hi") is None


class FakeSapi:
    def __init__(self):
        self.spoken, self.Voice = [], "David"

    def Speak(self, text, flags):
        if text:
            self.spoken.append((self.Voice, text))

    def WaitUntilDone(self, ms):
        return True


def offline_voice(monkeypatch, hindi):
    v = voice.Voice.__new__(voice.Voice)
    v._stop_speech, v._control, v._player, v._hindi_sapi = threading.Event(), None, None, hindi
    return v


def test_hindi_is_spoken_by_the_windows_hindi_voice(monkeypatch):
    hemant = sapi_voices.Voice("Microsoft Hemant", {"439"}, "Male", token="HemantToken")
    v, sapi = offline_voice(monkeypatch, hemant), FakeSapi()
    v._speak_offline(None, sapi, Part("मैं ठीक हूँ।", "hi"))
    v._speak_offline(None, sapi, Part("All good.", "en"))
    assert sapi.spoken == [("HemantToken", "मैं ठीक हूँ।"), ("David", "All good.")]


def test_no_hindi_voice_means_no_english_accent(monkeypatch):
    from jarvis import cache

    v, sapi = offline_voice(monkeypatch, None), FakeSapi()
    v._speak_offline(None, sapi, Part("मैं ठीक हूँ।", "hi"))
    v._speak_offline(None, sapi, Part("तू बता।", "hi"))
    assert sapi.spoken == [("David", sapi_voices.INSTALL_HINT)]  # told once how to install one; Hindi only shown
    assert "Add voices, Hindi" in sapi_voices.INSTALL_HINT
    assert cache.get(voice.Voice.HINT_KEY, 3600)  # and never again, in later sessions too


# ---------------------------------------------------------------- the echo reference while the offline voice talks
class FakeReference:
    def __init__(self):
        self.started, self.stopped = [], 0

    def start(self, pcm, text=""):
        self.started.append((len(pcm), text))

    def stop(self):
        self.stopped += 1


class FakeSound:
    def __init__(self, samples):
        self.samples = samples

    def play(self):
        return None  # finished at once


class FakePygame:
    class sndarray:
        @staticmethod
        def make_sound(samples):
            return FakeSound(samples)

        @staticmethod
        def array(sound):
            return sound.samples


def test_offline_speech_feeds_the_echo_canceller():
    player = tts.Player.__new__(tts.Player)
    player._pygame, player.rate, player.channels = FakePygame, 24000, 1
    switches, reference = [], FakeReference()
    control = tts.Control(reference, on_switch=lambda a, b: switches.append((a, b)))
    player.play_sound(FakeSound(np.zeros(2400, np.int16)), threading.Event(), control, "neural")
    control.use("neural-hi")
    pcm = (np.sin(np.arange(24000) / 5) * 31000).astype(np.int16).tobytes()  # David's near-clipping peaks
    assert player.play_pcm(pcm, 24000, threading.Event(), control, "मैं ठीक हूँ।", source="offline-hi")
    assert reference.started[-1] == (16000, "मैं ठीक हूँ।") and reference.stopped == 2
    assert switches == [("neural-hi", "offline-hi")]


def test_even_level_keeps_the_offline_voice_clear_of_clipping():
    loud = (np.sin(np.arange(24000) / 5) * 31640).astype(np.int16)
    out = tts.even_level(loud)
    assert np.abs(out).max() <= tts.PEAK + 1
    assert len(tts.even_level(np.zeros(0))) == 0


def test_a_voice_switch_relearns_the_echo_floor(monkeypatch):
    from jarvis import duplex

    processor = duplex.Processor(duplex.Reference())
    old = processor.floor_raw, processor.floor_out
    v = voice.Voice.__new__(voice.Voice)
    v.duplex = processor
    v._voice_switched("neural-hi", "neural-en")  # both neural: same echo level
    assert (processor.floor_raw, processor.floor_out) == old
    v._voice_switched("neural-hi", "offline-en")
    assert processor.floor_raw is not old[0] and processor.floor_out is not old[1]


def test_neural_no_audio_falls_to_offline_without_marking_down(monkeypatch):
    from concurrent.futures import Future

    v = voice.Voice.__new__(voice.Voice)
    v._neural, v._stop_speech, v._control = None, threading.Event(), None
    failed = Future()
    failed.set_exception(tts.Unsayable("no audio"))
    started = time.monotonic()
    assert v._play_neural(failed, Part("—", "hi")) is False and time.monotonic() - started < 1
