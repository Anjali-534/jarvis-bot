"""Any-machine support: the system check (mocked), problem report redaction, sysinfo name tables, and the voice
commands "run a system check" / "report a problem"."""
import json
import zipfile

import pytest

import config
from helpers import make_ctx
from jarvis import report, router, sysinfo, system_check
from jarvis.system_check import FAIL, OK, WARN, Check


# ---------------------------------------------------------------- system check
def test_run_all_keeps_going_when_a_check_crashes():
    def broken():
        raise RuntimeError("boom")

    results = system_check.run_all([lambda: Check("a", "A", OK, "fine"), broken])
    assert [r.status for r in results] == [OK, WARN]
    assert "RuntimeError" in results[1].detail
    text = system_check.as_text(results)
    assert "[OK  ] A: fine" in text and "[WARN]" in text


def test_windows_search_fix_goes_through_uac(monkeypatch):
    import psutil

    class Service:
        def as_dict(self):
            return {"status": "stopped", "start_type": "disabled"}

    monkeypatch.setattr(psutil, "win_service_get", lambda name: Service(), raising=False)
    calls = []
    monkeypatch.setattr(system_check, "run_elevated", lambda program, arguments="": calls.append((program, arguments)))
    check = system_check.check_windows_search()
    assert check.status == WARN and check.fix_label.startswith("Start it")
    check.fix()
    assert calls and calls[0][0] == "powershell.exe" and "Start-Service WSearch" in calls[0][1]
    assert "password" not in calls[0][1].lower()


def test_running_search_is_ok(monkeypatch):
    import psutil

    class Service:
        def as_dict(self):
            return {"status": "running", "start_type": "automatic"}

    monkeypatch.setattr(psutil, "win_service_get", lambda name: Service(), raising=False)
    assert system_check.check_windows_search().ok


def test_missing_winget_offers_the_store(monkeypatch):
    opened = []
    monkeypatch.setattr(system_check, "winget_path", lambda: None)
    monkeypatch.setattr(system_check, "open_uri", opened.append)
    check = system_check.check_winget()
    assert check.status == WARN
    check.fix()
    assert opened[0].startswith("ms-windows-store://")


def test_muted_speakers_can_be_unmuted(monkeypatch):
    from jarvis.skills import settings_control

    class Volume:
        muted = 1

        def GetMute(self):
            return self.muted

        def GetMasterVolumeLevelScalar(self):
            return 0.6

        def SetMute(self, value, context):
            self.muted = value

    volume = Volume()
    monkeypatch.setattr(settings_control, "master_volume", lambda: volume)
    monkeypatch.setattr(settings_control, "get_master", lambda: 60)
    check = system_check.check_speakers()
    assert check.status == WARN and check.fix_label == "Unmute"
    check.fix()
    assert volume.muted == 0


def test_no_speakers_is_a_failure_with_a_settings_link(monkeypatch):
    from jarvis.skills import settings_control

    def none():
        raise OSError("no device")

    monkeypatch.setattr(settings_control, "master_volume", none)
    assert system_check.check_speakers().status == FAIL


def test_ai_key_check(monkeypatch):
    monkeypatch.setattr(config, "AI_API_KEY", "")
    assert system_check.check_ai().status == WARN
    monkeypatch.setattr(config, "AI_API_KEY", "gsk_x")
    assert system_check.check_ai().ok


def test_non_english_windows_is_a_warning(monkeypatch):
    monkeypatch.setattr(sysinfo, "summary", lambda: {"windows": "11 Pro (build 26100)", "language": "de-DE",
                                                     "monitors": 2, "scaling": "150%", "theme": "dark",
                                                     "desktop": "local"})
    monkeypatch.setattr(sysinfo, "windows_version", lambda: "11")
    monkeypatch.setattr(sysinfo, "is_english_ui", lambda: False)
    check = system_check.check_windows()
    assert check.status == WARN and "de-DE" in check.detail and "2 monitor" in check.detail


def test_voice_system_check(monkeypatch):
    monkeypatch.setattr(system_check, "run_all", lambda: [Check("mic", "Microphone", OK),
                                                          Check("winget", "App installer (winget)", WARN, "missing")])
    ctx = make_ctx()
    assert router.handle(ctx, "run a system check") == "system check"
    assert "winget" in ctx.voice.last


# ---------------------------------------------------------------- sysinfo
def test_ui_names_match_in_other_languages():
    pattern = sysinfo.ui_name_pattern("search")
    assert pattern.search("Search") and pattern.search("खोजें") and pattern.search("Suchen")
    assert not pattern.search("Research papers")
    assert sysinfo.ui_name_pattern("unknown thing").search("Unknown thing")


def test_summary_has_every_field():
    info = sysinfo.summary()
    for key in ("windows", "language", "monitors", "scaling", "theme", "desktop", "admin"):
        assert key in info


# ---------------------------------------------------------------- report redaction
SECRETS = ["gsk_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", "AIzaSyA-1234567890abcdefghijklmnop", "sk-proj-abcdefghij1234567890",  # fake keys for the redaction test  secret-check: ignore
           "123456789:AAH-abcdefghijklmnopqrstuvwxyz0123456"]  # secret-check: ignore


@pytest.mark.parametrize("secret", SECRETS)
def test_secrets_are_removed(secret):
    assert secret not in report.redact_text(f"key is {secret} ok")


def test_emails_phones_urls_names_and_user_folder_are_removed():
    text = ("mail priya.k@example.com call +91 98765 43210 see https://x.com/a?token=abc "
            r"C:\Users\Priya\Desktop\cv.pdf Meera said hi")
    out = report.redact_text(text, names=["Meera"], user="Priya")
    for leaked in ("priya.k@example.com", "98765", "token=abc", r"\Users\Priya", "Meera"):
        assert leaked not in out
    assert "<email>" in out and "<phone>" in out and "?<query>" in out and r"\Users\<user>" in out and "<name>" in out


def test_log_lines_keep_structure_but_drop_content():
    said = "2026-12-07 10:00:01,123 INFO     jarvis.assistant: You said: mummy ko bolo main late hoon"
    reply = "2026-12-07 10:00:02,000 INFO     jarvis.voice: Jarvis: Theek hai, mummy ko bata diya"
    route = ("2026-12-07 10:00:01,500 INFO     jarvis.intent: [intent] (understood as: send whatsapp to mummy) "
             "typed 'secret plan'")
    action = "2026-12-07 10:00:03,000 INFO     jarvis.actions: [action] Sent WhatsApp to Mummy: late"
    assert report.redact_line(said).endswith("You said: [6 words redacted]")
    assert "mummy" not in report.redact_line(reply).lower()
    out = report.redact_line(route)
    assert "mummy" not in out and "secret plan" not in out and "(understood as: [redacted])" in out
    assert report.redact_line(action).endswith("[action] Sent [redacted]")
    assert report.redact_line(said).startswith("2026-12-07 10:00:01,123 INFO     jarvis.assistant: ")


def test_action_log_keeps_only_the_verb():
    line = "2026-12-02 16:47:32  Deleted C:\\Users\\Priya\\Desktop\\photo.jpg [no undo]"
    assert report.redact_action_line(line) == "2026-12-02 16:47:32  Deleted [redacted] [no undo]"


def test_personal_words_include_contacts_and_parts(monkeypatch, tmp_path):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (config.DATA_DIR / "contacts.json").write_text(json.dumps({"Riya Sharma": "+911234567890"}), encoding="utf-8")
    words = report.personal_words()
    assert {"Riya Sharma", "Riya", "Sharma", "Meera"} <= set(words)


def test_settings_show_only_shareable_values(monkeypatch):
    from jarvis import settings_store

    monkeypatch.setattr(settings_store, "load", lambda folder: {"AI_API_KEY": "gsk_x", "USER_NAME": "Priya",
                                                               "STT_ENGINE": "groq", "TELEGRAM_TOKEN": ""})
    assert report.safe_settings() == {"AI_API_KEY": "set", "STT_ENGINE": "groq", "TELEGRAM_TOKEN": "not set",
                                      "USER_NAME": "set"}


def test_make_report_writes_a_redacted_zip(tmp_path, monkeypatch):
    logs = config.LOG_DIR
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "jarvis.log").write_text(
        "2026-12-07 10:00:01,123 INFO     jarvis.assistant: You said: call Riya at 9876543210\n"
        "2026-12-07 10:00:02,123 INFO     jarvis.http: GET https://api.x.com/v1?key=gsk_ABCDEFGHIJKLMNOPQRSTUVWX\n",  # fake key  secret-check: ignore
        encoding="utf-8")
    (logs / "actions.log").write_text("2026-12-07 10:00:03  Called Riya\n", encoding="utf-8")
    monkeypatch.setattr(sysinfo, "summary", lambda: {"windows": "11", "language": "en-US"})
    path = report.make_report("Meera ka alarm nahi baja, mail meera@x.com", folder=tmp_path,
                              checks=[Check("mic", "Microphone", OK, "fine")])
    assert path.parent == tmp_path and path.suffix == ".zip"
    with zipfile.ZipFile(path) as archive:
        assert set(archive.namelist()) == {"README.txt", "summary.txt", "jarvis-log.txt", "actions-log.txt",
                                           "settings.json"}
        everything = "\n".join(archive.read(n).decode("utf-8") for n in archive.namelist())
    for leaked in ("Riya", "9876543210", "gsk_ABCDEFGH", "meera@x.com", "Meera"):
        assert leaked not in everything
    assert "[4 words redacted]" in everything and "alarm nahi baja" in everything and "[OK  ] Microphone" in everything


def test_voice_report_a_problem(monkeypatch, tmp_path):
    made, shown = [], []
    monkeypatch.setattr(report, "make_report", lambda description="": made.append(description) or tmp_path / "r.zip")
    monkeypatch.setattr(report, "reveal", shown.append)
    ctx = make_ctx(answers=["the alarm didn't ring"])
    assert router.handle(ctx, "report a problem") == "report problem"
    assert made == ["the alarm didn't ring"] and shown and "r.zip" in ctx.voice.last
    router.handle(make_ctx(answers=["skip"]), "problem report banao")
    assert made[-1] == ""
