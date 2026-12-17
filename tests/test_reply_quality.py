"""Replies that sound right: no cut-off fragments (a stream that ends early), a short line on rate limits, the
user's name opening a reply at most one time in five, and a closing "reply in Roman Hinglish" rule."""
import pytest
import requests
from helpers import StreamResponse, gemini_stream, make_ctx, openai_stream

import config
from jarvis import http, language, persona, personality
from jarvis.router import handle
from jarvis.skills import ai

GROQ = "https://api.groq.com/openai/v1"
PER_MINUTE = ('{"error":{"message":"Rate limit reached for model `qwen/qwen3.8-27b` on tokens per minute (TPM): '
              'Limit 8000, Used 7900, Requested 900.","type":"tokens","code":"rate_limit_exceeded"}}')
CHAT = "say something nice about mondays"  # no command pattern: goes to the chat AI


@pytest.fixture
def backends(monkeypatch):
    """Groq main, Gemini backup. Queue responses in backends['groq'] / backends['gemini']; calls are recorded."""
    monkeypatch.setattr(config, "AI_API_KEY", "groq-test-key")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")
    monkeypatch.setattr(config, "AI_BASE_URL", GROQ)
    monkeypatch.setattr(config, "AI_MODEL", "qwen/qwen3.8-27b")
    monkeypatch.setattr(config, "AI_REASONING_EFFORT", "none")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "gemini-test-key")
    queues = {"groq": [], "gemini": [], "calls": []}

    def post(url, payload, headers=None, timeout=None):
        who = "gemini" if "generativelanguage.googleapis.com" in url else "groq"
        queues["calls"].append({"who": who, "payload": payload})
        if not queues[who]:
            pytest.fail(f"unexpected request to {who}")
        response = queues[who].pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(http, "post_json", post)
    monkeypatch.setattr(http, "post_stream", post)
    monkeypatch.setattr(http, "get_json", lambda *a, **k: {"data": []})
    return queues


@pytest.fixture
def friend(monkeypatch):
    monkeypatch.setattr(config, "PERSONALITY", "friend")
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-PrabhatNeural")
    monkeypatch.setattr(config, "USER_GENDER", "female")


def who_was_asked(backends):
    return [c["who"] for c in backends["calls"]]


def groq_stream(text, finish=None, done=True, size=7):
    """An OpenAI-style stream of `text`; finish: the last chunk's finish_reason; done: ends with [DONE]."""
    events = [{"choices": [{"delta": {"content": text[i:i + size]}}]} for i in range(0, len(text), size)]
    if finish:
        events.append({"choices": [{"delta": {}, "finish_reason": finish}]})
    return StreamResponse(events + (["[DONE]"] if done else []))


def system_sent(backends, index=0):
    call = backends["calls"][index]
    if call["who"] == "groq":
        return call["payload"]["messages"][0]["content"]
    return call["payload"]["systemInstruction"]["parts"][0]["text"]


# ---------------------------------------------------------------- 1. cut-off replies
def test_a_reply_cut_by_the_token_cap_never_speaks_the_broken_sentence(backends):
    backends["groq"].append(groq_stream("Mondays are a fresh start. They give you a whole new wee", finish="length"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert ctx.voice.said == ["Mondays are a fresh start."]
    assert ctx.state["ai_history"][-1]["content"] == "Mondays are a fresh start."  # remembered as heard


def test_a_stream_that_closes_without_done_drops_its_last_half_sentence(backends):
    backends["groq"].append(groq_stream("Mondays are a fresh start. They give you a whole new wee", done=False))
    backends["gemini"] += [StreamResponse(status_code=503, text="high demand")] * 2  # nobody can finish it
    backends["groq"] += [StreamResponse(status_code=503, text="down")] * 2
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert ctx.voice.said == ["Mondays are a fresh start."]
    assert who_was_asked(backends) == ["groq", "gemini", "gemini", "groq", "groq"]  # the rest: each tried twice


def test_a_reply_that_breaks_off_is_finished_by_the_other_ai(backends):
    """A 503 half-way through: Gemini gets the question and what was said, and only the rest is spoken."""
    backends["groq"].append(groq_stream("Ye ek sticky note hai. Isme shopping list hai. Homework ka sawal hai 48 int",
                                        done=False))
    backends["gemini"].append(gemini_stream("Isme shopping list hai. Uska answer 1200 hai."))
    ctx = make_ctx()
    handle(ctx, "what's in this and solve the homework")
    assert ctx.voice.said == ["Ye ek sticky note hai.", "Isme shopping list hai.", "Uska answer 1200 hai."]
    asked = backends["calls"][1]["payload"]["contents"][-1]["parts"][-1]["text"]
    assert "Ye ek sticky note hai. Isme shopping list hai." in asked and "Carry on from exactly where it stopped" in asked
    history = ctx.state["ai_history"]
    assert history[-2]["content"] == "what's in this and solve the homework"  # the note never goes into history
    assert history[-1]["content"].endswith("Uska answer 1200 hai.")


def test_a_dropped_connection_mid_reply_is_finished_too(backends):
    class Dropping(StreamResponse):
        def iter_lines(self, decode_unicode=False):
            yield from groq_stream("Water evaporates in the sun. It rises as vapour.", done=False)._lines
            raise requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead")

    backends["groq"].append(Dropping(status_code=200))
    backends["gemini"].append(gemini_stream("It rises as vapour. Then it cools into clouds and falls as rain."))
    ctx = make_ctx()
    handle(ctx, CHAT)  # "It rises as vapour." was the last thing before the drop: not known to be finished
    assert ctx.voice.said == ["Water evaporates in the sun.", "It rises as vapour.",
                              "Then it cools into clouds and falls as rain."]


def test_a_safety_stop_is_not_carried_on(backends):
    backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
    backends["gemini"].append(gemini_stream("Mondays are a fresh start. They give you a whole new wee", finish="SAFETY"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert ctx.voice.said[-1] == "Mondays are a fresh start." and who_was_asked(backends) == ["groq", "gemini"]


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY", "OTHER", None])
def test_gemini_cut_short_drops_the_fragment_too(backends, finish):
    backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
    if finish:
        backends["gemini"].append(gemini_stream("Mondays are a fresh start. They give you a whole new wee", finish=finish))
    else:  # the stream just stopped: no final event at all
        cut = gemini_stream("Mondays are a fresh start. They give you a whole new wee")
        cut._lines = cut._lines[:-1]
        backends["gemini"].append(cut)
        # broke off, so the rest is asked for: Groq still busy, Gemini down now (and once more)
        backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
        backends["gemini"] += [StreamResponse(status_code=503, text="down")] * 2
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert ctx.voice.said[-1] == "Mondays are a fresh start."
    assert not any("wee" in s for s in ctx.voice.said)


def test_cut_off_before_a_full_sentence_asks_the_backup_once(backends):
    backends["groq"].append(groq_stream("Roast thodi der ke liy", finish="length"))
    backends["gemini"].append(gemini_stream("Roast thodi der ke liye rok dete hain, pehle chai pi le."))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert who_was_asked(backends) == ["groq", "gemini"]
    assert ctx.voice.said[-1] == "Roast thodi der ke liye rok dete hain, pehle chai pi le."
    assert not any(s == "Roast thodi der ke liy" for s in ctx.voice.said)
    assert backends["calls"][1]["payload"]["generationConfig"]["maxOutputTokens"] == ai.DETAIL_TOKENS  # more room


def test_cut_off_on_the_backup_asks_the_main_ai_once(backends):
    backends["groq"] += [StreamResponse(status_code=429, text=PER_MINUTE), openai_stream("Mondays are fine, yaar.")]
    backends["gemini"].append(gemini_stream("Monday ke baare mein kya bolu", finish="OTHER"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert who_was_asked(backends) == ["groq", "gemini", "groq"]
    assert ctx.voice.said[-1] == "Mondays are fine, yaar."


def test_cut_off_twice_says_a_short_line_not_a_fragment(backends, friend):
    backends["groq"].append(groq_stream("Mondays ar", finish="length"))
    backends["gemini"].append(gemini_stream("Mondays ar", finish="MAX_TOKENS"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert persona.is_line("ai_down", ctx.voice.last)
    assert not any("Mondays ar" in s for s in ctx.voice.said)


def test_a_rate_limit_inside_the_stream_says_ek_second(backends, friend):
    rate = {"error": {"message": "Rate limit reached on tokens per minute (TPM)", "code": "rate_limit_exceeded"}}
    backends["groq"].append(StreamResponse([{"choices": [{"delta": {"content": "Monday"}}]}, rate]))
    backends["gemini"].append(StreamResponse([{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}}]))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert persona.is_line("rate_limited", ctx.voice.last)
    assert "Monday" not in ctx.voice.said


def test_retry_hitting_a_429_says_ek_second(backends, friend):
    backends["groq"] += [StreamResponse(status_code=429, text=PER_MINUTE), StreamResponse(status_code=429,
                                                                                           text=PER_MINUTE)]
    backends["gemini"].append(gemini_stream("Mondays ar", finish="MAX_TOKENS"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert persona.is_line("rate_limited", ctx.voice.last)


def test_both_ais_rate_limited_says_the_short_busy_line(backends, friend):
    backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
    backends["gemini"].append(StreamResponse(status_code=429, text='{"error":{"status":"RESOURCE_EXHAUSTED"}}'))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert len(ctx.voice.said) == 1 and persona.is_line("rate_limited", ctx.voice.last)


def test_both_rate_limited_on_the_routing_call_says_it_without_asking_again(backends, friend, monkeypatch):
    monkeypatch.setattr(config, "AI_ROUTING", True)
    backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
    backends["gemini"].append(StreamResponse(status_code=429, text='{"error":{"status":"RESOURCE_EXHAUSTED"}}'))
    ctx = make_ctx()
    handle(ctx, "life mein kya karun yaar")
    assert persona.is_line("rate_limited", ctx.voice.last)
    assert who_was_asked(backends) == ["groq", "gemini"]


def test_a_rate_limit_plus_an_outage_still_says_ai_down(backends, friend):
    backends["groq"].append(StreamResponse(status_code=429, text=PER_MINUTE))
    backends["gemini"] += [StreamResponse(status_code=503, text="high demand")] * 2  # tried once more
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert persona.is_line("ai_down", ctx.voice.last)


def test_a_normal_ending_without_a_full_stop_is_spoken_whole(backends):
    backends["groq"].append(groq_stream("Tu ek lambi saans le, thodi der paani pi aur aaram kar", finish="stop"))
    ctx = make_ctx()
    handle(ctx, CHAT)
    assert ctx.voice.said == ["Tu ek lambi saans le, thodi der paani pi aur aaram kar"]


def test_sentences_never_yields_the_half_sentence_of_a_cut_stream():
    def chunks():
        yield "Pehla sentence poora hai. Doosra adh"
        raise ai.CutOff("finish_reason length", too_long=True)

    got = []
    with pytest.raises(ai.CutOff):
        for sentence in ai.sentences(chunks()):
            got.append(sentence)
    assert got == ["Pehla sentence poora hai."]


# ---------------------------------------------------------------- 2. the name at the start of a reply
@pytest.fixture
def named(friend, monkeypatch):
    monkeypatch.setattr(config, "NICKNAME", "Meera")
    monkeypatch.setattr(config, "USER_NAME", "Meera")


def test_the_name_may_open_one_reply_but_not_the_next(named):
    ctx = make_ctx()
    assert personality.name_opening(ctx, "Arre Meera, Canberra hai capital.") == "Arre Meera, Canberra hai capital."
    assert personality.name_opening(ctx, "Arre Meera, tu tension mat le.") == "Tu tension mat le."
    assert personality.name_opening(ctx, "Meera, photosynthesis simple hai.") == "Photosynthesis simple hai."


def test_at_most_one_reply_in_five_opens_with_the_name(named):
    ctx = make_ctx()
    kept = [personality.name_opening(ctx, "Meera, sun.").startswith("Meera") for _ in range(15)]
    assert kept == [True, False, False, False, False] * 3
    ctx = make_ctx()
    personality.name_opening(ctx, "Meera, sun.")
    for _ in range(4):
        personality.name_opening(ctx, "Sab theek hai.")
    assert personality.name_opening(ctx, "Arre Meera, sun.") == "Arre Meera, sun."  # 1 in 5 again


@pytest.mark.parametrize("reply", ["Theek hai Meera, kar deta hoon.", "Meera ka exam kal hai, yaad hai.",
                                   "Canberra hai capital, Meera."])
def test_a_name_in_the_middle_or_as_the_subject_is_left_alone(named, reply):
    ctx = make_ctx()
    personality.name_opening(ctx, "Arre Meera, pehla jawab.")
    assert personality.name_opening(ctx, reply) == reply


def test_devanagari_name_openings_are_caught_too(named):
    from jarvis import devanagari

    ctx = make_ctx()
    name = devanagari.to_devanagari("Meera")
    personality.name_opening(ctx, f"अरे {name}, पहला जवाब।")
    assert personality.name_opening(ctx, f"अरे {name}, दूसरा जवाब।") == "दूसरा जवाब।"


def test_chat_replies_drop_a_second_name_opening_in_a_row(backends, named):
    backends["groq"] += [openai_stream("Arre Meera, Canberra hai."), openai_stream("Arre Meera, tension mat le. "
                                                                                  "Sab theek hoga, Meera.")]
    ctx = make_ctx()
    handle(ctx, "tu kya sochta hai canberra ke baare mein")
    handle(ctx, "tu kya sochta hai exam ke baare mein")
    assert "Arre Meera, Canberra hai." in ctx.voice.said
    assert "Tension mat le." in ctx.voice.said and "Sab theek hoga, Meera." in ctx.voice.said  # mid-reply stays
    assert not any(s.startswith("Arre Meera, tension") for s in ctx.voice.said)


def test_routing_replies_follow_the_name_rule_too(named):
    from jarvis import intent

    ctx = make_ctx()
    intent._answer(ctx, "capital of australia", "Arre Meera, Canberra hai.")
    intent._answer(ctx, "aur?", "Meera, Sydney sabse bada city hai.")
    assert ctx.voice.said[-1] == "Sydney sabse bada city hai."


# ---------------------------------------------------------------- 3. the Hinglish reminder, last in the prompt
def test_hinglish_setting_ends_the_chat_prompt_with_a_roman_hinglish_rule(backends, friend):
    backends["groq"].append(openai_stream("Photosynthesis mein plants sunlight se khana banate hain."))
    handle(make_ctx(), "explain photosynthesis")
    system = system_sent(backends)
    last = system.rstrip().splitlines()[-1]
    assert last.startswith("LANGUAGE, most important") and "Roman script" in last and "Hinglish" in last
    assert "no Devanagari" in last and "Even if" in last


@pytest.mark.parametrize("setting, session", [("english", None), ("hinglish", "english"), ("hinglish", "hindi"),
                                              ("hindi", None)])
def test_no_hinglish_rule_for_other_languages(backends, friend, monkeypatch, setting, session):
    monkeypatch.setattr(config, "LANGUAGE", setting)
    if session:
        language.set_mode(session)
    backends["groq"].append(openai_stream("Photosynthesis is how plants make food."))
    handle(make_ctx(), "explain photosynthesis")
    assert "Roman script" not in system_sent(backends)


def test_the_hinglish_rule_comes_after_mood_and_roast_notes(backends, friend):
    from jarvis import roast

    backends["groq"].append(openai_stream("Roast thodi der baad, pehle chai."))
    ctx = make_ctx()
    roast.request(ctx)
    ai.ai(ctx, "roast me")
    system = system_sent(backends)
    assert system.index("roast") < system.index("LANGUAGE, most important")
    assert system.rstrip().endswith(language.closing_rule(persona.nickname()).strip()[-40:])


def test_english_setting_prompt_is_unchanged(friend, monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")
    assert language.closing_rule("Meera") == ""


# ---------------------------------------------------------------- filler openings
FILLER = ["Haan Meera, main water-cycle-notes.pdf summarize kar deta hoon.",
          "Club-minutes.docx file ke hisaab se key decisions yeh hain.", "Sure, let me summarise it for you.",
          "Here's a quick summary:", "Okay, main dekhta hoon.", "Chalo, main batata hoon.", "Haan, bilkul!",
          "Theek hai yaar, main samjhata hoon.", "Bilkul, main abhi padh ke batati hoon.", "Key points as follows:",
          "I'll break it down for you.", "Main summary bana raha hoon."]
ANSWERS = ["Is sticky note mein ek shopping list aur ek homework ka question hai.",
           "Photo walk botanical garden mein hone wali hai, Meera.",
           "First, sun ki garmi se oceans aur rivers ka water evaporate hota hai.", "Haan, 48 into 25 is 1200.",
           "Arre, yeh ek yellow sticky note hai jispe shopping list likhi hai.",
           "Main tujhe batata hoon ki photosynthesis mein paudhe dhoop se khana banate hain.",
           "Haan, main theek hoon, tu bata?", "Main bhi yahi soch raha hoon.", "Mera mood aaj accha hai."]


@pytest.mark.parametrize("sentence", FILLER)
def test_filler_openings_are_recognised(sentence):
    assert personality.is_filler(sentence)


@pytest.mark.parametrize("sentence", ANSWERS)
def test_answers_are_never_taken_for_filler(sentence):
    assert not personality.is_filler(sentence)


@pytest.mark.parametrize("opener", FILLER[:6])
def test_a_summary_starts_with_the_answer(backends, opener):
    backends["groq"].append(groq_stream(f"{opener} First, water evaporates in the sun. Second, it forms clouds.",
                                        finish="stop"))
    ctx = make_ctx()
    handle(ctx, "summarise the water cycle for me")
    assert ctx.voice.said == ["First, water evaporates in the sun.", "Second, it forms clouds."]
    assert ctx.state["ai_history"][-1]["content"].startswith("First, water")


def test_a_reply_that_is_only_a_promise_is_still_said(backends):
    backends["groq"].append(groq_stream("Theek hai yaar, main samjhata hoon.", finish="stop"))
    ctx = make_ctx()
    handle(ctx, "mujhe ye samjha de")
    assert ctx.voice.said == ["Theek hai yaar, main samjhata hoon."]
