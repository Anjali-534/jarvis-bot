"""Copied prompt examples and small talk (live log, 2026-12-24):

    You said: where were you
    [intent] tools offered: find_file, web_search
    Jarvis: कौनसा match?
    Jarvis: इंदिअ वाला?

"Kaunsa match? India wala?" was the clarify example in the routing prompt, copied word for word. Now: no sample
replies in any prompt, a guard that asks again when a reply copies one anyway, and small talk to Jarvis goes straight
to friendly chat."""
import pytest
from helpers import make_ctx, openai_stream
from test_friend_answers import friend, routing_prompt  # noqa: F401  (fixture)
from test_intent import ai_router, tool_call  # noqa: F401  (fixture)

import config
from jarvis import http, intent, persona
from jarvis.router import handle
from jarvis.skills import ai

# ---------------------------------------------------------------- the real log
def test_where_were_you_is_friendly_chat_not_a_file_search(ai_router, friend, monkeypatch):  # noqa: F811
    monkeypatch.setattr(http, "post_stream", lambda *a, **k: openai_stream("Yahin tha yaar, tera wait kar raha tha!"))
    ctx = make_ctx()
    assert handle(ctx, "where were you") == "chat direct"
    assert ai_router.requests == []  # never routed: no find_file, no web_search, no clarify
    assert "match" not in " ".join(ctx.voice.said).lower()


TWENTY = ["where were you", "where have you been", "where were you all day", "kahan the", "kahan the tum",
          "tum kahan the", "kahan gayab the", "kidhar the yaar", "what were you doing", "what are you doing",
          "what have you been up to", "kya kar rahe ho", "tum kya kar rahe the", "miss me?", "did you miss me",
          "mujhe miss kiya", "tum kaise ho", "aap kaise ho", "tumhara din kaisa tha", "how was your day",
          "are you bored", "tum mujhse naraz ho", "do you like me", "tu kya kar raha hai"]


@pytest.mark.parametrize("said", TWENTY)
def test_small_talk_to_jarvis_goes_straight_to_chat(ai_router, friend, monkeypatch, said):  # noqa: F811
    monkeypatch.setattr(http, "post_stream", lambda *a, **k: openai_stream("Bas yahin hoon yaar."))
    assert handle(make_ctx(), said) == "chat direct"
    assert ai_router.requests == []


@pytest.mark.parametrize("said", ["meri file kahan thi", "where is my resume", "resume kahan hai",
                                  "what were you doing with my file", "where were you born jarvis bata",
                                  "kahan the woh documents"])
def test_questions_about_things_are_not_small_talk(said):
    assert not any(__import__("re").search(p, said) for p in ai._PERSONAL)


def test_the_reply_tool_is_always_offered(ai_router, friend, caplog):  # noqa: F811
    import logging

    ai_router.append(tool_call("reply", text="Haan, bata kya chahiye."))
    with caplog.at_level(logging.INFO, logger="jarvis.intent"):
        handle(make_ctx(), "pichle hafte wali cheez")
    offered = [t["function"]["name"] for t in ai_router.requests[0]["payload"]["tools"]]
    assert offered[-1] == "reply"
    logged = caplog.text.split("tools offered: ")[1].splitlines()[0]
    assert logged.split(", ")[-1] == "reply"  # the log line no longer hides it
    assert intent.openai_tools([])[-1]["function"]["name"] == "reply"  # even with no skill on the shortlist
    assert intent.gemini_tools([])[0]["functionDeclarations"][-1]["name"] == "reply"


# ---------------------------------------------------------------- no sample replies in any prompt
@pytest.mark.parametrize("personality", ["friend", "professional"])
@pytest.mark.parametrize("language", ["hinglish", "english", "hindi"])
@pytest.mark.parametrize("gender", ["female", "male", "neutral"])
def test_no_prompt_carries_a_sample_reply(ai_router, monkeypatch, personality, language, gender):  # noqa: F811
    monkeypatch.setattr(config, "PERSONALITY", personality)
    monkeypatch.setattr(config, "LANGUAGE", language)
    monkeypatch.setattr(config, "USER_GENDER", gender)
    monkeypatch.setattr(config, "USER_NAME", "Meera")
    from jarvis import language as lang

    prompts = [intent.system_text(make_ctx()), ai.system_prompt() + lang.closing_rule("Meera"), persona.ai_style(),
               persona.ai_style(brief=True)]
    for prompt in prompts:
        for example in intent.OLD_EXAMPLES:
            assert example not in prompt
        for gone in ("main kar dunga", "main kar dungi", "tu kaisi hai", "tu kaisa hai", "thak gayi kya",
                     "aa gayi!", "haan bata", "sab theek?", "open swiggy", "e.g. 'Haan"):
            assert gone not in prompt, gone


def test_the_genders_are_still_described(friend, monkeypatch):  # noqa: F811
    assert "male endings (-a, -ta, -ga, gaya)" in persona.ai_style()
    assert "female endings (-i, -ti, -gi, gayi)" in persona.ai_style()
    brief = persona.ai_style(brief=True)
    assert "Hindi: male endings for yourself; " in brief and ": female endings. " in brief
    monkeypatch.setattr(config, "USER_GENDER", "neutral")
    assert "no verb or adjective about them may show a gender" in persona.ai_style()


# ---------------------------------------------------------------- the guard
@pytest.mark.parametrize("reply", ["Kaunsa match? India wala?", "kaunsa match india wala", "कौनसा match? इंडिया वाला?",
                                   "Kaunsa match? India wala ya?", "Pakka nahi pata yaar.",
                                   "Yes, I can open Chrome. Your hands were busy, I assume."])
def test_a_copied_example_is_spotted(reply):
    assert intent.parroting(reply) is not None


@pytest.mark.parametrize("reply", ["Yahin tha yaar, tera wait kar raha tha!", "India ka match kal shaam 7 baje hai.",
                                   "Pakka nahi pata yaar, par online dekh ke batata hoon ki metro kab khulegi.",
                                   "Kaunsa folder kholun, Documents ya Downloads?", "", "Haan."])
def test_a_real_answer_is_not_a_copy(reply):
    assert intent.parroting(reply) is None


def test_quoted_phrases_still_in_a_prompt_are_guarded_too():
    prompt = "Rules: ... follow-ups ('what about Noida?') reuse the last command; Meera's laptop ('x')."
    assert intent.prompt_examples(prompt)[-1] == "what about Noida?"  # 1 word and an apostrophe aren't examples
    assert intent.parroting("What about Noida?", prompt) == "what about Noida?"


def test_a_copied_reply_is_asked_again_without_it(ai_router, friend):  # noqa: F811
    ai_router.append(tool_call("reply", kind="clarify", text="Kaunsa match? India wala?"))
    ai_router.append(tool_call("reply", kind="clarify", text="Kis cheez ki baat kar rahi hai, thoda bata na?"))
    ctx = make_ctx()
    handle(ctx, "us din wala scene")
    assert len(ai_router.requests) == 2
    retry = routing_prompt(ai_router, 1)
    assert "Kaunsa match? India wala?" not in retry and intent.NO_PARROT_HINT.strip() in retry
    assert ctx.voice.last == "Kis cheez ki baat kar rahi hai, thoda bata na?"
    assert "match" not in " ".join(ctx.voice.said).lower()


def test_copied_twice_falls_back_to_plain_chat(ai_router, friend, monkeypatch):  # noqa: F811
    ai_router.append(tool_call("reply", kind="clarify", text="Kaunsa match? India wala?"))
    ai_router.append(tool_call("reply", text="Kaunsa match, India wala?"))
    monkeypatch.setattr(http, "post_stream", lambda *a, **k: openai_stream("Kaunsi baat yaar? Thoda yaad dila."))
    ctx = make_ctx()
    assert intent.decide(ctx, "us din wala scene") is None
    assert len(ai_router.requests) == 2
