"""WhatsApp: message anyone, call, and read the last message from someone.

A contact's number is looked up in Jarvis's contacts (data/contacts.json, {"mom": "919876543210"}), then Google
Contacts; with a number the chat opens through whatsapp://send. Without one, WhatsApp Desktop is driven through UI
Automation (jarvis.wa_desktop): search the name, pick the chat (asking which one when there are several), type into
the message box. Every message is read back and only sent on "yes"; a layout Jarvis doesn't recognise stops it
instead of typing blindly. Saving contacts is the contacts skill ("save contact Riya 98765 43210").
"""
import logging
import difflib
import json
import os
import re
import sys
import time
import urllib.parse
import webbrowser

import config
from jarvis import persona
from jarvis.router import join_and, skill

log = logging.getLogger(__name__)

WA = r"whats\s?app"
ADD_HOW = "Say save contact, then their name and number."


# ---------------------------------------------------------------- side effects (replaced in tests)
def open_uri(uri):
    os.startfile(uri)


def open_web(url):
    webbrowser.open(url)


def press_enter():
    import pyautogui

    pyautogui.press("enter")


def sleep(seconds):
    time.sleep(seconds)


def whatsapp_installed():
    """True if the whatsapp:// protocol is registered (WhatsApp Desktop is installed)."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "whatsapp"))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- contacts
def raw_contacts():
    """data/contacts.json as written: {"mom": "9198...", "dhruv": {"phone": "9198...", "email": "d@x.com"}}."""
    path = config.CONTACTS_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError:
        log.warning(f"[whatsapp] {path} is not valid JSON")
        return {}
    return data if isinstance(data, dict) else {}


def _field(value, *keys):
    if isinstance(value, dict):
        return next((str(value[k]).strip() for k in keys if value.get(k)), "")
    return str(value).strip()


def load_contacts():
    """name -> phone number (entries with only an email are skipped)."""
    contacts = {}
    for name, value in raw_contacts().items():
        number = _field(value, "phone", "number", "whatsapp")
        if str(name).strip() and number and "@" not in number:
            contacts[str(name).strip().lower()] = number
    return contacts


def load_emails():
    """name -> email address, from {"email": ...} entries or plain values that are addresses."""
    emails = {}
    for name, value in raw_contacts().items():
        address = _field(value, "email", "mail")
        if str(name).strip() and "@" in address:
            emails[str(name).strip().lower()] = address
    return emails


def save_contact(name, number):
    data = raw_contacts()
    key = next((k for k in data if str(k).strip().lower() == name.strip().lower()), name.strip().lower())
    if isinstance(data.get(key), dict):
        data[key]["phone"] = number  # keep their email
    else:
        data[key] = number
    path = config.CONTACTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def normalize_number(raw):
    """'98765 43210' -> '919876543210'. Returns None if it doesn't look like a phone number."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        return "91" + digits
    if 11 <= len(digits) <= 15:
        return digits
    return None


def spoken_number(number):
    """Group digits so TTS reads them clearly: 919876543210 -> '91 98765 43210'."""
    if len(number) == 12 and number.startswith("91"):
        return f"+91 {number[2:7]} {number[7:]}"
    return "+" + " ".join(re.findall(r"\d{1,4}", number))


def resolve_contact(text, contacts):
    """Return (name, number, leftover_message) or None. Handles typos and 'whatsapp mom i'm late'."""
    text = re.sub(r"^(?:my|to)\s+", "", (text or "").strip().lower()).strip(" .,")
    if not text or not contacts:
        return None
    if text in contacts:
        return text, contacts[text], ""
    close = difflib.get_close_matches(text, list(contacts), n=1, cutoff=0.7)
    if close:
        return close[0], contacts[close[0]], ""
    words = text.split()
    for size in range(min(len(words) - 1, 3), 0, -1):  # contact name followed by the message
        head, rest = " ".join(words[:size]), " ".join(words[size:])
        match = head if head in contacts else next(iter(difflib.get_close_matches(head, list(contacts), n=1, cutoff=0.8)), None)
        if match:
            return match, contacts[match], rest
    return None


_SEP = r"(?:saying|that says|which says|says|that|to say|and say|telling (?:her|him|them)|:)"
_SEND_PATTERNS = [
    re.compile(rf"^(?:send|write)\s+(?:a\s+|an\s+)?(?:{WA}(?:\s+message)?|message|text|msg)\s+to\s+(.+?)"
               rf"(?:\s+on\s+{WA})?(?:\s+{_SEP}\s+(.+))?$"),
    re.compile(rf"^(?:{WA}|message|text|msg|tell)\s+(?:to\s+)?(.+?)(?:\s+on\s+{WA})?(?:\s+{_SEP}\s+(.+))?$"),
    # Hinglish: "riya ko whatsapp kar ki main late hoon", "mummy ko msg bhej khana kha liya"
    re.compile(rf"^(.+?)\s+ko\s+(?:{WA}|msg|message|text|sms)(?:\s+(?:pe|par|pr))?"
               r"(?:\s+(?:kar|karo|kardo|krdo|kar\s+do|kar\s+de|kar\s+dena|bhej|bhejo|bhej\s+do|bhej\s+de|bhej\s+dena|"
               r"send\s+kar\w*|bol|bolo|bol\s+do|bata|batao|bata\s+do|likh|likho))?(?:\s+(?:ki|ke|that|:))?\s*(.*)$"),
]


def parse_message_command(command):
    """'send a whatsapp to mom saying i'll be late' -> ('mom', "i'll be late")."""
    command = re.sub(r"^(?:please|jarvis|hey jarvis)\s+", "", command.strip().lower()).rstrip(" .?!")
    command = re.sub(rf"^(?:open|khol(?:o)?)\s+{WA}\s+(?:and|then|aur)\s+", "", command)  # "open whatsapp and message riya"
    for pattern in _SEND_PATTERNS:
        match = pattern.match(command)
        if match:
            contact = re.sub(rf"\s+on\s+{WA}$", "", match.group(1)).strip()
            return contact, (match.group(2) or "").strip() or None
    return None


def tidy_message(text):
    text = re.sub(r"\bi\b", "I", text.strip())
    text = re.sub(r"\bi(?='(?:m|ll|ve|d)\b)", "I", text)
    return text[:1].upper() + text[1:]


def send(number, text):
    """Open the chat with the text filled in, wait, press Enter. Returns 'desktop' or 'web'."""
    encoded = urllib.parse.quote(text)
    if whatsapp_installed():
        open_uri(f"whatsapp://send?phone={number}&text={encoded}")
        sleep(config.WHATSAPP_SEND_DELAY)
        press_enter()
        return "desktop"
    open_web(f"https://web.whatsapp.com/send?phone={number}&text={encoded}")
    sleep(config.WHATSAPP_SEND_DELAY + 12)  # WhatsApp Web takes much longer to load
    press_enter()
    return "web"


# ---------------------------------------------------------------- skills
def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def find_number(text):
    """(display name, number, leftover message) from Jarvis contacts, then Google Contacts; None if unknown."""
    found = resolve_contact(text, load_contacts())
    if found:
        return found[0].title(), found[1], found[2]
    from jarvis.skills import contacts

    name = re.sub(r"^(?:my|to)\s+", "", (text or "").strip().lower()).strip(" .,")
    google = contacts.lookup(name) if name else None
    if google and google[2] == "google":
        return google[0], google[1], ""
    return None


def _squash(text):
    return re.sub(r"\W+", "", (text or "").lower())


def _same(message, draft):
    """Does the message box hold exactly this message (ignoring its "Type a message" placeholder)?"""
    draft = re.sub(r"^type (?:a message|to \S+)", "", (draft or "").strip(), flags=re.IGNORECASE)
    return _squash(message) == _squash(draft)


def _shows(message, bubble):
    """Is this chat bubble the message (WhatsApp adds the time and ticks after the text)?"""
    return bool(_squash(message)) and _squash(bubble).startswith(_squash(message))


def choose_chat(ctx, query, names):
    """Index of the chat to open: one clear match opens; several ask "which one" (top 3); None if none/cancelled."""
    from jarvis.skills import contacts

    if not names:
        return None
    exact = [i for i, n in enumerate(names) if n.lower() == query.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(names) == 1:
        return 0
    top = names[:3]
    options = join_and(top).replace(" and ", " ya " if persona.hinglish() else " or ")
    answer = ctx.ask(hl(f"Mujhe {options} mile. Kaunsa?", f"I found {options}. Which one?"))
    return contacts.pick(answer, top)


def desktop_chat(ctx, contact):
    """Open WhatsApp Desktop and the chat for `contact` by searching. Returns (session, chat name) or a reply."""
    from jarvis import wa_desktop

    session = wa_desktop.open_session()
    names = session.search(contact)
    if not names:
        return hl(f"WhatsApp mein {contact.title()} naam ka koi chat nahi mila.",
                  f"I couldn't find {contact.title()} in WhatsApp.")
    index = choose_chat(ctx, contact, names)
    if index is None:
        return hl("Theek hai, chhod diya.", "Okay, never mind.")
    session.open(index)
    return session, names[index]


def send_by_desktop(ctx, contact, message):
    """Search the contact in WhatsApp Desktop, type the message into the box, read it back, Enter only on yes."""
    from jarvis import wa_desktop

    try:
        opened = desktop_chat(ctx, contact)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        session.type_message(message)
        draft = session.draft()
        if draft and not _same(message, draft):
            session.clear_draft()
            return hl("Message box mein wo nahi dikha jo maine likha, isliye nahi bheja.",
                      "The message box didn't show what I typed, so I didn't send it.")
        if not ctx.confirm(hl(f"{chat} ko bhejun: '{message}'?", f"Send '{message}' to {chat}?")):
            session.clear_draft()
            return hl("Theek hai, nahi bheja.", "Okay, I didn't send it.")
        session.send()
        if any(direction == "out" and _shows(message, text) for direction, text in session.messages()):
            return hl(f"{chat} ko bhej diya.", f"Sent to {chat}.")
        return hl("Enter daba diya, par chat mein message abhi dikh nahi raha. WhatsApp ek baar check kar lo.",
                  "I pressed send, but I can't see the message in the chat yet. Please check WhatsApp.")
    except wa_desktop.WhatsAppError as exc:
        return str(exc)


@skill("whatsapp call", rf"^(?:please\s+)?(?:video\s+|voice\s+)?call\s+(.+?)\s+on\s+{WA}$",
       rf"^(?:please\s+)?{WA}\s+(?:video\s+|voice\s+)?call\s+(?:to\s+)?(.+)$",
       rf"^(.+?)\s+ko\s+{WA}\s+(?:pe\s+|par\s+)?(?:video\s+)?call\s+(?:kar|karo|kardo|kar\s+do|lagao|laga\s+do)\b.*$",
       category='whatsapp', help=['call mom on WhatsApp', 'Riya ko WhatsApp call karo'],
       params={"contact": "contact name"}, command="call {contact} on whatsapp", risky=True, confirms=True,
       keywords=("whatsapp call", "call whatsapp"))
def call_contact(ctx, command, match):
    from jarvis import wa_desktop

    contact = re.sub(r"^(?:my|to)\s+", "", match.group(1).strip())
    video = "video" in command
    kind = "video" if video else "voice"
    if not whatsapp_installed():
        return "WhatsApp Desktop isn't installed, and WhatsApp Web can't make calls. Please call from your phone."
    found = find_number(contact)
    try:
        if found:
            name, number, _ = found
            open_uri(f"whatsapp://send?phone={number}")
            sleep(2)
            session = wa_desktop.open_session()
        else:
            opened = desktop_chat(ctx, contact)
            if isinstance(opened, str):
                return opened
            session, name = opened
        if not ctx.confirm(hl(f"{name} ko WhatsApp {kind} call karun?", f"Start a WhatsApp {kind} call with {name}?")):
            return hl(f"Theek hai, {name} ki chat khuli hai, call nahi kiya.", f"Okay, {name}'s chat is open; no call.")
        session.call(video=video)
        return hl(f"{name} ko call kar raha hoon.", f"Calling {name}.")
    except wa_desktop.WhatsAppError as exc:
        if found:
            return (f"I've opened your chat with {found[0]}. Tap the {kind} call button at the top to start the call."
                    f" ({exc})")
        return str(exc)


@skill("whatsapp read",
       rf"\b(?:read|what(?:'s| is| was)|show)\b.*\b(?:last|latest|recent|new)\s+(?:{WA}\s+)?(?:message|msg|text)s?\s+"
       rf"from\s+(.+?)(?:\s+on\s+{WA})?\??$",
       rf"\bwhat did\s+(.+?)\s+(?:say|send|write)(?:\s+on\s+{WA})?\??$",
       rf"^(.+?)\s+(?:ka|ki|ke)\s+(?:last|aakhri|latest|naya)\s+(?:{WA}\s+)?(?:message|msg)\s+(?:padh|padho|suna|sunao|bata|batao|"
       r"read|kya\s+hai|kya\s+tha)\w*.*$",
       category='whatsapp', help=["read my last WhatsApp message from Riya", "Riya ka last message padh"],
       params={"contact": "contact name"}, command="read my last whatsapp message from {contact}",
       keywords=("last message", "message padh", "message suna"))
def read_last(ctx, command, match):
    from jarvis import wa_desktop

    contact = re.sub(r"^(?:my|to)\s+", "", match.group(1).strip())
    try:
        opened = desktop_chat(ctx, contact)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        incoming = [text for direction, text in session.messages() if direction == "in"]
    except wa_desktop.WhatsAppError as exc:
        return str(exc)
    if not incoming:
        return hl(f"{chat} ki chat mein unka koi message nahi dikh raha.", f"I can't see a message from {chat} in that chat.")
    return hl(f"{chat} ka last message: {incoming[-1]}", f"{chat}'s last message: {incoming[-1]}")


@skill("whatsapp message", rf"^(?:please\s+)?(?:send|write|message|text|msg|tell)\b.*\b{WA}\b",
       rf"^(?:please\s+)?{WA}\s+\S", rf"^(?:please\s+)?(?:open|khol(?:o)?)\s+{WA}\s+(?:and|then|aur)\s+(?:send|message|text|msg|"
       r"tell|write)\b", rf"^.+?\s+ko\s+(?:{WA}|msg|message|text|sms)\b(?!\s+(?:pe\s+|par\s+)?(?:video\s+)?call\b)",
       category='whatsapp', help=["send a WhatsApp to mom saying I'll be late", 'message Dhruv on WhatsApp that the demo is at 5',
                                  'Riya ko WhatsApp kar ki main late hoon', 'mummy ko msg bhej khana kha liya',
                                  'open WhatsApp and message Riya that I am late'],
       params={"contact": "contact name", "message": "the message text"}, command="send a whatsapp to {contact} saying {message}",
       risky=True, confirms=True, keywords=("whatsapp kar", "msg bhej", "message bhej", "msg kar", "message kar"))
def send_message(ctx, command, match):
    parsed = parse_message_command(command)
    if not parsed:
        return None
    contact_text, message = parsed
    if not contact_text:
        return None
    found = find_number(contact_text)
    if not found and not whatsapp_installed():
        if not load_contacts():
            return f"You haven't saved any WhatsApp contacts yet. {ADD_HOW}"
        return f"I don't have {contact_text} in your contacts, and WhatsApp Desktop isn't installed. {ADD_HOW}"
    leftover = found[2] if found else ""
    message = message or leftover or ctx.ask(hl("Kya bolna hai?", "What should I say?"))
    if not message or not message.strip():
        return hl("Theek hai, cancel.", "Okay, cancelled.")
    message = tidy_message(message)
    if not found:
        return send_by_desktop(ctx, contact_text, message)
    name, number, _ = found
    if not ctx.confirm(hl(f"{name} ko bhejun: '{message}'?", f"Send '{message}' to {name}?")):
        return hl("Theek hai, nahi bheja.", "Okay, I didn't send it.")
    how = send(number, message)
    if how == "web":
        return (f"Sent to {name} using WhatsApp Web. "
                "If it asked you to scan a QR code, log in and try again.")
    return hl(f"{name} ko bhej diya.", f"Sent to {name}.")
