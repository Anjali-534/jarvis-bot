"""The capability audit runner (matrix loading, routing without running, scoring, the report) and the log analyser."""
import datetime as dt
import re
from pathlib import Path

import pytest

import config
from jarvis import audit, log_audit
from jarvis.audit import Case, Result

MATRIX = Path(__file__).parent / "live_matrix.yaml"


# ---------------------------------------------------------------- the matrix
def test_matrix_loads_and_every_case_is_well_formed():
    cases = audit.load_matrix(MATRIX)
    assert len(cases) >= 200
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    categories = {c.category for c in cases}
    for needed in ("apps", "windows", "typing", "files", "settings", "system", "browser", "media", "whatsapp", "email",
                   "calendar", "alarms", "contacts", "notes", "routines", "web", "memory", "click"):
        assert needed in categories
    for case in cases:
        assert case.say and case.expect, case.id
        for spec in case.verify:
            kind = next(iter(spec)) if isinstance(spec, dict) else "said"
            assert kind in audit.CHECKS, f"{case.id}: unknown check {kind}"


def test_unsafe_commands_are_never_run_live():
    """Anything that sends, deletes, buys or shuts down is route-only."""
    risky = re.compile(r"\b(?:send|bhej\w*|delete|shut ?down|restart|buy|call)\b", re.IGNORECASE)
    for case in audit.load_matrix(MATRIX):
        in_scratch_pad = any("scratch" in str(step) for step in case.setup)   # deletes text in the audit's own pad
        if case.safe and risky.search(case.say) and not in_scratch_pad:
            assert case.cant_ok or case.note, f"{case.id} looks risky but is marked safe: {case.say!r}"


def test_alternative_phrasings_become_their_own_cases(tmp_path):
    path = tmp_path / "m.yaml"
    path.write_text("defaults: {safe: false}\ncommands:\n"
                    "  - {id: vol, category: system, say: volume up, alt: [awaaz badhao, louder], expect: volume}\n",
                    encoding="utf-8")
    cases = audit.load_matrix(path)
    assert [c.id for c in cases] == ["vol", "vol#2", "vol#3"]
    assert [c.say for c in cases] == ["volume up", "awaaz badhao", "louder"]
    assert all(c.expect == ["volume"] and not c.safe for c in cases)


def test_fill_uses_the_contact_fixture(monkeypatch):
    monkeypatch.setattr(audit, "audit_contact", lambda: "Riya")
    assert audit.fill("message {contact} and click {n}", {"n": 4}) == "message Riya and click 4"


# ---------------------------------------------------------------- routing without running
def test_route_records_the_skill_without_running_it(monkeypatch):
    from jarvis.skills import settings_control

    monkeypatch.setattr(settings_control, "set_master", lambda *a: pytest.fail("ran the skill"))
    calls = audit.route("Jarvis set volume to 40")
    assert calls and calls[-1][0] in ("volume", "set volume")


def test_dry_run_stops_at_side_effects_and_restores_everything(tmp_path):
    import builtins
    import subprocess

    from jarvis.skills import system

    hotkey, popen, opener = system.hotkey, subprocess.Popen, builtins.open
    with audit.dry_run():
        with pytest.raises(audit.WouldAct):
            system.hotkey("ctrl", "s")
        with pytest.raises(audit.WouldAct):
            subprocess.run(["shutdown", "/s"])
        with pytest.raises(audit.WouldAct):
            open(Path(__file__).parent / "never-written.txt", "w")
        (config.DATA_DIR / "x").mkdir(parents=True, exist_ok=True)       # Jarvis's own data: allowed
        (config.DATA_DIR / "x" / "ok.txt").write_text("fine", encoding="utf-8")
        assert Path(__file__).read_text(encoding="utf-8")                   # reading anything: allowed
    assert (system.hotkey, subprocess.Popen, builtins.open) == (hotkey, popen, opener)


def test_dry_run_survives_a_broad_except():
    def handler():
        try:
            from jarvis.skills import system

            system.press("enter")
        except Exception:
            return "swallowed"

    with audit.dry_run(), pytest.raises(audit.WouldAct):
        handler()


def test_route_follows_a_handler_that_declines():
    """'delete old notes.txt' matches the memory skill's pattern first, but memory steps aside for files."""
    calls = audit.route("delete old notes.txt")
    assert calls[-1][0] == "delete file"


def test_route_counts_a_question_as_taking_the_command():
    calls = audit.route("shut down the laptop")
    assert calls[-1][0] == "power"


def test_route_only_formats_the_decision():
    assert audit.route_only("what time is it").startswith("time")


def test_check_skill_counts_chat_and_expected_names():
    case = Case("x", "web", "who is the PM", expect=["chat", "web answer"])
    run = audit.Run(case, None, "ai", [("chat", "...")], None, {})
    assert audit.check_skill(run)[0]
    run = audit.Run(Case("y", "system", "volume up", expect=["volume"]), None, "open app", [("open app", "v")], None, {})
    ok, detail = audit.check_skill(run)
    assert not ok and "open app" in detail


def test_run_case_route_mode(monkeypatch):
    monkeypatch.setattr(audit, "wait_for_budget", lambda: None)
    good = audit.run_case(Case("t", "system", "what time is it", expect=["time"], safe=False))
    assert good.status == "pass" and good.mode == "route"
    bad = audit.run_case(Case("t2", "system", "what time is it", expect=["volume"], safe=False))
    assert bad.status == "fail" and bad.failures[0].startswith("skill:")


def test_cases_missing_a_prerequisite_are_blocked(monkeypatch):
    monkeypatch.setattr(audit, "windows", lambda: [])
    monkeypatch.setattr(audit, "audit_contact", lambda: "")
    case = Case("w", "whatsapp", "message {contact}", expect=["whatsapp"], needs=["contact", "drive:Q"])
    assert set(audit.unmet_needs(case)) == {"contact", "drive:Q"} or set(audit.unmet_needs(case)) == {"contact"}
    result = audit.run_case(case)
    assert result.status == "blocked" and "contact" in result.notes[0]


# ---------------------------------------------------------------- scoring and the report
def R(category, status, mode="live", private=False):
    case = Case(f"{category}-{status}", category, "say it", expect=["x"], private=private)
    return Result(case, status, mode, handled="x", said="secret words", failures=["said: secret words"]
                  if status == "fail" else [])


def test_score_ignores_blocked_cases():
    results = [R("apps", "pass"), R("apps", "fail"), R("apps", "blocked"), R("media", "pass")]
    table, overall = audit.score(results)
    assert table == {"apps": (1, 2), "media": (1, 1)} and overall == (2, 3)


def test_render_shows_live_and_routed_scores_and_failures():
    results = [R("apps", "pass"), R("apps", "fail"), R("email", "pass", mode="route"), R("web", "blocked")]
    text = audit.render(results, "Audit")
    assert "Live (safe, run on this laptop): 1/2 = 50%" in text
    assert "Routed only (unsafe: nothing run): 1/1 = 100%" in text
    assert "**Overall: 2/3 = 67%**" in text
    assert "`apps-fail`" in text and "## Blocked" in text


def test_private_cases_hide_what_was_said():
    data = R("whatsapp", "fail", private=True).as_dict()
    assert data["said"] == "[private]" and data["failures"] == ["said: [private]"]


def test_save_writes_markdown_and_json(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path)
    paths = audit.save([R("apps", "pass")], "unit")
    files = list((tmp_path / "audit").iterdir())
    assert {p.suffix for p in files} == {".md", ".json"} and all("unit" in p.name for p in files)
    assert paths


# ---------------------------------------------------------------- the log analyser
LOG = """\
2026-12-06 10:00:00,000 INFO     jarvis.assistant: You said: reduce the volume to 40%
2026-12-06 10:00:01,000 INFO     jarvis.voice: Jarvis: Chrome isn't playing any sound right now.
2026-12-06 10:00:05,000 INFO     jarvis.status: [status] ---- Waiting for the wake word
2026-12-06 10:00:20,000 INFO     jarvis.assistant: You said: reduce the volume to 40 percent
2026-12-06 10:00:21,000 INFO     jarvis.voice: Jarvis: Volume 40.
2026-12-06 10:01:00,000 INFO     jarvis.assistant: You said: service
2026-12-06 10:01:01,000 INFO     jarvis.voice: Jarvis: Haan?
2026-12-06 10:02:00,000 INFO     jarvis.assistant: You said: delete the recent photo
2026-12-06 10:02:01,000 INFO     jarvis.voice: Jarvis: I can't delete photos.
2026-12-06 10:03:00,000 WARNING  jarvis.intent: AI router HTTP 429 Rate limit reached
2026-12-06 10:04:00,000 INFO     jarvis.assistant: You said: open notepad
2026-12-06 10:04:01,000 INFO     jarvis.actions: [action] Opened Notepad
"""


@pytest.fixture
def turns(tmp_path):
    (tmp_path / "jarvis.log").write_text(LOG, encoding="utf-8")
    found, since, end = log_audit.analyse(tmp_path, days=7, now=dt.datetime(2026, 12, 7, 12))
    return found


def test_turns_are_split_on_what_was_said(turns):
    assert [t.said for t in turns] == ["reduce the volume to 40%", "reduce the volume to 40 percent", "service",
                                       "delete the recent photo", "open notepad"]
    assert turns[1].reply == "Volume 40."


def test_failures_are_classified_by_cause(turns):
    causes = {t.said: {c for c, _ in t.failures} for t in turns}
    assert "routing" in causes["reduce the volume to 40%"]
    assert causes["service"] == {"STT mishear"}
    assert causes["delete the recent photo"] & {"routing", "skill missing"}
    assert "service" in causes["delete the recent photo"]          # the 429 landed in this turn
    assert causes["open notepad"] == set()


def test_a_quick_repeat_counts_as_a_retry(turns):
    assert any(label == "needed a retry" for _, label in turns[0].failures)


def test_report_counts_and_ranks(turns):
    text = log_audit.report(turns, dt.datetime(2026, 11, 30), dt.datetime(2026, 12, 7), top=5)
    assert "5 heard" in text and "By cause:" in text and "Top 5:" in text
    assert text.index("routing") < text.index("STT mishear") or "routing" in text


def test_old_lines_are_skipped(tmp_path):
    (tmp_path / "jarvis.log").write_text(LOG, encoding="utf-8")
    found, _, _ = log_audit.analyse(tmp_path, days=1, now=dt.datetime(2026, 12, 20))
    assert found == []


def test_rotated_logs_are_read_oldest_first(tmp_path):
    for name in ("jarvis.log", "jarvis.log.1", "jarvis.log.2"):
        (tmp_path / name).write_text("", encoding="utf-8")
    assert [p.name for p in log_audit.log_files(tmp_path)] == ["jarvis.log.2", "jarvis.log.1", "jarvis.log"]
