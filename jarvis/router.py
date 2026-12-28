"""Skill registry, conversation Context and the command dispatcher.

A skill is a function ``handler(ctx, command, match)`` registered with ``@skill``:

* return a non-empty string  -> it is spoken
* return "" or True          -> handled, nothing more to say
* return None                -> "not mine", the router tries the next skill
"""
import logging
import re
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

from jarvis import persona, turns

log = logging.getLogger(__name__)


@dataclass
class Skill:
    name: str
    patterns: list
    handler: Callable
    examples: list = field(default_factory=list)  # example phrases for help and COMMANDS.md
    category: str | None = None                   # a key of jarvis.skills.general.CATEGORIES
    # AI tool calling (jarvis.intent): set params to expose this skill as a tool the AI can pick
    params: dict | None = None    # {"place?": "city or area", "day?": ["today", "tomorrow"]}; "?" = optional
    command: object = None        # template "weather[ in {place}][ {day}]" or fn(args) -> canonical command
    tool: str | None = None       # tool name (default: the skill name)
    also: tuple = ()              # other skills this tool's commands may land on (e.g. volume down, mute)
    risky: bool = False           # always confirm before running when the AI picked it
    confirms: bool = False        # the skill already asks for confirmation itself
    module: str = ""              # the module that registered it (jarvis.skills orders SKILLS by module)
    # extra trigger phrases for the AI pre-filter (Hinglish too): "number save" matches "riya ka number save kar"
    keywords: tuple = ()
    # the AI's tool call runs this with its arguments directly (no canonical command to re-parse): fn(ctx, args)
    run_args: Callable | None = None


SKILLS: list[Skill] = []
FALLBACK: Skill | None = None


class SpokenError(Exception):
    """Raise from a skill to stop it and speak a friendly message."""


def skill(name, *patterns, help=(), category=None, params=None, command=None, tool=None, also=(), risky=False,
          confirms=False, keywords=(), run_args=None):
    """Register a skill triggered by any of the regex patterns (case-insensitive).

    help: an example phrase, or a list of them, shown by "help" / "help with <category>".
    category: which help category the skill belongs to.
    params / command: expose the skill to the AI as a tool (see jarvis.intent). params maps argument names to a
        description, a list of allowed values, or ("integer", description); a trailing "?" marks it optional.
        command turns the AI's arguments back into a phrase this skill understands.
    risky: confirm before running when the AI chose it (confirms=True if the skill already asks).
    keywords: phrases whose words all appearing in a command point at this skill ("number save", "alarm laga"):
        they help the AI pre-filter pick it, and a "can't do" answer is retried with it (see jarvis.intent).
    """
    examples = [help] if isinstance(help, str) and help else list(help)
    module = sys._getframe(1).f_globals.get("__name__", "")

    def decorator(fn):
        SKILLS.append(Skill(name, [re.compile(p, re.IGNORECASE) for p in patterns], fn, examples, category,
                            params, command or (name if params == {} else None), tool, tuple(also), risky, confirms,
                            module, tuple(keywords), run_args))
        return fn

    return decorator


def skills_in(category):
    return [s for s in SKILLS if s.category == category]


def fallback(fn):
    """Register the handler for anything no skill matched (the AI)."""
    global FALLBACK
    FALLBACK = Skill(fn.__name__, [], fn)
    return fn


STARTUP: list[Callable] = []


def on_startup(fn):
    """Register fn(ctx) to run once when the listening loop starts (e.g. background pollers)."""
    STARTUP.append(fn)
    return fn


def run_startup(ctx):
    for fn in STARTUP:
        try:
            fn(ctx)
        except Exception:  # a broken integration must never stop Jarvis from starting
            log.exception("Startup hook %s failed", getattr(fn, "__name__", fn))


YES_WORDS = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "haan", "han", "ha", "haa", "ji", "haan ji",
    "of course", "do it", "go ahead", "confirm", "confirmed", "please", "absolutely", "correct", "right",
    "proceed", "yes please", "done", "send it", "delete it",
    # Hinglish answers to "Kar doon?" / "Bhej doon?" (seen in the logs as "not understood")
    "kar do", "kar de", "kardo", "karde", "karo", "kar", "kar dijiye", "laga do", "laga de", "lagao", "bhej do",
    "bhej de", "bhejo", "bhej", "send karo", "send kar do", "theek hai", "thik hai", "theek", "chalega", "bilkul",
    "zaroor", "zarur", "jaroor", "sahi", "sahi hai", "chalo", "hmm haan", "haanji", "hanji", "ho jaye",
}


HINDI_YES = {"हां", "हा", "जी", "जी हां", "हां जी", "ठीक है", "बिल्कुल", "जरूर", "कर दो", "भेज दो", "हां भेज दो"}
HINDI_NO = {"नहीं", "नही", "ना", "मत", "रहने दो", "मत करो", "मत भेजो", "नहीं करना"}


NO = re.compile(r"^(?:no|nope|nah|nahi|nahin|na|mat|rehne do|chhodo|chodo|no thanks|nahi chahiye)\b")


def is_yes(answer: str) -> bool:
    from jarvis import translit

    if translit.has_devanagari(answer):  # Hindi mode: "हाँ" / "नहीं"
        words = " ".join(translit.tokenize(translit.norm(answer)))
        if any(re.search(rf"(?<!\S){translit.norm(w)}(?!\S)", words) for w in HINDI_NO):
            return False
        return any(re.search(rf"(?<!\S){translit.norm(w)}(?!\S)", words) for w in HINDI_YES)
    answer = re.sub(r"[^\w\s]", "", (answer or "").lower()).strip()
    if not answer or re.search(r"\b(?:no|nope|nah|don't|dont|cancel|stop|nahi|mat)\b", answer):
        return False
    return answer in YES_WORDS or any(re.search(rf"\b{re.escape(w)}\b", answer) for w in YES_WORDS)


@dataclass
class Context:
    voice: object
    state: dict = field(default_factory=dict)
    running: bool = True
    sleeping: bool = False
    last_skill: str | None = None
    _one_sec: object = field(default=None, repr=False)  # pending "One sec." timer

    def say(self, text, wait=True):
        if text:
            pending, self._one_sec = self._one_sec, None
            one_sec = _is_one_sec(text)
            if pending is not None and not one_sec:
                pending.cancel()  # the skill spoke in time
            turns.check()  # stopped: nothing more is said
            if not one_sec:
                self.state["last_said"] = text
                token = turns.current()
                if token is not None:
                    token.info["said"] = True
                    if not token.finishing:
                        token.note = None  # what was done has been told now
            self.voice.speak(text, wait=wait)

    def ask(self, prompt, timeout=None, phrase_limit=None):
        """Say prompt, return the (lower-case) answer. timeout / phrase_limit: a longer listen, e.g. dictation."""
        from jarvis import stop_listener

        self.say(prompt)
        listen = {k: v for k, v in (("timeout", timeout), ("phrase_time_limit", phrase_limit)) if v is not None}
        token, stop_waiting = turns.current(), getattr(self.voice, "abort_listen", None)
        turns.check()
        forget = token.on_cancel(stop_waiting) if token is not None and stop_waiting else None
        try:
            with stop_listener.paused(self):  # a running "ruk" listener lets go of the mic for the answer
                answer = (self.voice.listen(**listen) or "").strip().lower()
        finally:
            if forget is not None:
                forget()
        turns.check()  # stopped while it was asking: that's no answer
        return answer

    def confirm(self, prompt):
        return is_yes(self.ask(prompt))


ONE_SEC = "One sec."


def _is_one_sec(text):
    return text == ONE_SEC or persona.is_line("one_sec", text) or persona.is_line("thinking", text)


def _start_one_sec(ctx, soft=False):
    """Say "One sec." if the skill hasn't said anything after ONE_SEC_AFTER seconds (slow network calls).
    soft: a chat reply is coming, not a look-up: "Hmm..." instead of "let me check"."""
    import config

    delay = getattr(config, "ONE_SEC_AFTER", 0)
    if not delay or delay <= 0:
        return None

    token = turns.current()

    def fire():
        if token is not None and token.cancelled:
            return
        if ctx._one_sec is timer:  # still waiting and nothing said yet
            ctx._one_sec = None
            if soft:
                from jarvis import emotion

                emotion.used_sound(ctx)  # "Hmm..." is this reply's one human sound
            ctx.say(persona.line("thinking" if soft else "one_sec"), wait=False)

    timer = threading.Timer(delay, fire)
    timer.daemon = True
    ctx._one_sec = timer
    timer.start()
    return timer


LIST_CHUNK = 3
WANT_MORE = "Want more?"


def join_and(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def speak_list(ctx, intro, items, join=join_and, end=".", chunk=LIST_CHUNK, print_full=True):
    """Speak a long list a few items at a time: up to 3, then "Want more?". The full list is printed.

    Returns the last part for the router to speak (or "" if the user didn't want more), so a skill can
    simply `return speak_list(ctx, "You have 7 events today.", items)`.
    """
    items = [str(i) for i in items]
    if print_full and len(items) > chunk:
        log.info("\n" + (intro + "\n" if intro else "") + "\n".join(f"  {n}. {item}" for n, item in enumerate(items, 1)))
    shown, first = 0, True
    while True:
        part = items[shown:shown + chunk]
        shown += len(part)
        text = " ".join(t for t in ((intro if first else ""), (join(part) + end) if part else "") if t)
        first = False
        if shown >= len(items):
            return text
        ctx.say(text)
        if not ctx.confirm(WANT_MORE):
            return ""


@contextmanager
def one_sec(ctx, soft=False):
    """Say "One sec." if nothing has been said ONE_SEC_AFTER seconds into the block."""
    timer = _start_one_sec(ctx, soft)
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()
            if ctx._one_sec is timer:
                ctx._one_sec = None


def _run(ctx, sk, command, match):
    with one_sec(ctx, soft=sk.category == "general"):  # chat and feelings: "Hmm...", not "dekhta hoon"
        return _run_handler(ctx, sk, command, match)


def _run_handler(ctx, sk, command, match):
    token = turns.current()
    if token is not None:
        token.check()
        if token.control is not None and sk.category not in ("general", "memory", "web"):
            token.control.wait_for_actions(token)  # a message an earlier turn is still sending goes out first
        token.skill = sk.name
    try:
        result = sk.handler(ctx, command, match)
        if token is not None and (sk.risky or sk.confirms) and result:
            token.info["acted"] = True
        if token is not None and token.cancelled and token.note is None and isinstance(result, str) and result \
                and token.info.get("acted"):
            token.note = (result, result)  # it was done before the stop: say so
        return result
    except SpokenError as exc:
        return str(exc)
    except Exception as exc:  # never let one skill crash the assistant
        from jarvis import stop_listener

        if isinstance(exc, stop_listener.Aborted):  # "Hey Jarvis, ruk" / Ctrl+Alt+J during a long action
            return "Theek hai, ruk gaya." if persona.hinglish() else "Okay, stopped."
        from jarvis import http

        if http.is_request_error(exc):
            log.warning(f"[{sk.name}] network error: {exc}")
            return persona.line("network_error")
        log.exception("Skill %s crashed", sk.name)
        return persona.line("error")


NO_CARING = {"general", "memory", None}  # chat, greetings, the friend skills: the reply already cares


def _deliver(ctx, sk, result):
    ctx.last_skill = sk.name
    if isinstance(result, str) and result:
        if sk is not FALLBACK:  # fixed skill replies get the friend's openers; the AI already has the style
            from jarvis import language, mimicry

            result = persona.restyle(language.localize(result))
            if mimicry.mode(ctx) is not None and not sk.module.endswith(".mimicry"):
                result = mimicry.restyle(ctx, result)  # "cricket commentator ki tarah": the weather, commentated
        ctx.say(result)
        if sk is not FALLBACK:
            from jarvis import roast  # the answer first, then now and then one playful line ("Your hands were busy")

            line = roast.after_skill(ctx, sk, result) if mimicry.mode(ctx) is None else None
            if line:
                ctx.say(line)
    if sk is not FALLBACK and sk.category not in NO_CARING and result is not None:
        from jarvis import mood  # a task done while the user is low: the task first, then one caring line

        line = mood.caring_line(ctx, persona.hinglish())
        if line:
            ctx.say(line)
    return sk.name


def blocked(ctx, sk):
    """The message to say instead of running `sk`, when this context may not use it (the phone remote can't type
    into windows unless TELEGRAM_ALLOW_KEYBOARD is on), else None."""
    return (ctx.state.get("blocked_modules") or {}).get(sk.module)


def must_confirm(ctx, sk):
    """The phone remote confirms every risky action with buttons, even ones that don't ask on the laptop."""
    return bool(ctx.state.get("confirm_risky")) and (sk.risky or sk.name in ctx.state.get("confirm_skills", ())) \
        and not sk.confirms


def _try_skills(ctx, command):
    for sk in SKILLS:
        match = next((m for m in (p.search(command) for p in sk.patterns) if m), None)
        if match is None:
            continue
        refusal = blocked(ctx, sk)
        if refusal:
            ctx.say(refusal)
            return _deliver(ctx, sk, "")
        if must_confirm(ctx, sk):
            if not ctx.confirm(f"Do this on the laptop: {command}?"):
                ctx.say(persona.line("not_done"))
                return _deliver(ctx, sk, "")
        result = _run(ctx, sk, command, match)
        if result is not None:
            return _deliver(ctx, sk, result)
    return None


# fn(event, ctx, value) for each top-level turn: ("begin", ctx, command), then ("end", ctx, skill name or None).
# The chat window uses them to show spoken turns too. Empty unless something registers.
TURN_HOOKS: list[Callable] = []


def _hooks(event, ctx, value):
    for fn in list(TURN_HOOKS):
        try:
            fn(event, ctx, value)
        except Exception:  # the chat window must never break a turn
            log.exception("turn hook failed")


def handle(ctx, command):
    """Route one command. Returns the name of the skill that handled it.

    A new command (typed or spoken) stops the one that's still running in this conversation (jarvis.turns)."""
    return turn(ctx, command, _handle)


def turn(ctx, command, run):
    """One turn: run(ctx, command) with the turn's bookkeeping around it (its cancellation token, Jarvis's emotion
    fading, may-this-reply-roast, the turn hooks). handle() routes; the chat window's file answers use it too.
    A turn that's still running is stopped first and gets a moment to wind down. None if this one was stopped."""
    from jarvis import priority

    control = turns.control(ctx.state)
    outer = turns.current()
    if outer is not None and outer.control is control:  # a skill routes another command (a correction, an offer)
        return run(ctx, command)
    token = turns.take_reserved() or control.open()
    with turns.using(token):
        try:
            if token.previous is not None:
                control.wait_for_previous(token)
                _speak_again(ctx.voice)
            elif getattr(ctx.voice, "_hushed", False):  # stopping an earlier reply silenced the voice: not this one
                ctx.voice._hushed = False
            token.on_cancel(lambda: _silence(ctx.voice))
            with priority.ahead():  # you're waiting for this: ahead of builds and browsers on a busy PC
                return _top_level(ctx, command, run, token)
        finally:
            token.end()


def _silence(voice):
    """The turn was stopped: stop talking, and stop listening for an answer to a question."""
    stop = getattr(voice, "stop_speaking", None)
    if stop is not None:
        stop()
    if hasattr(voice, "reply_cut"):  # the real voice: remember only what the user heard of it
        voice.interrupted = True


def _speak_again(voice):
    if getattr(voice, "_hushed", False):
        voice._hushed = False
    if getattr(voice, "interrupted", False) is True:
        voice.interrupted = False


def _top_level(ctx, command, run, token):
    from jarvis import emotion, roast

    result = None
    emotion.new_turn(ctx)  # Jarvis's own emotion fades a step with each thing the user says
    roast.start_turn(ctx, command)  # may this reply end with a roast? (now and then, never twice in a row)
    _hooks("begin", ctx, command)
    try:
        token.check()
        result = run(ctx, command)
        return result
    except turns.Cancelled:
        token.stopped = True
        if token.info.get("said"):  # "aur batao" still knows what this was about
            remember_turn(ctx, command, token.skill or "stopped")
        return None
    finally:
        roast.end_turn(ctx)
        if token.stopped and token.note is not None:
            _say_what_was_done(ctx, token)
        _hooks("end", ctx, result or (token.skill if token.stopped else None))


def _say_what_was_done(ctx, token):
    """"Message bhej diya tha, uske baad roka.": an action was carried out before (or while) the user stopped it."""
    text = turns.note_text(token.note, persona.hinglish())
    log.info("[turn] %s", text)
    try:
        _speak_again(ctx.voice)
        ctx.voice.speak(text, wait=False)
    except Exception:
        log.exception("couldn't say what was done")


def _handle(ctx, command):
    from jarvis import translit

    original = re.sub(r"\s+", " ", (command or "").replace("﻿", "").strip())
    command = original.lower()
    if not command:
        return None
    ctx.state["original"] = original  # with capitals, for "type ..." (skills get the lower-case command)
    ctx.state["heard"] = command  # what was actually said (skills reached via the AI get an English command)
    from jarvis import roast_battle

    move = roast_battle.intercept(ctx, command)  # their line in a roast battle, or "bas, hurt ho gaya" after a roast
    if move:
        return move
    if translit.has_devanagari(command):
        # Hindi mode: try the English rewrite first; chat that isn't a command reaches the AI unchanged
        rewritten = translit.normalize_command(command)
        if rewritten != command:
            log.info(f"(understood as: {rewritten})")
            handled = _try_skills(ctx, rewritten)
            if handled:
                return handled
    ctx.state.pop("last_said", None)
    ctx.state.pop("understood", None)
    offer = ctx.state.pop("offer", None)  # "can't order pizza, Google pe dhoondh doon?" -> "haan"
    if offer and is_yes(command):
        log.info(f"(offer accepted: {offer})")
        return handle(ctx, offer)
    if offer and NO.search(command):
        ctx.say(persona.line("never_mind"))
        remember_turn(ctx, command, "offer")
        return "offer"
    from jarvis import learning

    corrected = learning.handle_correction(ctx, command)  # "nahi, mera matlab tha X" right after an action
    if corrected:
        return corrected
    from jarvis import emotion

    reacted = emotion.react(ctx, command)  # praise, a scolding, a taunt, "sorry yaar", "do you really feel?"
    if reacted:
        if reacted in ("reaction", "feelings"):  # else the task in it was routed (and remembered) on its own
            remember_turn(ctx, command, reacted)
            learning.observe(ctx, ctx.state.get("heard") or command, reacted)
        return reacted
    command = learning.shortcut(command) or command  # a phrase you corrected before
    command = learning.apply_aliases(command)  # your words: "mummy" -> the contact you meant
    command = app_context(ctx, command)  # "now search X" right after opening WhatsApp -> WhatsApp
    handled = _try_skills(ctx, command)
    if not handled and FALLBACK is not None:
        from jarvis import intent

        if ctx.state.get("rich") and FALLBACK.name == "ai":
            from jarvis.skills import ai

            if ai.RICH_DIRECT.search(command):  # typed "write python code for ...": the chat AI, shown as Markdown
                handled = _deliver(ctx, FALLBACK, _run(ctx, FALLBACK, command, None) or "")
        handled = handled or intent.resolve(ctx, command)  # natural language -> a registered skill, or a direct AI answer
        if not handled:
            result = _run(ctx, FALLBACK, command, None)
            handled = _deliver(ctx, FALLBACK, result or "")
    if handled:
        if handled in ("open", "switch window", "open app"):  # "open whatsapp": follow-ups now go to WhatsApp
            for app in APP_FOLLOWUPS:
                if app in command.replace(" ", ""):
                    set_active_app(ctx, app)
        remember_turn(ctx, command, handled)
        learning.observe(ctx, ctx.state.get("heard") or command, handled)
        nudge = persona.late_night_nudge(ctx.state) if persona.is_friend() and handled != "exit" else None
        if nudge:
            ctx.say(nudge)
        return handled
    ctx.say(persona.line("dont_know"))
    return None


MAX_TURNS_REMEMBERED = 3


# ---------------------------------------------------------------- the app in use
ACTIVE_APP_SECONDS = 180      # "open whatsapp", then follow-ups for 3 minutes (or while it's the front window)
APP_FOLLOWUPS: dict = {}      # app name -> fn(command) returning a rewritten command for that app, or None


def app_followup(app):
    """Register fn(command) -> command for ambiguous follow-ups while `app` is in use (e.g. WhatsApp's searches)."""
    def decorator(fn):
        APP_FOLLOWUPS[app] = fn
        return fn

    return decorator


def set_active_app(ctx, app):
    import time

    ctx.state["active_app"] = (app, time.monotonic())


def foreground_app():
    """The registered app whose window is in front, if any (WhatsApp's title is "WhatsApp" / "(3) WhatsApp")."""
    import re as _re

    try:
        from jarvis import desktop

        window = desktop.active_window()
    except Exception:
        return None
    if window is None:
        return None
    for app in APP_FOLLOWUPS:
        if app in (window.exe or "").lower() or _re.fullmatch(rf"(?:\(\d+\)\s*)?{app}", (window.title or "").lower()):
            return app
    return None


def active_app(ctx):
    import time

    front = foreground_app()
    if front:
        return front
    app, since = ctx.state.get("active_app") or (None, 0)
    return app if app and time.monotonic() - since < ACTIVE_APP_SECONDS else None


def app_context(ctx, command):
    """Rewrite an ambiguous follow-up for the app in use ("now search Riya" -> "search riya on whatsapp")."""
    app = active_app(ctx)
    rewrite = APP_FOLLOWUPS.get(app)
    if rewrite is None:
        return command
    new = rewrite(command)
    if new and new != command:
        log.info("(%s is in use: understood as: %s)", app, new)
        ctx.state["understood"] = new
        return new
    return command


def remember_turn(ctx, command, skill_name):
    """Keep the last 3 turns so the AI can resolve follow-ups ("what about Noida?", "and tomorrow?")."""
    if ctx.state.get("last_said"):
        ctx.state["last_answer"] = ctx.state["last_said"]  # "copy that" copies it in full
    turns = ctx.state.setdefault("turns", [])
    turns.append({"you": command, "understood": ctx.state.get("understood") or command, "skill": skill_name,
                  "jarvis": (ctx.state.get("last_said") or "")[:200]})
    del turns[:-MAX_TURNS_REMEMBERED]
