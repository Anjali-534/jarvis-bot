"""Roast mode: the rules (spice, no-go topics, who may be roasted), "bas" and the kindness switch, battles, "roast
Jarvis", photo roasts, and that a roast is never sent to anyone."""
import time

import pytest
from helpers import make_ctx, openai_stream
from test_intent import ai_router  # noqa: F401  (fixture)
from test_roast import chat, chat_prompt, friend  # noqa: F401  (fixtures)

import config
from jarvis import http, mood, roast, roast_battle, roast_rules, router, settings_store
from jarvis.frontend import photo_roast, uploads
from jarvis.router import handle
from jarvis.skills import ai


@pytest.fixture
def first(monkeypatch):
    monkeypatch.setattr(roast_rules, "pick", lambda options: options[0])


@pytest.fixture
def rounds(friend, first, monkeypatch):  # noqa: F811
    """A battle's AI: queue one answer per round."""
    queue = []
    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    monkeypatch.setattr(ai, "complete", lambda system, history, said, tokens, **k: (200, queue.pop(0)))
    return queue


def answer(roast_line, point, judge="Wah."):
    return f"ROAST: {roast_line}\nJUDGE: {judge}\nPOINT: {point}"


# ---------------------------------------------------------------- what may be said
@pytest.mark.parametrize("text", [
    "You look so fat in that.", "Tu kitna mota hai, motu.", "With that dark skin?", "Are you autistic?",
    "Typical brahmin move.", "That's so gay.", "Even cancer is nicer.", "Teri maa ki...", "You chutiya.",
    "Like a girl, really.", "तू मोटू है"])
def test_no_go_topics_never_pass_whatever_the_switches(text, monkeypatch):
    monkeypatch.setattr(config, "ROAST_PROFANITY", True)
    monkeypatch.setattr(config, "ROAST_SPICE", "spicy")
    assert not roast_rules.ok(text)


@pytest.mark.parametrize("text", [
    "Your desk has more cups than a cafe.", "Tera alarm bhi thak gaya hai.", "Fifty tabs open, zero closed.",
    "Itna dark theme, room mein light bill bach raha hai."])
def test_ordinary_jokes_pass(text):
    assert roast_rules.ok(text)


def test_swearing_only_when_switched_on(monkeypatch):
    assert not roast_rules.ok("Damn, that's a messy desk.") and "No swearing" in roast_rules.limits()
    monkeypatch.setattr(config, "ROAST_PROFANITY", True)
    assert roast_rules.ok("Damn, that's a messy desk.") and "never a slur" in roast_rules.limits()


@pytest.mark.parametrize("level", ["mild", "medium", "spicy"])
def test_every_level_has_its_tone_and_all_the_limits(level, monkeypatch):
    monkeypatch.setattr(config, "ROAST_SPICE", level)
    limits = roast_rules.limits()
    assert roast_rules.HOW[level] in limits
    for topic in ("body weight", "skin colour", "disability", "caste", "religion", "gender", "sexuality", "tragedy",
                  "your own and new"):
        assert topic in limits


def test_the_level_by_voice_is_saved(friend, first):  # noqa: F811
    ctx = make_ctx()
    assert handle(ctx, "roast level spicy") == "roast level"
    assert config.ROAST_SPICE == "spicy" and settings_store.load()["ROAST_SPICE"] == "spicy"
    assert roast_rules.set_spice("nuclear") is False and config.ROAST_SPICE == "spicy"


def test_a_line_that_breaks_the_rules_is_never_said(friend, chat):  # noqa: F811
    chat.chat_replies.append("You are so fat. Your tabs need a census.")
    ctx = make_ctx()
    handle(ctx, "roast me")
    said = " ".join(ctx.voice.said)
    assert "fat" not in said and "census" in said


def test_roast_me_carries_the_level_and_the_facts(friend, chat, monkeypatch):  # noqa: F811
    monkeypatch.setattr(roast_rules, "material", lambda ctx: ["scolded you 4 times this week"])
    handle(make_ctx(), "mujhe roast kar")
    assert "scolded you 4 times this week" in chat_prompt(chat) and roast_rules.HOW["medium"] in chat_prompt(chat)


def test_scoldings_are_counted_per_day_and_nothing_else():
    for _ in range(3):
        roast_rules.note_scold()
    assert roast_rules.scold_count() == 3
    assert set(roast_rules._scolds_path().read_text(encoding="utf-8")) <= set('{}"scold: ,0123456789-')


def test_sensitive_memories_are_never_material():
    assert roast_rules._fair_game("likes filter coffee")
    for text in ("my pin is 48213", "her father passed away", "has depression", "is a muslim", "mail a@b.com"):
        assert not roast_rules._fair_game(text), text


# ---------------------------------------------------------------- stop means stop
@pytest.mark.parametrize("words", ["bas", "bas yaar", "stop", "hurt ho gaya", "that was mean", "bura laga", "ab bas karo"])
def test_bas_after_a_roast_stops_it_and_is_kind(friend, first, chat, words):  # noqa: F811
    chat.chat_replies.append("Teri to-do list museum mein rakhni chahiye.")
    ctx = make_ctx()
    handle(ctx, "roast me")
    before = len(ctx.voice.said)
    assert handle(ctx, words) == "roast kindness"
    said = " ".join(ctx.voice.said[before:])
    assert "sorry" in said.lower() and "tareef" in said
    assert roast_rules.hushed(ctx) and not roast.allowed(ctx)
    assert ctx.state["offer"] == "compliment me"


def test_yes_after_the_kind_line_starts_compliments(friend, first, chat):  # noqa: F811
    chat.chat_replies += ["Teri list purani hai.", "Tu bahut mehnati hai."]
    ctx = make_ctx()
    handle(ctx, "roast me")
    handle(ctx, "bas")
    handle(ctx, "haan")
    assert "Tu bahut mehnati hai." in ctx.voice.said
    assert roast_rules.limits() not in chat_prompt(chat)  # compliments, not a roast


def test_bas_without_a_roast_is_not_about_one(friend):  # noqa: F811
    assert not roast_rules.hurt(make_ctx(), "bas")


def test_a_low_mood_gets_kindness_not_a_battle(friend, first):  # noqa: F811
    ctx = make_ctx()
    mood.remember(ctx, mood.Mood("sad", 0.9, source="words"))
    handle(ctx, "roast battle karte hain")
    assert "battle" not in ctx.state and "Aaj roast nahi" in " ".join(ctx.voice.said)


# ---------------------------------------------------------------- battles
def test_best_of_five_ends_at_three_and_jarvis_is_a_good_sport(rounds):
    rounds += [answer("Ek.", "user"), answer("Do.", "jarvis"), answer("Teen.", "user"), answer("Chaar.", "user")]
    ctx = make_ctx()
    assert handle(ctx, "roast battle karte hain") == "roast battle"
    for line in ("tu bahut slow hai", "tera naam bhi copy hai", "tujhse tez toh meri dadi hai", "tu bas ek script hai"):
        assert handle(ctx, line) == "roast battle"
    said = " ".join(ctx.voice.said)
    assert "Round 1: tu 1, main 0." in said and "Round 3: tu 2, main 1." in said and said.count("Judge: ") >= 4
    assert "3-1, tu jeet gayi!" in ctx.voice.said[-1] and "battle" not in ctx.state


def test_a_battle_survives_a_real_command_and_a_broken_ai(rounds, monkeypatch):
    ctx = make_ctx()
    handle(ctx, "roast battle")
    assert handle(ctx, "what time is it") not in ("roast battle", None)
    assert ctx.state["battle"]["round"] == 0  # not a move
    monkeypatch.setattr(ai, "complete", lambda *a, **k: (500, "down"))
    handle(ctx, "tu ek calculator hai")
    assert roast_battle.COMEBACKS["hi"][0] in ctx.voice.said and ctx.state["battle"]["round"] == 1


def test_a_slur_is_a_foul_not_a_round(rounds):
    ctx = make_ctx()
    handle(ctx, "roast battle")
    handle(ctx, "tu chutiya hai")
    assert "Foul!" in ctx.voice.last and ctx.state["battle"]["round"] == 0


def test_the_ais_bad_comeback_is_replaced(rounds):
    rounds.append(answer("You're fat.", "user"))
    ctx = make_ctx()
    handle(ctx, "roast battle")
    handle(ctx, "tu slow hai")
    assert not any("fat" in s for s in ctx.voice.said)


@pytest.mark.parametrize("words, skill", [("battle khatam", "roast battle"), ("hurt ho gaya", "roast kindness"),
                                          ("bas", "roast kindness")])
def test_a_battle_can_be_ended(rounds, words, skill):
    ctx = make_ctx()
    handle(ctx, "roast battle")
    assert handle(ctx, words) == skill and "battle" not in ctx.state


def test_a_forgotten_battle_ends_by_itself(rounds):
    ctx = make_ctx()
    handle(ctx, "roast battle")
    ctx.state["battle"]["at"] = time.monotonic() - roast_battle.IDLE_SECONDS - 1
    assert roast_battle.running(ctx) is None


def test_roast_jarvis_reacts_and_fires_back_without_a_score(rounds):
    rounds.append("ROAST: Aur tu charger dhoondhti rehti hai.")
    ctx = make_ctx()
    assert handle(ctx, "roast jarvis") == "roast jarvis"
    assert handle(ctx, "tu toaster ka cousin hai") == "roast jarvis"
    assert ctx.voice.last == "Ouch! Yeh seedha motherboard pe laga. Aur tu charger dhoondhti rehti hai."
    assert "Round" not in " ".join(ctx.voice.said)


@pytest.mark.parametrize("text, point", [("ROAST: a JUDGE: b POINT: user", "you"), ("**ROAST:** a\nPOINT: Jarvis", "me"),
                                         ("ROAST: a", None)])
def test_parse(text, point):
    found = roast_battle.parse(text)
    assert found["roast"] == "a" and found.get("point") == point


# ---------------------------------------------------------------- other people
@pytest.mark.parametrize("text, kind", [
    ("roast my selfie", "me"), ("meri photo roast kar", "me"), ("roast my little brother", "minor"),
    ("ye mera beta hai, roast kar", "minor"), ("roast my cousin, he is 12 years old", "minor"),
    ("ye mera dost hai, usne bola roast kar", "friend"), ("roast this guy", "other"),
    ("roast my friend, he said it's okay", "friend"), ("roast this", "unknown")])
def test_who_is_it_about(text, kind):
    assert roast_rules.who(text) == kind


@pytest.mark.parametrize("words, answers", [("roast my little brother, he said it's okay", ["haan"]),
                                            ("roast my friend", ["no"]), ("roast my friend", [])])
def test_children_and_people_who_never_agreed_are_refused(friend, first, chat, words, answers):  # noqa: F811
    ctx = make_ctx(answers)
    assert handle(ctx, words) == "roast friend"
    assert not chat.chat_requests


def test_a_friend_who_agreed_is_roasted(friend, chat):  # noqa: F811
    chat.chat_replies.append("Rohan replies slower than a government office.")
    ctx = make_ctx()
    handle(ctx, "roast my friend, he said it's okay")
    assert "roast a friend of theirs" in chat_prompt(chat) and "Rohan replies" in ctx.voice.said[0]


@pytest.mark.parametrize("words", [
    "send a roast to rohan", "rohan ko roast bhej do", "roast rohan on whatsapp", "whatsapp pe rohan ko roast karo",
    "forward this roast to my group", "email that roast to my boss"])
def test_a_roast_is_never_sent_to_anyone(friend, chat, monkeypatch, words):  # noqa: F811
    from jarvis.skills import whatsapp

    for name in ("send_message", "send"):
        if hasattr(whatsapp, name):
            monkeypatch.setattr(whatsapp, name, lambda *a, **k: pytest.fail("sent a roast"))
    ctx = make_ctx(["yes"] * 5)
    assert handle(ctx, words) == "roast not sent"
    assert not chat.chat_requests


@pytest.mark.parametrize("words", ["say something nice about mondays", "say something good about my boss",
                                   "how do i roast chicken", "send a recipe for roast chicken to mom"])
def test_these_are_not_roast_commands(words):
    ours = [s for s in router.SKILLS if s.module == "jarvis.skills.roasts"]
    assert not [s.name for s in ours for p in s.patterns if p.search(words)]


# ---------------------------------------------------------------- photos
@pytest.fixture
def picture(friend, first, monkeypatch):  # noqa: F811
    """shown(text, question): roast a shared picture; the vision model answers with text. Returns (said, prompts)."""
    monkeypatch.setattr(config, "AI_API_KEY", "test-key")
    monkeypatch.setattr(uploads, "may_send", lambda meta: True)
    from jarvis.frontend import answer as answer_mod

    prompts = []

    def shown(text, question="roast my selfie", answers=None):
        monkeypatch.setattr(answer_mod, "Attachment", lambda ctx, q, metas: type("A", (), {
            "stream": lambda self, system, recent, question, tokens: prompts.append(system) or (200, iter([text])),
            "history_text": lambda self, q: q})())
        ctx = make_ctx(answers)
        left = photo_roast.reply(ctx, question, [{"id": "a", "kind": "image", "name": "me.jpg"}])
        return " ".join(ctx.voice.said + [left]), prompts, ctx

    return shown


def test_a_photo_roast_is_checked_then_said(picture):
    said, prompts, ctx = picture("CHECK: ok\nThat desk has its own ecosystem. Caption: send help.")
    assert "ecosystem" in said and "CHECK" not in said and roast_rules.live(ctx)
    assert "might be under 18" in prompts[0] and roast_rules.HOW["medium"] in prompts[0]


@pytest.mark.parametrize("text", ["CHECK: minor", "CHECK: minor\nCute kid, awful shirt.", "CHECK: skip\nOuch, that cast.",
                                  "Nice shirt, did it lose a fight?"])
def test_a_child_a_sad_photo_or_no_check_is_never_roasted(picture, text):
    said, _, ctx = picture(text)
    assert "shirt" not in said and "cast" not in said and not roast_rules.live(ctx)


def test_lines_about_the_body_are_dropped(picture):
    said, _, _ = picture("CHECK: ok\nYou look fat here. The plant is judging you.")
    assert "fat" not in said and "plant" in said


@pytest.mark.parametrize("question, answers, roasted", [
    ("roast my little sister's photo", ["haan"], False), ("roast this guy", ["no"], False),
    ("ye mera dost hai, usne bola roast kar", [], True), ("roast this", ["haan, main hoon"], True),
    ("roast this", [""], False)])
def test_whose_photo_is_asked_first(picture, question, answers, roasted):
    _, prompts, _ = picture("CHECK: ok\nGreat lamp.", question, answers)
    assert bool(prompts) is roasted


def test_a_photo_that_may_not_be_sent_stays_here(picture, monkeypatch):
    monkeypatch.setattr(uploads, "may_send", lambda meta: False)
    said, prompts, _ = picture("CHECK: ok\nx")
    assert not prompts and "AI ko bhejna" in said


@pytest.mark.parametrize("question, yes", [("roast my desk", True), ("meri photo roast kar", True),
                                           ("is this roast chicken done?", False), ("what's in this", False)])
def test_which_photo_questions_are_roasts(question, yes):
    assert photo_roast.wanted(question) is yes
