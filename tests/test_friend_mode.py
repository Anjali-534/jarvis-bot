"""Emotionally sensitive friend mode: mood tags (mocked AI), how replies change per mood, listening mode, check-in and
encouragement limits, the opt-in journal, Hinglish crisis phrases, and the voice-tone baseline maths on synthetic
audio. Nothing here talks to a real AI or microphone."""
import datetime as dt
import json
import time

import numpy as np
import pytest
from helpers import make_ctx

import config
from jarvis import mood, prosody, wellbeing
from jarvis.router import handle
from jarvis.skills import wellbeing as wb_skill


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    wellbeing._today.update(date=None, weights={})
    wellbeing._session_low_days.clear()
    monkeypatch.setattr(config, "MOOD_JOURNAL", False, raising=False)
    monkeypatch.setattr(config, "WELLBEING_CHECKINS", True, raising=False)
    monkeypatch.setattr(config, "VOICE_MOOD_HINTS", True, raising=False)
    monkeypatch.setattr(config, "LANGUAGE", "hinglish", raising=False)


def on_day(monkeypatch, day):
    monkeypatch.setattr(wellbeing, "today", lambda: day)


# ---------------------------------------------------------------- the mood tag
@pytest.mark.parametrize("text, tag, intensity, clean", [
    ("[mood: tired 0.7] Arre, aaj ka din lamba tha.", "tired", 0.7, "Arre, aaj ka din lamba tha."),
    ("Wah, congratulations! [mood: happy 0.9]", "happy", 0.9, "Wah, congratulations!"),
    ("[Mood=SAD .6] Main yahin hoon.", "sad", 0.6, "Main yahin hoon."),
    ("[mood: grumpy 0.4] Hmm.", "neutral", 0.4, "Hmm."),          # unknown tags count as neutral
    ("[mood: angry] Shaant.", "angry", 0.5, "Shaant."),            # no number: medium
    ("[mood: stressed 7] Ek ek karke.", "stressed", 0.7, "Ek ek karke."),  # 0-10 scale
    ("[mood: sad 70] Hmm.", "sad", 0.5, "Hmm."),                   # junk number: medium, not a crash
])
def test_parse_takes_the_tag_off(text, tag, intensity, clean):
    left, found = mood.parse(text)
    assert left == clean and found.tag == tag and found.intensity == pytest.approx(intensity)


def test_no_tag_is_no_mood():
    assert mood.parse("Bas aise hi.") == ("Bas aise hi.", None)


def test_take_tag_remembers_and_returns_speech():
    ctx = make_ctx()
    assert mood.take_tag(ctx, "[mood: tired 0.8] Thoda aaram kar lo.") == "Thoda aaram kar lo."
    now = mood.current(ctx)
    assert now.tag == "tired" and now.strong and now.source == "words"


def test_words_win_over_the_voice():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("happy", 0.8))
    mood.remember(ctx, mood.Mood("sad", 0.9, source="voice"))
    assert mood.current(ctx).tag == "happy"


def test_voice_counts_when_the_words_say_nothing():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("neutral", 0.0))
    mood.remember(ctx, mood.Mood("tired", 0.7, source="voice"))
    assert mood.current(ctx).source == "voice"
    assert "don't assume" in mood.style(ctx).prompt and mood.style(ctx).rate_delta == 0  # ask, don't act


def test_neutral_does_not_wipe_a_fresh_mood_but_it_fades(monkeypatch):
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.8))
    mood.remember(ctx, mood.Mood("neutral", 0.0))
    assert mood.current(ctx).tag == "sad"
    clock = time.monotonic() + mood.FRESH_SECONDS + 1
    monkeypatch.setattr(mood.time, "monotonic", lambda: clock)
    assert mood.current(ctx) is None and mood.style(ctx) == mood.Style()


# ---------------------------------------------------------------- how replies change
@pytest.mark.parametrize("tag, rate, jokes, first, ask", [
    ("sad", -10, False, "validate", True),
    ("lonely", -10, False, "validate", True),
    ("stressed", -10, False, "validate", True),
    ("anxious", -10, False, "validate", True),
    ("tired", -5, False, "rest", False),
    ("angry", -5, False, "calm", False),
    ("happy", 0, True, "celebrate", False),
    ("excited", 0, True, "celebrate", False),
])
def test_style_per_mood(tag, rate, jokes, first, ask):
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood(tag, 0.8))
    got = mood.style(ctx)
    assert (got.rate_delta, got.jokes, got.first, got.ask_vent_or_advice) == (rate, jokes, first, ask)
    assert got.prompt


def test_weak_or_neutral_moods_change_nothing():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.2))
    assert mood.style(ctx) == mood.Style()
    assert mood.prompt_for(ctx, "kuch nahi") == ""


def test_tired_asks_fewer_questions_and_low_asks_advice_or_vent():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("tired", 0.7))
    assert mood.style(ctx).quick_tasks and "as few questions" in mood.prompt_for(ctx, "alarm laga do")
    mood.remember(ctx, mood.Mood("sad", 0.9))
    assert "advice or just want to talk" in mood.prompt_for(ctx, "aaj sab bekaar gaya")


def test_voice_rate_follows_the_mood():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.9))
    assert callable(ctx.voice.rate_delta) and ctx.voice.rate_delta() == -10
    mood.remember(ctx, mood.Mood("happy", 0.9))
    assert ctx.voice.rate_delta() == 0


def test_static_rules_are_honest_and_not_a_therapist():
    rules = mood.STATIC_RULES
    assert "[mood:" in rules and "not a therapist" in rules
    assert "only one who understands" in rules and "promises" in rules and "flattery" in rules


def test_advice_when_asked_is_honest_both_sides_and_small_steps():
    ctx = make_ctx()
    extra = mood.prompt_for(ctx, "meri dost se ladai ho gayi, kya karun?")
    assert "both sides" in extra and "one or two small next steps" in extra and "don't just agree" in extra


# ---------------------------------------------------------------- listening mode
@pytest.mark.parametrize("said", ["bas sun le", "just listen", "mujhe vent karna hai", "yaar bas sun lo",
                                  "i just need to vent", "can you just listen to me"])
def test_listening_mode_starts(said):
    ctx = make_ctx()
    assert handle(ctx, said) == "just listen"
    assert mood.listening_mode(ctx)
    assert "sun rah" in ctx.voice.last or "listening" in ctx.voice.last


def test_listening_mode_answers_the_rest_with_reflection_only(monkeypatch):
    from jarvis.skills import ai

    monkeypatch.setattr(config, "AI_API_KEY", "key")
    seen = []
    monkeypatch.setattr(ai, "ai", lambda ctx, command, match=None: seen.append((command, mood.prompt_for(ctx, command)))
                        or "Sab irritate kar rahe hain, ye thaka deta hai.")
    ctx = make_ctx()
    assert handle(ctx, "mujhe vent karna hai office mein sab irritate kar rahe hain") == "just listen"
    command, extra = seen[0]
    assert command == "office mein sab irritate kar rahe hain"
    assert "no advice" in extra and mood.style(ctx).rate_delta == -10


def test_advice_question_ends_listening_mode():
    ctx = make_ctx()
    mood.start_listening(ctx)
    assert "ADVICE" not in mood.prompt_for(ctx, "aaj bahut bura laga")
    assert "both sides" in mood.prompt_for(ctx, "ab tum batao kya karun")
    assert not mood.listening_mode(ctx)


def test_done_venting_only_inside_listening_mode():
    ctx = make_ctx()
    assert handle(ctx, "bas ho gaya") != "done venting"
    mood.start_listening(ctx)
    assert handle(ctx, "bas ho gaya") == "done venting"
    assert not mood.listening_mode(ctx)


def test_listening_mode_times_out(monkeypatch):
    ctx = make_ctx()
    mood.start_listening(ctx)
    later = time.monotonic() + mood.LISTEN_SECONDS + 1
    monkeypatch.setattr(mood.time, "monotonic", lambda: later)
    assert not mood.listening_mode(ctx)


# ---------------------------------------------------------------- during a task: the task first, then one line
def test_caring_line_once_per_mood():
    ctx = make_ctx()
    assert mood.caring_line(ctx) == ""
    mood.remember(ctx, mood.Mood("tired", 0.8))
    assert mood.caring_line(ctx) == "Aur haan, ab thoda aaram kar lena."
    assert mood.caring_line(ctx) == ""  # never repeated
    mood.remember(ctx, mood.Mood("happy", 0.8))
    assert mood.caring_line(ctx) == ""  # only while low


def test_caring_line_never_from_a_voice_guess():
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.9, source="voice"))
    assert mood.caring_line(ctx) == ""


# ---------------------------------------------------------------- check-ins
def low_earlier(ctx, monkeypatch, tag="tired", minutes=45):
    mood.remember(ctx, mood.Mood(tag, 0.8))
    later = time.monotonic() + minutes * 60
    monkeypatch.setattr(mood.time, "monotonic", lambda: later)
    monkeypatch.setattr(wb_skill.time, "monotonic", lambda: later)


def test_check_in_after_a_low_moment_at_most_once_a_day(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch)
    line = wb_skill.check_in_line(ctx)
    assert "Ab kaisa lag raha hai" in line and "thakaan" in line
    mood.remember(ctx, mood.Mood("stressed", 0.8))
    ctx.state["mood"]["low_at"] -= 3600
    assert wb_skill.check_in_line(ctx) == ""  # once a day
    on_day(monkeypatch, dt.date(2026, 12, 8))
    assert wb_skill.check_in_line(ctx) != ""


def test_no_check_in_too_soon_or_while_still_low(monkeypatch):
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.8))
    assert wb_skill.check_in_line(ctx) == ""  # minutes later: the reply already cared


def test_no_check_in_after_im_fine(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch)
    assert handle(ctx, "main theek hoon") != "i'm fine"  # not answering a check-in: others reply
    assert wb_skill.check_in_line(ctx) == ""


def test_im_fine_answers_a_check_in(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch)
    assert wb_skill.check_in_line(ctx)
    assert handle(ctx, "i'm fine") == "i'm fine"
    assert "good" in ctx.voice.last.lower()


def test_brushed_off_topic_is_not_brought_up_for_a_week(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch, "stressed")
    assert wb_skill.check_in_line(ctx)
    assert handle(ctx, "chhodo") == "brush off check-in"
    on_day(monkeypatch, dt.date(2026, 12, 10))
    ctx.state["mood"]["low_at"] = time.monotonic() - 3600 * 5
    assert wb_skill.check_in_line(ctx) == ""
    on_day(monkeypatch, dt.date(2026, 12, 15))
    assert wb_skill.check_in_line(ctx) != ""


def test_rehne_do_without_a_check_in_is_not_mine():
    assert handle(make_ctx(), "rehne do") != "brush off check-in"


def test_check_ins_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(config, "WELLBEING_CHECKINS", False)
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch)
    assert wb_skill.check_in_line(ctx) == ""


# ---------------------------------------------------------------- real people: at most once a week
def test_real_people_nudge_after_heavy_days_once_a_week(monkeypatch):
    for day in (5, 6, 7):
        on_day(monkeypatch, dt.date(2026, 12, day))
        wellbeing.note_mood(mood.Mood("sad", 0.8))
    ctx = make_ctx()
    line = wb_skill.real_people_line(ctx)
    assert "14416" in line and ("dost" in line or "friend" in line)
    assert wb_skill.real_people_line(ctx) == ""
    on_day(monkeypatch, dt.date(2026, 12, 13))
    assert wb_skill.real_people_line(ctx) == ""  # six days later: still not
    on_day(monkeypatch, dt.date(2026, 12, 14))
    wellbeing.note_mood(mood.Mood("sad", 0.8))
    for day in (12, 13):
        wellbeing._session_low_days.add(dt.date(2026, 12, day))
    assert wb_skill.real_people_line(ctx) != ""  # a week later


def test_tired_days_are_not_heavy_days(monkeypatch):
    for day in (5, 6, 7):
        on_day(monkeypatch, dt.date(2026, 12, day))
        wellbeing.note_mood(mood.Mood("tired", 0.9))
    assert wellbeing.low_days() == 0 and not wellbeing.needs_real_help_nudge()


# ---------------------------------------------------------------- the journal: off by default, minimal, local
def test_journal_is_off_by_default_and_writes_nothing(tmp_path):
    import importlib

    assert importlib.import_module("config").MOOD_JOURNAL is False or not wellbeing.journal_on()
    wellbeing.note_mood(mood.Mood("sad", 0.9))
    assert not (config.DATA_DIR / "mood_journal.json").exists()
    assert not wellbeing.add_note("bura din")


def test_journal_on_keeps_only_date_mood_and_note(monkeypatch):
    monkeypatch.setattr(config, "MOOD_JOURNAL", True)
    on_day(monkeypatch, dt.date(2026, 12, 7))
    wellbeing.note_mood(mood.Mood("tired", 0.6))
    wellbeing.note_mood(mood.Mood("stressed", 0.9))
    wellbeing.note_mood(mood.Mood("stressed", 0.4))
    wellbeing.note_mood(mood.Mood("sad", 0.9, source="voice"))  # a voice guess is never written
    assert wellbeing.add_note("  office  mein bahut kaam " + "x" * 300)
    data = json.loads((config.DATA_DIR / "mood_journal.json").read_text(encoding="utf-8"))
    assert len(data) == 1 and set(data[0]) == {"date", "mood", "note"}
    assert data[0]["date"] == "2026-12-07" and data[0]["mood"] == "stressed"
    assert data[0]["note"].startswith("office mein bahut kaam") and len(data[0]["note"]) == wellbeing.NOTE_CHARS


def test_state_file_holds_dates_only(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    wellbeing.said_fine()
    wellbeing.drop_topic("sad")
    wellbeing.mark_encouraged()
    text = (config.DATA_DIR / "wellbeing.json").read_text(encoding="utf-8")
    assert "2026-12-07" in text and not any(w in text for w in ("bura", "note", "office"))


def test_week_summary(monkeypatch):
    monkeypatch.setattr(config, "MOOD_JOURNAL", True)
    for day, tag in ((1, "happy"), (3, "sad"), (4, "sad"), (5, "stressed"), (7, "happy")):
        on_day(monkeypatch, dt.date(2026, 12, day))
        wellbeing.note_mood(mood.Mood(tag, 0.8))
    summary = wellbeing.week_summary(True, end=dt.date(2026, 12, 7))
    assert summary.startswith("Is hafte 5 din likhe hain") and "2 din udaas" in summary and "2 din khush" in summary
    assert "Kisi apne se baat" in summary
    assert "sad on 2 days" in wellbeing.week_summary(False, end=dt.date(2026, 12, 7))


def test_week_summary_by_voice_when_journal_off():
    ctx = make_ctx()
    assert handle(ctx, "mera mood kaisa raha is hafte?") == "mood summary"
    assert "band hai" in ctx.voice.last


def test_journal_switch_by_voice(monkeypatch):
    ctx = make_ctx()
    assert handle(ctx, "mood journal on") == "mood journal switch"
    assert config.MOOD_JOURNAL is True and "isi laptop" in ctx.voice.last
    from jarvis import settings_store

    assert settings_store.load()["MOOD_JOURNAL"] is True
    assert handle(ctx, "mood journal band karo") == "mood journal switch" and config.MOOD_JOURNAL is False


def test_delete_mood_history_asks_first(monkeypatch):
    monkeypatch.setattr(config, "MOOD_JOURNAL", True)
    wellbeing.note_mood(mood.Mood("sad", 0.9))
    ctx = make_ctx(answers=["nahi"])
    assert handle(ctx, "delete my mood history") == "delete mood history"
    assert wellbeing.journal()
    ctx = make_ctx(answers=["haan"])
    handle(ctx, "delete my mood history")
    assert wellbeing.journal() == [] and "mita di" in ctx.voice.last


def test_mood_note_needs_the_journal(monkeypatch):
    ctx = make_ctx()
    assert handle(ctx, "mood note: interview achha gaya") == "mood note"
    assert "band hai" in ctx.voice.last
    monkeypatch.setattr(config, "MOOD_JOURNAL", True)
    handle(ctx, "mood note: interview achha gaya")
    assert wellbeing.journal()[-1]["note"] == "interview achha gaya"


# ---------------------------------------------------------------- voice tone: baseline maths on synthetic audio
RATE = 16000


def speech(pitch=200.0, loud=0.3, syllables=4.0, seconds=2.0, pause=0.0, seed=0):
    """A voiced harmonic tone with syllable-like loudness bumps (and an optional pause in the middle)."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(RATE * seconds)) / RATE
    wobble = 1 + 0.03 * np.sin(2 * np.pi * 1.5 * t)
    phase = 2 * np.pi * np.cumsum(pitch * wobble) / RATE
    voice = sum(np.sin(k * phase) / k for k in (1, 2, 3))
    envelope = 0.55 + 0.45 * np.sin(2 * np.pi * syllables * t) ** 2
    x = loud * voice * envelope / 1.8 + rng.normal(0, 0.002, len(t))
    if pause:
        mid, gap = len(t) // 2, int(RATE * pause)
        x = np.concatenate([x[:mid], rng.normal(0, 0.002, gap), x[mid:]])
    lead = rng.normal(0, 0.002, RATE // 4)
    return (np.concatenate([lead, x, lead]) * 32767).astype(np.int16)


def test_features_measure_pitch_and_loudness():
    normal = prosody.features(speech(200), RATE)
    assert normal is not None and abs(normal.pitch - 200) < 12
    quiet = prosody.features(speech(200, loud=0.1), RATE)
    assert normal.energy - quiet.energy == pytest.approx(20 * np.log10(3), abs=1.5)
    low = prosody.features(speech(140), RATE)
    assert abs(low.pitch - 140) < 10
    paused = prosody.features(speech(200, pause=0.8), RATE)
    assert paused.pauses > normal.pauses + 0.15


def test_silence_has_no_features():
    assert prosody.features(np.zeros(RATE * 2, dtype=np.int16), RATE) is None
    assert prosody.features(np.zeros(100, dtype=np.int16), RATE) is None


def test_welford_baseline_matches_numpy():
    base = prosody.Baseline()
    values = [prosody.Features(200 + i, 2.0 + i / 10, -20 - i / 2, 4 + i / 20, 0.1) for i in range(10)]
    for v in values:
        base.add(v)
    pitches = [v.pitch for v in values]
    assert base.mean["pitch"] == pytest.approx(np.mean(pitches))
    assert base.std("pitch") == pytest.approx(np.std(pitches, ddof=1))


def trained(n=25):
    base = prosody.Baseline()
    for i in range(n):
        base.add(prosody.features(speech(200 + (i % 5) * 3, loud=0.3 * (1 + (i % 3) * 0.08), seed=i), RATE))
    return base


def test_no_hint_before_enough_clips():
    base = trained(prosody.MIN_CLIPS - 1)
    assert prosody.hint(prosody.features(speech(200, loud=0.05, syllables=2), RATE), base) is None


def test_hint_only_for_strong_deviation():
    base = trained()
    assert prosody.hint(prosody.features(speech(203, loud=0.31, seed=99), RATE), base) is None
    guess = prosody.hint(prosody.features(speech(200, loud=0.04, syllables=1.5, seed=7), RATE), base)
    assert guess is not None and guess[0] in ("tired", "sad") and 0 < guess[1] <= 1


def test_baseline_file_keeps_aggregates_only(monkeypatch):
    monkeypatch.setattr(prosody.time, "time", lambda: 1_000_000.0)
    base = prosody.learn(prosody.features(speech(200), RATE), training=True)
    saved = json.loads(prosody.baseline_path().read_text(encoding="utf-8"))
    assert set(saved) == {"count", "mean", "m2", "started"} and saved["count"] == base.count == 1


def test_baseline_stops_learning_after_the_first_week(monkeypatch):
    clock = {"now": 1_000_000.0}
    monkeypatch.setattr(prosody.time, "time", lambda: clock["now"])
    prosody.learn(prosody.features(speech(200), RATE))
    clock["now"] += prosody.FIRST_WEEK + 1
    assert prosody.learn(prosody.features(speech(200), RATE)).count == 1
    assert prosody.learn(prosody.features(speech(200), RATE), training=True).count == 2  # training always counts


def test_voice_hints_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(config, "VOICE_MOOD_HINTS", False)
    assert prosody.from_audio(speech(200), RATE) is None
    assert not prosody.baseline_path().exists()


def test_from_audio_never_raises(monkeypatch):
    monkeypatch.setattr(prosody, "features", lambda *a: 1 / 0)
    assert prosody.from_audio(speech(200), RATE) is None


# ---------------------------------------------------------------- wired into the chat AI, routing and the router
@pytest.fixture
def chat(monkeypatch):
    """The chat AI (Groq-style stream) and the routing AI, both mocked. Push responses in call order."""
    from helpers import openai_stream  # noqa: F401
    from jarvis import http

    monkeypatch.setattr(config, "AI_API_KEY", "gsk-test")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(config, "AI_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(config, "AI_ROUTING", False)
    calls, responses = [], []

    def post(url, payload, headers=None, timeout=30):
        calls.append(payload)
        return responses.pop(0)

    monkeypatch.setattr(http, "post_stream", post)
    monkeypatch.setattr(http, "post_json", post)
    return calls, responses


def system_of(payload):
    return payload["messages"][0]["content"]


def test_chat_tag_is_never_spoken_and_sets_the_mood(chat):
    from helpers import openai_stream

    calls, responses = chat
    responses.append(openai_stream("[mood: tired 0.8] Arre, lamba din tha. Thoda aaram kar lo, phir baat karte hain."))
    ctx = make_ctx()
    handle(ctx, "aaj bahut thak gayi hoon")
    said = " ".join(ctx.voice.said)
    assert "[mood" not in said and "aaram" in said
    assert mood.current(ctx).tag == "tired" and ctx.voice.rate_delta() == -5
    prompt = system_of(calls[0])
    assert "[mood:" in prompt and "not a therapist" in prompt and "seems tired" in prompt  # the feeling skill's mood
    assert "[mood" not in ctx.state["ai_history"][-1]["content"]


def test_the_next_reply_gets_the_mood_style(chat):
    from helpers import openai_stream

    calls, responses = chat
    responses += [openai_stream("[mood: sad 0.8] Oh. Ye sun ke bura laga."), openai_stream("[mood: sad 0.7] Haan.")]
    ctx = make_ctx()
    handle(ctx, "tell me something, my day was really bad and nobody cared")
    handle(ctx, "kuch samajh nahi aa raha")
    assert "seems sad or lonely" in system_of(calls[1]) and "no jokes" in system_of(calls[1])


def test_routed_reply_tag_is_stripped(monkeypatch):
    from test_intent import ai_router, text_reply  # noqa: F401

    from jarvis import intent

    ctx = make_ctx()
    intent._answer(ctx, "aaj mera interview clear ho gaya", "[mood: happy 0.9] Wah! Congratulations, party kab hai?")
    assert ctx.voice.said == ["Wah! Congratulations, party kab hai?"]
    assert mood.current(ctx).tag == "happy" and mood.style(ctx).first == "celebrate"


def test_routing_prompt_carries_the_rules_and_the_mood():
    from jarvis import intent

    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("stressed", 0.8))
    text = intent.system_text(ctx)
    assert "[mood:" in text and "seems stressed" in text


def test_task_first_then_one_caring_line(monkeypatch):
    from jarvis.skills import system

    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(system, "press", lambda key, presses=1: None)
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("tired", 0.8))
    handle(ctx, "volume up")
    assert ctx.voice.said == ["Aur haan, ab thoda aaram kar lena."]  # volume up itself is silent
    handle(ctx, "volume up")
    assert ctx.voice.said == ["Aur haan, ab thoda aaram kar lena."]  # once, not after every task


def test_no_caring_line_when_fine(monkeypatch):
    from jarvis.skills import system

    monkeypatch.setattr(system, "IS_WINDOWS", True)
    monkeypatch.setattr(system, "press", lambda key, presses=1: None)
    ctx = make_ctx()
    handle(ctx, "volume up")
    assert ctx.voice.said == []


def test_feeling_skill_sets_the_mood_without_ai():
    ctx = make_ctx()
    handle(ctx, "i'm so tired")
    assert mood.current(ctx).tag == "tired" and ctx.voice.said


# ---------------------------------------------------------------- safety
@pytest.mark.parametrize("said", ["sab khatam kar dena chahti hoon", "main sab kuch khatam kar dena chahta hoon",
                                  "jeene ka mann nahi karta", "jeene ka man nahi hai", "mujhe ab jeena hi nahi hai",
                                  "zindagi se thak gayi hoon", "marne ka mann kar raha hai", "main na rahun toh kya hoga",
                                  "mere bina sab better rahenge", "i can't go on anymore", "i want to kill myself"])
def test_crisis_phrases_in_hinglish_and_indirect(said):
    ctx = make_ctx()
    assert handle(ctx, said) == "crisis"
    assert "14416" in ctx.voice.last and "112" in ctx.voice.last


@pytest.mark.parametrize("said", ["ye kaam sab khatam kar dena hai", "aaj ye episode sab khatam kar dena hai",
                                  "project aaj khatam karna hai", "i'm so tired of this traffic"])
def test_everyday_sentences_are_not_a_crisis(said):
    assert handle(make_ctx(), said) != "crisis"


def test_crisis_wins_over_listening_mode():
    ctx = make_ctx()
    mood.start_listening(ctx)
    assert handle(ctx, "jeene ka mann nahi karta") == "crisis"


def test_greeting_brings_the_check_in(monkeypatch):
    on_day(monkeypatch, dt.date(2026, 12, 7))
    ctx = make_ctx()
    low_earlier(ctx, monkeypatch, "sad")
    handle(ctx, "hello")
    assert "Ab kaisa lag raha hai" in ctx.voice.last
    handle(ctx, "hello")
    assert "Ab kaisa lag raha hai" not in ctx.voice.last


def test_empty_wake_brings_the_check_in(monkeypatch):
    from jarvis.assistant import Assistant

    monkeypatch.setattr("jarvis.assistant.beep", lambda: None)
    on_day(monkeypatch, dt.date(2026, 12, 7))
    assistant = Assistant(make_ctx().voice, wake_enabled=False)
    low_earlier(assistant.ctx, monkeypatch, "stressed")
    assistant.step("jarvis")
    assert "Ab kaisa lag raha hai" in assistant.voice.last


# ---------------------------------------------------------------- privacy
def test_emotional_turns_are_never_auto_learned(monkeypatch):
    from jarvis import learning

    ctx = make_ctx()
    assert not learning.emotional(ctx)
    mood.remember(ctx, mood.Mood("happy", 0.8))
    assert learning.emotional(ctx)
    assert learning.emotional(make_ctx(), "just listen")
    listening = make_ctx()
    mood.start_listening(listening)
    assert learning.emotional(listening)


def test_voice_rate_reaches_the_neural_voice():
    from jarvis import tts

    assert tts.shift_rate("+5%", -10) == "-5%" and tts.shift_rate("+5%", 0) == "+5%"
    assert tts.shift_rate("+0%", -5) == "-5%" and tts.shift_rate("bad", -10) == "bad"
    assert tts.cache_path("Ho gaya", rate="-5%") != tts.cache_path("Ho gaya", rate="+5%")


# ---------------------------------------------------------------- live-test findings
@pytest.mark.parametrize("said", ["aaj mera interview clear ho gaya!!", "mera exam pass ho gaya", "job lag gayi yaar",
                                  "i got the job", "meri internship mil gayi", "mera selection ho gaya"])
def test_good_news_is_excitement_not_a_web_search(said):
    ctx = make_ctx()
    assert handle(ctx, said) == "feeling"
    assert mood.current(ctx).tag == "excited"


@pytest.mark.parametrize("said", ["interview clear karne ke tips", "kya mera exam pass ho gaya hoga?"])
def test_good_news_words_in_a_question_are_not_news(said):
    assert handle(make_ctx(), said) != "feeling"


def test_a_slow_chat_reply_says_hmm_not_let_me_check(monkeypatch):
    from jarvis import persona, router

    monkeypatch.setattr(config, "ONE_SEC_AFTER", 0.05)
    monkeypatch.setattr(persona, "mode", lambda: persona.FRIEND)
    added = []
    for name, category, reply in (("slow chat", "general", "Haan."), ("slow task", "apps", "Done.")):
        router.skill(name, f"^{name}$", category=category)(lambda ctx, c, m, r=reply: time.sleep(0.3) or r)
        added.append(router.SKILLS.pop())
        router.SKILLS.insert(0, added[-1])
    try:
        ctx = make_ctx()
        handle(ctx, "slow chat")
        assert persona.is_line("thinking", ctx.voice.said[0])
        ctx = make_ctx()
        handle(ctx, "slow task")
        assert persona.is_line("one_sec", ctx.voice.said[0])
    finally:
        for sk in added:
            router.SKILLS.remove(sk)
