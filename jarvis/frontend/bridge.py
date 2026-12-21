"""The chat window's link to Jarvis: the SAME conversation as the voice loop, typed or spoken.

A typed message runs through the normal router (or, with files, jarvis.frontend.answer) on a Context that shares
the voice loop's state: one AI history, one roast counter, one mood, one memory. Spoken turns show up in the chat
too (router.TURN_HOOKS), and everything Jarvis says, typed or spoken, is streamed to the window sentence by
sentence. The voice loop itself is untouched: the bridge only listens in on what it says.
"""
import itertools
import logging
import queue
import threading
import time

import config
from jarvis import router
from jarvis.frontend import chats as chat_store
from jarvis.frontend import uploads

log = logging.getLogger(__name__)

ANSWER_SECONDS = 60       # a question asked during a typed turn waits this long for the typed answer
STATE_EVERY = 0.25
DEFAULT_QUESTION = {"image": "What's in this picture?", "document": "Give me a short summary of this."}


class WebVoice:
    """The typed side's "voice": what Jarvis says goes to the window (and out loud, unless muted); a question a
    skill asks ("pakka delete karun?") is answered by the next typed message."""

    text_mode = True      # no microphone on this side: skills skip mic-only things
    is_chat = True

    def __init__(self, bridge):
        self.bridge = bridge
        self._hushed = False
        self.interrupted = False

    def speak(self, text, wait=True):
        self.bridge.said(text, "web", wait)

    def listen(self, *args, **kwargs):
        return self.bridge.wait_for_answer()

    def wait_idle(self):
        voice = self.bridge.real_voice
        if self.bridge.voice_on and voice is not None and getattr(voice, "wait_idle", None):
            voice.wait_idle()


class Bridge:
    def __init__(self, ctx=None):
        self.chats = chat_store.Chats()
        self.voice_on = True
        self.voice_ctx = self.web = self.real_voice = None
        self._real_speak = None
        self._subscribers = []
        self._sub_lock = threading.Lock()
        self._answers = queue.Queue()
        self._asking = False
        self._turn_ids = itertools.count(1)
        self.turn = None          # {"id", "source"} while a turn runs
        self.phone_turn = None    # the id of the Telegram turn that runs, beside this one
        self._phone_said = False
        self.last_state = None
        self._stop = threading.Event()
        router.TURN_HOOKS.append(self._hook)
        self.attach(ctx if ctx is not None else router.Context(_Silent()))

    # ------------------------------------------------------------ joining the voice loop
    def attach(self, ctx):
        """Share this Context's conversation (the voice loop's; again after the supervisor restarts it)."""
        self.voice_ctx = ctx
        ctx.state.setdefault("turn_lock", threading.RLock())
        self.web = router.Context(WebVoice(self), state=ctx.state)
        voice = ctx.voice
        if isinstance(voice, _Silent):
            self.real_voice, self._real_speak = None, None
            return
        if not getattr(voice, "_chat_wrapped", False):
            original = voice.speak

            def speak(text, wait=True):
                self.said(text, "voice", wait, speak_aloud=False)
                if self.voice_on:
                    return original(text, wait=wait)
                return None

            voice._chat_original, voice.speak, voice._chat_wrapped = original, speak, True
        self.real_voice, self._real_speak = voice, voice._chat_original

    @property
    def state(self):
        return self.voice_ctx.state

    @property
    def assistant(self):
        return self.state.get("assistant")

    def close(self):
        self._stop.set()
        if self._hook in router.TURN_HOOKS:
            router.TURN_HOOKS.remove(self._hook)

    # ------------------------------------------------------------ events for the window (server-sent events)
    def subscribe(self):
        q = queue.Queue(maxsize=1000)
        with self._sub_lock:
            self._subscribers.append(q)
        q.put({"type": "state", "value": self.current_state()})
        return q

    def unsubscribe(self, q):
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event):
        event = {**event, "at": time.time()}
        with self._sub_lock:
            for q in list(self._subscribers):
                try:
                    q.put_nowait(event)
                except queue.Full:  # a window that stopped reading: let it go
                    self._subscribers.remove(q)

    # ------------------------------------------------------------ what Jarvis says
    def said(self, text, source, wait=True, speak_aloud=True):
        if not text:
            return
        from jarvis.skills import ai

        text = ai.strip_labels(text)  # "[notes.pdf] ..."
        if not text:
            return
        filler = router._is_one_sec(text)  # "Hmm...", "One sec.": a typing hint, not a message
        if not filler:
            self.chats.add("jarvis", text, source)
        self.publish({"type": "say", "text": text, "source": source, "filler": filler,
                      "turn": self.turn["id"] if self.turn else None})
        if source == "web" and not getattr(config, "CHAT_SPEAK", True):
            speak_aloud = False  # "Speak replies to typed messages" is off: shown, not said
        if speak_aloud and self.voice_on and self._real_speak is not None:
            try:
                self._real_speak(text, wait=wait)
            except Exception:
                log.debug("speaking a typed reply failed", exc_info=True)

    # ------------------------------------------------------------ what you and Jarvis say on Telegram
    def _phone_hook(self, event, ctx, value):
        """Shown here too, with a phone icon. It stays its own conversation: the AI here doesn't answer from it."""
        if event == "begin":
            self.phone_turn, self._phone_said = next(self._turn_ids), False
            ctx.voice.mirror = self.from_phone
            self.from_phone("user", value)
        else:
            self.publish({"type": "turn_end", "turn": self.phone_turn, "skill": value})
            self.phone_turn = ctx.voice.mirror = None

    def from_phone(self, role, text):
        from jarvis.skills import ai

        text = (text if role == "user" else ai.strip_labels(text) or "").strip()
        if not text:
            return
        if role == "user" and self._phone_said:  # an answer to a question: the next reply goes below it
            self.phone_turn = next(self._turn_ids)
        self._phone_said = role != "user"
        filler = role != "user" and router._is_one_sec(text)
        if not filler:
            self.chats.add(role, text, "telegram")
        event = {"type": "user"} if role == "user" else {"type": "say", "filler": filler}
        self.publish({**event, "text": text, "source": "telegram", "turn": self.phone_turn})

    def _hook(self, event, ctx, value):
        if ctx.state.get("remote") and hasattr(ctx.voice, "mirror"):
            self._phone_hook(event, ctx, value)
            return
        if self.voice_ctx is None or ctx.state is not self.voice_ctx.state:
            return  # another conversation
        if event == "begin":
            source = "web" if ctx is self.web else "voice"
            self.turn = {"id": next(self._turn_ids), "source": source}
            if source == "voice":
                self.chats.add("user", value, "voice")
                self.publish({"type": "user", "text": value, "source": "voice", "turn": self.turn["id"]})
        else:
            if self.turn:
                self.publish({"type": "turn_end", "turn": self.turn["id"], "skill": value})
            self.turn = None
        self._push_state()

    # ------------------------------------------------------------ a typed message
    def wait_for_answer(self, timeout=ANSWER_SECONDS):
        while not self._answers.empty():
            self._answers.get_nowait()
        self._asking = True
        self.publish({"type": "ask"})
        try:
            return (self._answers.get(timeout=timeout) or "").strip().lower()
        except queue.Empty:
            return ""
        finally:
            self._asking = False

    def needs_consent(self, file_ids):
        """The files that must be okayed before their content may go to Groq / Gemini."""
        metas = [uploads.get(i) for i in file_ids]
        return [uploads.public(m) for m in metas if m and uploads.may_send(m) is None]

    def chat(self, text, file_ids=()):
        """Run one typed message (blocks until Jarvis has answered). Returns {"ok"} or {"error"}."""
        text = (text or "").strip()
        if self._asking:  # a skill asked something ("delete karun?"): this is the answer
            self.chats.add("user", text, "web")
            self.publish({"type": "user", "text": text, "source": "web", "answer": True})
            self._answers.put(text)
            return {"ok": True, "answered": True}
        metas = [uploads.get(i) for i in file_ids]
        if any(m is None for m in metas):
            return {"error": "That file isn't here any more. Please upload it again."}
        if not text and not metas:
            return {"error": "Type something first."}
        if not text:
            text = DEFAULT_QUESTION["image" if all(m["kind"] == "image" for m in metas) else "document"]
        self.chats.add("user", text, "web", metas)
        self.publish({"type": "user", "text": text, "source": "web",
                      "files": [{"id": m["id"], "name": m["name"], "kind": m["kind"]} for m in metas]})
        try:
            if metas:
                from jarvis.frontend import answer, ocr

                before = ocr.reads
                answer.reply(self.web, text, metas)
                if ocr.reads > before:  # read on this laptop: Hindi text needs Windows' Hindi OCR
                    self._ocr_tip()
            else:
                router.handle(self.web, text)
        except Exception:
            log.exception("[chat] the turn failed")
            from jarvis import persona

            self.said(persona.line("ai_trouble"), "web")
        return {"ok": True}

    def _ocr_tip(self):
        from jarvis.frontend import ocr

        try:
            tip = ocr.hindi_hint()
        except Exception:
            log.debug("couldn't check the OCR languages", exc_info=True)
            return
        if tip:
            self.publish({"type": "notice", "text": tip})

    # ------------------------------------------------------------ listening / thinking / speaking
    def current_state(self):
        voice = self.real_voice
        try:
            if voice is not None and self.voice_on and voice.is_speaking():
                return "speaking"
        except Exception:
            pass
        if self.turn:
            return "thinking"
        assistant = self.assistant
        if assistant is None:
            return "idle"
        status = assistant.status
        return {assistant.LISTENING: "listening", assistant.IN_CONVERSATION: "listening",
                assistant.WAITING: "waiting", assistant.SLEEPING: "sleeping", assistant.MUTED: "mic-off",
                assistant.MIC_PROBLEM: "mic-problem"}.get(status, "idle")

    def _push_state(self):
        state = self.current_state()
        if state != self.last_state:
            self.last_state = state
            self.publish({"type": "state", "value": state})

    def watch_state(self):
        """Background thread: publish state changes (the voice loop's listening / speaking)."""
        while not self._stop.wait(STATE_EVERY):
            try:
                self._push_state()
            except Exception:
                log.debug("state watch failed", exc_info=True)

    # ------------------------------------------------------------ controls
    def mic(self):
        """The mic button: what the wake word does (listen now, interrupting a reply)."""
        assistant = self.assistant
        if assistant is None:
            return False
        assistant.wake()
        self._push_state()
        return True

    def set_voice(self, on):
        self.voice_on = bool(on)
        if not on and self.real_voice is not None:
            stop = getattr(self.real_voice, "stop_speaking", None)
            if stop:
                stop()
        self.publish({"type": "voice", "on": self.voice_on})

    def new_chat(self):
        self.state["ai_history"] = []
        self.state.pop("turns", None)
        return self.chats.new()

    def open_chat(self, chat_id):
        """Carry on a past chat: it becomes the current one, and the AI remembers its last turns."""
        from jarvis.skills import ai

        chat = self.chats.open(chat_id)
        if chat is None:
            return None
        history = [{"role": "user" if m["role"] == "user" else "assistant", "content": m["text"]}
                   for m in chat["messages"] if m.get("source") != "telegram"]  # that's another conversation
        self.state["ai_history"] = history[-ai.MAX_TURNS * 2:]
        return chat

    def clear_history(self):
        self.state["ai_history"] = []
        self.state.pop("turns", None)
        return self.chats.clear()

    # ------------------------------------------------------------ settings shown in the window
    def settings(self):
        from jarvis import language, persona, roast

        return {"roast": bool(config.ROAST), "serious": roast.serious(),
                "language": "english" if language.mode() == "english" or not language.wants_hinglish()
                else "hinglish",
                "personality": "friend" if persona.casual() else "professional", "voice": self.voice_on,
                "upload_send": (config.UPLOAD_SEND or "ask").lower(),
                "speak_typed": bool(getattr(config, "CHAT_SPEAK", True)),
                "open_on_start": bool(getattr(config, "CHAT_OPEN_ON_START", False)),
                "hotkey": getattr(config, "CHAT_HOTKEY", "") or "",
                "mic": self.assistant is not None, "assistant": config.ASSISTANT_NAME}

    def update_settings(self, changes):
        from jarvis import language, persona, roast, settings_store

        if "roast" in changes:
            roast.set_enabled(bool(changes["roast"]))
        if "serious" in changes:
            roast.set_serious(bool(changes["serious"]))
        if changes.get("language") in ("hinglish", "english"):
            language.set_mode(changes["language"], save=True)
        if changes.get("personality") in ("friend", "professional"):
            settings_store.update({"PERSONALITY": changes["personality"]})
            config.PERSONALITY = changes["personality"]
            persona.set_mode(None)
        if "voice" in changes:
            self.set_voice(bool(changes["voice"]))
        for key, name in (("speak_typed", "CHAT_SPEAK"), ("open_on_start", "CHAT_OPEN_ON_START")):
            if key in changes:
                settings_store.update({name: bool(changes[key])})
                setattr(config, name, bool(changes[key]))
        if changes.get("upload_send") in ("ask", "always", "never"):
            settings_store.update({"UPLOAD_SEND": changes["upload_send"]})
            config.UPLOAD_SEND = changes["upload_send"]
        return self.settings()


class _Silent:
    """A voice for a chat window with no voice loop (no microphone, or tests): says nothing out loud."""

    text_mode = True

    def speak(self, text, wait=True):
        pass

    def listen(self, *args, **kwargs):
        return ""
