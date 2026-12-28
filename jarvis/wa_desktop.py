"""WhatsApp Desktop through UI Automation: search a chat by name, type into the message box, send, read, call.

The Windows app is WhatsApp Web inside WebView2, so its controls carry the web page's accessible names ("Search
or start a new chat", "Type a message", "Voice call") and CSS classes ("message-in" / "message-out"). Every element
is found through UIA before Jarvis touches it; when an expected element isn't there, LayoutUnknown is raised and the
skill stops instead of typing blindly. Nothing here presses Enter on its own: the skill confirms first.
"""
import logging
import re
import sys
import time
from dataclasses import dataclass

from jarvis import turns, uia

log = logging.getLogger(__name__)

SEARCH = re.compile(r"^(?:search or start (?:a )?new chat|search input textbox|search)$", re.I)
# a side panel's own search (New chat: "Search name, number or @username"): never the chat search
PANEL_SEARCH = re.compile(r"^(?:search (?:name|contacts|people|groups|communities|settings)\b|secret code$)", re.I)
SELF = re.compile(r"\(you\)|message yourself", re.I)
NEW_CHAT = re.compile(r"^new chat$", re.I)
SECRET_CODE = re.compile(r"^(?:secret code|enter your secret code)$", re.I)  # a locked chat's prompt (seen live)
CANCEL = re.compile(r"^cancel$", re.I)
UNREAD = re.compile(r"^\d+\s+unread messages?\s+", re.I)
COMPOSER = re.compile(r"^(?:type a message|type to .+|message input|write a message)", re.I)
RESULTS = re.compile(r"^(?:chat list|search results\.?|chats)$", re.I)
HEADER = re.compile(r"^(?:contact info|group info|chat info)\s+(.+)$", re.I)
VOICE_CALL = re.compile(r"^(?:voice call|audio call|start (?:a )?voice call)$", re.I)
VIDEO_CALL = re.compile(r"^(?:video call|start (?:a )?video call)$", re.I)
LOGGED_OUT = re.compile(r"^(?:log in|link with phone number|scan (?:the )?qr code.*|welcome to whatsapp.*)$", re.I)
STATUS = re.compile(r"^\s*(?:delivered|read|sent|pending|played|seen)\s*$", re.I)
TRAILING_STATUS = re.compile(r"\d\s*(?:am|pm)?\s+(?:delivered|read|sent|pending|seen)\s*$", re.I)  # "12:48 pm Delivered"
SENDER = re.compile(r"^(.+?):\s*$")
HEADERS = {"chats", "contacts", "messages", "groups", "contacts on whatsapp", "not in your contacts", "archived",
           "frequently contacted", "chat list", "search results."}
WEEKDAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
TIME = re.compile(rf"^(?:\d{{1,2}}[:.]\d{{2}}\s*(?:am|pm)?|yesterday|today|{WEEKDAY}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}})$", re.I)
TRAILING_TIME = re.compile(rf"\s+(?:\d{{1,2}}[:.]\d{{2}}\s*(?:am|pm)?|yesterday|today|{WEEKDAY}|\d{{1,2}}/\d{{1,2}}/\d{{2,4}})$",
                           re.I)
LOAD_SECONDS = 15
COLD_SECONDS = 90      # started or woken from the tray: its page can take a minute or more to load (seen live: 98 s)
RESULT_SECONDS = 4.0   # how long search results may take to appear
OPEN_SECONDS = 4.0     # how long a chat may take to open
NUMBER_OPEN_SECONDS = 30.0  # whatsapp://send?phone= took 11 s live, and over 15 s just after a wake from the tray


class WhatsAppError(Exception):
    """Base class: the message is safe to speak."""


class NotInstalled(WhatsAppError):
    pass


class NotLoggedIn(WhatsAppError):
    pass


class LayoutUnknown(WhatsAppError):
    pass


class Locked(WhatsAppError):
    """The chat is a locked chat: WhatsApp asks for its secret code, which Jarvis never types."""


class Busy(WhatsAppError):
    """WhatsApp lost the front, or another chat is open (someone is using the laptop): stopped, nothing sent."""


def _start_app():
    import os

    os.startfile("whatsapp:")


def _open_uri(uri):
    import os

    os.startfile(uri)


def paste(text):
    """Ctrl+V the text, then put the clipboard back as it was (text, images, files)."""
    from jarvis import desktop

    saved = desktop.save_clipboard()
    try:
        desktop.set_clipboard(text)
        uia.press("ctrl+v")
        time.sleep(0.3)  # the web box reads the clipboard after the keystroke
    finally:
        try:
            desktop.restore_clipboard(saved)
        except Exception as exc:
            log.info("[whatsapp] couldn't put your clipboard back: %s", exc)


def _show_hidden():
    """Closing WhatsApp with X only hides it in the tray, and "whatsapp:" doesn't bring it back: show its own
    hidden main window ("WhatsApp", a WinUI window of WhatsApp.Root.exe). True if one was shown."""
    if sys.platform != "win32":
        return False
    try:
        import win32con
        import win32gui
        import win32process

        from jarvis import desktop
    except ImportError:
        return False
    found = []

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) or not re.fullmatch(APP_TITLE, win32gui.GetWindowText(hwnd) or "", re.I):
            return True
        if win32gui.GetClassName(hwnd) != "WinUIDesktopWin32WindowClass":
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if (desktop._process_name(pid) or "").lower() in APP_EXES:
            found.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(visit, None)
    except Exception as exc:  # pywin32 can raise at the end of the walk; what was found still counts
        log.info("[whatsapp] looking for a hidden WhatsApp window: %s", exc)
    shown = False
    for hwnd in found:
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            shown = True
        except Exception as exc:
            log.info("[whatsapp] couldn't show the hidden window: %s", exc)
    if shown:
        log.info("[whatsapp] WhatsApp was hidden in the tray; showing its window")
    return shown


def _window_up():
    """True if WhatsApp has a visible main window."""
    import win32gui
    import win32process

    from jarvis import desktop

    found = []

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and re.fullmatch(APP_TITLE, win32gui.GetWindowText(hwnd) or "", re.I):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if (desktop._process_name(pid) or "").lower() in APP_EXES:
                found.append(hwnd)
        return bool(not found)

    try:
        win32gui.EnumWindows(visit, None)
    except Exception:  # pywin32 raises when the callback stops the walk early
        pass
    return bool(found)


def _running():
    import psutil

    for proc in psutil.process_iter(["name"]):
        if (proc.info.get("name") or "").lower() in APP_EXES:
            return True
    return False


def reopen_if_lost(launch, within=10.0, poll=0.5, first=1.5):
    """WhatsApp quits (instead of hiding) when it's closed with WM_CLOSE, and a "whatsapp:" launch that lands while
    the old instance is still shutting down is swallowed: nothing opens. "Close whatsapp" then "open whatsapp" a
    second later hit that. Watch in the background; if no window came up and the process is gone, launch again."""
    if sys.platform != "win32":
        return None
    import threading

    def watch():
        end = time.monotonic() + within
        turns.sleep(first)  # a cold start may not have its process yet
        while time.monotonic() < end:
            try:
                if _window_up():
                    return
                if not _running():
                    log.info("[whatsapp] the launch was lost while the old WhatsApp was closing; launching it again")
                    launch()
                    return
            except Exception as exc:
                log.debug("[whatsapp] couldn't check the launch: %s", exc)
                return
            turns.sleep(poll)

    thread = threading.Thread(target=watch, name="whatsapp-reopen", daemon=True)
    thread.start()
    return thread


def _name(wrapper):
    return (wrapper.element_info.name or "").replace("\n", " ").strip()


def _row_name(row):
    return (row.name or "").replace("\n", " ").strip()


def _first(scope, kind, pattern):
    found = uia.find(scope, kind=kind, name=pattern)
    return found[0] if found else None


class _Step:
    """Times one step: '[whatsapp] typed the name (0.41 s)' in the log, and in the --timing report."""

    def __init__(self, label):
        self.label = label

    def __enter__(self):
        self.started = time.perf_counter()
        return self

    def __exit__(self, *exc):
        from jarvis import timing

        seconds = time.perf_counter() - self.started
        timing.add(f"wa:{self.label}", seconds)
        log.log(logging.INFO if timing.ENABLED else logging.DEBUG, "[whatsapp] %s (%.2f s)", self.label, seconds)
        return False


def step(label):
    return _Step(label)


def web_document(window):
    """WhatsApp's web page inside the window (UIA id RootWebArea). Searching inside it takes milliseconds; the
    whole window holds the page twice and takes seconds. Falls back to the window itself (and in tests)."""
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_defines import IUIA
        from pywinauto.uia_element_info import UIAElementInfo

        iuia = IUIA()
        condition = iuia.iuia.CreatePropertyCondition(iuia.UIA_dll.UIA_AutomationIdPropertyId, "RootWebArea")
        element = window.element_info.element.FindFirst(iuia.tree_scope["descendants"], condition)
        return UIAWrapper(UIAElementInfo(element)) if element else window
    except Exception:
        return window


def row_title(row):
    """'Riya Didi 👻' from a chat-list row: its name is title + time + last message, and an inner item holds
    title + time, so the title is that inner name without the trailing time."""
    whole = _name(row)
    inner = [n for n in (_name(d) for d in uia.find(row, kind="DataItem")) if n and n != whole]
    title = inner[0] if inner else whole
    return UNREAD.sub("", TRAILING_TIME.sub("", title)).strip()


def squash(text):
    return re.sub(r"[^\w]+", "", (text or "").lower())


def digits(text):
    return re.sub(r"\D", "", text or "")


def shows(message, bubble):
    """Is this chat bubble the message (WhatsApp adds the time and ticks after the text)?"""
    return bool(squash(message)) and squash(bubble).startswith(squash(message))


@dataclass
class Target:
    """The chat Jarvis means to be in. Clicks, pastes and Enter happen only while the open chat matches it."""
    title: str = ""    # the chat-list title that was clicked ("Riya Didi 👻", "@riya (You)")
    number: str = ""   # digits, when opened through whatsapp://send?phone=
    name: str = ""     # the name Jarvis knows them by ("mom"), for the number path
    me: bool = False   # your own chat

    def matches(self, header, composer):
        """header: the chat title ("Riya Didi 👻"); composer: the message box's name ("Type a message to +91 ...")."""
        if self.me and (SELF.search(header) or SELF.search(composer)):
            return True
        shown = squash(SELF.sub("", header))
        if self.title and shown and shown == squash(SELF.sub("", self.title)):
            return True
        if self.number and len(self.number) >= 10 and self.number[-10:] in digits(f"{header} {composer}"):
            return True
        wanted = squash(self.name)
        return bool(self.number and wanted and shown and (wanted == shown or (len(wanted) >= 3 and wanted in shown)))


class Session:
    """One WhatsApp Desktop window, ready to use (logged in, layout recognised)."""

    def __init__(self, window):
        self.window = window
        self.doc = web_document(window)
        self._rows = []
        self.target = None

    # ------------------------------------------------------------ elements
    def _edits(self):
        return uia.find(self.doc, kind="Edit")

    def _search_box(self):
        """The chat search box: named "Search or start a new chat" until something is typed, then unnamed; it is
        the Edit that is neither the message box nor a side panel's search."""
        edits = [e for e in self._edits() if not PANEL_SEARCH.match(_name(e))]
        box = next((e for e in edits if SEARCH.match(_name(e))), None) or \
            next((e for e in edits if not COMPOSER.match(_name(e))), None)
        if box is None:
            raise LayoutUnknown("I couldn't find WhatsApp's search box, so I stopped instead of typing blindly.")
        return box

    def locked_prompt(self):
        """WhatsApp's "Enter your secret code" dialog (a locked chat) is open."""
        return any(SECRET_CODE.match(_name(e)) for e in self._edits())

    def cancel_locked_prompt(self):
        """Close the secret code dialog with its Cancel button (never typing anything into it)."""
        button = _first(self.doc, "Button", CANCEL)
        if button is not None:
            uia.click(button)  # UIA Invoke: no keys, no mouse
        else:
            self._guard(chat=False, what="closing the secret code dialog")
            uia.press("esc")
        turns.sleep(0.4)

    def close_panels(self):
        """Close a side panel (New chat...) or the secret code dialog left open: at most twice."""
        if self.locked_prompt():
            self.cancel_locked_prompt()
        for _ in range(2):
            if not any(PANEL_SEARCH.match(_name(e)) for e in self._edits()):
                return
            self._guard(chat=False, what="closing a panel")
            uia.press("esc")
            turns.sleep(0.4)

    def _composer_or_none(self):
        return next((e for e in self._edits() if COMPOSER.match(_name(e))), None)

    def _composer(self):
        box = self._composer_or_none()
        if box is None:
            raise LayoutUnknown("I couldn't find WhatsApp's message box, so I stopped instead of typing blindly.")
        return box

    # ------------------------------------------------------------ the focus lock
    def in_target_chat(self):
        if self.target is None:
            return False
        box = self._composer_or_none()
        return box is not None and self.target.matches(self.chat_name(), _name(box))

    def _guard(self, chat=True, what="continuing"):
        """Before every click, paste and Enter: WhatsApp is the front window and (chat=True) the open chat is the
        intended one. If not, bring WhatsApp back once; if it still isn't right, raise Busy: never act blind."""
        for attempt in range(2):
            front = uia.is_foreground(self.window)
            right = not chat or self.in_target_chat()
            if front and right:
                return
            problem = "another window is in front" if not front else f"the open chat is {self.chat_name()!r}"
            log.info("[whatsapp] before %s: %s%s", what, problem, "; bringing WhatsApp back" if not attempt else "")
            if attempt == 0:
                uia.bring_to_front(self.window)
                turns.sleep(0.3)
        raise Busy(f"WhatsApp wasn't in front with the right chat before {what}, so I stopped.")

    # ------------------------------------------------------------ search and open
    def search(self, name):
        """Type the name into the chat search box; return the result titles, best first.
        The box's text is read back: if it isn't exactly the name, nothing else happens (no typing blindly)."""
        with step("focus WhatsApp"):
            self._guard(chat=False, what="searching")
            self.close_panels()
        for attempt in range(2):
            with step("click the search box"):
                box = self._search_box()
                self._guard(chat=False, what="clicking the search box")
                uia.click_real(box)
            with step("type the name"):
                self._guard(chat=False, what="typing the name")
                uia.press("ctrl+a")
                uia.press("backspace")
                uia.type_text(name)
            typed, deadline = "", time.monotonic() + 1.5
            while time.monotonic() < deadline:  # the web box catches up a few characters after the keystrokes
                typed = uia._value(box).strip()
                if squash(typed) == squash(name):
                    break
                turns.sleep(0.1)
            if squash(typed) == squash(name):
                break
            log.info("[whatsapp] the search box shows %r, not %r; trying again", typed, name)
            self.close_panels()  # e.g. the locked chats' "Secret code" box took the keys
        else:
            raise LayoutUnknown("WhatsApp's search box didn't take the name, so I stopped.")
        with step("wait for results"):
            self._rows = self._wait_for_rows(name)
        return [title for title, _ in self._rows]

    def _wait_for_rows(self, name):
        """Results as soon as one matches the name; otherwise once the list stops changing (or nothing came)."""
        deadline, rows, last = time.monotonic() + RESULT_SECONDS, [], None
        wanted = squash(name)
        turns.sleep(0.3)
        while time.monotonic() < deadline:
            rows = self._result_rows()
            titles = [t for t, _ in rows]
            if any(wanted and wanted in squash(t) for t in titles):
                break
            if titles and titles == last:
                break
            last = titles
            turns.sleep(0.3)
        return rows

    def _result_rows(self):
        rows, seen = [], set()
        for grid in uia.find(self.doc, name=RESULTS):
            if grid.element_info.control_type not in ("DataGrid", "List", "Grid", "Group", "Table"):
                continue
            for row in grid.children():
                if row.element_info.control_type not in ("DataItem", "ListItem"):
                    continue
                title = row_title(row)
                if title and title.lower() not in HEADERS and title not in seen:
                    seen.add(title)
                    rows.append((title, row))
        return rows

    def _wait_for_chat(self, seconds=OPEN_SECONDS):
        """Until the intended chat is the open one (its header, not just any message box: the previous chat's box
        is still there while the new one opens)."""
        deadline = time.monotonic() + seconds
        while not self.in_target_chat():
            if self.locked_prompt():
                self.cancel_locked_prompt()
                raise Locked("That chat is locked with a secret code, so I didn't open it. I never type secret codes.")
            if time.monotonic() >= deadline:
                shown = self.chat_name()
                raise LayoutUnknown(f"WhatsApp shows the chat {shown!r}, not the one I meant, so I stopped."
                                    if shown else "The chat didn't open, so I stopped.")
            turns.sleep(0.2)

    def open(self, index):
        """Open a search result (a real click: grid rows don't open through UIA's Invoke). Returns the chat name."""
        title, row = self._rows[index]
        self.target = Target(title=title, me=bool(SELF.search(title)))
        with step("open the chat"):
            self._guard(chat=False, what="opening the chat")
            uia.click_real(row)
            self._wait_for_chat()
        return self.chat_name() or title

    def open_number(self, number, name=""):
        """Open the chat with this number through whatsapp://send?phone= (no search). Returns the chat name."""
        self.target = Target(number=digits(number), name=name)
        with step("open the chat by number"):
            if not self.in_target_chat():
                _open_uri(f"whatsapp://send?phone={digits(number)}")
                self._wait_for_chat(NUMBER_OPEN_SECONDS)
        return self.chat_name() or name

    def open_self(self):
        """Open your own chat ("<name> (You)"). Returns the chat name.

        WhatsApp 2.26: searching "you" lists exactly that chat (seen live; New chat there is a number dial pad)."""
        for query in ("you", "message yourself"):
            self.search(query)
            mine = [i for i, (title, row) in enumerate(self._rows) if SELF.search(title) or SELF.search(_name(row))]
            if mine:
                self.open(mine[0])
                self.target.me = True
                return self.chat_name() or "you"
        raise LayoutUnknown("I couldn't find your own '(You)' chat, so I stopped.")

    def chat_name(self):
        """The open chat's title, from the header ("Contact info Riya Didi") or the message box's name."""
        header = next((m.group(1) for m in (HEADER.match(_name(b)) for b in uia.find(self.doc, kind="Button")) if m),
                      None)
        if header:
            return header.strip()
        box = self._composer_or_none()
        match = re.match(r"type (?:a message )?to (.+)", _name(box) if box else "", re.I)
        return match.group(1).strip() if match else ""

    def number(self):
        """The open chat's phone number (digits), when WhatsApp shows it ("Type a message to +91 98765 43210")."""
        box = self._composer_or_none()
        found = digits(re.sub(r"^.*?\bto\b", "", _name(box), flags=re.I)) if box is not None else ""
        return found if 10 <= len(found) <= 15 else None

    # ------------------------------------------------------------ the message box
    def paste_message(self, text):
        """Put the text in the open chat's message box: clipboard + Ctrl+V (your clipboard is put back after)."""
        with step("paste the message"):
            box = self._composer()
            self._guard(what="clicking the message box")
            uia.click_real(box)
            if self.draft():
                log.info("[whatsapp] the message box wasn't empty; clearing it first")
                self._guard(what="clearing the message box")
                uia.press("ctrl+a")
                uia.press("backspace")
            self._guard(what="pasting the message")
            paste(text)

    def draft(self):
        """What the message box holds now ("" if it can't be read)."""
        box = self._composer()
        value = uia._value(box).strip()  # an empty box reports a lone newline
        if value:
            return value
        pieces = [_name(t) for t in uia.find(box, kind="Text")]
        return " ".join(p for p in pieces if p)

    def clear_draft(self):
        """Empty the message box. True if it is empty afterwards."""
        with step("clear the message box"):
            self._guard(what="clearing the message box")
            uia.click_real(self._composer())
            self._guard(what="clearing the message box")
            uia.press("ctrl+a")
            uia.press("backspace")
            turns.sleep(0.2)
            return not self.draft()

    def send(self):
        """Press Enter in the message box (only after the user said yes, and only in the intended chat)."""
        with step("press Enter"):
            self._guard(what="clicking the message box")
            uia.click_real(self._composer())
            self._guard(what="pressing Enter")
            uia.press("enter")

    def sent_ok(self, text, any_direction=False, seconds=4.0):
        """Did the message arrive in THIS chat: is the last outgoing message (any message, in your own chat, which
        has no ticks) the text? Returns (True, None) or (False, what was wrong)."""
        with step("verify the message"):
            deadline = time.monotonic() + seconds
            while True:
                if not self.in_target_chat():
                    return False, "wrong chat"
                mine = [t for d, t in self.messages() if any_direction or d == "out"]
                last = mine[-1] if mine else None
                if last is not None and shows(text, last):
                    return True, None
                if time.monotonic() >= deadline:
                    return False, "not the last message" if last is not None else "no message"
                turns.sleep(0.3)

    # ------------------------------------------------------------ reading and calling
    def messages(self, limit=15):
        """The open chat's visible messages, oldest first: [("in" | "out", text)].

        Only what lies between the chat's header and its message box (never the chat list). Each message is a row
        (DataItem). The first of a run carries a sender label ("You:" / "Riya:"); outgoing ones carry a status
        ("Delivered", "Read"; live, inside a button "12:48 pm Delivered"). Text is its Text / ListItem / Hyperlink names."""
        found, current, direction = [], None, None
        elements = uia.rows(self.doc)  # one cached call: reading each element live took minutes on a long chat
        start = next((i for i, e in enumerate(elements)
                      if e.kind == "Button" and HEADER.match(_row_name(e))), -1)

        def close():
            if current is not None and current["text"]:
                found.append((current["dir"] or direction or "in", " ".join(current["text"]).strip()))

        for element in elements[start + 1:]:
            kind, name = element.kind, _row_name(element)
            if kind == "Edit" and COMPOSER.match(name):
                break
            if kind == "DataItem":
                close()
                current = {"dir": None, "text": []}
                continue
            if current is None:
                continue
            sender = SENDER.match(name) if kind == "Group" else None
            if sender:
                direction = "out" if sender.group(1).lower() == "you" else "in"
                current["dir"] = direction
            elif STATUS.match(name) or (kind in ("Group", "Button") and TRAILING_STATUS.search(name)):
                current["dir"] = "out"
            elif kind in ("Text", "ListItem", "Hyperlink") and name and not TIME.match(name):  # a link alone is a Hyperlink
                current["text"].append(name)
        close()
        return found[-limit:]

    def call(self, video=False):
        button = _first(self.doc, "Button", VIDEO_CALL if video else VOICE_CALL)
        if button is None:
            raise LayoutUnknown("I couldn't find the call button in this chat, so I didn't press anything.")
        with step("press the call button"):
            self._guard(what="pressing the call button")
            uia.click(button)


# WhatsApp Desktop itself, never a window that merely mentions WhatsApp in its title (WhatsApp Web in Chrome,
# "WhatsApp Image ..." in Photos): its process, or the exact title "WhatsApp" / "(21) WhatsApp".
APP_EXES = ("whatsapp.root.exe", "whatsapp.exe")
APP_TITLE = r"(?:\(\d+\)\s*)?WhatsApp"


def find_app_window(timeout=0.0):
    return uia.find_window(exe=APP_EXES, title_re=APP_TITLE, timeout=timeout)


def is_installed():
    if sys.platform != "win32":
        return False
    from jarvis.skills import whatsapp

    return whatsapp.whatsapp_installed()


def open_session(timeout=LOAD_SECONDS):
    """Open (or focus) WhatsApp Desktop and wait until it's usable. Raises a WhatsAppError with a spoken reason."""
    if not is_installed():
        raise NotInstalled("WhatsApp Desktop isn't installed, so I can't search your chats.")
    load = timeout
    with step("find the window"):
        try:
            window = find_app_window()
            if window is None and _show_hidden():  # closed to the tray
                window, load = find_app_window(timeout=3), max(timeout, COLD_SECONDS)
            if window is None:
                _start_app()
                window, load = find_app_window(timeout=timeout), max(timeout, COLD_SECONDS)
        except uia.UIAError as exc:
            raise LayoutUnknown(f"I can't read WhatsApp's window ({exc}).") from exc
    if window is None:
        raise LayoutUnknown("WhatsApp didn't open in time.")
    uia.focus(window)
    with step("wait for the page"):
        deadline = time.monotonic() + load
        while True:
            doc = web_document(window)
            if uia.find(doc, kind="Edit"):
                return Session(window)
            if uia.find(doc, name=LOGGED_OUT):
                raise NotLoggedIn("WhatsApp Desktop isn't logged in on this laptop. Link it with your phone first.")
            if time.monotonic() >= deadline:
                log.info("[whatsapp] layout not recognised:\n%s", uia.as_text(uia.snapshot(doc, limit=60)))
                raise LayoutUnknown("I don't recognise WhatsApp's layout, so I stopped instead of typing blindly.")
            turns.sleep(1.0)


# ---------------------------------------------------------------- layout dump (for fixing selectors)
LABEL_TYPES = {"Button", "Edit", "MenuItem", "TabItem", "Hyperlink", "CheckBox", "RadioButton", "ComboBox",
               "Window", "Document", "Pane", "ToolBar", "Menu", "SplitButton"}


ROW_TYPES = {"DataItem", "ListItem", "DataGrid", "List", "TreeItem"}
NAMED_LABEL = re.compile(r"^(contact info|group info|type a message to|type to|search results for)\s+.+$", re.I)


def safe_label(kind, name, in_row=False):
    """A control's name as the dump shows it: UI labels only ("New chat", "Contact info <name>"), never message
    text, chat names, previews or numbers."""
    name = (name or "").replace("\n", " ").strip()
    if not name:
        return '""' if kind in LABEL_TYPES else ""
    if kind not in LABEL_TYPES or in_row:  # text, and anything inside a chat row or message bubble
        return f"<text, {len(name)} chars>"
    named = NAMED_LABEL.match(name)
    if named:
        return f'"{named.group(1)} <name>"'
    if len(name) > 40 or re.search(r"\d{3,}", name):  # a file name, a call log line, a phone number
        return f"<label, {len(name)} chars>"
    return '"' + re.sub(r"\d", "#", name) + '"'  # "Unread 21" -> "Unread ##"


def dump_layout(path, window=None, limit=2500):
    """Write the WhatsApp window's UIA tree to `path`: types, ids, classes, and names of UI labels only.

    Text, chat rows, message bubbles and anything inside them are written as <text, N chars>; names of people
    and numbers are masked (safe_label): no message content, chat previews or contacts."""
    from pathlib import Path

    window = window or find_app_window()
    window = web_document(window) if window is not None else None
    if window is None:
        raise LayoutUnknown("WhatsApp isn't open.")
    lines, count = [], 0

    def walk(wrapper, depth, in_row=False):
        nonlocal count
        if count >= limit:
            return
        info = wrapper.element_info
        kind = info.control_type or "?"
        shown = safe_label(kind, info.name, in_row)
        in_row = in_row or kind in ROW_TYPES
        classes = " ".join(c for c in (info.class_name or "").split() if not re.match(r"^x[0-9a-z]{4,}$", c))[:50]
        lines.append(f"{'  ' * depth}{kind} {shown} id={info.automation_id or ''} cls={classes}".rstrip())
        count += 1
        try:
            for child in wrapper.children():
                walk(child, depth + 1, in_row)
        except Exception as exc:
            lines.append(f"{'  ' * depth}  !! {exc}")

    walk(window, 0)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count


if __name__ == "__main__":  # python -m jarvis.wa_desktop --dump   (writes data/logs/whatsapp_uia.txt)
    import config

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    out = config.LOG_DIR / "whatsapp_uia.txt"
    print(f"{dump_layout(out, open_session().window)} elements -> {out}")  # starts WhatsApp if it's closed
