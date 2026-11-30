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

from jarvis import uia

log = logging.getLogger(__name__)

SEARCH = re.compile(r"^(?:search or start (?:a )?new chat|search input textbox|search name or number|search)$", re.I)
COMPOSER = re.compile(r"^(?:type a message|type to .+|message input|write a message)", re.I)
RESULTS = re.compile(r"^(?:chat list|search results\.?|chats)$", re.I)
VOICE_CALL = re.compile(r"^(?:voice call|audio call|start (?:a )?voice call)$", re.I)
VIDEO_CALL = re.compile(r"^(?:video call|start (?:a )?video call)$", re.I)
LOGGED_OUT = re.compile(r"^(?:log in|link with phone number|scan (?:the )?qr code.*|welcome to whatsapp.*)$", re.I)
HEADERS = {"chats", "contacts", "messages", "groups", "contacts on whatsapp", "not in your contacts", "archived",
           "frequently contacted"}
TIME = re.compile(r"^(?:\d{1,2}[:.]\d{2}\s*(?:am|pm)?|yesterday|today|\d{1,2}/\d{1,2}/\d{2,4})$", re.I)
LOAD_SECONDS = 15


class WhatsAppError(Exception):
    """Base class: the message is safe to speak."""


class NotInstalled(WhatsAppError):
    pass


class NotLoggedIn(WhatsAppError):
    pass


class LayoutUnknown(WhatsAppError):
    pass


def _start_app():
    import os

    os.startfile("whatsapp:")


def _first(window, kind, pattern):
    found = uia.find(window, kind=kind, name=pattern)
    return found[0] if found else None


def _texts(wrapper):
    """Visible text pieces inside an element, without timestamps and status icons."""
    pieces = []
    try:
        for child in wrapper.descendants(control_type="Text"):
            name = (child.element_info.name or "").strip()
            if name and not TIME.match(name) and name not in pieces:
                pieces.append(name)
    except Exception:
        pass
    return pieces


class Session:
    """One WhatsApp Desktop window, ready to use (logged in, layout recognised)."""

    def __init__(self, window):
        self.window = window

    # ------------------------------------------------------------ elements
    def _search_box(self):
        box = _first(self.window, "Edit", SEARCH)
        if box is None:
            box = next((b for b in uia.find(self.window, kind="Button", name=SEARCH)), None)
        if box is None:
            raise LayoutUnknown("I couldn't find WhatsApp's search box, so I stopped instead of typing blindly.")
        return box

    def _composer(self):
        box = _first(self.window, "Edit", COMPOSER)
        if box is None:
            raise LayoutUnknown("I couldn't find WhatsApp's message box, so I stopped instead of typing blindly.")
        return box

    # ------------------------------------------------------------ search and open
    def search(self, name):
        """Type the name into the search box; return the result names, best first."""
        box = self._search_box()
        uia.focus(self.window)
        uia.click(box)
        box = _first(self.window, "Edit", SEARCH) or box  # a button turns into the edit box
        uia.set_text(box, name)
        time.sleep(1.5)
        self._rows = self._result_rows()
        return [title for title, _ in self._rows]

    def _result_rows(self):
        rows = []
        for container in uia.find(self.window, name=RESULTS):
            try:
                items = [d for d in container.descendants() if d.element_info.control_type in ("ListItem", "DataItem")]
            except Exception:
                items = []
            for item in items:
                texts = _texts(item)
                title = texts[0] if texts else (item.element_info.name or "").split("\n")[0].strip()
                if title and title.lower() not in HEADERS and title not in [t for t, _ in rows]:
                    rows.append((title, item))
        return rows

    def open(self, index):
        _, row = self._rows[index]
        uia.click(row)
        time.sleep(1.2)
        self._composer()  # the chat is open only once its message box shows

    def chat_name(self):
        """The open chat's title (the header), if readable."""
        composer = _first(self.window, "Edit", COMPOSER)
        name = composer.element_info.name if composer is not None else ""
        match = re.match(r"type to (.+)", name or "", re.I)
        return match.group(1).strip() if match else ""

    # ------------------------------------------------------------ the message box
    def type_message(self, text):
        box = self._composer()
        uia.click(box)
        uia.set_text(box, text, replace=False)
        time.sleep(0.3)

    def draft(self):
        box = self._composer()
        value = uia._value(box)
        return value or " ".join(_texts(box))

    def clear_draft(self):
        box = _first(self.window, "Edit", COMPOSER)
        if box is not None:
            uia.click(box)
            uia.press("ctrl+a")
            uia.press("backspace")

    def send(self):
        """Press Enter in the message box (only after the user said yes)."""
        uia.click(self._composer())
        uia.press("enter")
        time.sleep(1.0)

    # ------------------------------------------------------------ reading and calling
    def messages(self, limit=15):
        """The visible messages, oldest first: [("in" | "out", text)]."""
        found = []
        for wrapper in uia.find(self.window, class_part="message-"):
            classes = wrapper.element_info.class_name or ""
            direction = "in" if "message-in" in classes else "out" if "message-out" in classes else None
            if direction is None:
                continue
            text = " ".join(_texts(wrapper)).strip()
            if text:
                found.append((direction, text))
        return found[-limit:]

    def call(self, video=False):
        button = _first(self.window, "Button", VIDEO_CALL if video else VOICE_CALL)
        if button is None:
            raise LayoutUnknown("I couldn't find the call button in this chat, so I didn't press anything.")
        uia.click(button)


def is_installed():
    if sys.platform != "win32":
        return False
    from jarvis.skills import whatsapp

    return whatsapp.whatsapp_installed()


def open_session(timeout=LOAD_SECONDS):
    """Open (or focus) WhatsApp Desktop and wait until it's usable. Raises a WhatsAppError with a spoken reason."""
    if not is_installed():
        raise NotInstalled("WhatsApp Desktop isn't installed, so I can't search your chats.")
    try:
        window = uia.find_window(title="WhatsApp")
        if window is None:
            _start_app()
            window = uia.find_window(title="WhatsApp", timeout=timeout)
    except uia.UIAError as exc:
        raise LayoutUnknown(f"I can't read WhatsApp's window ({exc}).") from exc
    if window is None:
        raise LayoutUnknown("WhatsApp didn't open in time.")
    uia.focus(window)
    deadline = time.monotonic() + timeout
    while True:
        if _first(window, "Edit", SEARCH) is not None or _first(window, "Button", SEARCH) is not None:
            return Session(window)
        if uia.find(window, name=LOGGED_OUT):
            raise NotLoggedIn("WhatsApp Desktop isn't logged in on this laptop. Link it with your phone first.")
        if time.monotonic() >= deadline:
            log.info("[whatsapp] layout not recognised:\n%s", uia.as_text(uia.snapshot(window, limit=60)))
            raise LayoutUnknown("I don't recognise WhatsApp's layout, so I stopped instead of typing blindly.")
        time.sleep(1.0)
