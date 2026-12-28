"""The chat window's link to Jarvis: the SAME conversation as the voice loop, typed or spoken.

A typed message runs through the normal router (or, with files, jarvis.frontend.answer) on a Context that shares
the voice loop's state: one AI history, one roast counter, one mood, one memory. Spoken turns show up in the chat
too (router.TURN_HOOKS), and everything Jarvis says, typed or spoken, is streamed to the window sentence by
sentence. The voice loop itself is untouched: the bridge only listens in on what it says.

Every turn can be stopped (jarvis.turns). A message sent while Jarvis is busy stops the running turn and starts at
once; the server never waits for a turn (submit() runs it on a thread of its own).
"""
import itertools
import logging
import queue
import threading
import time

import config
from jarvis import router, turns
from jarvis.frontend import chats as chat_store
from jarvis.frontend import uploads

log = logging.getLogger(__name__)

ANSWER_SECONDS = 60       # a question asked during a typed turn waits this long for the typed answer
STATE_EVERY = 0.25
STOPPED_SECONDS = 1.2     # how long the status says "Stopped"
CHAT_REPLIES = {"ai", "chat direct", "chat follow-up"}
# Replies that can be made again: only talk. Never an action (a message sent twice, an app opened twice)
AGAIN = CHAT_REPLIES | {"roast me", "roast again", "compliment me", "file answer", "roast photo"}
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

    def stop_speaking(self):
        """This turn was stopped: nothing more of it is said out loud."""
        self._hushed = True
        stop = getattr(self.bridge.real_voice, "stop_speaking", None)
        if stop:
            stop()

    def abort_listen(self):
        self.bridge.no_answer()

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
        self.turn = None          # {"id", "source"} while a turn runs (the newest one)
        self._stopped_until = 0.0
        self._threads = []
        self.phone_turn = None    # the id of the Telegram turn that runs, beside this one
        self._phone_said = False
        self.voice_chatting = False
        self._always_listening = False
        self.last_state = None
        self._stop = threading.Event()
        router.TURN_HOOKS.append(self._hook)
        self.attach(ctx if ctx is not None else router.Context(_Silent()))

    # ------------------------------------------------------------ joining the voice loop
    def attach(self, ctx):
        """Share this Context's conversation (the voice loop's; again after the supervisor restarts it)."""
        self.voice_ctx = ctx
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
            voice.live, voice.live_wanted = self.publish, lambda: bool(self._subscribers)  # words while you talk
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

        rich = isinstance(text, ai.Rich)  # Markdown: shown formatted; a shorter version is said
        aloud = text.spoken if rich else None
        if not rich:
            text = aloud = ai.strip_labels(text)  # "[notes.pdf] ..."
        if not text:
            return
        filler = router._is_one_sec(text)  # "Hmm...", "One sec.": a typing hint, not a message
        message = None if filler else self.chats.add("jarvis", text, source, md=rich)
        mine = self._mine()
        if message and mine:
            mine["said"].append(message["id"])
        self.publish({"type": "say", "text": text, "source": source, "filler": filler, "md": rich,
                      "turn": mine["id"] if mine else None})
        if source == "web" and (self.web.voice._hushed or not getattr(config, "CHAT_SPEAK", True)):
            speak_aloud = False  # Stop was pressed, or "Speak replies to typed messages" is off: shown, not said
        if speak_aloud and aloud and self.voice_on and self._real_speak is not None:
            try:
                self._real_speak(aloud, wait=wait)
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
            self.turn = {"id": next(self._turn_ids), "source": source, "said": []}
            token = turns.current()
            if token is not None:
                token.info["chat"] = self.turn
            ctx.state["rich"] = source == "web"  # typed: a formatted answer where that reads better
            if source == "web":
                self.web.voice._hushed = False
                if self.real_voice is not None:
                    self.real_voice._hushed = False  # an earlier Stop doesn't silence this reply
            if source == "web":
                self.publish({"type": "turn", "turn": self.turn["id"]})
            if source == "voice":
                self.chats.add("user", value, "voice")
                self.publish({"type": "user", "text": value, "source": "voice", "turn": self.turn["id"]})
        else:
            token, mine = turns.current(), self._mine()
            if mine:
                # a typed answer that was already written in full is whole, even if its reading out was stopped
                cut = token is not None and (token.stopped or (token.cancelled and mine["source"] == "voice"))
                self.chats.tag(mine["said"], value, stopped=cut, did=bool(token is not None and token.info.get("acted")))
                self.publish({"type": "turn_end", "turn": mine["id"], "skill": value, "again": value in AGAIN,
                              "stopped": cut})
            if token is not None and token.cancelled and self.turn is mine:
                self._show_stopped()
            if self.turn is mine:  # not a newer one that has started already
                self.turn = None
        self._push_state()

    def _mine(self):
        """The turn this thread works for: a stopped one may still be winding down beside the new one."""
        token = turns.current()
        return (token.info.get("chat") if token is not None else None) or self.turn

    def _show_stopped(self):
        self._stopped_until = time.monotonic() + STOPPED_SECONDS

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

    def no_answer(self):
        """The question Jarvis asked gets no answer (the turn was stopped)."""
        if self._asking:
            self._answers.put("")

    def _answering(self):
        """Is the next message the answer to a question ("delete karun?")?"""
        running = self.control.running()
        return self._asking and not (running is not None and running.cancelled)

    @property
    def control(self):
        return turns.control(self.state)

    def needs_consent(self, file_ids):
        """The files that must be okayed before their content may go to Groq / Gemini."""
        metas = [uploads.get(i) for i in file_ids]
        return [uploads.public(m) for m in metas if m and uploads.may_send(m) is None]

    def _for_the_file(self, text):
        """A message typed under "asking about photo.jpg": is it about the file, or a command ("open notepad", "bas")?"""
        from jarvis import roast_battle, roast_rules

        heard = text.lower().strip()
        return not (roast_battle.running(self.web) or roast_rules.hurt(self.web, heard)
                    or roast_battle._is_command(heard))

    def chat(self, text, file_ids=(), followup=False, edit=False):
        """Run one typed message (blocks until Jarvis has answered). Returns {"ok"} or {"error"}.
        followup: the files were shared earlier; this is another question about them. edit: it replaces the last one."""
        job = self._accept(text, file_ids, followup, edit)
        return job() if callable(job) else job

    def submit(self, text, file_ids=(), followup=False, edit=False):
        """chat() without waiting for the answer: that comes through the live events."""
        return self._start(self._accept(text, file_ids, followup, edit))

    def _start(self, job):
        if not callable(job):
            return job
        thread = threading.Thread(target=job, name="chat-turn", daemon=True)
        self._threads = [t for t in self._threads if t.is_alive()] + [thread]
        thread.start()
        return {"ok": True}

    def join(self, timeout=30):
        """Wait until every submitted message has been answered (tests)."""
        end = time.monotonic() + timeout
        for thread in list(self._threads):
            thread.join(max(0.0, end - time.monotonic()))

    def _open_turn(self):
        """Stop whatever is running, now, before the new message is even routed."""
        voice = self.real_voice
        try:
            talking = voice is not None and voice.is_speaking()  # e.g. "Say it again", outside any turn
        except Exception:
            talking = False
        token = self.control.open("web")
        if talking and token.previous is None:
            voice.stop_speaking()
        return token

    def _accept(self, text, file_ids, followup, edit):
        """Check a message, put it in the chat and stop the running turn. Returns the job that answers it, or what to
        tell the window instead."""
        text = (text or "").strip()
        if self._answering():  # a skill asked something ("delete karun?"): this is the answer
            self.chats.add("user", text, "web")
            self.publish({"type": "user", "text": text, "source": "web", "answer": True})
            self._answers.put(text)
            return {"ok": True, "answered": True}
        if edit and not file_ids:
            file_ids, followup = self._files_of_last()
        if followup and not self._for_the_file(text):
            file_ids = ()
        metas = [uploads.get(i) for i in file_ids]
        if any(m is None for m in metas):
            return {"error": "That file isn't here any more. Please upload it again."}
        if not text and not metas:
            return {"error": "Type something first."}
        if not text:
            text = DEFAULT_QUESTION["image" if all(m["kind"] == "image" for m in metas) else "document"]
        token = self._open_turn()
        if edit:
            self.control.wait_for_previous(token)  # its last words belong to the message that's going away
            self._drop_edited()
        shown = [] if followup else metas
        self.chats.add("user", text, "web", shown, about=[m["id"] for m in metas] if followup else None)
        self.publish({"type": "user", "text": text, "source": "web", "edited": edit,
                      "files": [{"id": m["id"], "name": m["name"], "kind": m["kind"]} for m in shown]})
        if metas:
            self.state["chat_files"] = {"ids": [m["id"] for m in metas], "at": time.monotonic()}
        return lambda: self._run(text, metas, token)

    # ------------------------------------------------------------ editing the last message
    def _files_of_last(self):
        """(file ids, was it a follow-up about them) of the message being edited."""
        asked, _ = self.chats.last_exchange()
        asked = asked or {}
        return asked.get("about") or [f["id"] for f in asked.get("files") or []], bool(asked.get("about"))

    def _drop_edited(self):
        """The edited message replaces the last one. If that one DID something (a message sent, a file moved), it
        stays in the chat: it can't be unsent, and hiding it would be wrong."""
        asked, replies = self.chats.last_exchange()
        if asked is None or any(r.get("did") for r in replies):
            return
        self.chats.drop_last_exchange()
        self._forget_exchange(asked["text"])
        self.publish({"type": "edited"})

    def _forget_exchange(self, asked):
        """The AI's memory of the last question goes too, or it would answer "as I said"."""
        history = self.state.get("ai_history") or []
        if len(history) >= 2 and history[-2]["content"].lower().endswith(asked.lower()):
            del history[-2:]
        turns_kept = self.state.get("turns") or []
        if turns_kept and turns_kept[-1].get("you", "").lower() == asked.lower():
            turns_kept.pop()

    def _run(self, text, metas, token=None):
        turns.reserve(token)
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
        finally:
            self._finish(token)
        return {"ok": True}

    @staticmethod
    def _finish(token):
        turns.take_reserved()
        if token is not None:
            token.end()  # (already over, unless the turn never got going)

    def _ocr_tip(self):
        from jarvis.frontend import ocr

        try:
            tip = ocr.hindi_hint()
        except Exception:
            log.debug("couldn't check the OCR languages", exc_info=True)
            return
        if tip:
            self.publish({"type": "notice", "text": tip})

    # ------------------------------------------------------------ the buttons on a reply
    def regenerate(self, wait=True):
        """Answer the last message again (stopping the answer that's still coming). Only talk: an action is never
        done twice."""
        running = self.control.running()
        if running is not None and running.skill not in AGAIN | {None}:
            return {"error": "Wait for this one to finish first."}
        token = None
        if running is not None:
            token = self._open_turn()
            self.control.wait_for_previous(token)
        job = self._again(token)
        if not callable(job):
            self._finish(token)
            return job
        return job() if wait else self._start(job)

    def _again(self, token):
        asked, replies = self.chats.last_exchange()
        skill = replies[-1].get("skill") if replies else None
        if asked is None or skill not in AGAIN:
            return {"error": "That one can't be done again. Just ask me."}
        ids = asked.get("about") or [f["id"] for f in asked.get("files") or []]
        metas = [uploads.get(i) for i in ids]
        if any(m is None for m in metas):
            return {"error": "That file isn't here any more. Please upload it again."}
        token = token or self._open_turn()
        self.chats.drop_last_reply()
        self._forget_exchange(asked["text"])
        self.publish({"type": "again"})
        if metas or skill not in CHAT_REPLIES:
            return lambda: self._run(asked["text"], metas, token)

        def run(ctx, command):  # straight to the chat AI: routing it again could pick an action this time
            done = router._deliver(ctx, router.FALLBACK, router._run(ctx, router.FALLBACK, command, None) or "")
            router.remember_turn(ctx, command, done)
            return done

        def job():
            turns.reserve(token)
            try:
                router.turn(self.web, asked["text"], run)
            except Exception:
                log.exception("[chat] regenerating failed")
                self.publish({"type": "notice", "text": "That didn't work. Try again."})
                return {"error": "That didn't work. Try again."}
            finally:
                self._finish(token)
            return {"ok": True}

        return job

    def speak_again(self, text):
        from jarvis.skills import ai

        text = ai.strip_markdown(text or "")[:3000]
        if not text or self._real_speak is None:
            return False
        stop = getattr(self.real_voice, "stop_speaking", None)
        if stop:
            stop()
        self.real_voice._hushed = False
        self._real_speak(text, wait=False)
        return True

    # ------------------------------------------------------------ listening / thinking / speaking
    def current_state(self):
        voice, running = self.real_voice, self.control.running()
        if running is not None and running.cancelled:  # an action that must not stop half-way, or just leaving
            return "finishing" if running.finishing else "stopped"
        try:
            if voice is not None and self.voice_on and voice.is_speaking():
                return "speaking"
        except Exception:
            pass
        if self.turn or (running is not None and running.source == "web"):
            return "thinking"
        if time.monotonic() < self._stopped_until:
            return "stopped"
        assistant = self.assistant
        if assistant is None:
            return "idle"
        status = assistant.status
        return {assistant.LISTENING: "listening", assistant.IN_CONVERSATION: "listening",
                assistant.WAITING: "waiting", assistant.SLEEPING: "sleeping", assistant.MUTED: "mic-off",
                assistant.MIC_PROBLEM: "mic-problem"}.get(status, "idle")

    def _push_state(self):
        if self.voice_chatting and not getattr(self.assistant, "conversation", False):  # "bas", or a long silence
            self.voice_chatting = False
            self.publish({"type": "voice_chat", "on": False})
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

    def hold(self, down):
        """Hold to talk: recording while the mic button is down."""
        assistant = self.assistant
        if assistant is None:
            return False
        assistant.hold(bool(down))
        self._push_state()
        return True

    def voice_chat(self, on):
        """Voice chat: a conversation with no wake word, until "bas", a long silence, or the X."""
        assistant = self.assistant
        if assistant is None:
            return False
        if on:
            if not self.voice_on:
                self.set_voice(True)
            self._always_listening = bool(assistant.conversation) and not self.voice_chatting
            assistant.start_conversation()
            assistant.wake()
            self.voice_chatting = True
        elif self.voice_chatting:
            self.voice_chatting = False
            self.stop()
            if not self._always_listening:  # "always keep listening" stays on
                assistant.end_conversation("closed in the window")
                assistant.cancel_listening()
        self.publish({"type": "voice_chat", "on": self.voice_chatting})
        self._push_state()
        return True

    def stop(self):
        """The Stop button / Esc: the running turn (its AI request, search, action or question) and the voice stop now."""
        from jarvis import stop_listener
        from jarvis.skills import app_agent

        voice, assistant = self.real_voice, self.assistant
        listening = self.current_state() == "listening"
        if self.control.cancel("the Stop button") or self.current_state() == "speaking":
            self._show_stopped()
        self.web.voice._hushed = True
        halt = getattr(voice, "stop_speaking", None)
        if halt:
            halt()
        if app_agent.RUNNING.is_set():
            app_agent.request_stop()
        stop_listener.request_if_active()
        self.no_answer()
        if listening and assistant is not None and not assistant.conversation:
            assistant.cancel_listening()
        self._push_state()

    def run_by_voice(self, text):
        """A chip that needs the microphone (parrot mode): run it in the voice loop. False: not possible now."""
        if self.assistant is None:
            return False
        self.assistant.run_command(text)
        return True

    def apps(self):
        """Installed app names, for "Open apps...": A to Z."""
        from jarvis.skills import app_index

        names = {str(a["name"]).strip() for a in app_index.load() if a.get("name")}
        return sorted(names, key=str.lower)

    def characters(self):
        from jarvis import mimicry

        return [{"label": c.names[0].title(), "say": f"{c.names[0]} ki tarah bol"} for c in mimicry.CHARACTERS.values()]

    def set_voice(self, on):
        self.voice_on = bool(on)
        if not on and self.real_voice is not None:
            stop = getattr(self.real_voice, "stop_speaking", None)
            if stop:
                stop()
        self.publish({"type": "voice", "on": self.voice_on})

    def _leave_chat(self):
        """Another chat comes on screen: an answer still on its way must not land in it."""
        running = self.control.running()
        if running is not None and running.cancel("another chat was opened"):
            running.ended.wait(turns.WIND_DOWN)

    def new_chat(self):
        self._leave_chat()
        self.state["ai_history"] = []
        self.state.pop("turns", None)
        return self.chats.new()

    def open_chat(self, chat_id):
        """Carry on a past chat: it becomes the current one, and the AI remembers its last turns."""
        from jarvis.skills import ai

        self._leave_chat()
        chat = self.chats.open(chat_id)
        if chat is None:
            return None
        history = [{"role": "user" if m["role"] == "user" else "assistant", "content": m["text"] + (ai.INTERRUPTED if m.get("stopped") else "")}
                   for m in chat["messages"] if m.get("source") != "telegram"]  # that's another conversation
        self.state["ai_history"] = history[-ai.MAX_TURNS * 2:]
        return chat

    def delete_chat(self, chat_id):
        """Delete one chat; if it's the one on screen, start fresh. Returns {"deleted", "chat"}."""
        current = self.chats.current()["id"] == chat_id
        if current:
            self._leave_chat()
        deleted = self.chats.delete(chat_id)
        return {"deleted": deleted, "chat": self.new_chat() if deleted and current else None}

    def clear_history(self):
        self._leave_chat()
        self.state["ai_history"] = []
        self.state.pop("turns", None)
        return self.chats.clear()

    # ------------------------------------------------------------ settings shown in the window
    def settings(self):
        from jarvis import language, persona, roast, roast_rules

        return {"roast": bool(config.ROAST), "serious": roast.serious(), "spice": roast_rules.spice(),
                "voice_chat": self.voice_chatting,
                "language": "english" if language.mode() == "english" or not language.wants_hinglish()
                else "hinglish",
                "personality": "friend" if persona.casual() else "professional", "voice": self.voice_on,
                "upload_send": (config.UPLOAD_SEND or "ask").lower(),
                "speak_typed": bool(getattr(config, "CHAT_SPEAK", True)),
                "open_on_start": bool(getattr(config, "CHAT_OPEN_ON_START", False)),
                "hotkey": getattr(config, "CHAT_HOTKEY", "") or "",
                "mic": self.assistant is not None, "assistant": config.ASSISTANT_NAME}

    def update_settings(self, changes):
        from jarvis import language, persona, roast, roast_rules, settings_store

        if "roast" in changes:
            roast.set_enabled(bool(changes["roast"]))
        if "spice" in changes:
            roast_rules.set_spice(changes["spice"])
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
