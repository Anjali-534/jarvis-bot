"""Settings inside the chat window: the same tabs, checks and storage as the separate Settings window.

    panel = Panel(publish)
    panel.titles(), panel.tab(id)   -> [{id, title}], {id, title, hint, fields, actions, status}: for the page to draw
    panel.save(tab, values)         -> {"errors"} or {"saved", "restart"}: checked by jarvis.setup_logic / profile
    panel.action(name, args)        -> a button (test a key, forget something learned, train "Hey Jarvis"...)

API keys never leave this PC's Credential Manager for the page: it only gets a masked hint ("gsk_...f3"), and an empty
field keeps the saved key. Long jobs (training, downloads) run in one background thread and report with "job" events.
Settings that are read while running apply at once; for the rest the page offers a restart.
"""
import logging
import tempfile
import threading
from pathlib import Path

import config
from jarvis import guided, roast_rules, settings_store
from jarvis import setup_logic as logic

log = logging.getLogger(__name__)

# Changing one of these only takes effect after a restart
RESTART = {"ASSISTANT_NAME", "WAKE_WORDS", "TTS_ENGINE", "TTS_VOICE", "VOICE_NAME", "WAKE_WORD_ENABLED",
           "CONVERSATION_MODE", "WAKE_LEVEL", "MIC_DEVICE", "STT_ENGINE", "BARGE_IN", "BARGE_IN_SENSITIVITY",
           "INDEX_EXCLUDE", "AI_PROVIDER", "AI_BASE_URL", "AI_MODEL", "AI_REASONING_EFFORT", "AI_API_KEY",
           "TELEGRAM_BOT_TOKEN", "WAQI_TOKEN", "TAVILY_API_KEY", "SPOTIFY_CLIENT_ID"}
WAKE_LEVELS = {"low": "Low: fewer accidental wake-ups", "medium": "Medium",
               "high": "High: hears you more easily (more accidental wake-ups)"}
BARGE_LEVELS = {"auto": "Automatic: Low on laptop speakers, Medium with headphones",
                "low": "Low: only clear speech stops him", "medium": "Medium", "high": "High: stops at the first word",
                "off": "Off: only the Stop button, Ctrl+Alt+J or the tray"}
SENDING = {"ask": "Ask me each time", "always": "Always", "never": "Never (I can only read the text out)"}
LEARN = {"LEARN_CONVERSATIONS": "Learn from conversations (people, places, likes, routines you mention)",
         "LEARN_CORRECTIONS": "Learn from corrections and your words",
         "LEARN_HABITS": "Learn my habits (usual times, apps, contacts, files)",
         "SUGGEST_ROUTINES": "Suggest routines (at most once a week)",
         "LEARN_WRITING_STYLE": "Learn my writing style from my own sent messages (only a short summary is kept)"}
WELLBEING = {"MOOD_JOURNAL": ("Mood journal: one mood word a day, on this PC only", False),
             "WELLBEING_CHECKINS": ("Gentle check-ins after a low moment (at most once a day)", True),
             "VOICE_MOOD_HINTS": ("Notice my tone of voice (compared with my usual one, on this PC)", True)}


TABS = {"profile": "Profile", "assistant": "Assistant", "voice": "Voice", "wake": "Hey Jarvis", "my_voice": "My voice",
        "roast": "Roast", "ai": "AI keys", "connections": "Connections", "learned": "Learned", "words": "My words",
        "wellbeing": "Wellbeing", "files": "Files", "window": "This window", "check": "System check",
        "data": "Startup & data"}


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        log.debug("[settings] couldn't read something for the panel", exc_info=True)
        return default


def _true(value):
    return value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes", "on")


# ---------------------------------------------------------------- fields
def _field(kind, key, label, value=None, **more):
    return {"type": kind, "key": key, "label": label, "value": value, **more}


def _select(key, label, options, value, **more):
    chosen = value if value in options else next(iter(options))
    return _field("select", key, label, chosen, options=[{"value": k, "label": v} for k, v in options.items()], **more)


def _secret(values, key, label, **more):
    mask = values.get(f"_mask_{key}") or ""
    return _field("secret", key, label, "", placeholder=f"Saved ({mask}). Leave empty to keep it." if mask else "Not set",
                  **more)


def _action(name, label, **more):
    return {"name": name, "label": label, **more}


class Panel:
    def __init__(self, publish):
        self.publish = publish
        self.job = None               # {"name", "stop"} while one runs
        self._lock = threading.Lock()
        self._checks = []

    # ------------------------------------------------------------ what the page draws
    def _values(self):
        """The saved settings on top of the ones in force."""
        saved = logic.current_values()
        return _Values(saved)

    def tabs(self):
        v = self._values()
        return [getattr(self, f"_{name}")(v) for name in TABS]

    def tab(self, tab_id):
        """One tab only: listing voices or microphones takes seconds the first time, and most visits need one tab."""
        return getattr(self, f"_{tab_id}")(self._values()) if tab_id in TABS else None

    @staticmethod
    def titles():
        return [{"id": k, "title": t} for k, t in TABS.items()]

    def _profile(self, v):
        from jarvis import profile

        return {"id": "profile", "title": "Profile", "hint": "What Jarvis knows about you and how he should talk to you.",
                "photo": profile.photo_path().exists(), "fields": [
                    _field("text", "USER_NAME", "Full name", v.get("USER_NAME", "")),
                    _field("text", "NICKNAME", "What should Jarvis call you?", v.get("NICKNAME", "")),
                    _select("WORK", "What best describes your work?", profile.WORKS, v.get("WORK", "")),
                    _field("text", "WORK_DETAIL", "More about your work (optional)", v.get("WORK_DETAIL", "")),
                    _field("textarea", "ABOUT_ME", "About you (optional)", v.get("ABOUT_ME", ""), max=profile.MAX_TEXT),
                    _field("textarea", "CUSTOM_INSTRUCTIONS", "How should Jarvis respond?",
                           v.get("CUSTOM_INSTRUCTIONS", ""), max=profile.MAX_TEXT),
                    _select("USER_GENDER", "Gender (for Hindi grammar)", logic.GENDERS, v.get("USER_GENDER", "neutral")),
                    _field("text", "DEFAULT_LOCATION", "City or pincode", v.get("DEFAULT_LOCATION", "")),
                    _select("LANGUAGE", "Language", logic.LANGUAGES, v.get("LANGUAGE", "english")),
                    _select("DISPLAY_SCRIPT", "Hindi on screen", profile.DISPLAY_SCRIPTS,
                            v.get("DISPLAY_SCRIPT", "devanagari"))], "actions": []}

    def _assistant(self, v):
        voices = {name: label for name, label, _ in logic.VOICES}
        voices.update(dict(_safe(logic.offline_voices, [])))
        current = (f"offline:{v.get('VOICE_NAME', '')}" if v.get("TTS_ENGINE") == "pyttsx3" and v.get("VOICE_NAME")
                   else v.get("TTS_VOICE", "en-IN-PrabhatNeural"))
        voices.setdefault(current, current.replace("offline:", "Windows voice: "))
        return {"id": "assistant", "title": "Assistant", "hint": "His name, voice and personality.", "fields": [
            _field("text", "ASSISTANT_NAME", "Name", v.get("ASSISTANT_NAME", "Jarvis")),
            _select("TTS_VOICE", "Voice", voices, current),
            _select("PERSONALITY", "Personality", logic.PERSONALITIES, v.get("PERSONALITY", "friend"))],
            "actions": [_action("play_sample", "Play this voice", fields=["TTS_VOICE", "ASSISTANT_NAME"])]}

    def _voice(self, v):
        names = {"": "Windows default", **{n: n for n in _safe(logic.microphones, [])}}
        current = v.get("MIC_DEVICE") or ""
        names.setdefault(current, f"{current} (not connected)")
        barge = "off" if not _true(v.get("BARGE_IN", True)) else str(v.get("BARGE_IN_SENSITIVITY", "auto")).lower()
        return {"id": "voice", "title": "Voice", "hint": "How he listens.", "fields": [
            _select("MIC_DEVICE", "Microphone", names, current),
            _select("STT_ENGINE", "Speech recognition", {
                "google": "Online (Google: free, fast)", "whisper": "Offline (on this PC, needs a download)"},
                v.get("STT_ENGINE", "google")),
            _field("switch", "CHAT_LIVE_TRANSCRIPT", "Show my words while I'm still talking",
                   _true(v.get("CHAT_LIVE_TRANSCRIPT", True)),
                   help="With online recognition this sends what you're saying a few extra times. Off: only the final "
                        "words."),
            _field("switch", "CONVERSATION_MODE", "Always keep listening, no 'Hey Jarvis' needed",
                   _true(v.get("CONVERSATION_MODE", False)), help="Until 'bas' or 2 minutes of quiet."),
            _select("BARGE_IN_SENSITIVITY", "Talking over Jarvis", BARGE_LEVELS, barge)],
            "actions": [_action("offline_speech", "Download offline speech", job=True)]}

    def _wake(self, v):
        return {"id": "wake", "title": "Hey Jarvis",
                "hint": "Teach Jarvis to hear YOUR 'Hey Jarvis'. About 5 minutes: you say it 24 times, talk for a minute, "
                        "then stay quiet for a minute. Train once on each mic you use. The recordings stay on this PC.",
                "status": _safe(guided.wake_state, ""), "fields": [
                    _field("switch", "WAKE_WORD_ENABLED", "Listen for 'Hey Jarvis'", _true(v.get("WAKE_WORD_ENABLED", True))),
                    _select("WAKE_LEVEL", "Sensitivity", WAKE_LEVELS, v.get("WAKE_LEVEL", "medium"))],
                "actions": [_action("train_wake", "Train 'Hey Jarvis'", job=True, primary=True)]}

    def _my_voice(self, v):
        from jarvis import my_voice

        return {"id": "my_voice", "title": "My voice",
                "hint": "Optional: Jarvis says short lines in YOUR voice. This doesn't change how he hears you (that's the "
                        "Hey Jarvis tab). Live microphone only, plays on this PC only.",
                "status": _safe(guided.my_voice_state, ""), "fields": [
                    _field("switch", "MY_VOICE", "Speak short lines in my voice", _true(v.get("MY_VOICE", False)),
                           disabled=not _safe(my_voice.ready, False))],
                "actions": [_action("set_up_my_voice", "Set up my voice", job=True, primary=True),
                            _action("test_my_voice", "Play a test line", job=True),
                            _action("delete_my_voice", "Delete my voice", danger=True,
                                    confirm="Delete all your voice samples, the model and the consent? This can't be "
                                            "undone.")]}

    def _roast(self, v):
        return {"id": "roast", "title": "Roast",
                "hint": "Playful, never cruel: nothing about bodies, skin colour, disability, caste, religion, gender or "
                        "sexuality, whatever the level. Say 'bas' or 'hurt ho gaya' and he stops at once.", "fields": [
                    _field("switch", "ROAST", "A light joke now and then", _true(v.get("ROAST", True)),
                           help="Off: only when you ask for a roast."),
                    _select("ROAST_SPICE", "Spice level when you ask", roast_rules.SPICES, v.get("ROAST_SPICE", "medium")),
                    _field("switch", "ROAST_PROFANITY", "Allow mild swearing", _true(v.get("ROAST_PROFANITY", False)),
                           help="Slurs are never allowed.")], "actions": []}

    def _ai(self, v):
        providers = {k: p["label"] for k, p in logic.AI_PROVIDERS.items()}
        current = next((k for k, p in logic.AI_PROVIDERS.items()
                        if p["settings"]["AI_BASE_URL"] == v.get("AI_BASE_URL")), "groq")
        return {"id": "ai", "title": "AI keys", "hint": "With a free key Jarvis can chat, see pictures and answer anything.",
                "fields": [_select("provider", "Provider", providers, current), _secret(v, "AI_API_KEY", "API key")],
                "actions": [_action("test_ai", "Test key", fields=["provider", "AI_API_KEY"]),
                            _action("get_ai_key", "Get a free key", fields=["provider"])]}

    def _connections(self, v):
        return {"id": "connections", "title": "Connections", "hint": "Each one is optional.", "fields": [
            _secret(v, "TELEGRAM_BOT_TOKEN", "Telegram phone remote: bot token"),
            _secret(v, "WAQI_TOKEN", "Air quality: WAQI token"),
            _secret(v, "TAVILY_API_KEY", "Better web search: Tavily key"),
            _field("text", "SPOTIFY_CLIENT_ID", "Spotify Client ID", v.get("SPOTIFY_CLIENT_ID", ""),
                   help=f"Redirect URI: {config.SPOTIFY_REDIRECT_URI}"),
            _field("file", "google_json", "Google (Gmail and Calendar): OAuth client JSON", accept=".json")],
            "actions": [_action("test_connections", "Test what I typed",
                                fields=["TELEGRAM_BOT_TOKEN", "WAQI_TOKEN", "TAVILY_API_KEY", "SPOTIFY_CLIENT_ID"]),
                        *(_action("open_page", f"Get: {name.title()}", args={"page": name})
                          for name in ("telegram", "waqi", "tavily", "spotify", "google"))]}

    def _learned(self, v):
        from jarvis import learning, profile

        items = [{"id": i["id"], "text": i["text"], "tag": i["type"], "pinned": bool(i["pinned"]),
                  "actions": ["delete"] + (["edit", "pin"] if i["type"] in ("fact", "correction", "alias") else [])}
                 for i in sorted(_safe(learning.items, []), key=lambda i: (not i["pinned"], i["type"]))]
        paused = _safe(learning.paused, False)
        return {"id": "learned", "title": "Learned", "hint": "Everything here stays on this PC.",
                "status": (f"{len(items)} things learned." if items else "Nothing learned yet.")
                + (" Learning is paused." if paused else ""),
                "fields": [_field("switch", key, label, _true(v.get(key, profile.LEARNING_SWITCHES[key])))
                           for key, label in LEARN.items()],
                "items": items, "actions": [
                    _action("learn_pause", "Resume learning" if paused else "Pause learning"),
                    _action("learn_export", "Export to Documents"),
                    _action("learn_reset", "Forget all of it", danger=True,
                            confirm="Erase everything Jarvis learned on its own? What you asked it to remember stays.")]}

    def _words(self, v):
        from jarvis import my_words

        return {"id": "words", "title": "My words", "hint": "Words only you use, and what they mean.", "fields": [
            _field("text", "said", "What you say", "", transient=True),
            _field("text", "meaning", "What it means (a folder, file, contact, app or word)", "", transient=True)],
            "items": [{"id": w["id"], "text": f"\"{w['said']}\" → {w['meaning']}"
                       + (" (not there any more)" if w["missing"] else ""), "tag": "word", "actions": ["delete"]}
                      for w in _safe(my_words.listed, [])],
            "nosave": True, "actions": [_action("word_add", "Add", fields=["said", "meaning"], primary=True)]}

    def _wellbeing(self, v):
        return {"id": "wellbeing", "title": "Wellbeing",
                "hint": "Jarvis answers like a caring friend; he's not a therapist. If things feel heavy, Tele-MANAS is free "
                        "on 14416, and 112 for an emergency.",
                "fields": [_field("switch", key, label, _true(v.get(key, default)))
                           for key, (label, default) in WELLBEING.items()],
                "actions": [_action("delete_mood", "Delete mood history", danger=True,
                                    confirm="Delete all saved mood history?")]}

    def _files(self, v):
        patterns = str(v.get("INDEX_EXCLUDE") or config.INDEX_EXCLUDE)
        return {"id": "files", "title": "Files",
                "hint": "File search knows names only, never what's inside.", "fields": [
                    _select("UPLOAD_SEND", "Send shared files to the AI (Gemini, Groq)", SENDING, v.get("UPLOAD_SEND", "ask")),
                    _field("textarea", "INDEX_EXCLUDE", "Folders left out of file search, one per line",
                           "\n".join(p.strip() for p in patterns.split(";") if p.strip()), rows=8)],
                "actions": [_action("default_exclusions", "Usual list")]}

    def _window(self, v):
        return {"id": "window", "title": "This window", "hint": "", "window": True, "fields": [
            _field("switch", "CHAT_OPEN_ON_START", "Open this window when Jarvis starts",
                   _true(v.get("CHAT_OPEN_ON_START", False)), help="Closing it keeps Jarvis running in the tray."),
            _field("switch", "CHAT_SPEAK", "Speak replies to typed messages", _true(v.get("CHAT_SPEAK", True)))],
            "actions": []}

    def _check(self, v):
        return {"id": "check", "title": "System check", "hint": "Can Jarvis hear, speak and control this PC?", "fields": [],
                "nosave": True, "items": [], "actions": [_action("check_run", "Check now", primary=True)]}

    def _data(self, v):
        from jarvis import startup

        return {"id": "data", "title": "Startup & data",
                "hint": f"Your settings, memory and chats: {config.DATA_DIR}. Caches, logs and voice clips: "
                        f"{config.LOCAL_DIR}. API keys: Windows Credential Manager.",
                "fields": [_field("switch", "START_WITH_WINDOWS", "Start Jarvis when I log in",
                                  bool(_safe(startup.is_installed, False)))],
                "actions": [_action("open_data", "Open data folder"), _action("restart", "Restart Jarvis"),
                            _action("reset", "Reset everything", danger=True,
                                    confirm="This deletes all your settings, memories, notes, routines, contacts, sign-ins "
                                            "and API keys. It can't be undone.", type_to_confirm="RESET")]}

    # ------------------------------------------------------------ saving
    def _clean(self, tab, values, v):
        """(settings to save, errors) for one tab: the checks of jarvis.setup_logic and jarvis.profile."""
        from jarvis import profile

        if tab == "profile":
            clean, errors = logic.validate_profile(values)
            more, more_errors = profile.validate(values)
            keep = {"WORK", "WORK_DETAIL", "ABOUT_ME", "CUSTOM_INSTRUCTIONS", "DISPLAY_SCRIPT"}
            clean.update({k: x for k, x in more.items() if k in keep})
            return clean, {**errors, **more_errors}
        if tab == "assistant":
            clean, errors = logic.validate_assistant({**values})
            keep = {"ASSISTANT_NAME", "WAKE_WORDS", "PERSONALITY", "TTS_ENGINE", "TTS_VOICE", "VOICE_NAME"}
            return {k: x for k, x in clean.items() if k in keep}, errors
        if tab == "ai":
            provider, key = values.get("provider"), str(values.get("AI_API_KEY") or "").strip()
            if provider not in logic.AI_PROVIDERS:
                return {}, {"provider": "Pick a provider."}
            if not key and v.get("_has_AI_API_KEY"):
                return dict(logic.AI_PROVIDERS[provider]["settings"]), {}
            try:
                return logic.ai_settings(provider, key), {}
            except logic.Problem as exc:
                return {}, {"AI_API_KEY": str(exc)}
        if tab == "connections":
            clean = {k: str(values.get(k) or "").strip() for k in ("TELEGRAM_BOT_TOKEN", "WAQI_TOKEN", "TAVILY_API_KEY")
                     if str(values.get(k) or "").strip()}
            spotify = str(values.get("SPOTIFY_CLIENT_ID") or "").strip()
            if spotify:
                fine, message = logic.validate_spotify_client_id(spotify)
                if not fine:
                    return {}, {"SPOTIFY_CLIENT_ID": message}
                clean["SPOTIFY_CLIENT_ID"] = spotify
            return clean, {}
        return self._simple(tab, values)

    def _simple(self, tab, values):
        """Tabs of switches and choices: only what the tab shows, only values it offers."""
        shown = self.tab(tab)
        if shown is None or shown.get("nosave"):
            return {}, {"": "Nothing to save here."}
        clean, errors = {}, {}
        for field in shown["fields"]:
            key = field["key"]
            if key not in values or field.get("disabled"):
                continue
            if field["type"] == "switch":
                clean[key] = _true(values[key])
            elif field["type"] == "select":
                if values[key] not in {o["value"] for o in field["options"]}:
                    errors[key] = "Pick one of the options."
                else:
                    clean[key] = values[key]
        if tab == "files" and "INDEX_EXCLUDE" in values:
            more, more_errors = logic.validate_exclusions(str(values["INDEX_EXCLUDE"]))
            clean.update(more)
            errors.update(more_errors)
        if tab == "voice":
            barge = clean.get("BARGE_IN_SENSITIVITY")
            if barge:
                clean.update(BARGE_IN=barge != "off", BARGE_IN_SENSITIVITY="auto" if barge == "off" else barge)
            from jarvis import offline_speech

            if clean.get("STT_ENGINE") == "whisper" and not _safe(offline_speech.installed, False):
                errors["STT_ENGINE"] = "Download offline speech first, or pick Online."
        return clean, errors

    def save(self, tab, values):
        if not isinstance(values, dict):
            return {"errors": {"": "Nothing to save."}}
        v = self._values()
        clean, errors = self._clean(tab, values, v)
        if errors:
            return {"errors": errors}
        before = {key: v.get(key) for key in clean}
        logic.save(clean)
        changed = {k for k, x in clean.items() if not k.startswith("_") and str(x) != str(before.get(k))}
        self._apply(clean)
        return {"saved": True, "restart": bool(changed & RESTART)}

    @staticmethod
    def _apply(clean):
        """Use the settings that are read while running at once."""
        for key, value in clean.items():
            if key in RESTART or key.startswith("_") or not hasattr(config, key):
                continue
            setattr(config, key, value)
        if "PERSONALITY" in clean:
            from jarvis import persona

            persona.set_mode(None)
        if "LANGUAGE" in clean:
            from jarvis import language

            language.reset()

    # ------------------------------------------------------------ buttons
    def action(self, name, args):
        args = args if isinstance(args, dict) else {}
        handler = getattr(self, f"do_{name}", None)
        if handler is None:
            return {"error": "I don't know that button."}
        try:
            result = handler(args)
        except Exception as exc:
            log.warning("[settings] %s failed: %s", name, exc, exc_info=True)
            return {"error": f"That didn't work: {exc}"}
        return result if isinstance(result, dict) else {"message": str(result or "Done.")}

    def do_play_sample(self, a):
        name = config.NICKNAME or config.USER_NAME or ""
        logic.play_sample(a.get("TTS_VOICE") or config.TTS_VOICE, name, a.get("ASSISTANT_NAME") or "Jarvis")
        return "Played."

    def do_test_ai(self, a):
        key = str(a.get("AI_API_KEY") or "")
        if not key:
            from jarvis import vault

            key = vault.get("AI_API_KEY") or ""
        return logic.test_ai_key(a.get("provider") or "groq", key)[1]

    def do_get_ai_key(self, a):
        logic.open_page(logic.AI_PROVIDERS.get(a.get("provider"), logic.AI_PROVIDERS["groq"])["key_url"])
        return "Opened in your browser."

    def do_open_page(self, a):
        page = logic.KEY_PAGES.get(a.get("page"))
        if not page:
            return {"error": "I don't know that page."}
        logic.open_page(page)
        return "Opened in your browser."

    def do_test_connections(self, a):
        tests = (("TELEGRAM_BOT_TOKEN", "Telegram", logic.test_telegram_token), ("WAQI_TOKEN", "WAQI", logic.test_waqi_token),
                 ("TAVILY_API_KEY", "Tavily", logic.test_tavily_key),
                 ("SPOTIFY_CLIENT_ID", "Spotify", logic.validate_spotify_client_id))
        out = [f"{label}: {test(str(a[key]).strip())[1]}" for key, label, test in tests if str(a.get(key) or "").strip()]
        return " ".join(out) or "Type a key first; saved ones aren't tested again."

    def do_google_json(self, a):
        text = str(a.get("content") or "")
        if not text or len(text) > 100_000:
            return {"error": "That doesn't look like the Google JSON file."}
        with tempfile.TemporaryDirectory(prefix="jarvis-google-") as folder:
            path = Path(folder) / "client.json"
            path.write_text(text, encoding="utf-8")
            return logic.import_google_credentials(str(path))[1]

    def do_learn_item(self, a):
        from jarvis import learning

        item = next((i for i in learning.items() if i["id"] == a.get("id")), None)
        if item is None:
            return {"error": "That isn't there any more.", "refresh": True}
        what = a.get("what")
        if what == "delete":
            learning.delete_item(item["id"])
        elif what == "pin":
            learning.pin_item(item["id"], not item["pinned"])
        elif what == "edit" and str(a.get("text") or "").strip():
            learning.edit_item(item["id"], str(a["text"]).strip()[:300])
        else:
            return {"error": "Nothing changed."}
        return {"message": "Done.", "refresh": True}

    def do_learn_pause(self, a):
        from jarvis import learning

        learning.set_paused(not learning.paused())
        return {"message": "Learning is paused." if learning.paused() else "Learning is on again.", "refresh": True}

    def do_learn_export(self, a):
        from jarvis import learning

        return f"Saved to {learning.export()}"

    def do_learn_reset(self, a):
        from jarvis import learning

        learning.reset()
        return {"message": "Forgotten.", "refresh": True}

    def do_word_add(self, a):
        from jarvis import my_words

        problem = my_words.add(str(a.get("said") or ""), str(a.get("meaning") or ""))
        return {"error": str(problem)} if problem else {"message": "Added.", "refresh": True}

    def do_word_delete(self, a):
        from jarvis import learning

        learning.delete_item(str(a.get("id") or ""))
        return {"message": "Done.", "refresh": True}

    def do_delete_mood(self, a):
        from jarvis import wellbeing

        days = wellbeing.delete_history()
        return f"Deleted {days} day{'s' if days != 1 else ''} of mood history." if days else "There's no mood history."

    def do_delete_my_voice(self, a):
        from jarvis import my_voice

        my_voice.delete_all()
        settings_store.update({"MY_VOICE": False})
        config.MY_VOICE = False
        return {"message": "Deleted: samples, voice model, cache, consent and engine.", "refresh": True}

    def do_default_exclusions(self, a):
        return {"values": {"INDEX_EXCLUDE": "\n".join(logic.default_exclusions().split(";"))},
                "message": "The usual list. Press Save to use it."}

    def do_check_run(self, a):
        from jarvis import system_check

        self._checks = list(system_check.run_all())
        bad = sum(not c.ok for c in self._checks)
        return {"message": "All good." if not bad else f"{bad} thing{'s' if bad > 1 else ''} to look at.",
                "items": [{"id": str(i), "text": f"{c.name}: {c.detail}", "tag": c.status,
                           "actions": ["fix"] if c.fix is not None else [], "fix": c.fix_label or "Fix"}
                          for i, c in enumerate(self._checks)]}

    def do_check_fix(self, a):
        try:
            check = self._checks[int(a.get("id"))]
        except (TypeError, ValueError, IndexError):
            return {"error": "Run the check again first."}
        if check.fix is None:
            return {"error": "There's no automatic fix for that one."}
        check.fix()
        return "Fix started. Check again in a moment."

    def do_open_data(self, a):
        logic.open_data_folder()
        return "Opened."

    def do_restart(self, a):
        from jarvis.frontend import server

        if not server.restart_jarvis():
            return {"error": "Restart Jarvis from the tray icon."}
        return {"message": "Restarting... this window reconnects by itself.", "restarting": True}

    def do_reset(self, a):
        if a.get("confirm") != "RESET":
            return {"error": "Type RESET to confirm."}
        removed = logic.reset_everything()
        from jarvis.frontend import server

        server.restart_jarvis()
        return {"message": f"Removed {removed} items. Jarvis starts again with the setup.", "restarting": True}

    # ------------------------------------------------------------ long jobs
    def do_train_wake(self, a):
        return self._start("train_wake", guided.train_wake)

    def do_set_up_my_voice(self, a):
        return self._start("set_up_my_voice", guided.set_up_my_voice, pause=True)

    def do_test_my_voice(self, a):
        return self._start("test_my_voice", guided.test_my_voice, pause=True)

    def do_offline_speech(self, a):
        from jarvis import offline_speech

        def job(say, progress, stopped):
            offline_speech.download(progress=say)
            return "Offline speech installed. Pick 'Offline' and save."

        return self._start("offline_speech", job)

    def do_stop_job(self, a):
        with self._lock:
            if self.job is None:
                return "Nothing is running."
            self.job["stop"].set()
        return "Stopping..."

    def _start(self, name, fn, pause=False):
        """Run fn(say, progress, stopped) in the background, one job at a time. pause: Jarvis doesn't listen to it."""
        with self._lock:
            if self.job is not None:
                return {"error": "Busy with another recording or download. Wait for it, or press Stop."}
            stop = threading.Event()
            self.job = {"name": name, "stop": stop}

        def tell(**event):
            self.publish({"type": "job", "name": name, **event})

        def run():
            from contextlib import nullcontext

            from jarvis import wake_training

            failed = False
            try:
                with wake_training.TrainingLock() if pause else nullcontext():
                    result = fn(lambda text: tell(text=str(text)), lambda share: tell(progress=round(float(share), 3)),
                                stop.is_set)
            except Exception as exc:
                log.warning("[settings] %s failed", name, exc_info=True)
                result, failed = f"That didn't work: {exc}", True
            with self._lock:
                self.job = None
            tell(text=str(result), done=True, failed=failed)

        threading.Thread(target=run, name=f"settings-{name}", daemon=True).start()
        return {"message": "Started.", "job": name}


class _Values(dict):
    """settings.json, falling back to the value in force (an environment variable, a default)."""

    def get(self, key, default=None):
        if key in self:
            return self[key]
        found = getattr(config, key, None) if not key.startswith("_") else None
        return default if found is None else found
