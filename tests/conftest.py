"""Every test runs offline, without real apps, and without the user's real data files, settings or secrets."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# Before config loads: no settings.json, no .env, no Credential Manager, no migration
os.environ["JARVIS_TESTING"] = "1"
os.environ["JARVIS_NO_VAULT"] = "1"
# ...and its own empty data folder: a background thread that outlives its test must never write to the real one
# (seen live: an empty app index and file index in data/ after a test run)
_HOME = tempfile.TemporaryDirectory(prefix="jarvis-tests-", ignore_cleanup_errors=True)
os.environ["JARVIS_HOME"] = _HOME.name

import config  # noqa: E402
import jarvis.skills  # noqa: E402,F401
from jarvis import geo, google_auth, http, router  # noqa: E402
from jarvis.skills import calendar, spotify, vscode, whatsapp  # noqa: E402

# real handlers that may return None to fall through ("start chrome" isn't a routine, "open chrome" isn't a file)
PURE_SKILLS = {"calculator", "run routine", "open file", "find file", "recall memory", "forget memory"}


@pytest.fixture
def recorded_skills(monkeypatch):
    """Replace every handler with one that just reports its name (routing tests)."""
    for sk in router.SKILLS:
        if sk.name not in PURE_SKILLS:
            monkeypatch.setattr(sk, "handler", lambda ctx, cmd, m, name=sk.name: f"<{name}>")
    monkeypatch.setattr(router.FALLBACK, "handler", lambda ctx, cmd, m: "<ai>")
    monkeypatch.setattr(router.FALLBACK, "name", "ai")


def _no_real_laptop_control(monkeypatch, tmp_path, forbidden):
    """Windows, keys, clipboard, files, settings and media: all faked. Tests opt in with the `win` fixture."""
    from jarvis import actions, desktop
    from jarvis.skills import app_index, files, keyboard_control, media_session, routines, settings_control

    for name in ("list_windows", "active_window", "focus", "show", "close", "is_alive", "type_text", "get_clipboard",
                 "set_clipboard", "start", "start_app_id", "monitor_count"):
        monkeypatch.setattr(desktop, name, forbidden)
    monkeypatch.setattr(desktop, "focused_is_password", lambda: False)
    monkeypatch.setattr(config, "APP_INDEX_FILE", tmp_path / "data" / "app_index.json")
    monkeypatch.setattr(config, "FILE_INDEX_DB", tmp_path.with_name(tmp_path.name + "-index") / "file_index.db")  # not in
    # tmp_path: tests index that folder
    monkeypatch.setattr(config, "ROUTINES_FILE", tmp_path / "data" / "routines.json")
    monkeypatch.setattr(config, "MEMORY_FILE", tmp_path / "data" / "memory.json")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")  # the phone remote never starts in tests
    monkeypatch.setattr(config, "TELEGRAM_FILE", tmp_path / "data" / "telegram.json")
    monkeypatch.setattr(config, "TELEGRAM_ALLOW_KEYBOARD", False)
    monkeypatch.setattr(config, "TELEGRAM_CONFIRM_SECONDS", 60)
    monkeypatch.setattr(config, "TELEGRAM_NOTIFY", False)
    monkeypatch.setattr(config, "TELEGRAM_MAX_FILE_MB", 50)
    from jarvis import notify

    monkeypatch.setattr(notify, "_phone_forwarders", [])
    monkeypatch.setattr(config, "MEMORY_REMINDER_HOUR", 9)
    monkeypatch.setattr(config, "TYPE_CONFIRM_CHARS", 200)
    monkeypatch.setattr(config, "AI_ALTERNATE", False)  # main AI first, unless a test turns taking turns on
    from jarvis import budget

    budget.reset()  # no Groq token budget carried over between tests
    from jarvis import learning, profile

    learning.flush_events()
    learning._state.clear()
    learning._state.update(since_extract=0, last_action=None, last_learned=None)
    learning._cache.update(key=None, data=None, checked=0)
    learning._recent.clear()
    learning._style_buffer.clear()
    profile._detected["hinglish"] = None
    monkeypatch.setattr(config, "LEARN_CONVERSATIONS", False)  # no background AI calls unless a test asks
    monkeypatch.setattr(config, "SUGGEST_ROUTINES", False)     # no surprise questions
    monkeypatch.setattr(config, "LEARN_WRITING_STYLE", False)
    for key in ("WORK", "WORK_DETAIL", "ABOUT_ME", "CUSTOM_INSTRUCTIONS"):
        monkeypatch.setattr(config, key, "")
    monkeypatch.setattr(app_index, "scan_shortcuts", lambda: [])
    monkeypatch.setattr(app_index, "scan_store_apps", lambda: [])
    monkeypatch.setattr(app_index, "sleep", lambda s: None)
    from jarvis.skills import ai as ai_skill

    monkeypatch.setattr(ai_skill, "RETRY_PAUSE", 0)  # one retry after a dropped connection: no real wait
    app_index.reset_cache()
    monkeypatch.setattr(files, "known_folders", lambda: {})
    monkeypatch.setattr(files, "index_roots", lambda: [])
    for name in ("open_path", "reveal", "trash", "restore_from_bin"):
        monkeypatch.setattr(files, name, forbidden)
    files.reset_index()
    from jarvis import file_index

    monkeypatch.setattr(file_index, "es_path", lambda: None)  # never the real Everything, drives or Recent list
    monkeypatch.setattr(file_index, "start", lambda: None)
    monkeypatch.setattr(file_index, "fixed_drives", lambda: [])
    monkeypatch.setattr(file_index, "recent_items", lambda since=0.0: [])
    monkeypatch.setattr(file_index, "windows_search_recent", lambda *a, **k: None)
    monkeypatch.setattr(keyboard_control, "scroll_by", forbidden)
    monkeypatch.setattr(media_session, "sessions", lambda: [])  # no media session: the media keys are used
    for name in ("radio_states", "set_radio", "get_theme", "set_theme", "set_dnd", "empty_bin", "clear_temp",
                 "get_master", "set_master", "set_mic_mute", "output_devices", "set_output",
                 "open_settings_page", "battery_saver_threshold", "set_battery_saver_threshold", "saved_networks",
                 "connect_wifi", "wifi_details"):
        monkeypatch.setattr(settings_control, name, forbidden)
    monkeypatch.setattr(settings_control, "audio_sessions", lambda: [])  # no app is playing sound
    monkeypatch.setattr(routines, "sleep", lambda s: None)
    routines._ran.clear()
    actions.clear()


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError(f"unexpected real side effect: {args[:1]}")

    for name in ("get_json", "get_text", "post_json", "post_stream"):
        monkeypatch.setattr(http, name, forbidden)
    for name in ("open_uri", "open_web", "press_enter"):
        monkeypatch.setattr(whatsapp, name, forbidden)
    monkeypatch.setattr(whatsapp, "sleep", lambda seconds: None)
    monkeypatch.setattr(vscode, "shell", forbidden)
    monkeypatch.setattr(vscode, "git", forbidden)
    # Google and Spotify: no real sign-in, API call, app launch or media key
    monkeypatch.setattr(google_auth, "service", forbidden)
    monkeypatch.setattr(google_auth, "run_flow", forbidden)
    for name in ("open_uri", "media_key", "run_flow"):
        monkeypatch.setattr(spotify, name, forbidden)
    monkeypatch.setattr(spotify, "sleep", lambda seconds: None)
    monkeypatch.setattr(calendar, "schedule_alert", forbidden)
    # Alarms, UI Automation, WhatsApp Desktop and the app agent: no real task, click, keypress or AI step
    from jarvis import alarm_runner, alarms, uia, wa_desktop
    from jarvis.skills import app_agent

    monkeypatch.setattr(alarms, "run_schtasks", forbidden)
    for name in ("windows", "find_window", "window_for_handle", "focus", "bring_to_front", "snapshot", "find", "click", "click_real", "type_text",
                 "set_text", "press"):
        monkeypatch.setattr(uia, name, forbidden)
    monkeypatch.setattr(wa_desktop, "open_session", forbidden)
    monkeypatch.setattr(wa_desktop, "_start_app", forbidden)
    monkeypatch.setattr(wa_desktop, "_show_hidden", lambda: False)  # never show the real tray-hidden window
    for name in ("speak", "send_phone", "Sound", "Volume", "Window"):
        monkeypatch.setattr(alarm_runner, name, forbidden)
    # Click anything, vision, system check fixes: no real click, mouse move, overlay, screenshot or UAC prompt
    from jarvis import overlay, system_check, vision
    from jarvis.skills import click_anything

    for name in ("click_at", "drag", "move_cursor", "cursor", "focus_target_window", "_key"):
        monkeypatch.setattr(click_anything, name, forbidden)
    for name in ("collect", "painter", "foreground_hwnd", "window_rect", "monitor_rect_for"):
        monkeypatch.setattr(overlay, name, forbidden)
    overlay.STATE.mode, overlay.STATE.targets, overlay.STATE.grid = None, [], None
    monkeypatch.setattr(vision, "screenshot", forbidden)
    from jarvis import sysinfo

    monkeypatch.setattr(sysinfo, "scaling", lambda *a, **k: 1.0)  # the real display is 125 %: tests use 100 %
    monkeypatch.setattr(system_check, "open_uri", forbidden)
    monkeypatch.setattr(system_check, "run_elevated", forbidden)
    monkeypatch.setattr(app_agent, "ask_ai", forbidden)
    monkeypatch.setattr(app_agent, "STEP_PAUSE", 0)
    monkeypatch.setattr(app_agent, "OPEN_TIMEOUT", 0)
    app_agent.STOP.clear()  # the shared stop flag (jarvis.stop_listener.ABORT)
    from jarvis import stop_listener

    stop_listener.ACTIVE.clear()
    app_agent.RUNNING.clear()
    from jarvis import google_contacts

    google_contacts._warmed["done"] = False

    monkeypatch.setattr(config, "USER_NAME", "Meera")
    # Personality: the original professional wording, always the first variant (friend tests switch it on)
    from jarvis import persona

    monkeypatch.setattr(config, "PERSONALITY", "professional")
    monkeypatch.setattr(config, "NICKNAME", "Meera")
    monkeypatch.setattr(persona, "_session_mode", None)
    monkeypatch.setattr(persona, "choose", lambda options: options[0])
    monkeypatch.setattr(persona, "AVOID_REPEAT", False)
    monkeypatch.setattr(config, "TTS_ENGINE", "pyttsx3")  # no neural voice downloads
    monkeypatch.setattr(config, "TTS_VOICE", "en-IN-PrabhatNeural")  # Jarvis is male, the user female
    monkeypatch.setattr(config, "TTS_VOICE_HINDI", "")
    monkeypatch.setattr(config, "TTS_RETRIES", 2)
    monkeypatch.setattr(config, "TTS_TIMEOUT", 6.0)
    monkeypatch.setattr(config, "VOICE_NAME", "david")
    monkeypatch.setattr(config, "VOICE_NAME_HINDI", "")
    monkeypatch.setattr(config, "LANGUAGE", "english")
    monkeypatch.setattr(config, "DISPLAY_SCRIPT", "devanagari")
    monkeypatch.setattr(config, "ADDRESS", "auto")
    from jarvis import language as reply_language, tts

    reply_language.reset()  # no "Hindi mein baat karo" left over from another test
    monkeypatch.setattr(tts, "BACKOFF", 0.01)  # retries without the real 0.5 s / 1 s waits
    monkeypatch.setattr(config, "USER_GENDER", "female")
    monkeypatch.setattr(config, "TTS_CACHE_DIR", tmp_path / "data" / "tts_cache")
    monkeypatch.setattr(config, "WAQI_TOKEN", "")
    monkeypatch.setattr(config, "AI_API_KEY", "")
    monkeypatch.setattr(config, "AI_PROVIDER", "openai")  # tests that need Gemini switch it on
    monkeypatch.setattr(config, "AI_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(config, "AI_MODEL", "gpt-4o-mini")
    monkeypatch.setattr(config, "WHATSAPP_SEND_DELAY", 3.0)
    monkeypatch.setattr(config, "NOTIFY", False)          # no real toasts popping up during tests
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "data" / "logs")
    monkeypatch.setattr(config, "RED_ZONE_THRESHOLD", 200)
    monkeypatch.setattr(config, "CONTACTS_FILE", tmp_path / "data" / "contacts.json")
    monkeypatch.setattr(config, "PROJECTS_FILE", tmp_path / "data" / "projects.json")
    monkeypatch.setattr(config, "PROJECT_ROOTS", [])
    monkeypatch.setattr(config, "GOOGLE_CREDENTIALS_FILE", tmp_path / "data" / "google_credentials.json")
    monkeypatch.setattr(config, "GOOGLE_TOKEN_FILE", tmp_path / "data" / "google_token.json")
    monkeypatch.setattr(config, "SPOTIFY_TOKEN_FILE", tmp_path / "data" / "spotify_token.json")
    monkeypatch.setattr(config, "SPOTIFY_CLIENT_ID", "")
    monkeypatch.setattr(config, "CALENDAR_REMINDERS", True)
    monkeypatch.setattr(config, "CACHE_FILE", tmp_path / "data" / "cache.json")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(config, "AI_ROUTING", False)  # intent tests switch it on
    monkeypatch.setattr(config, "AI_ROUTER_MODEL", "")
    monkeypatch.setattr(config, "BRIEFING_TIME", "")
    monkeypatch.setattr(config, "BRIEFING_MUSIC", "")
    monkeypatch.setattr(config, "BRIEFING_SECTIONS", ["weather", "aqi", "calendar", "email", "reminders", "news"])  # never rewrite the real .env
    from jarvis.skills import ai as ai_skill

    monkeypatch.setattr(ai_skill, "_switch_pending", False)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")  # backup tests switch it on
    from jarvis.skills import browse

    for name in ("ddgs_text", "ddgs_backend", "tavily_search", "download"):  # no real web search in tests
        monkeypatch.setattr(browse, name, forbidden)
    monkeypatch.setattr(browse.webbrowser, "open", forbidden)
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "auto")
    monkeypatch.setattr(config, "TAVILY_API_KEY", "")
    monkeypatch.setattr(config, "SEARCH_BUDGET", 8.0)
    monkeypatch.setattr(config, "SEARCH_CACHE_MINUTES", 30)
    monkeypatch.setattr(config, "GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setattr(config, "GEMINI_ROUTER_TIMEOUT", 8.0)
    monkeypatch.setattr(ai_skill, "_on_backup", False)
    monkeypatch.setattr(ai_skill, "_backup_pending", False)
    monkeypatch.setattr(config, "SAMPLES_DIR", tmp_path / "data" / "samples")
    monkeypatch.setattr(config, "ONE_SEC_AFTER", 0)   # tests that need "One sec." turn it on
    monkeypatch.setattr(config, "TURN_TICK", False)   # no real "your turn" ticks from the speakers (tests turn it on)
    from jarvis import roast

    monkeypatch.setattr(roast, "chance", lambda: 1.0)  # no random roasts after replies (tests/test_roast.py pins one)
    monkeypatch.setattr(roast, "_serious", False)
    monkeypatch.setattr(config, "ROAST", True)
    monkeypatch.setattr(config, "ROAST_SPICE", "medium")
    monkeypatch.setattr(config, "ROAST_PROFANITY", False)
    monkeypatch.setattr(config, "CHAT_LIVE_TRANSCRIPT", True)
    monkeypatch.setattr(config, "FRONTEND", False)  # no chat-window server from run_startup (its tests start one)
    monkeypatch.setattr(config, "CHAT_HOTKEY", "")  # no real global keyboard hook
    from jarvis import hotkey as hotkey_module

    monkeypatch.setattr(hotkey_module, "USE_WINDOWS", False)  # never a real system-wide RegisterHotKey
    monkeypatch.setattr(config, "CHAT_OPEN_ON_START", False)
    monkeypatch.setattr(config, "CHAT_SPEAK", True)
    monkeypatch.setattr(config, "UPLOAD_SEND", "ask")
    from jarvis import duplex

    monkeypatch.setattr(duplex, "_headphones", {"at": float("inf"), "value": False})  # never ask the real speaker
    monkeypatch.setattr(config, "CALENDAR_REMINDER_MINUTES", 10)
    monkeypatch.setattr(vscode, "_cache", None)
    geo._CACHE.clear()
    # The test world: a Hinglish-speaking user in a sample city with known coordinates (no geocoding calls)
    monkeypatch.setattr(config, "LANGUAGE", "hinglish")
    monkeypatch.setattr(config, "DEFAULT_LOCATION", "New Delhi")
    monkeypatch.setattr(config, "HOME_LAT", None)
    monkeypatch.setattr(config, "HOME_LON", None)
    monkeypatch.setattr(geo, "FALLBACK_PLACES", {"new delhi": geo.Place("New Delhi", 28.6139, 77.2090),
                                                 "delhi": geo.Place("Delhi", 28.6519, 77.2315)})
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "LOCAL_DIR", tmp_path / "data")
    from jarvis import file_index as file_index_module

    monkeypatch.setattr(file_index_module, "USE_WORKER", False)  # no second process (tests/test_index_worker.py has one)
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "data" / "settings.json")
    _no_real_laptop_control(monkeypatch, tmp_path, forbidden)
    yield
    from jarvis.skills import notes

    from jarvis import file_index

    file_index.reset()  # close the database before its folder goes
    notes.cancel_all_timers()  # a reminder must not fire into a later test (or pop a real toast)
    calendar.stop_reminders()
    from jarvis.skills import briefing

    briefing.stop_scheduler()
