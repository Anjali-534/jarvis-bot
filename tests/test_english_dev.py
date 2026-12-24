"""English words inside Hindi replies (live log, 2026-12-24: "Kaunsa match? India wala?" was shown and spoken as
"कौनसा match? इंदिअ वाला?": "India" went through the Hindi letter-by-letter speller)."""
import re
from pathlib import Path

import pytest

from jarvis import devanagari, english_dev

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- the real log
def test_india_is_never_spelled_letter_by_letter():
    assert devanagari.to_devanagari("Kaunsa match? India wala?") == "कौनसा match? इंडिया वाला?"
    assert "इंदिअ" not in devanagari.display("Kaunsa match? India wala?")
    hindi = [p.text for p in devanagari.plan("Kaunsa match? India wala?", lean="hi") if p.lang == "hi"]
    assert hindi and all("इंदिअ" not in text for text in hindi)  # spoken right too


# ---------------------------------------------------------------- the standard spellings
@pytest.mark.parametrize("word, dev", [("India", "इंडिया"), ("match", "मैच"), ("phone", "फ़ोन"), ("file", "फ़ाइल"),
                                       ("WhatsApp", "व्हाट्सएप"), ("laptop", "लैपटॉप"), ("whatsapp", "व्हाट्सएप")])
def test_the_dictionary_has_the_usual_spellings(word, dev):
    assert english_dev.standard(word) == dev
    assert english_dev.to_devanagari(word) == dev


@pytest.mark.parametrize("sentence, latin", [("Phone ki battery khatam ho gayi", "battery"),
                                             ("Laptop pe file khol de", "file"), ("Riya ko WhatsApp kar", "WhatsApp"),
                                             ("Aaj match hai kya", "match")])
def test_well_known_english_words_stay_in_latin_letters(sentence, latin):
    assert latin in devanagari.to_devanagari(sentence)


@pytest.mark.parametrize("sentence, expected", [
    ("Meera aur Rohan aa gaye", "मीरा और रोहन आ गए"),    # Indian names: Hindi spelling, as before
    ("Priya ko bata de", "प्रिया को बता दे"), ("Dhruv ki baat", "ध्रुव की बात"),
    ("Australia jaana hai", "ऑस्ट्रेलिया जाना है"),       # English names: the dictionary or their sounds
    ("Mike ne bola tha", "माइक ने बोला था"), ("Kolkata mein baarish hai", "कोलकाता में बारिश है"),
    ("Sania ka phone aaya", "सनिया का phone आया"),         # a final "ia" is "िया" even by Hindi rules
])
def test_names_are_written_the_right_way(sentence, expected):
    assert devanagari.to_devanagari(sentence) == expected


def test_devanagari_reads_back_as_the_english_word():
    assert devanagari.to_roman("इंडिया का मैच") == "India ka match"


# ---------------------------------------------------------------- by their sounds (the pronouncing dictionary)
@pytest.mark.parametrize("word, dev", [("india", "इंडिया"), ("laptop", "लैपटॉप"), ("match", "मैच"),
                                       ("computer", "कंप्यूटर"), ("school", "स्कूल"), ("meeting", "मीटिंग"),
                                       ("fire", "फ़ायर"), ("test", "टेस्ट"), ("microsoft", "माइक्रोसॉफ़्ट"),
                                       ("play", "प्ले"), ("station", "स्टेशन"), ("phone", "फ़ोन"), ("file", "फ़ाइल"),
                                       ("australia", "ऑस्ट्रेलिया"), ("canyon", "कैन्यन"), ("father", "फ़ादर"),
                                       ("happy", "हैपी"), ("string", "स्ट्रिंग")])
def test_english_sounds_become_hindis_spelling_of_english(word, dev):
    phones = english_dev.phonemes(word)
    assert phones, word
    assert english_dev.from_phonemes(phones, word) == dev


@pytest.mark.parametrize("word, dev", [("Mike", "माइक"), ("Kate", "केट"), ("india", "इंडिया"), ("blue", "ब्लू"),
                                       ("desk", "डेस्क"), ("laptop", "लैपटॉप")])
def test_a_word_the_dictionary_lacks_gets_a_phonetic_guess(word, dev):
    assert english_dev.from_phonemes(english_dev.guess_phonemes(word), word) == dev


def test_an_unknown_english_looking_name_is_never_left_half_converted():
    for word in ("Blackwood", "Thorncliffe", "Quixby"):
        dev = english_dev.english_name(word)
        assert dev and not re.search(r"[A-Za-z]", dev) and devanagari.has_devanagari(dev), word


def test_the_dictionary_is_bisected_not_loaded_into_a_dict():
    assert english_dev.phonemes("india") == ["IH1", "N", "D", "IY0", "AH0"]
    assert english_dev.phonemes("zzqxv") is None and english_dev.phonemes("o'clock") is None
    assert isinstance(english_dev._data["blob"], bytes) and english_dev._data["starts"].typecode == "I"
    assert len(english_dev._data["starts"]) > 100_000


def test_the_dictionary_ships_with_its_licence():
    assert (ROOT / "jarvis" / "assets" / "cmudict.dict.gz").stat().st_size < 1_200_000
    licence = (ROOT / "jarvis" / "assets" / "CMUDICT-LICENSE.txt").read_text(encoding="utf-8")
    assert "Carnegie Mellon University" in licence
    spec = (ROOT / "packaging" / "jarvis.spec").read_text(encoding="utf-8")
    assert "cmudict.dict.gz" in spec and "CMUDICT-LICENSE.txt" in spec
