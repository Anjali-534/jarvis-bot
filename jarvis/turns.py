"""Turns that can be stopped: one cancellation token per turn, and a new turn that stops the old one.

Each conversation (a Context's state) has one Control. router.turn() opens a Token for every top-level turn:

    control = turns.control(ctx.state)
    token = control.open("web")      # cancels the turn that's running, if any
    with turns.using(token): ...     # this thread now works for that turn

Cancelling (Stop, Esc, Ctrl+Alt+J, "ruk", or a new message) wakes everything the turn waits for: the AI's HTTP
stream is closed, page downloads are cut off, speech stops. The turn's own thread notices at its next check() (every
ctx.say / ctx.ask, network call, wait, and step of a long action) and leaves by raising Cancelled.

Cancelled is a BaseException on purpose: skills catch Exception all over (to try the other AI, to skip a section), and
none of them may swallow a stop. `finally` and `with` blocks still run.

Actions that change something never stop half-way:

    with turns.finish("Message bhej diya tha", "The message had already been sent"):
        session.send()

Inside finish() nothing raises Cancelled. A stop that comes before it means the action never starts; one that comes
during it waits for the end, and then Jarvis says what was done ("Message bhej diya tha, uske baad roka.").
"""
import logging
import queue
import threading
import time
from contextlib import contextmanager

log = logging.getLogger(__name__)

WIND_DOWN = 1.0        # seconds a new turn waits for the one it stopped
ACTION_WAIT = 30.0     # seconds a new ACTION waits for an unfinished one (two must never drive the PC at once)
_local = threading.local()


class Cancelled(BaseException):
    """This turn was stopped."""


class Token:
    """One turn: is it cancelled, and what has to be shut down if it is."""

    def __init__(self, source="", control=None):
        self.source, self.control = source, control
        self.previous = None                # the turn this one replaced
        self.reason = ""                    # why it was cancelled
        self.skill = None                   # the skill that ran (or is running)
        self.note = None                    # (hinglish, english): what had been done when it was stopped
        self.stopped = False                # it was left early (raised Cancelled)
        self.info = {}                      # the chat window's own bookkeeping (turn id, reply ids)
        self._event, self.ended = threading.Event(), threading.Event()
        self._lock = threading.Lock()
        self._closers = {}
        self._finishing = 0

    # ------------------------------------------------------------ cancelling
    @property
    def cancelled(self):
        return self._event.is_set()

    @property
    def finishing(self):
        """An action that can't stop half-way is running right now."""
        return self._finishing > 0

    @property
    def live(self):
        return not self.ended.is_set()

    def cancel(self, reason="stop"):
        """Stop this turn. False if it had already been stopped or was over."""
        with self._lock:
            if self._event.is_set() or self.ended.is_set():
                return False
            self.reason = reason
            self._event.set()
            closers = list(self._closers.values())
        log.info("[turn] stopped (%s)%s", reason, ": finishing the action first" if self.finishing else "")
        for close in closers:
            _quietly(close)
        return True

    def on_cancel(self, close):
        """Call close() when this turn is cancelled (now, if it already was). Returns a function that forgets it."""
        with self._lock:
            now = self._event.is_set()
            key = object()
            if not now:
                self._closers[key] = close
        if now:
            _quietly(close)
        return lambda: self._closers.pop(key, None)

    def check(self):
        if self._event.is_set() and not self._finishing:
            raise Cancelled(self.reason)

    def end(self):
        self.ended.set()
        self._closers.clear()

    # ------------------------------------------------------------ actions that never stop half-way
    def begin_action(self):
        with self._lock:  # a stop is either before the action (it never starts) or after its start (it finishes)
            if self._event.is_set() and not self._finishing:
                raise Cancelled(self.reason)
            self._finishing += 1

    def end_action(self):
        with self._lock:
            self._finishing -= 1


def _quietly(fn):
    try:
        fn()
    except Exception:
        log.debug("[turn] couldn't shut something down", exc_info=True)


class Control:
    """The turns of one conversation: at most one runs, and the newest wins."""

    def __init__(self):
        self._lock = threading.Lock()
        self.current = None
        self._live = []

    def open(self, source=""):
        """A token for a new turn. Whatever is still running is cancelled."""
        token = Token(source, self)
        with self._lock:
            self._live = [t for t in self._live if t.live]
            old = [t for t in self._live if not t.cancelled]
            token.previous = self.current if self.current is not None and self.current.live else None
            self.current = token
            self._live.append(token)
        for t in old:
            t.cancel("a new request")
        return token

    def cancel(self, reason="stop"):
        """Stop the running turn. False if nothing was running."""
        token = self.running()
        return token.cancel(reason) if token is not None else False

    def running(self):
        """The current turn's token while it runs, else None."""
        token = self.current
        return token if token is not None and token.live else None

    def wait_for_previous(self, token, seconds=WIND_DOWN):
        """Give the turn this one replaced a moment to leave. True if it has."""
        previous, token.previous = token.previous, None
        if previous is None:
            return True
        done = previous.ended.wait(seconds)
        if not done:
            log.info("[turn] the last turn is still finishing (%s); starting anyway", previous.skill or "an action")
        return done

    def wait_for_actions(self, token, seconds=ACTION_WAIT):
        """Before an action: an earlier turn's half-done one (a message being sent) finishes first."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not any(t.finishing and t.live for t in list(self._live) if t is not token):
                return
            token.check()
            time.sleep(0.05)


def control(state):
    """The conversation's Control (made on first use)."""
    return state.setdefault("turn_control", Control())


# ---------------------------------------------------------------- the turn this thread works for
def current():
    return getattr(_local, "token", None)


@contextmanager
def using(token):
    before = current()
    _local.token = token
    try:
        yield token
    finally:
        _local.token = before


def reserve(token):
    """This thread's next router.turn() runs as `token` (opened earlier, when the message arrived)."""
    _local.reserved = token


def take_reserved():
    token = getattr(_local, "reserved", None)
    _local.reserved = None
    return token


def carry(fn):
    """fn for another thread, still working for this turn (its downloads are cut off with it)."""
    token = current()

    def run(*args, **kwargs):
        with using(token):
            return fn(*args, **kwargs)

    return run


def cancelled():
    """Should this turn stop now? (False while an action that can't stop half-way is running.)"""
    token = current()
    return token is not None and token.cancelled and not token.finishing


def check():
    """Raise Cancelled if this turn was stopped. Costs nothing: call it between steps."""
    token = current()
    if token is not None:
        token.check()


def sleep(seconds, step=0.1):
    """time.sleep that a stop cuts short."""
    if current() is None:
        time.sleep(seconds)
        return
    check()
    for _ in range(int(seconds / step)):
        time.sleep(step)
        check()
    rest = seconds % step
    if rest > 0.001:
        time.sleep(rest)
    check()


# ---------------------------------------------------------------- actions that change something
class Action:
    def __init__(self):
        self.done = True

    def not_done(self):
        """It turned out nothing was changed: nothing to report."""
        self.done = False


@contextmanager
def finish(hinglish, english):
    """An action that must not stop half-way, and how to say it was done if the turn is stopped after it started.
    Raises Cancelled at the start if the turn was already stopped: then it never begins."""
    token = current()
    action = Action()
    if token is None:
        yield action
        return
    token.begin_action()
    try:
        yield action
        if action.done:
            token.note = (hinglish, english)
            token.info["acted"] = True
    finally:
        token.end_action()


@contextmanager
def undoing(hinglish, english):
    """Clean up after a stop that came mid-way (a draft left in a message box): with it done, say this instead."""
    token = current()
    if token is None:
        yield
        return
    with token._lock:
        token._finishing += 1
    try:
        yield
        token.note = (hinglish, english, "undone")
    finally:
        token.end_action()


def note_text(note, hinglish):
    """'Message bhej diya tha, uske baad roka.'"""
    text = (note[0] if hinglish else note[1]).strip().rstrip(".")
    if len(note) > 2:
        return text + "."
    return text + (", uske baad roka." if hinglish else ". I stopped after that.")


# ---------------------------------------------------------------- waiting for something slow
def result(future, timeout):
    """future.result(timeout), but a stop doesn't wait for it."""
    end = time.monotonic() + timeout
    while True:
        check()
        left = end - time.monotonic()
        if future.done() or left <= 0:
            return future.result(timeout=0)
        try:
            return future.result(timeout=min(0.1, left))
        except TimeoutError:
            continue  # not ready yet (or its own TimeoutError: then it's done, and raised above)


def run(fn, late=None, name="turn-call"):
    """fn() (a blocking call that can't be interrupted), but a stop doesn't wait for it: it's left to finish on its
    own thread, and late(result) tidies up what it returns then."""
    token = current()
    if token is None or token.finishing:
        return fn()
    token.check()
    box, lock, done = {}, threading.Lock(), threading.Event()

    def work():
        try:
            with using(token):
                value = fn()
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            box["error"] = exc
        else:
            with lock:
                box["value"] = value
                left = box.get("left")
            if left and late is not None:
                _quietly(lambda: late(value))
        done.set()

    threading.Thread(target=work, name=name, daemon=True).start()
    forget = token.on_cancel(done.set)
    try:
        done.wait()
    finally:
        forget()
    if token.cancelled:
        with lock:
            box["left"] = True
            ready = "value" in box
        if ready and late is not None:
            _quietly(lambda: late(box["value"]))
        token.check()
    if "error" in box:
        raise box["error"]
    return box["value"]


_END = object()


def iterate(items):
    """Go through a blocking iterator (a network stream) so that a stop is noticed at once, not at the next item."""
    token = current()
    if token is None or token.finishing:
        yield from items
        return
    waiting = queue.Queue(maxsize=200)
    gone = threading.Event()

    def put(kind, value):
        while not gone.is_set():
            try:
                waiting.put((kind, value), timeout=0.5)
                return True
            except queue.Full:
                continue
        return False

    def pump():
        try:
            with using(token):
                for item in items:
                    if not put("item", item):
                        return
        except BaseException as exc:  # noqa: BLE001 - handed to the reader
            put("error", exc)
        else:
            put("end", None)

    threading.Thread(target=pump, name="turn-stream", daemon=True).start()

    def wake():
        try:
            waiting.put_nowait(("wake", None))
        except queue.Full:
            pass  # then the reader isn't waiting

    forget = token.on_cancel(wake)
    try:
        while True:
            kind, value = waiting.get()
            token.check()
            if kind == "item":
                yield value
            elif kind == "error":
                raise value
            elif kind == "end":
                return
    finally:
        gone.set()
        forget()
