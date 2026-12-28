"""Jarvis's personality (jarvis/personality.txt) and roasts: answer first, a light roast now and then (never twice in a
row, never on heavy moments), "roast on/off", "serious mode", "roast me", and Rule 1's "shall I look it up?"."""
import random

import pytest
from helpers import make_ctx, openai_stream
from test_intent import ai_router, tool_call  # noqa: F401  (fixture)

import config
from jarvis import http, mood, persona, personality, roast, settings_store
from jarvis.router import handle
from jarvis.skills import ai, browse


@pytest.fixture
def friend(monkeypatch):
    monkeypatch.setattr(config, "PERSONALITY", "friend")
    monkeypatch.setattr(config, "TTS_ENGINE", "edge")
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-PrabhatNeural")  # Jarvis is male
    monkeypatch.setattr(config, "USER_GENDER", "female")
    monkeypatch.setattr(config, "USER_NAME", "Meera")
    monkeypatch.setattr(config, "NICKNAME", "Meera")
    monkeypatch.setattr(persona, "choose", lambda options: options[0])
    monkeypatch.setattr(persona, "AVOID_REPEAT", False)
    persona.set_mode(None)


@pytest.fixture
def roasty(monkeypatch):
    """Every reply that MAY roast does (the dice always say yes)."""
    monkeypatch.setattr(roast, "chance", lambda: 0.0)


@pytest.fixture
def chat(ai_router, monkeypatch):  # noqa: F811
    """The routing call (ai_router) and the streamed chat call, both mocked. chat.replies: what the chat AI says."""
    sent = []
    replies = []
    monkeypatch.setattr(http, "post_stream", lambda url, payload, **k: sent.append(payload)
                        or openai_stream(replies.pop(0) if replies else "Ok."))
    ai_router.chat_requests, ai_router.chat_replies = sent, replies
    return ai_router


def chat_prompt(chat, index=-1):
    return chat.chat_requests[index]["messages"][0]["content"]


def asked_to_roast(prompt):
    """The prompt asks for a roast on this turn (beyond the personality's own rule, which names the words)."""
    return prompt.count("Roast this turn") > personality.text().count("Roast this turn")


ROAST_TIME = persona.PHRASES["roast_time"]["friend"][0]


# ---------------------------------------------------------------- the personality file
def test_the_personality_file_is_the_chat_prompt(friend):
    prompt = ai.system_prompt()
    assert "You are Jarvis: Meera's personal assistant and close friend from New Delhi" in prompt
    assert prompt.startswith("You are Jarvis: Meera's")  # the personality comes first
    assert "never a customer-care bot" in prompt and "Rule 1, answer first, always" in prompt
    assert "Never dodge a question with a joke" in prompt and "offer to look it up online" in prompt
    assert "Never about their looks, family, health, money, religion, studies or work" in prompt
    assert prompt.count("Meera") <= 6  # the name, said everywhere, makes the AI open every reply with it
    assert "one to three short sentences" in prompt and "No markdown, bullet points, emojis, code symbols or URLs" \
        in prompt
    assert "a short sorry, then fix it" in prompt
    assert "WHEN to roast" not in prompt and "{name}" not in prompt  # notes stay out, placeholders are filled
    assert not asked_to_roast(prompt)
    # the safety, language and grammar rules are still there
    assert "Tele-MANAS helpline, 14416" in prompt and "your own verbs and adjectives take male endings" in prompt
    assert "light teasing is fine" not in prompt  # the old tone line is gone: roasts are decided in code


def test_editing_the_file_changes_the_next_reply(friend, tmp_path, monkeypatch):
    path = tmp_path / "personality.txt"
    path.write_text("# a note\nYou are {assistant}, {name}'s pirate friend.\nSay arr.\n", encoding="utf-8")
    monkeypatch.setattr(personality, "FILE", path)
    assert "You are Jarvis, Meera's pirate friend. Say arr." in ai.system_prompt()
    path.write_text("You are {assistant}, {name}'s ninja friend.\n", encoding="utf-8")
    import os

    os.utime(path, ns=(1, 10 ** 18))  # a new modification time, as a save gives it
    assert "ninja friend" in ai.system_prompt() and "pirate" not in ai.system_prompt()


def test_a_missing_file_still_leaves_a_personality(friend, tmp_path, monkeypatch):
    monkeypatch.setattr(personality, "FILE", tmp_path / "nope.txt")
    assert "Meera's personal assistant and close friend from New Delhi" in ai.system_prompt()


def test_professional_mode_keeps_its_own_tone_and_never_roasts(friend, roasty):
    persona.set_mode(persona.PROFESSIONAL)
    try:
        assert "customer-care" not in ai.system_prompt()
        ctx = make_ctx()
        handle(ctx, "what time is it")
        assert len(ctx.voice.said) == 1
    finally:
        persona.set_mode(None)


# ---------------------------------------------------------------- roasts after fixed replies
def test_a_light_question_gets_the_answer_then_the_roast(friend, roasty):
    ctx = make_ctx()
    handle(ctx, "what time is it")
    assert ctx.voice.said[0].startswith("It's ") and ctx.voice.said[1] == ROAST_TIME


def test_never_twice_in_a_row(friend, roasty):
    ctx = make_ctx()
    counts = []
    for _ in range(4):
        before = len(ctx.voice.said)
        handle(ctx, "tell me a joke")
        counts.append(len(ctx.voice.said) - before)
    assert counts == [2, 1, 2, 1]  # joke + roast, joke, joke + roast, joke


def test_the_third_time_is_called_out(friend, roasty, monkeypatch):
    ctx = make_ctx()
    for _ in range(3):
        handle(ctx, "what time is it")
    assert ctx.voice.said[-1] == "Waise aaj time ke liye yeh third time hai, bas bata raha hoon."


def test_english_roasts(friend, roasty, monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")
    ctx = make_ctx()
    handle(ctx, "what's 17 times 23")
    assert ctx.voice.said[:2] == ["17 times 23 is 391.", "Your phone has a calculator too, but I'm flattered you asked me."]
    ctx = make_ctx()
    for _ in range(3):
        handle(ctx, "what time is it")
    assert ctx.voice.said[-1] == "That's the third time you've asked me the time today, by the way."


def test_about_one_reply_in_four_or_five(friend, monkeypatch):
    monkeypatch.setattr(roast, "chance", random.Random(7).random)
    monkeypatch.setattr(roast, "REPEAT_FROM", 10 ** 6)
    ctx = make_ctx()
    roasts = 0
    for _ in range(400):
        handle(ctx, "tell me a joke")
        roasts += ctx.voice.said[-1] == persona.PHRASES["roast_joke"]["friend"][0]
    assert 0.17 <= roasts / 400 <= 0.28


@pytest.mark.parametrize("command", ["what time is it, no roast", "serious answer please, what time is it"])
def test_no_roast_in_the_command(friend, roasty, command):
    ctx = make_ctx()
    handle(ctx, command)
    assert len(ctx.voice.said) == 1


def test_a_failed_reply_is_never_roasted(friend, roasty):
    from jarvis.router import SKILLS

    time_skill = next(s for s in SKILLS if s.name == "time")
    ctx = make_ctx()
    roast.start_turn(ctx, "what time is it")
    assert roast.after_skill(ctx, time_skill, "Sorry, I couldn't read the clock.") is None


def test_no_roast_while_she_feels_low(friend, roasty):
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("stressed", 0.7))
    handle(ctx, "what time is it")
    roasts = {line for key, entry in persona.PHRASES.items() if key.startswith("roast_") for line in entry["friend"]}
    assert ctx.voice.said[0].startswith("It's ") and not roasts & set(ctx.voice.said)  # (a caring line may follow)


# ---------------------------------------------------------------- switches
def test_roast_off_is_saved_and_roast_on_brings_them_back(friend, roasty):
    ctx = make_ctx()
    handle(ctx, "roast off")
    assert ctx.voice.said[-1] == "Theek hai, roast band. Wapas chahiye toh 'roast on' bol dena."
    assert settings_store.load(config.DATA_DIR)["ROAST"] is False and config.ROAST is False
    handle(ctx, "what time is it")
    assert ctx.voice.said[-1].startswith("It's ")
    handle(ctx, "roast on")
    assert settings_store.load(config.DATA_DIR)["ROAST"] is True and ctx.voice.said[-1] == "Roast mode on. Ab bach ke rehna!"
    handle(ctx, "what time is it")
    assert ctx.voice.said[-1] == ROAST_TIME


@pytest.mark.parametrize("off", ["no more roasts", "stop roasting me", "turn off roasts", "roast band karo"])
def test_ways_to_turn_roasts_off(friend, off):
    handle(make_ctx(), off)
    assert config.ROAST is False


def test_serious_mode_lasts_until_roast_on(friend, roasty):
    ctx = make_ctx()
    handle(ctx, "serious mode")
    assert ctx.voice.said[-1] == "Theek hai, serious mode. 'Roast on' bolne tak koi roast nahi."
    for _ in range(3):
        handle(ctx, "tell me a joke")
    assert not any(line in persona.PHRASES["roast_joke"]["friend"] for line in ctx.voice.said)
    handle(ctx, "roast on")
    assert not roast.serious()


def test_existing_commands_still_win():
    from jarvis.router import SKILLS

    names = lambda c: [s.name for s in SKILLS if any(p.search(c) for p in s.patterns)]  # noqa: E731
    assert names("talk professionally")[0] == "professional mode" and names("what time is it")[0] == "time"
    assert names("roast on")[0] == "roast switch" and names("serious mode")[0] == "serious mode"


# ---------------------------------------------------------------- the AI's replies
def test_a_light_chat_question_may_roast(friend, roasty, chat):
    chat.chat_replies.append("Plants make food from sunlight, water and CO2. Bio ka homework, ya bas curiosity?")
    ctx = make_ctx()
    handle(ctx, "explain photosynthesis")
    assert asked_to_roast(chat_prompt(chat))
    handle(ctx, "explain gravity")
    assert not asked_to_roast(chat_prompt(chat))  # never twice in a row


@pytest.mark.parametrize("command", ["i'm so stressed about my exam", "i'm feeling really low"])
def test_stress_gets_care_and_no_roast(friend, roasty, chat, command):
    ctx = make_ctx()
    handle(ctx, command)
    assert not asked_to_roast(chat_prompt(chat))
    assert "no jokes in that moment" in chat_prompt(chat)


@pytest.mark.parametrize("command", ["i failed my test", "I just flunked the quiz", "i didn't pass the driving test",
                                     "main exam mein fail ho gayi"])
def test_bad_news_goes_to_the_caring_chat_with_no_roast(friend, roasty, chat, command):
    chat.chat_replies.append("Arre, ek test se kuch tay nahi hota. Kya hua, bata?")
    ctx = make_ctx()
    assert handle(ctx, command) == "chat direct"  # the full friend rules, not the routing call's "which test?"
    assert chat.requests == [] and not asked_to_roast(chat_prompt(chat))
    assert ctx.voice.said[:2] == ["Arre, ek test se kuch tay nahi hota.", "Kya hua, bata?"]


def test_other_failures_still_reach_their_commands():
    from jarvis.skills.ai import _DIRECT
    import re

    for command in ("whatsapp message fail ho gaya, dobara bhej do", "the build failed, run it again"):
        assert not any(re.search(p, command) for p in _DIRECT)


def test_roast_me_after_bad_news_waits_for_a_better_day(friend, chat):
    chat.chat_replies.append("Arre, koi na. Kya hua, bata?")
    ctx = make_ctx()
    handle(ctx, "i failed my test")
    mood.remember(ctx, mood.Mood("sad", 0.7))  # (the AI's mood tag for that reply)
    asked = len(chat.requests)
    said = len(ctx.voice.said)
    handle(ctx, "roast me")
    assert len(chat.requests) == asked  # a fixed kind line: no AI call that could roast them anyway
    assert len(ctx.voice.said) > said


def test_a_routed_answer_on_a_roast_turn_is_told_to_answer_first(friend, roasty, chat):
    chat.append(tool_call("reply", text="Canberra! Sydney nahi, sab yahi galti karte hain."))
    handle(make_ctx(), "australia mein sabse famous jagah konsi hai")
    routing = chat.requests[0]["payload"]["messages"][0]["content"]
    assert "Roast this turn: if you reply, answer fully first, then ONE short, light roast" in routing


def test_roast_me(friend, chat):
    chat.chat_replies.append("Tune teen baar time poocha aaj. Ghadi gift karun?")
    ctx = make_ctx()
    assert handle(ctx, "roast me") == "roast me"
    assert "Meera asked you to roast them: one or two short, light, affectionate roasts about harmless habits" \
        in chat_prompt(chat)
    assert "Leave out anything they said about feelings, exams, tests, studies, work" in chat_prompt(chat)
    assert ctx.voice.said[:2] == ["Tune teen baar time poocha aaj.", "Ghadi gift karun?"]


def test_roast_me_without_an_ai_key(friend, monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "")
    ctx = make_ctx()
    handle(ctx, "roast me")
    assert ctx.voice.said == ["Khud roast maanga? Bas, yahi roast hai."]


# ---------------------------------------------------------------- Rule 1: don't know -> offer to look it up, by voice
def test_dont_know_offers_a_voice_search_and_haan_runs_it(friend, chat, monkeypatch):
    looked_up = []
    monkeypatch.setattr(browse, "look_up", lambda ctx, query, question=None, earlier=None:
                        looked_up.append(query) or "Teen saal pehle khula tha.")
    chat.chat_replies.append("Pakka nahi pata yaar. Online dekh loon?")
    ctx = make_ctx()
    handle(ctx, "explain why the cafe near my office closed")
    assert ctx.state["offer"] == "search the web for explain why the cafe near my office closed"
    handle(ctx, "haan")
    assert looked_up and ctx.voice.said[-1] == "Teen saal pehle khula tha."


@pytest.mark.parametrize("reply, offers", [
    ("Pakka nahi pata yaar. Online dekh loon?", True),
    ("पक्का नहीं पता यार, online check कर दूँ?", True),
    ("I'm not sure. Want me to look it up?", True),
    ("Canberra hai, Sydney nahi.", False),
    ("Photosynthesis mein plants sunlight se khana banate hain.", False),
])
def test_offers_lookup(reply, offers):
    assert personality.offers_lookup(reply) is offers


def test_talk_professionally_in_english_drops_the_friend_prompt(friend, monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")
    assert "customer-care" in ai.system_prompt()  # (cached)
    persona.set_mode(persona.PROFESSIONAL)
    try:
        assert "customer-care" not in ai.system_prompt() and "professional" in ai.system_prompt()
    finally:
        persona.set_mode(None)
