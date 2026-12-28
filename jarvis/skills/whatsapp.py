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
from jarvis import persona, turns
from jarvis.router import app_followup, join_and, skill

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
    turns.sleep(seconds)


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


def _same(message, draft):
    """Does the message box hold exactly this message (ignoring its "Type a message" placeholder)?"""
    from jarvis import wa_desktop

    draft = re.sub(r"^type (?:a message|to \S+)", "", (draft or "").strip(), flags=re.IGNORECASE)
    return wa_desktop.squash(message) == wa_desktop.squash(draft)


def choose_chat(ctx, query, names):
    """Index of the chat to open: one clear match opens; several ask "which one" (top 3); None if none/cancelled."""
    from jarvis import wa_desktop
    from jarvis.skills import contacts

    if not names:
        return None
    wanted = wa_desktop.squash(query)
    exact = [i for i, n in enumerate(names) if wa_desktop.squash(n) == wanted]
    if len(exact) == 1:
        return exact[0]
    if len(names) == 1:
        return 0
    from jarvis import learning

    order = learning.rank_by_habit(list(range(min(3, len(names)))), label=lambda i: names[i])  # your usual first
    top = [names[i] for i in order]
    options = join_and(top).replace(" and ", " ya " if persona.hinglish() else " or ")
    answer = ctx.ask(hl(f"Mujhe {options} mile. Kaunsa?", f"I found {options}. Which one?"))
    picked = contacts.pick(answer, top)
    return order[picked] if picked is not None else None


def speakable(name):
    """'Riya Didi 👻' -> 'Riya Didi': chat names often carry emoji, which TTS reads out or garbles."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.'&+-]", " ", name or "")).strip() or (name or "").strip()


def desktop_chat(ctx, contact, number=None):
    """Open the chat in WhatsApp Desktop: with a known number through whatsapp://send (no search), else by searching
    the name ("Riya Didi" finds nothing -> "Riya" too). Returns (session, chat name), or a reply to speak."""
    from jarvis import wa_desktop, wa_parse

    session = wa_desktop.open_session()
    if contact == wa_parse.SELF:
        return session, speakable(session.open_self())
    if number:
        return session, speakable(session.open_number(number, contact))
    contact = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", contact)).strip().lower()  # "Riya Didi 👻" -> "riya didi"
    names = session.search(contact)
    shorter = wa_parse.without_relation(contact)
    if not names and shorter:
        log.info("[whatsapp] nothing for %r; trying %r", contact, shorter)
        names = session.search(shorter)
    if not names:
        return hl(f"WhatsApp mein {contact.title()} naam ka koi chat nahi mila.",
                  f"I couldn't find {contact.title()} in WhatsApp.")
    index = choose_chat(ctx, contact, names)
    if index is None:
        return hl("Theek hai, chhod diya.", "Okay, never mind.")
    asked = len(names) > 1 and sum(wa_desktop.squash(n) == wa_desktop.squash(contact) for n in names) != 1
    if asked:  # you picked one of several: "'didi' matlab Riya Didi hai na?" (asked once)
        from jarvis import learning

        learning.propose_alias(ctx, "contact", contact, speakable(names[index]))
    return session, speakable(session.open(index) or names[index])


BUSY = ("Tu laptop use kar rahi thi, maine roka. Phir bolun?", "You were using the laptop, so I stopped. Shall I try again?")


def with_focus_retry(ctx, attempt):
    """Run attempt(); if WhatsApp lost the front or another chat opened (wa_desktop.Busy), say so and offer one
    retry. Any other WhatsApp problem is spoken as it is."""
    from jarvis import wa_desktop

    ctx.state.pop("wa_draft_left", None)
    try:
        return attempt()
    except wa_desktop.Busy as exc:
        log.info("[whatsapp] stopped: %s", exc)
    except wa_desktop.Locked:
        return hl("Ye chat locked hai (secret code wali). Main secret code nahi daalta, isliye nahi kholi.",
                  "That chat is locked with a secret code. I never type secret codes, so I didn't open it.")
    except wa_desktop.WhatsAppError as exc:
        return str(exc)
    if not ctx.confirm(hl(*BUSY)):
        left = ctx.state.pop("wa_draft_left", None)
        return hl("Theek hai, kuch nahi bheja." + (f" {left} ki message box mein draft reh gaya hai, use hata dena."
                                                     if left else ""),
                  "Okay, nothing was sent." + (f" The draft is still in {left}'s message box." if left else ""))
    try:
        return attempt()
    except wa_desktop.Busy as exc:
        log.info("[whatsapp] stopped again: %s", exc)
        return hl("Tu phir laptop use kar rahi thi, isliye roka. Kuch nahi bheja.",
                  "You were using the laptop again, so I stopped. Nothing was sent.")
    except wa_desktop.WhatsAppError as exc:
        return str(exc)


def _take_draft_back(session):
    from jarvis import wa_desktop

    try:
        with turns.undoing("Message nahi bheja, message box bhi saaf kar diya",
                           "The message wasn't sent, and I cleared the message box"):
            cleared = session.clear_draft()
    except wa_desktop.WhatsAppError as exc:
        log.info("[whatsapp] couldn't clear the draft after a stop: %s", exc)
        cleared = False
    if not cleared:
        with turns.undoing("Message nahi bheja, par box mein draft reh gaya; use hata dena",
                           "The message wasn't sent, but the draft is still in the message box"):
            pass


def deliver(ctx, session, chat, message, me=False):
    """Paste the message into the open chat, read the box back, ask "<chat> ko bhejun: '<message>'?", and only on
    yes press Enter (the session checks the chat header first) and check the chat's last outgoing message."""
    from jarvis import wa_desktop

    pasted = False
    try:
        session.paste_message(message)
        pasted = True
        draft = session.draft()
        if not _same(message, draft):
            cleared = session.clear_draft()
            return hl(f"Message box mein '{draft}' aaya, '{message}' nahi, isliye nahi bheja."
                      + ("" if cleared else " Box saaf nahi ho paya, use dekh lena."),
                      f"The message box showed '{draft}', not '{message}', so I didn't send it."
                      + ("" if cleared else " I couldn't clear the box; please check it."))
        if not ctx.confirm(hl(f"{'Khud' if me else chat} ko bhejun: '{message}'?",
                              f"Send '{message}' to {'yourself' if me else chat}?")):
            if session.clear_draft():
                return hl("Theek hai, nahi bheja. Message box saaf kar diya.", "Okay, not sent. I cleared the message box.")
            return hl("Theek hai, nahi bheja, par message box mein draft reh gaya; use hata dena.",
                      "Okay, not sent, but the draft is still in the message box.")
        with turns.finish("Message bhej diya tha", "The message had already been sent") as sending:
            session.send()
            ok, why = session.sent_ok(message, any_direction=me)
            if not ok:
                sending.not_done()  # what to say about it is below
    except wa_desktop.Busy:
        ctx.state["wa_draft_left"] = chat
        raise
    except turns.Cancelled:  # stopped before Enter: nothing was sent, and no draft is left behind
        if pasted:
            _take_draft_back(session)
        raise
    if ok:
        from jarvis import learning

        learning.note_own_message(message)  # only with "learn my writing style" on; kept in memory, never saved
        return hl("Bhej diya ✓", "Sent ✓")
    return {
        "wrong chat": hl(f"Enter ke baad doosri chat khul gayi, isliye {chat} mein confirm nahi kar paya. WhatsApp dekh lo.",
                         f"Another chat opened after Enter, so I couldn't confirm it in {chat}. Please check WhatsApp."),
        "no message": hl(f"Enter daba diya, par {chat} ki chat mein koi bheja hua message nahi dikh raha. WhatsApp dekh lo.",
                         f"I pressed Enter, but I can't see any sent message in {chat}. Please check WhatsApp."),
    }.get(why, hl(f"Enter daba diya, par {chat} ki chat ka aakhri bheja hua message '{message}' nahi hai. WhatsApp dekh lo.",
                  f"I pressed Enter, but the last sent message in {chat} isn't '{message}'. Please check WhatsApp."))


OFFERS_FILE = "whatsapp_save_offers.json"


def _offered(contact):
    """True if Jarvis already offered to save this contact's number (it asks once per contact, ever)."""
    path = config.DATA_DIR / OFFERS_FILE
    try:
        done = set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()
    except (OSError, ValueError):
        done = set()
    if contact in done:
        return True
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(done | {contact}), ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return False


def offer_save(ctx, session, contact, chat, reply):
    """After a chat was found by searching: say the reply, then offer once to save its number, so next time it opens
    straight through whatsapp://send. The number WhatsApp shows for the chat is offered as it is; a saved phone
    contact shows only a name, so then the number is asked for. Returns what is left to say."""
    if _offered(contact):
        return reply
    try:
        number = normalize_number(session.number() or "")
    except Exception:
        number = None
    ctx.say(reply)
    if number:
        if not ctx.confirm(hl(f"{chat} ka number {spoken_number(number)} save kar doon? Agli baar seedha khulega.",
                              f"Shall I save {chat}'s number, {spoken_number(number)}, so it opens straight away "
                              "next time?")):
            return hl("Theek hai, save nahi kiya.", "Okay, not saved.")
    else:
        if not ctx.confirm(hl(f"Agli baar search na karna pade, iske liye {chat} ka number save kar doon?",
                              f"Shall I save {chat}'s number, so next time I don't have to search?")):
            return hl("Theek hai, save nahi kiya.", "Okay, not saved.")
        answer = ctx.ask(hl(f"{chat} ka number bolo.", f"What's {chat}'s number?"))
        number = normalize_number(answer or "")
        if not number:
            return hl("Number samajh nahi aaya, save nahi kiya.", "I didn't catch a phone number, so I didn't save it.")
    save_contact(contact, number)
    return hl(f"{chat} ka number save kar diya.", f"Saved {chat}'s number.")


def send_by_desktop(ctx, contact, message, number=None):
    """WhatsApp Desktop: open the chat (by number, else by search), paste, confirm, send, verify."""
    from jarvis import wa_parse

    me = contact == wa_parse.SELF

    def attempt():
        opened = desktop_chat(ctx, contact, number)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        ctx.state["wa_contact"] = contact if me else chat
        reply = deliver(ctx, session, chat, message, me)
        return reply if me or number else offer_save(ctx, session, contact, chat, reply)

    return with_focus_retry(ctx, attempt)


CANCEL = re.compile(r"^(?:cancel|rehne\s+d[eo]|rahne\s+d[eo]|nahi|nahin|na|no|mat\s+bhej\w*|mat|chhodo|chodo|"
                    r"kuch\s+nahi|nothing|stop|ruk|bas)\b")
DICTATION_SECONDS = 15


def ask_message(ctx):
    """'Kya bolna hai?' Nothing heard -> ask once more with a longer listen; only an explicit cancel cancels.
    Returns the message, or None."""
    answer = ctx.ask(hl("Kya bolna hai?", "What should I say?"), phrase_limit=DICTATION_SECONDS)
    if answer and CANCEL.match(answer):
        return None
    if not answer:
        answer = ctx.ask(hl("Sunai nahi diya. Kya bolna hai? Aaram se boliye.",
                            "I didn't catch that. What should I say? Take your time."),
                         timeout=10, phrase_limit=DICTATION_SECONDS)
        if not answer or CANCEL.match(answer):
            return None
    return answer


def remember_whatsapp(ctx, contact=None):
    """WhatsApp is the app in use now: follow-ups like "now search X" go to it (router.app_context)."""
    from jarvis import router

    router.set_active_app(ctx, "whatsapp")
    if contact:
        ctx.state["wa_contact"] = contact


def open_chat(ctx, contact, number=None):
    from jarvis import wa_parse

    if not whatsapp_installed():
        return "WhatsApp Desktop isn't installed, so I can't open chats."

    def attempt():
        opened = desktop_chat(ctx, contact, number)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        remember_whatsapp(ctx, chat)
        reply = hl(f"{chat} ki chat khol di.", f"I've opened your chat with {chat}.")
        return reply if number or contact == wa_parse.SELF else offer_save(ctx, session, contact, chat, reply)

    return with_focus_retry(ctx, attempt)


def handle_request(ctx, request):
    """Run a parsed WhatsApp request (send or open). A known number (Jarvis or Google Contacts) always opens the
    chat through whatsapp://send; only without one is WhatsApp searched. Returns the reply."""
    from jarvis import wa_parse

    remember_whatsapp(ctx)
    if request.misheard:
        log.info("(understood message: hi)")
    found = None if request.is_self else find_number(request.contact)
    name, number = (found[0], found[1]) if found else (request.contact, None)
    if found:
        log.info("[whatsapp] %s has a saved number: opening the chat by number (no search)", name)
    if request.action == "open":
        return open_chat(ctx, name if found else request.contact, number)
    message = request.message or (found[2] if found and found[2] else None) or ask_message(ctx)
    if not message or not message.strip():
        return hl("Theek hai, cancel.", "Okay, cancelled.")
    message = tidy_message(message)
    installed = whatsapp_installed()
    if request.is_self:
        if not installed:
            return "WhatsApp Desktop isn't installed, so I can't message you."
        return send_by_desktop(ctx, wa_parse.SELF, message)
    if installed:
        return send_by_desktop(ctx, name if found else request.contact, message, number)
    if not found:
        if not load_contacts():
            return f"You haven't saved any WhatsApp contacts yet. {ADD_HOW}"
        return f"I don't have {request.contact} in your contacts, and WhatsApp Desktop isn't installed. {ADD_HOW}"
    ctx.state["wa_contact"] = name
    if not ctx.confirm(hl(f"{name} ko bhejun: '{message}'?", f"Send '{message}' to {name}?")):
        return hl("Theek hai, nahi bheja.", "Okay, I didn't send it.")
    with turns.finish("Message bhej diya tha", "The message had already been sent"):
        send(number, message)  # WhatsApp Web (no Desktop app)
    return (f"Sent to {name} using WhatsApp Web. "
            "If it asked you to scan a QR code, log in and try again.")


def parse_request(ctx, command):
    from jarvis import wa_parse

    request = wa_parse.parse(command, previous=ctx.state.get("wa_contact"))
    if request is None or not request.contact:
        return None
    # "whatsapp mom i'm on my way": a saved contact followed by the message
    if request.action == "send" and not request.message and not request.is_self:
        found = resolve_contact(request.contact, load_contacts())
        if found and found[2]:
            request.contact, request.message = found[0], found[2]
    return request


def message_args(ctx, args):
    """The whatsapp_message tool, called directly with the AI's arguments (no re-parsing of text)."""
    from jarvis import wa_parse

    contact = str(args.get("contact", "")).strip()
    if not contact:
        return None
    contact = wa_parse.SELF if contact.lower() in wa_parse.SELF_WORDS | {"me", "myself", "self"} else contact.lower()
    action = "open" if str(args.get("action", "send")).lower() == "open" else "send"
    return handle_request(ctx, wa_parse.Request(contact, str(args.get("message") or "").strip() or None, action))


@skill("whatsapp call", rf"^(?:please\s+)?(?:video\s+|voice\s+)?call\s+(.+?)\s+on\s+{WA}$",
       rf"^(?:please\s+)?{WA}\s+(?:video\s+|voice\s+)?call\s+(?:to\s+)?(.+)$",
       rf"^(.+?)\s+ko\s+{WA}\s+(?:pe\s+|par\s+)?(?:video\s+)?call\s+(?:kar|karo|kardo|kar\s+do|lagao|laga\s+do)\b.*$",
       category='whatsapp', help=['call mom on WhatsApp', 'Riya ko WhatsApp call karo'],
       params={"contact": "contact name"}, command="call {contact} on whatsapp", risky=True, confirms=True,
       keywords=("whatsapp call", "call whatsapp"))
def call_contact(ctx, command, match):
    contact = re.sub(r"^(?:my|to)\s+", "", match.group(1).strip())
    video = "video" in command
    kind = "video" if video else "voice"
    if not whatsapp_installed():
        return "WhatsApp Desktop isn't installed, and WhatsApp Web can't make calls. Please call from your phone."
    found = find_number(contact)

    def call():
        opened = desktop_chat(ctx, found[0] if found else contact, found[1] if found else None)
        if isinstance(opened, str):
            return opened
        session, name = opened
        if not ctx.confirm(hl(f"{name} ko WhatsApp {kind} call karun?", f"Start a WhatsApp {kind} call with {name}?")):
            return hl(f"Theek hai, {name} ki chat khuli hai, call nahi kiya.", f"Okay, {name}'s chat is open; no call.")
        with turns.finish(f"{name} ko call laga di thi", f"The call to {name} had already started"):
            session.call(video=video)
        return hl(f"{name} ko call kar raha hoon.", f"Calling {name}.")

    def attempt():
        from jarvis import wa_desktop

        try:
            return call()
        except wa_desktop.LayoutUnknown as exc:
            if not found:
                raise
            open_uri(f"whatsapp://send?phone={found[1]}")  # the chat, so the user can tap call themselves
            return (f"I've opened your chat with {found[0]}. Tap the {kind} call button at the top to start the call."
                    f" ({exc})")

    return with_focus_retry(ctx, attempt)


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
    found = find_number(contact)
    try:
        opened = desktop_chat(ctx, found[0] if found else contact, found[1] if found else None)
        if isinstance(opened, str):
            return opened
        session, chat = opened
        incoming = [text for direction, text in session.messages() if direction == "in"]
    except wa_desktop.WhatsAppError as exc:
        return str(exc)
    if not incoming:
        return hl(f"{chat} ki chat mein unka koi message nahi dikh raha.", f"I can't see a message from {chat} in that chat.")
    return hl(f"{chat} ka last message: {incoming[-1]}", f"{chat}'s last message: {incoming[-1]}")


def whatsapp_request(ctx, command, match):
    request = parse_request(ctx, command)
    if request is None:
        return None
    return handle_request(ctx, request)


@skill("whatsapp open",
       rf"\b(?:search|find|dhoondh\w*|dhoond\w*|dhundh\w*|dhund\w*)\b.*\b{WA}\b",
       rf"\b{WA}\b.*\b(?:search|find|dhoondh\w*|dhoond\w*|dhundh\w*|dhund\w*)\b",
       rf"^.+?\s+(?:ka|ki|ke)\s+(?:chat|{WA})\s+(?:khol\w*|open\w*|dikha\w*)",
       rf"^(?:open|khol(?:o)?)\s+(?:the\s+)?(?:chat\s+(?:with|of)\s+.+|.+?(?:'s)?\s+chat)(?:\s+on\s+{WA})?$",
       category='whatsapp', help=["WhatsApp pe Riya Didi search karo", "Riya ka chat khol", "search Dhruv on WhatsApp"],
       keywords=("chat khol", "whatsapp search", "search whatsapp"))
def open_whatsapp_chat(ctx, command, match):
    request = parse_request(ctx, command)
    if request is None or request.action == "send":
        return None  # "search X aur unhen message likho hi" is a send: the message skill takes it
    return handle_request(ctx, request)


@skill("whatsapp message",
       # anything mentioning WhatsApp, except opening / closing / switching to the app itself
       rf"^(?!(?:please\s+)?(?:open|khol\w*|launch|start|close|quit|band\s+kar\w*|switch\s+to|go\s+to)\s+{WA}"
       rf"(?:\s+(?:app|kar\w*|do|de))*\s*$|{WA}\s+(?:khol\w*|band\s+kar\w*|open|close)(?:\s+(?:kar\w*|do|de))*\s*$)"
       rf".*\b{WA}\b",
       rf"^(?:please\s+)?(?:message|msg|text|sms)\s+\S",
       rf"^(?:please\s+)?(?:send|write)\s+(?:a\s+|an\s+)?(?:message|msg|text)\s+to\s+\S",
       rf"^.+?\s+ko\s+(?:.+\s+)?(?:likh\w*|bhej\w*|bol\w*|keh\w*|kaho)\b",
       r"\b(?:khud|myself|apne\s+aap)\b.*\b(?:message|msg|bhej\w*|send|likh\w*)\b",
       r"^(?:unko|usko|isko|inko|unhen|unhe|unhein)\s+.*\b(?:bhej\w*|likh\w*|bol\w*|keh\w*|kaho)\b",  # "unko hi bhej"
       category='whatsapp', help=["send a WhatsApp to mom saying I'll be late", 'message Dhruv on WhatsApp that the demo is at 5',
                                  'Riya ko WhatsApp kar ki main late hoon', 'mummy ko msg bhej khana kha liya',
                                  'Riya Didi ko message likho hi', 'Riya Didi ko bol ki main aa rahi hoon',
                                  'khud ko message bhej buy milk', 'open WhatsApp and message Riya that I am late'],
       params={"contact": "contact name (or 'myself')", "message?": "the message text, in the user's words",
               "action?": ["send", "open"]},
       command=lambda args: (f"search {args.get('contact', '')} on whatsapp" if args.get("action") == "open" else
                             f"send a whatsapp to {args.get('contact', '')}"
                             + (f" saying {args['message']}" if args.get("message") else "")),
       run_args=message_args, risky=True, confirms=True,
       keywords=("whatsapp kar", "msg bhej", "message bhej", "msg kar", "message kar", "message likh", "ko likho",
                 "ko bhej", "ko bol"))
def send_message(ctx, command, match):
    return whatsapp_request(ctx, command, match)


# ---------------------------------------------------------------- follow-ups while WhatsApp is in use
_FOLLOW_SEARCH = re.compile(r"^(?:(?:now|ab|abhi|ok|okay|acha|accha|phir|fir|then|and)\s+)*(?:search|find|dhoondh\w*|"
                            r"dhoond\w*|dhundh\w*|dhund\w*)\s+(?!(?:the\s+)?(?:web|google|internet|online|net)\b)\S")
_FOLLOW_OTHER = [
    re.compile(r"\s(?:ko\s+)?(?:search|dhoondh\w*|dhoond\w*|dhundh\w*|dhund\w*)(?:\s+(?:karo|kar|kar\s+do|kijiye))?$"),
    re.compile(r"\s(?:ka|ki|ke)\s+chat\s+(?:khol\w*|open\w*|dikha\w*)"),
    re.compile(r"^(?:(?:now|ab|abhi)\s+)?(?:message|msg|text)\s+\S"),
    re.compile(r"\sko\s+(?:.+\s+)?(?:likh\w*|bhej\w*|bol\w*)\b"),
]


@app_followup("whatsapp")
def whatsapp_followup(command):
    """While WhatsApp is open / in front: "now search Riya", "Riya ko search karo", "Riya ka chat khol",
    "message Riya", "Riya ko likho hi" are about WhatsApp, not the web or chat."""
    text = command.strip().lower()
    if re.search(rf"\b{WA}\b|\b(?:e-?mail|mail)\b", text):
        return None
    if _FOLLOW_SEARCH.search(text) or any(p.search(text) for p in _FOLLOW_OTHER):
        return f"{text} on whatsapp"
    return None
