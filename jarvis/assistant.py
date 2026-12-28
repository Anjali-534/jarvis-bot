"""The listening loop, shared by the console (main.py) and the tray app (run_jarvis.pyw).

The tray, the hotkey and voice commands all control one Assistant:
wake() / sleep() / set_muted() / stop() are thread-safe flags the loop checks.
"""
import logging
import re
import sys
import threading
import time

import config
from jarvis import persona, timing, turns
from jarvis import telegram_remote  # noqa: F401  (registers the phone remote's startup hook)
from jarvis.frontend import server as chat_window  # noqa: F401  (registers the chat window's startup hook)
from jarvis.router import Context, handle, run_startup

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- wake word
def _wake_words():
    words = set(config.WAKE_WORDS)
    words |= {w.replace("ok ", "okay ") for w in words if w.startswith("ok ")}
    words |= {"जार्विस", "हे जार्विस"}  # how Hindi speech recognition writes "Jarvis"
    return sorted(words, key=len, reverse=True)


# If a trailing "jarvis" follows one of these, it's part of the command (e.g. a project name).
_DANGLING = re.compile(r"\b(?:of|in|for|on|to|at|about|from|with|into|called|named|open|run|start|pull|"
                       r"launch|close|status|work on|roast)$")

# If a leading "jarvis" is followed by one of these, it's the subject ("जार्विस का गिट स्टेटस", "jarvis project ...").
_SUBJECT_NEXT = re.compile(r"^(?:का|की|के|को|में|मे|से|पर|प्रोजेक्ट|project|folder|repo)(?:\s|$)")


# "Jarvis" as speech recognition often mishears it (seen in the logs: "service open notepad", "jar volume up").
WAKE_RESIDUE = ("service", "jarvish", "jaarvis", "jervis", "javis", "jarvi", "travis", "jar")
# ...but these words after a leading "service" / "jar" make it a real word ("service center ka number", "jar of jam")
_RESIDUE_SUBJECT = re.compile(
    r"^(?:center|centre|centers|charge|charges|station|provider|tax|request|requests|ka|ki|ke|ko|wala|wali|wale|"
    r"book|booking|mein|me|of|for|is|was|history|number|desk|status|time|date|record|records|bill|due|kab|kahan|"
    r"karwani|karwana|karani|karana|ho|hai|se|and|aur|the|my)\b")
# ...and before a trailing "service" ("book the car service", "customer service")
_RESIDUE_OWNER = re.compile(
    r"\b(?:customer|car|bike|scooty|gaadi|laptop|phone|mobile|ac|room|food|delivery|bank|internet|wifi|network|"
    r"google|amazon|the|my|a|this|that|of|ki|ka|ke|free|paid|streaming|web|email|cloud|after|sales|repair|"
    r"windows|update|print|spooler|search|audio|bluetooth)$")


def strip_residue(command):
    """'service open notepad' -> 'open notepad'; 'service' alone -> '' (only the wake word was heard)."""
    text = (command or "").strip()
    for word in WAKE_RESIDUE:
        if re.fullmatch(rf"{word}[\s.!?,]*", text):
            return ""
        lead = re.fullmatch(rf"{word}[\s,.!?]+(.+)", text)
        if lead and not _RESIDUE_SUBJECT.match(lead.group(1)):
            return lead.group(1).strip()
        trail = re.fullmatch(rf"(.+?)[\s,]+{word}[\s.!?]*", text)
        if trail and not _RESIDUE_OWNER.search(trail.group(1)) and not _DANGLING.search(trail.group(1)):
            return trail.group(1).strip()
    return text


def strip_wake_word(text, wake_words=None):
    """Return (woke, command). The wake word is stripped from the start, end or middle, then a misheard leftover of
    it ("service", "jar") at either end of the command."""
    woke, command = _strip_wake_word(text, wake_words)
    if command == "exit":
        return woke, command
    return woke, strip_residue(command)


def _strip_wake_word(text, wake_words=None):
    words = wake_words or _wake_words()
    t = re.sub(r"\s+", " ", (text or "").lower()).strip()
    alternatives = "|".join(re.escape(w) for w in words)
    if re.fullmatch(rf"(?:please\s+)?(?:turn off|shut ?down|stop|close|bye|goodbye|good bye|exit|quit)[\s,]+(?:{alternatives})[.!]?", t):
        return True, "exit"
    for word in words:
        w = re.escape(word)
        lead = re.fullmatch(rf"{w}(?!\w)[\s,.!?]*(.*)", t)
        if lead:
            rest = lead.group(1).strip()
            if _SUBJECT_NEXT.match(rest):
                return True, t  # the name is the project, not the wake word
            return True, rest
        trail = re.fullmatch(rf"(.*?)[\s,]*\b{w}[\s.!?]*", t)
        if trail:
            before = trail.group(1).strip()
            if _DANGLING.search(before):
                return True, t  # "git status of jarvis": the name is the project, not the wake word
            return True, before
    for word in words:
        middle = re.search(rf"\b{re.escape(word)}\b[\s,]*", t)
        if middle:
            after = t[middle.end():].strip()
            return True, after or t[:middle.start()].strip(" ,")
    return False, t


def beep():
    """A short 'I'm listening' chime (a beep, not speech, so the mic doesn't hear words)."""
    if sys.platform == "win32":
        try:
            import winsound

            winsound.Beep(880, 120)
        except Exception:
            pass


_TONES = []  # PlaySound(SND_MEMORY | SND_ASYNC) needs the sound to stay alive while it plays


def tone_wav(notes, volume=0.18, rate=22050):
    """A WAV (bytes) of sine notes [(hz, ms)], softly faded in and out."""
    import io
    import math
    import struct
    import wave

    samples = []
    for hz, ms in notes:
        count = int(rate * ms / 1000)
        for i in range(count):
            fade = min(1.0, i / (rate * 0.012), (count - i) / (rate * 0.03))
            samples.append(int(32767 * volume * fade * math.sin(2 * math.pi * hz * i / rate)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return out.getvalue()


def turn_tick(voice=None):
    """'Your turn': one soft, short tick after a reply, when the next thing can be said without "Hey Jarvis".
    Skipped if the user is already talking (their words are waiting in the mic buffer); the tick itself is dropped from the
    mic afterwards so it's never taken for speech."""
    if sys.platform != "win32":
        return
    mic = getattr(voice, "mic", None)
    pending = getattr(mic, "pending", None)
    if callable(pending) and pending() > 5:
        return
    try:
        import winsound

        sound = tone_wav([(1046, 45)], volume=0.07)
        winsound.PlaySound(sound, winsound.SND_MEMORY | winsound.SND_NODEFAULT)  # 45 ms, waits for it
        if mic is not None and callable(pending):
            time.sleep(0.06)
            mic.flush()
    except Exception:
        log.debug("couldn't play the turn tick", exc_info=True)


def standby_tone():
    """Back to waiting for "Hey Jarvis": a soft, low two-note chime (falling), quieter than the wake beep."""
    if sys.platform != "win32":
        return
    try:
        import winsound

        sound = tone_wav([(392, 110), (294, 170)])
        _TONES[:] = [sound]
        winsound.PlaySound(sound, winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        log.debug("couldn't play the standby tone", exc_info=True)


def _warm_up():
    """Import the network stack in the background so the first online command isn't slower."""
    try:
        from jarvis import http

        http.session()
    except Exception:
        pass


# "bas" / "stop listening" end conversation mode (said while it's on)
END_CONVERSATION = re.compile(r"^(?:bas|bas karo|bas kar|bas ho gaya|stop listening|stop|chup|chup ho ja|chup raho|"
                              r"(?:ok |okay |chalo |acha |accha |bas,? )?(?:bye|bye bye|bye jarvis|good ?bye)|"
                              r"(?:conversation|chat) mode (?:off|band\w*)|baat band\w*|that'?s all|that is all)[.!]?$")
HEARTBEAT_SECONDS = 60


# ---------------------------------------------------------------- the loop
class Assistant:
    LISTENING, WAITING, SLEEPING, MUTED, MIC_PROBLEM = (
        "Listening...", "Waiting for 'Hey Jarvis'", "Sleeping", "Muted", "Mic problem")
    IN_CONVERSATION = "In conversation"

    def __init__(self, voice, wake_enabled=True, on_status=None, on_exit=None):
        self.voice = voice
        self.ctx = Context(voice)
        self.ctx.state["assistant"] = self  # lets skills reach the tray/loop if they need to
        self.wake_enabled = wake_enabled and not getattr(voice, "text_mode", False)
        self.mic_muted = False
        self.on_status = on_status or (lambda status: None)
        self.on_exit = on_exit
        self._forced = threading.Event()   # hotkey/tray "wake up": accept the next phrase without the wake word
        self._last_reply = time.monotonic()
        self._last_heard = time.monotonic()
        self._listen_started = None        # when the listen that's being handled started (the follow-up window)
        self._tick_due = False             # a reply just ended: a soft "your turn" tick before the next listen
        self._misses = 0
        self._last_status = None
        self.conversation = bool(config.CONVERSATION_MODE) and self.wake_enabled
        self.tick = time.monotonic()       # the loop's own heartbeat: the supervisor restarts a loop that stops
        self.crashed = False
        self._errors = 0
        self._beat = {"at": time.monotonic(), "frames": self._frames()}
        self._one_try = False              # the mic button was held: if nothing was said, back to the wake word
        from jarvis import roast_rules

        try:  # "bas" over a roast is for the roast, not just "be quiet"
            voice.stop_is_command = lambda: roast_rules.just_roasted(self.ctx)
            voice.on_interrupt = lambda: turns.control(self.ctx.state).cancel("you spoke")
        except AttributeError:
            pass

    # ------------------------------------------------------------ status and controls (thread-safe flags)
    @property
    def status(self):
        if self.mic_muted:
            return self.MUTED
        if getattr(self.voice, "mic_state", "ok") == "problem":
            return self.MIC_PROBLEM
        if self.ctx.sleeping:
            return self.SLEEPING
        if self.needs_wake_word():
            return self.WAITING
        return self.IN_CONVERSATION if self.conversation else self.LISTENING

    def _notify_status(self):
        self._expire_conversation()
        status = self.status
        if status != self._last_status:
            before, self._last_status = self._last_status, status
            log.info("[status] ---- %s ----", status)
            if status == self.WAITING and before in (self.LISTENING, self.IN_CONVERSATION):
                standby_tone()
            try:
                self.on_status(status)
            except Exception:
                log.exception("status callback failed")

    def wake(self, chime=True):
        """Hotkey / tray: stop whatever is going on (thinking, a search, a long action, talking) and listen right
        now, no wake word needed."""
        from jarvis import stop_listener
        from jarvis.skills import app_agent

        turns.control(self.ctx.state).cancel("the hotkey or the mic button")
        app_agent.request_stop()
        stop_listener.request_if_active()  # a routine or long typing too
        for action in ("stop_speaking", "cancel_wait"):
            fn = getattr(self.voice, action, None)
            if fn:
                fn()
        self.mic_muted = False
        self.ctx.sleeping = False
        self._forced.set()
        self._last_reply = time.monotonic()
        self._notify_status()
        if chime:
            beep()

    # ------------------------------------------------------------ the chat window's mic button
    def hold(self, down):
        """Talk while the button is held: recording starts now and ends when it's let go."""
        hold = getattr(self.voice, "hold_to_talk", None)
        if hold is None:
            return
        if not down:
            self._one_try = True
            return hold(False)
        self._one_try = False
        hold(True)
        if not getattr(self.voice, "recording", False):  # already listening (a question, a conversation): just hold
            self.wake(chime=False)

    def cancel_listening(self):
        """"X" / Esc: stop listening and go back to waiting for the wake word."""
        self._forced.clear()
        self._last_reply = time.monotonic() - config.FOLLOW_UP_SECONDS - 1
        abort = getattr(self.voice, "abort_listen", None)
        if abort:
            abort()
        self._notify_status()

    def run_command(self, text):
        """Run this as if it had been said (chips that need the microphone: parrot mode)."""
        self.voice.pending_command = text
        self.wake(chime=False)

    def sleep(self):
        self.ctx.sleeping = True
        self._forced.clear()
        self.conversation = False
        self._notify_status()

    def set_muted(self, muted):
        self.mic_muted = bool(muted)
        self._notify_status()

    def toggle_mute(self):
        self.set_muted(not self.mic_muted)

    def stop(self):
        self.ctx.running = False

    @property
    def running(self):
        return self.ctx.running

    # ------------------------------------------------------------ conversation mode
    def start_conversation(self):
        """Keep listening without the wake word until "bas" or CONVERSATION_SILENCE_SECONDS of quiet."""
        self.conversation = True
        self.ctx.sleeping = False
        self._last_heard = self._last_reply = time.monotonic()
        log.info("[conversation] on: no wake word needed until 'bas' or %d s of quiet",
                 config.CONVERSATION_SILENCE_SECONDS)
        self._notify_status()

    def end_conversation(self, why="you said bas"):
        if self.conversation:
            log.info("[conversation] off (%s)", why)
        self.conversation = False
        self._last_reply = time.monotonic() - config.FOLLOW_UP_SECONDS - 1  # straight back to the wake word
        self._notify_status()

    def _expire_conversation(self):
        if self.conversation and time.monotonic() - self._last_heard > config.CONVERSATION_SILENCE_SECONDS:
            self.conversation = False
            self._last_reply = time.monotonic() - config.FOLLOW_UP_SECONDS - 1
            log.info("[conversation] off (%d s of quiet)", config.CONVERSATION_SILENCE_SECONDS)

    # ------------------------------------------------------------ one utterance
    def needs_wake_word(self):
        """Should the next listen wait for the offline wake word? (False in the follow-up window and in
        conversation mode.)"""
        if not self.wake_enabled or not getattr(self.voice, "offline_wake", False) or self._forced.is_set():
            return False
        if self.ctx.sleeping:
            return True
        if self.conversation and time.monotonic() - self._last_heard <= config.CONVERSATION_SILENCE_SECONDS:
            return False
        return time.monotonic() - self._last_reply > config.FOLLOW_UP_SECONDS

    def listen_once(self):
        """Listen (waiting for the offline wake word if needed) and handle what was heard."""
        self._notify_status()
        from jarvis import wake_training

        if wake_training.paused():  # "Hey Jarvis" clips are being recorded in Settings: don't wake on them
            time.sleep(0.5)
            return None
        self._listen_started = time.monotonic()
        if self.needs_wake_word():
            self._tick_due = False
            heard = self.voice.listen(wake=True)
            return self.step(heard, detected=bool(getattr(self.voice, "last_wake", False)))
        if self._tick_due:
            self._tick_due = False
            turn_tick(self.voice)
        return self.step(self.voice.listen())

    def _heard_from(self):
        """When the listen that heard this started (its speech began inside the window even if transcribing ended
        after it). Now, if step() wasn't called from a listen."""
        started, self._listen_started = self._listen_started, None
        return started if started is not None else time.monotonic()

    def step(self, heard, detected=False):
        """Process one thing heard. Returns the skill that handled it, or None if ignored.

        detected: the offline wake word already fired, so no spoken wake word is needed.
        """
        one_try, self._one_try = self._one_try, False
        if not heard:
            if one_try:
                self._forced.clear()
            if not self.wake_enabled and not self.ctx.sleeping:
                self._misses += 1
                if self._misses >= 2:
                    self.ctx.say(persona.line("didnt_catch"))
                    self._misses = 0
            return None
        self._misses = 0
        self._last_heard = time.monotonic()
        woke, command = strip_wake_word(heard)
        forced = self._forced.is_set() or detected
        if forced:
            self._forced.clear()
            woke = True
        from jarvis import roast_rules

        if (self.conversation and END_CONVERSATION.match(command or "")
                and not roast_rules.just_roasted(self.ctx)):  # "bas" after a roast is about the roast
            self.end_conversation()
            self.ctx.say(persona.line("conversation_off"))
            return "conversation"
        if command and self._stops_other_turn(command):
            self._last_reply = time.monotonic()
            return "stop"
        if self.ctx.sleeping:
            if not woke:
                return None
            self.ctx.sleeping = False
            self._notify_status()
            if not command:
                self.ctx.say(persona.line("back"))
                self._last_reply = time.monotonic()
                return None
        elif (self.wake_enabled and not woke and not self.conversation
              and self._heard_from() - self._last_reply > config.FOLLOW_UP_SECONDS):
            return None  # (they started talking inside the follow-up window: that counts, however long it took)
        handled = None
        if not command:
            from jarvis.skills import wellbeing as friend  # a rare check-in after a low moment, else "haan?"

            self.ctx.say(friend.check_in_line(self.ctx) or persona.line("yes"))
        else:
            turn = timing.current()
            tts_before = turn.durations.get("tts", 0.0) if turn else 0.0
            started = time.perf_counter()
            begin, end = getattr(self.voice, "begin_reply", None), getattr(self.voice, "end_reply", None)
            if begin is not None:
                begin()  # the user can talk while Jarvis thinks, or over its reply
            try:
                handled = handle(self.ctx, command)
            finally:
                if end is not None:
                    end()
            if turn:  # skill time without the time spent speaking the reply
                turn.add("skill", time.perf_counter() - started - (turn.durations.get("tts", 0.0) - tts_before))
            timing.finish()
        self._last_reply = time.monotonic()
        voice = self.voice
        self._tick_due = bool(config.TURN_TICK and handled and not getattr(voice, "pending_command", None)
                              and not getattr(voice, "interrupted", False) and not self.ctx.sleeping)
        self._notify_status()  # "go to sleep" may have changed it
        return handled

    def _stops_other_turn(self, command):
        """"Ruk" / "stop" while a typed message is being answered: stop that; nothing else to do."""
        from jarvis import duplex, roast_rules

        control = turns.control(self.ctx.state)
        if control.running() is None or not duplex.is_stop(command) or roast_rules.just_roasted(self.ctx):
            return False
        control.cancel(f"you said {command}")
        return True

    def greet(self):
        self.ctx.say(persona.online_greeting())
        name = config.ASSISTANT_NAME
        if self.wake_enabled and getattr(self.voice, "offline_wake", False):
            log.info("Say 'Hey Jarvis', wait for the beep, then say 'help' to hear what I can do. "
                     "Full list: COMMANDS.md")
        else:
            log.info(f"Say '{name}, help' to hear what I can do. Full list: COMMANDS.md"
                     if self.wake_enabled else "Say 'help' to hear what I can do. Full list: COMMANDS.md")
        if config.HOTKEY and not getattr(self.voice, "text_mode", False):
            log.info("Or press %s to talk without the wake word.", config.HOTKEY.upper())
        self._last_reply = time.monotonic()
        self._notify_status()

    # ------------------------------------------------------------ health
    def _frames(self):
        mic = getattr(self.voice, "mic", None)
        return getattr(mic, "frames", 0) if mic is not None else 0

    def _tts_stats(self):
        stats = getattr(self.voice, "tts_stats", None)
        try:
            return stats() if callable(stats) else ""
        except Exception:
            return ""

    def heartbeat(self, force=False):
        """Every HEARTBEAT_SECONDS while idle: what it's waiting for, how much audio is arriving, mic restarts."""
        now = time.monotonic()
        elapsed = now - self._beat["at"]
        if not force and elapsed < HEARTBEAT_SECONDS:
            return None
        frames = self._frames()
        rate = (frames - self._beat["frames"]) / elapsed if elapsed > 0 else 0.0
        self._beat = {"at": now, "frames": frames}
        mic = getattr(self.voice, "mic", None)
        restarts = getattr(mic, "restarts", 0) if mic is not None else 0
        last = getattr(mic, "last_restart", None) if mic is not None else None
        line = (f"[heartbeat] {self.status} | mic {rate:.0f} frames/s | mic restarts {restarts}"
                + (f" (last {last[0]:%H:%M:%S}: {last[1]})" if last else "")
                + (" | conversation mode" if self.conversation else "")
                + self._wake_checks()
                + (f" | neural voice this hour: {stats}" if (stats := self._tts_stats()) else ""))
        log.info(line)
        return line

    def _wake_checks(self):
        """' | wake checks 4/h (12 today)': clips sent to speech recognition to check a near wake word."""
        today = getattr(self.voice, "clip_checks", None) or {}
        checks = getattr(self.voice, "wake_checks", None)
        if not today.get("count") and checks is None:
            return ""
        per_hour = checks.per_hour() if checks is not None else 0
        return f" | wake checks {per_hour}/h ({today.get('count', 0)} today)"

    def run(self):
        """The loop. Returns when someone says goodbye, stop() is called, or Ctrl+C. An error while listening or in
        a command is logged and the loop carries on: it never stops by itself."""
        self.greet()
        try:
            run_startup(self.ctx)  # e.g. calendar reminders, if Google is connected
        except Exception:
            log.exception("[loop] a startup task failed; carrying on")
        threading.Thread(target=_warm_up, name="warm-up", daemon=True).start()
        try:
            while self.ctx.running:
                self.tick = time.monotonic()
                self.heartbeat()
                if self.mic_muted:
                    time.sleep(0.25)
                    continue
                try:
                    self.listen_once()
                    self._errors = 0
                except Exception:
                    self._errors += 1
                    log.exception("[loop] error while listening (%d in a row); carrying on", self._errors)
                    time.sleep(min(5.0, 0.5 * self._errors))
        except KeyboardInterrupt:
            self.ctx.say(persona.line("goodbye_short"))
        except BaseException:
            self.crashed = True
            log.exception("[loop] the listening loop died")
            raise
        finally:
            self.ctx.running = False
            if self.on_exit and not self.crashed:
                try:
                    self.on_exit()
                except Exception:
                    log.exception("exit callback failed")
        return self.ctx


# ---------------------------------------------------------------- keeping the loop alive
class Supervisor:
    """Runs the listening loop on its own thread and keeps it alive.

    If the loop dies, or a command keeps it busy for more than STUCK_SECONDS (it logs where it's stuck), a fresh
    loop is started on the same microphone: at most MAX_RESTARTS times in WINDOW_SECONDS, then a notification. A
    normal end (goodbye, Quit) is not restarted; on_exit runs then."""

    MAX_RESTARTS, WINDOW_SECONDS, CHECK_SECONDS = 5, 600, 2.0

    def __init__(self, make_assistant, on_exit=None, on_give_up=None, on_new=None, stuck_seconds=None,
                 clock=time.monotonic):
        self.make_assistant = make_assistant
        self.on_exit, self.on_give_up, self.on_new = on_exit, on_give_up, on_new
        self.stuck_seconds = config.STUCK_SECONDS if stuck_seconds is None else stuck_seconds
        self.clock = clock
        self.assistant = None
        self.thread = None
        self.restarts = []
        self.gave_up = False
        self.stopping = False

    def _start(self):
        assistant = self.make_assistant()
        assistant.on_exit = None  # the supervisor decides when Jarvis really ends
        self.assistant = assistant
        if self.on_new:
            self.on_new(assistant)

        def run():
            try:
                assistant.run()
            except BaseException:
                assistant.crashed = True

        self.thread = threading.Thread(target=run, name="voice-loop", daemon=True)
        self.thread.start()

    def restart(self, reason):
        now = self.clock()
        self.restarts = [t for t in self.restarts if now - t < self.WINDOW_SECONDS]
        if len(self.restarts) >= self.MAX_RESTARTS:
            if not self.gave_up:
                self.gave_up = True
                log.error("[supervisor] %s; already restarted %d times in %d minutes, giving up", reason,
                          len(self.restarts), self.WINDOW_SECONDS // 60)
                if self.on_give_up:
                    try:
                        self.on_give_up(reason)
                    except Exception:
                        log.exception("give-up callback failed")
            return False
        self.restarts.append(now)
        log.warning("[supervisor] %s; starting a fresh listening loop (%d/%d in %d min)", reason, len(self.restarts),
                    self.MAX_RESTARTS, self.WINDOW_SECONDS // 60)
        old = self.assistant
        if old is not None:
            old.ctx.running = False  # if a stuck command ever returns, that loop ends quietly
        self._start()
        return True

    def check(self):
        """One look at the loop. Returns "ok", "ended" (a normal end), "restarted" or "gave up"."""
        assistant, thread = self.assistant, self.thread
        if thread is not None and not thread.is_alive():
            if self.stopping or (not assistant.crashed and not assistant.running):
                return "ended"
            return "restarted" if self.restart("the listening loop died") else "gave up"
        if self.stuck_seconds and self.clock() - assistant.tick > self.stuck_seconds:
            frame = sys._current_frames().get(thread.ident) if thread is not None else None
            if frame is not None:
                import traceback

                log.warning("[supervisor] a command has been running for %.0f s; it's at:\n%s",
                            self.clock() - assistant.tick, "".join(traceback.format_stack(frame)[-8:]))
            return "restarted" if self.restart(f"busy in one command for over {self.stuck_seconds} s") else "gave up"
        return "ok"

    def run_forever(self):
        """Start the loop and watch it until Jarvis really ends. Returns the last loop's Context."""
        self._start()
        try:
            while True:
                if self.thread is not None:
                    self.thread.join(timeout=self.CHECK_SECONDS)
                if self.check() in ("ended", "gave up"):
                    break
        except KeyboardInterrupt:
            self.stop()
            if self.thread is not None:
                self.thread.join(timeout=3)
        finally:
            if self.on_exit and not self.gave_up:
                try:
                    self.on_exit()
                except Exception:
                    log.exception("exit callback failed")
        return self.assistant.ctx if self.assistant else None

    def stop(self):
        self.stopping = True
        if self.assistant is not None:
            self.assistant.stop()
