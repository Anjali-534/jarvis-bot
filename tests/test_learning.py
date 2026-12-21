"""Profile + learning from you (AI mocked): photo checks, prompt size, auto-memories and the sensitive filter,
corrections -> shortcuts, aliases confirmed once, habits, retrieval budget, the controls, and the writing style that
stays off unless you turn it on."""
import json
import logging
from datetime import datetime, timedelta

import pytest
from helpers import FakeVoice, make_ctx
from PIL import Image

import config
from jarvis import learning, profile
from jarvis.router import handle
from jarvis.skills import memory


@pytest.fixture
def learn_on(monkeypatch):
    for key in ("LEARN_CONVERSATIONS", "LEARN_CORRECTIONS", "LEARN_HABITS", "SUGGEST_ROUTINES"):
        monkeypatch.setattr(config, key, True)
    monkeypatch.setattr(learning, "_extract_in_background", lambda: learning.run_extraction(_fake_ai["fn"]))
    return _fake_ai


_fake_ai = {"fn": None, "seen": []}


def fake_ai(facts):
    def complete(system, command):
        _fake_ai["seen"].append(command)
        return json.dumps({"facts": facts})
    _fake_ai["seen"].clear()
    _fake_ai["fn"] = complete
    return complete


# ---------------------------------------------------------------- the profile photo
def photo(tmp_path, kind, size=(1200, 800), name=None):
    path = tmp_path / (name or f"p.{kind}")
    Image.new("RGB", size, (200, 80, 40)).save(path, {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF"}[kind])
    return path


@pytest.mark.parametrize("kind", ["jpg", "png", "webp"])
def test_photos_are_cropped_square_and_resized(tmp_path, kind):
    saved = profile.save_photo(photo(tmp_path, kind))
    image = Image.open(saved)
    assert saved == profile.photo_path() and image.size == (512, 512) and image.format == "PNG"


def test_a_circle_preview_has_transparent_corners(tmp_path):
    profile.save_photo(photo(tmp_path, "png", (300, 300)))
    circle = profile.circle(96)
    assert circle.size == (96, 96) and circle.getpixel((0, 0))[3] == 0 and circle.getpixel((48, 48))[3] == 255


def test_other_types_and_disguised_files_are_refused(tmp_path):
    with pytest.raises(profile.ProfileError, match="PNG, JPEG or WebP"):
        profile.save_photo(photo(tmp_path, "gif"))
    fake = tmp_path / "evil.png"
    fake.write_bytes(b"MZ not really a picture")
    with pytest.raises(profile.ProfileError, match="PNG, JPEG or WebP"):
        profile.save_photo(fake)
    broken = tmp_path / "broken.png"
    broken.write_bytes(profile.PHOTO_TYPES["png"] + b"garbage")
    with pytest.raises(profile.ProfileError, match="damaged"):
        profile.save_photo(broken)


def test_photos_over_10_mb_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(profile, "PHOTO_MAX_BYTES", 1000)
    with pytest.raises(profile.ProfileError, match="limit is 10 MB"):
        profile.save_photo(photo(tmp_path, "png", (400, 400)))


# ---------------------------------------------------------------- the profile fields and the prompt
def test_profile_fields_are_checked():
    clean, errors = profile.validate({"WORK": "developer", "WORK_DETAIL": "I build a logistics app",
                                      "ABOUT_ME": "x" * 501, "CUSTOM_INSTRUCTIONS": "short answers"})
    assert clean["WORK"] == "developer" and "ABOUT_ME" in errors and clean["LEARN_WRITING_STYLE"] is False
    assert profile.validate({"WORK": "astronaut"})[1] == {"WORK": "Pick one of the options."}


def test_the_profile_fits_in_about_150_tokens_and_keeps_your_instructions(monkeypatch):
    monkeypatch.setattr(config, "USER_NAME", "Meera Sharma")
    monkeypatch.setattr(config, "NICKNAME", "Meeru")
    monkeypatch.setattr(config, "WORK", "developer")
    monkeypatch.setattr(config, "WORK_DETAIL", "I build a logistics app")
    monkeypatch.setattr(config, "ABOUT_ME", "I live in Pune with my parents and a dog. " * 20)
    monkeypatch.setattr(config, "CUSTOM_INSTRUCTIONS", "Hinglish, short answers, be funny, no emojis.")
    text = profile.prompt_text()
    assert len(text) <= profile.PROMPT_BUDGET and "Hinglish, short answers, be funny, no emojis." in text
    assert "Meera Sharma (call them Meeru)" in text and "Software developer / engineer: I build a logistics app" in text
    assert len(profile.prompt_text(brief=True)) <= 160 and "About them" not in profile.prompt_text(brief=True)


def test_the_profile_reaches_both_ai_prompts(monkeypatch):
    from jarvis import intent
    from jarvis.skills import ai

    monkeypatch.setattr(config, "CUSTOM_INSTRUCTIONS", "no emojis please")
    assert "no emojis please" in ai.system_prompt() and "no emojis please" in intent.system_text(make_ctx())


def test_old_name_settings_move_out_of_env(tmp_path):
    from jarvis import settings_store

    env = tmp_path / ".env"
    env.write_text("USER_NAME=Meera\nNICKNAME=Meeru\nOTHER=1\n", encoding="utf-8")
    assert profile.migrate_env(env) == ["NICKNAME", "USER_NAME"]
    assert env.read_text(encoding="utf-8") == "OTHER=1\n" and "USER_NAME=Meera" in (tmp_path / ".env.bak").read_text()
    assert settings_store.load()["NICKNAME"] == "Meeru"
    assert profile.migrate_env(env) == []  # once


def test_auto_language_follows_how_you_talk(monkeypatch):
    from jarvis import persona

    monkeypatch.setattr(config, "LANGUAGE", "auto")
    profile.note_language("kal ka mausam kaisa hai yaar")
    assert persona.hinglish()
    profile.note_language("what is the weather tomorrow")
    assert not persona.hinglish()


# ---------------------------------------------------------------- a) auto-memories
GOOD = {"fact": "The user's sister is Riya", "category": "people", "confidence": 0.9}
SENSITIVE = [
    {"fact": "The user's PAN is ABCDE1234F", "category": "other", "confidence": 0.95},
    {"fact": "The user has diabetes", "category": "health", "confidence": 0.9},
    {"fact": "The user's salary is 12 lakhs", "category": "work", "confidence": 0.9},
    {"fact": "The user votes for a political party", "category": "other", "confidence": 0.9},
    {"fact": "The user likes long walks", "category": "preferences", "confidence": 0.4},  # not sure enough
]


def test_durable_facts_are_learned_and_sensitive_ones_never(learn_on, caplog):
    caplog.set_level(logging.INFO)
    saved = learning.learn_facts([GOOD] + SENSITIVE)
    assert [m["text"] for m in saved] == ["The user's sister is Riya"]
    entry = memory.memories()[0]
    assert entry["source"] == "learned" and entry["confidence"] == 0.9
    assert "(learned: The user's sister is Riya)" in caplog.text
    assert learning.learn_facts([GOOD]) == []  # not twice


def test_every_few_turns_an_extraction_runs_without_low_moments(learn_on, recorded_skills):
    fake_ai([GOOD])
    ctx = make_ctx()
    for said in ["meri sister riya ka birthday aa raha hai", "main bahut udaas hoon aaj", "what time is it",
                 "open notepad"]:
        handle(ctx, said)
    assert _fake_ai["seen"] and "udaas" not in _fake_ai["seen"][0] and "riya" in _fake_ai["seen"][0]
    assert any(m.get("source") == "learned" for m in memory.memories())


def test_explicitly_remembered_things_are_not_learned_ones(learn_on):
    memory.add("My PAN is with my dad")
    assert learning.items() == []


def test_the_ai_reply_is_parsed_safely():
    assert learning.parse_facts('sure! {"facts": [{"fact": "x"}]} hope it helps') == [{"fact": "x"}]
    assert learning.parse_facts("no json here") == [] and learning.parse_facts('{"facts": "oops"}') == []


# ---------------------------------------------------------------- b) corrections
@pytest.mark.parametrize("said, expected", [
    ("nahi, mera matlab tha spotify pe", (True, "spotify pe")), ("i meant open notepad", (True, "open notepad")),
    ("galat", (True, "")), ("not this, the other one", (True, "")), ("wrong one", (True, "")),
    ("nahi", (False, "")), ("no thanks", (False, "")), ("nahi, mera matlab tha", (True, "")),
    ("nahi dhruv ka birthday 14 feb hai, update kar", (False, "")),
])
def test_what_counts_as_a_correction(said, expected):
    assert learning.correction_target(said) == expected


def test_a_correction_runs_what_you_meant_and_becomes_a_shortcut(learn_on, recorded_skills, caplog):
    caplog.set_level(logging.INFO)
    ctx = make_ctx()
    assert handle(ctx, "calculator kholo") == "open"
    assert handle(ctx, "nahi, mera matlab tha open notepad") == "open"
    assert ctx.voice.said[-1] == "<open>" and "(learned: 'calculator kholo' = open notepad)" in caplog.text
    caplog.clear()
    assert handle(make_ctx(), "calculator kholo") == "open"
    assert "(using what you taught me: 'calculator kholo' = open notepad)" in caplog.text
    assert "'calculator kholo' means: open notepad" in learning.context_for("calculator kholo", routing=True)


def test_galat_asks_what_was_meant(learn_on, recorded_skills):
    ctx = make_ctx(["open notepad"])
    handle(ctx, "calculator kholo")
    handle(ctx, "galat")
    assert ctx.voice.said[-2] in ("Toh kya matlab tha?", "What did you mean?") and learning.load()["corrections"]


def test_a_late_no_is_not_a_correction(learn_on, recorded_skills, monkeypatch):
    ctx = make_ctx()
    handle(ctx, "calculator kholo")
    learning._state["last_action"]["at"] -= learning.CORRECTION_SECONDS + 1
    handle(ctx, "nahi, mera matlab tha open notepad")
    assert learning.load()["corrections"] == []


# ---------------------------------------------------------------- c) your words
def test_an_alias_is_confirmed_once_then_used(learn_on, tmp_path):
    work = tmp_path / "Work"
    work.mkdir()
    ctx = make_ctx(["haan"])
    assert learning.propose_alias(ctx, "path", "office folder", str(work)) is True
    assert "'office folder' matlab" in ctx.voice.said[0]
    assert learning.alias_for("path", "office folder kholo") == str(work)
    ctx2 = make_ctx()
    assert learning.propose_alias(ctx2, "path", "office folder", str(work)) is True and ctx2.voice.said == []


def test_a_declined_alias_is_never_asked_again(learn_on):
    ctx = make_ctx(["nahi"])
    assert learning.propose_alias(ctx, "contact", "didi", "Riya Didi") is False
    again = make_ctx()
    assert learning.propose_alias(again, "contact", "didi", "Riya Didi") is False and again.voice.said == []
    assert learning.apply_aliases("didi ko msg bhej") == "didi ko msg bhej"


def test_contact_aliases_rewrite_what_you_say(learn_on):
    learning.propose_alias(make_ctx(["haan"]), "contact", "mummy", "Mummy Ji")
    assert learning.apply_aliases("mummy ko msg bhej khana bana") == "mummy ji ko msg bhej khana bana"


def test_teaching_a_word_by_voice(learn_on, tmp_path, monkeypatch):
    work = tmp_path / "Work"
    work.mkdir()
    ctx = make_ctx(["haan"])
    assert handle(ctx, f"jab main office folder bolun to {work} samajhna") == "teach word"
    assert learning.aliases("path")[0]["value"].lower() == str(work).lower()


def test_the_file_search_uses_your_word(learn_on, tmp_path, monkeypatch):
    from jarvis import actions
    from jarvis.skills import files

    monkeypatch.setattr(actions, "is_protected", lambda path: False)  # pytest's temp folder is under AppData
    monkeypatch.setattr(actions, "is_system", lambda path: False)

    work = tmp_path / "Work"
    work.mkdir()
    learning.propose_alias(make_ctx(["haan"]), "path", "office folder", str(work))
    entry = files.resolve(None, "office folder")
    assert entry.path == str(work)


# ---------------------------------------------------------------- d) habits
def add_events(days, hour, apps):
    base = datetime.now().replace(hour=hour, minute=5, second=0, microsecond=0)
    for d in range(days):
        for app in apps:
            learning.record_event(f"open {app}", f"open {app}", "open", when=base - timedelta(days=d))
    learning.flush_events()


def test_a_daily_habit_becomes_a_routine_suggestion_once_a_week(learn_on, monkeypatch):
    from jarvis.skills import routines

    add_events(5, 10, ["vs code", "chrome"])
    now = datetime.now().replace(hour=10, minute=30)
    assert learning.routine_candidate(now) == (10, ["chrome", "vs code"])
    ctx = make_ctx(["haan"])
    assert learning.maybe_suggest_routine(ctx, "open", "open chrome", now) is True
    assert "routine bana doon?" in ctx.voice.said[0].lower() and "10 baje" in routines.load()["routines"]
    assert learning.maybe_suggest_routine(make_ctx(), "open", "open chrome", now + timedelta(days=1)) is False


def test_a_dismissed_suggestion_never_comes_back(learn_on):
    add_events(5, 9, ["notepad", "spotify"])
    now = datetime.now().replace(hour=9, minute=10)
    assert learning.maybe_suggest_routine(make_ctx(["nahi"]), "open", "open notepad", now) is True
    later = make_ctx()
    assert learning.maybe_suggest_routine(later, "open", "open notepad", now + timedelta(days=30)) is False
    assert later.voice.said == []


def test_suggestions_can_be_switched_off(learn_on, monkeypatch):
    monkeypatch.setattr(config, "SUGGEST_ROUTINES", False)
    add_events(5, 10, ["vs code", "chrome"])
    assert learning.maybe_suggest_routine(make_ctx(), "open", "open chrome", datetime.now().replace(hour=10)) is False


def test_habits_rank_choices_and_fill_the_usual_alarm(learn_on):
    for _ in range(3):
        learning.record_event("riya gupta ko msg bhej", "send a whatsapp to riya gupta", "whatsapp message")
        learning.record_event("alarm laga 7 baje", "set an alarm for 7:00 am", "set alarm")
    learning.flush_events()
    assert learning.rank_by_habit(["Riya Sharma", "Riya Gupta"]) == ["Riya Gupta", "Riya Sharma"]
    assert learning.usual_alarm_time() == "7:00 am"


def test_the_alarm_offers_your_usual_time(learn_on, monkeypatch):
    for _ in range(2):
        learning.record_event("alarm 7 baje", "set an alarm for 7:00 am", "set alarm")
    learning.flush_events()
    ctx = make_ctx(["haan"])
    handle(ctx, "alarm laga do")
    assert "Roz wala 7:00 am" in ctx.voice.said[0]


# ---------------------------------------------------------------- e) reply style, f) retrieval
def test_reply_style_is_learned_from_what_you_ask(learn_on):
    learning.learn_style("thoda chhota bol yaar")
    learning.learn_style("english mein bata")
    assert learning.style_text() == "The user prefers: short answers, replies in English."


def test_retrieval_stays_within_budget_and_relevant(learn_on):
    for i in range(60):
        memory.add(f"The user likes thing number {i} a lot", source="learned")
    memory.add("The user's sister Riya lives in Pune", source="learned")
    context = learning.context_for("riya kahan rehti hai")
    assert len(context) <= learning.CONTEXT_CHARS + 120 and "Riya lives in Pune" in context
    assert context.index("Riya") < 200  # the relevant one first
    assert learning.context_for("riya", routing=True) == ""  # routing gets corrections and aliases only


def test_nothing_is_used_while_paused(learn_on):
    memory.add("The user's sister Riya lives in Pune", source="learned")
    learning.set_paused(True)
    assert learning.context_for("riya") == "" and learning.shortcut("anything") is None


# ---------------------------------------------------------------- you stay in control
def test_what_have_you_learned(learn_on, caplog):
    caplog.set_level(logging.INFO)
    learning.learn_facts([GOOD])
    ctx = make_ctx()
    assert handle(ctx, "tune mere baare mein kya seekha") == "what you learned"
    assert "1 baatein" in ctx.voice.last and "sister is Riya" in ctx.voice.last
    assert "[learned fact] The user's sister is Riya" in caplog.text


def test_forget_that_forgets_what_was_just_learned(learn_on):
    learning.learn_facts([GOOD])
    ctx = make_ctx()
    handle(ctx, "forget that")
    assert memory.memories() == [] and "bhool gaya" in ctx.voice.last


def test_pause_and_resume(learn_on):
    fake_ai([GOOD])
    handle(make_ctx(), "learning band kar")
    learning._recent.append({"text": "meri sister riya hai", "low": False})
    assert learning.paused() and learning.run_extraction(_fake_ai["fn"]) == [] and memory.memories() == []
    handle(make_ctx(), "resume learning")
    learning._recent.append({"text": "meri sister riya hai", "low": False})
    assert not learning.paused() and len(learning.run_extraction(_fake_ai["fn"])) == 1


def test_reset_keeps_what_you_asked_to_remember(learn_on):
    memory.add("Dhruv's birthday is 12 Feb")
    learning.learn_facts([GOOD])
    learning.remember_correction("music chala", "play music on spotify")
    ctx = make_ctx(["haan"])
    handle(ctx, "reset everything you learned")
    assert [m["text"] for m in memory.memories()] == ["Dhruv's birthday is 12 Feb"] and learning.items() == []


def test_export_edit_pin_delete(learn_on, tmp_path):
    learning.learn_facts([GOOD])
    item = learning.items()[0]
    learning.pin_item(item["id"])
    learning.edit_item(item["id"], "The user's sister is Riya Sharma")
    assert learning.items()[0]["text"] == "The user's sister is Riya Sharma" and learning.items()[0]["pinned"]
    path = learning.export(tmp_path / "learned.json")
    assert "Riya Sharma" in path.read_text(encoding="utf-8")
    learning.delete_item(item["id"])
    assert learning.items() == []


# ---------------------------------------------------------------- writing style: off unless you turn it on
def test_writing_style_is_off_by_default():
    assert config.LEARN_WRITING_STYLE is False and profile.LEARNING_SWITCHES["LEARN_WRITING_STYLE"] is False
    learning.note_own_message("hey! kal milte hain :)")
    assert len(learning._style_buffer) == 0
    ctx = make_ctx()
    handle(ctx, "riya ko mere style mein reply likh")
    assert "Learn my writing style" in ctx.voice.last


def test_only_a_summary_of_your_style_is_kept(monkeypatch):
    monkeypatch.setattr(config, "LEARN_WRITING_STYLE", True)
    mine = ["hey!! kal milte hain :)", "haan done, thanks yaar", "ok cool, 5 baje", "acha theek hai", "bye, tc"]
    for text in mine:
        learning.note_own_message(text)
    summary = learning.update_writing_style(lambda system, command: "Short, casual Hinglish; 'yaar'; smileys.",
                                            gmail_texts=[])
    stored = learning.store_path().read_text(encoding="utf-8")
    assert summary.startswith("Short, casual") and not any(text in stored for text in mine)
    assert len(learning._style_buffer) == 0


def test_a_correction_after_a_chat_answer_corrects_that_turn(learn_on, recorded_skills):
    """Live: "music chala" was answered as chat; "nahi, mera matlab tha spotify pe chala" went to the alarm before."""
    ctx = make_ctx()
    handle(ctx, "alarm laga 7 baje")
    assert handle(ctx, "music chala") == "ai"
    handle(ctx, "nahi, mera matlab tha open spotify")
    assert [c["phrase"] for c in learning.load()["corrections"]] == ["music chala"]


def test_what_you_asked_to_remember_is_not_learned_again(learn_on, recorded_skills):
    memory.add("Meri sister ka naam Riya hai, wo Pune mein rehti hai")
    assert learning.acceptable({"fact": "The user's sister Riya lives in Pune", "category": "people",
                                "confidence": 0.9}) is False  # same fact in other words


def test_learned_facts_stay_out_of_the_routing_prompt(learn_on):
    from jarvis import intent

    memory.add("The user's sister Riya lives in Pune", source="learned")
    ctx = make_ctx()
    ctx.state["heard"] = "riya kahan rehti hai"
    assert "Riya lives in Pune" not in intent.system_text(ctx)


def test_facts_are_said_back_to_you():
    assert learning.spoken_fact("The user's sister is Riya") == "your sister is Riya"
    assert learning.spoken_fact("The user likes filter coffee") == "you like filter coffee"
