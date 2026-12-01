"""Understanding WhatsApp requests, English and Hinglish: who, what to say, and whether to send or just open.

    parse("WhatsApp per Riya Didi search karo aur unhen message likho hi")
        -> Request(contact="riya didi", message="hi", action="send")
    parse("Riya Didi ko hi bhej")                -> contact "riya didi", message "hi"
    parse("Riya Didi ko bol ki main aa rahi hoon")-> message "main aa rahi hoon"
    parse("search Riya Didi on WhatsApp")        -> action "open" (no message)
    parse("Riya Didi ka chat khol")              -> action "open"
    parse("khud ko message bhej test from jarvis") -> contact SELF, message "test from jarvis"

Words after likho / bhejo / bol / bolo / send / saying / that / ki are the message. "unhen / unko / usko / isko"
mean the contact just mentioned (in the same sentence, or the last WhatsApp contact). A lone "hay" / "hai" / "hey"
after likho / bhejo is a mishearing of "hi". Pure functions: no WhatsApp, no UI.
"""
import re
from dataclasses import dataclass

SELF = "__self__"
WA = r"whats\s?app"
MEDIUM = rf"(?:{WA}|msg|message|messages|text|sms)"
SEND_VERB = (r"(?:likho|likh(?:\s+(?:do|de|dena|dijiye))?|bhejo|bhej(?:\s+(?:do|de|dena|dijiye))?|bhejna|send(?:\s+kar\w*)?|"
             r"bol(?:o|na)?(?:\s+(?:do|de|dena))?|bata(?:o|na)?(?:\s+(?:do|de))?|kaho|keh(?:\s+do)?|kar(?:o|do|na)?"
             r"(?:\s+(?:do|de|dena))?)")
SEPARATOR = r"(?:ki|ke|that|saying|says|to say|kehna|:)"
OPEN_VERB = r"(?:khol\w*|open\w*|dikha\w*|nikal\w*)"
SEARCH_VERB = r"(?:search|dhoondh\w*|dhoond\w*|dhundh\w*|dhund\w*|find|talash)"
PRONOUNS = {"unhen", "unhe", "unhein", "unko", "usko", "isko", "inko", "use", "usse", "unse", "him", "her", "them",
            "uske", "unke", "inhe", "inhen"}
SELF_WORDS = {"khud", "khudko", "myself", "apne aap", "apne aap ko", "apne aapko"}  # not "mujhe": that's "send me a file"
MISHEARD_HI = {"hay", "hai", "hey", "hii", "hiii", "hi", "haai", "hy"}
RELATIONS = {"didi", "di", "bhaiya", "bhaiyya", "bhai", "mummy", "mumma", "mom", "papa", "dad", "chachu", "chacha",
             "chachi", "mama", "mami", "masi", "mausi", "bua", "nani", "nana", "dadi", "dada", "ji", "sir", "madam",
             "maam", "aunty", "uncle", "jiju", "bhabhi"}
FILLER = re.compile(r"^(?:(?:please|plz|jarvis|hey jarvis|ok jarvis|now|ab|abhi|zara|jara|yaar|bhai|ek kaam karo|sun|"
                    r"accha|acha|ok|okay)\s+)+")


@dataclass
class Request:
    contact: str
    message: str | None = None
    action: str = "send"          # "send" | "open"
    misheard: bool = False        # "hay" -> "hi"

    @property
    def is_self(self):
        return self.contact == SELF


def _clean(text):
    t = re.sub(r"\s+", " ", (text or "").lower()).strip(" .?!")
    t = FILLER.sub("", t)
    # "open whatsapp and ...", "whatsapp kholo aur ..."
    t = re.sub(rf"^(?:open|khol(?:o)?)\s+{WA}\s+(?:and|then|aur|phir|fir)\s+", "", t)
    t = re.sub(rf"^{WA}\s+(?:khol(?:o)?|open)\s+(?:kar(?:o)?\s+)?(?:and|aur|phir|fir)\s+", "", t)
    # "whatsapp per/pe/par/mein ...", "... on whatsapp", "in whatsapp"
    t = re.sub(rf"\b{WA}\s+(?:per|pe|par|pr|mein|me|main|mai|se)\b\s*", "", t)
    t = re.sub(rf"\s*\b(?:on|in|via|through|using)\s+{WA}\b", "", t)
    return re.sub(r"\s+", " ", t).strip(" ,")


def _name(text):
    """'riya didi' from 'my riya didi', 'to riya', "riya's"."""
    text = re.sub(r"^(?:my|to|the|meri|mera|mere|apni|apne)\s+", "", (text or "").strip(" ,"))
    # the AI's wording: "contact named riya", "the chat with riya", "a person called riya"
    text = re.sub(r"^(?:(?:a|the|my)\s+)?(?:contact|chat|person|user|friend)\s+(?:named|called|with|of)\s+", "", text)
    text = re.sub(r"^(?:contact|chat)\s+(?=\S)", "", text) if re.match(r"^(?:contact|chat)\s+\S+", text) else text
    text = re.sub(r"(?:'s|’s)$", "", text)
    return re.sub(r"\s+(?:ka|ki|ke|ko|se)$", "", text).strip(" ,")


def _message(text):
    text = re.sub(rf"^{SEPARATOR}\s+", "", (text or "").strip(" ,:")).strip(" ,\"'")
    return text or None


def _send_clause(clause):
    """(contact, message) for one clause that sends something, or None."""
    patterns = [
        # send a message to X saying Y / write to X that Y
        rf"^(?:send|write)\s+(?:a\s+|an\s+)?(?:{MEDIUM}(?:\s+message)?\s+)?to\s+(?P<c>.+?)(?:\s+{SEPARATOR}\s+(?P<m>.+))?$",
        # message X saying Y / tell X that Y / whatsapp X Y
        rf"^(?:{MEDIUM}|tell)\s+(?:to\s+)?(?P<c>.+?)(?:\s+{SEPARATOR}\s+(?P<m>.+))?$",
        # X ko (whatsapp|message) likho/bhejo/bol (ki) Y
        rf"^(?P<c>.+?)\s+(?:ko|se)\s+(?:{MEDIUM}\s+)?{SEND_VERB}(?:\s+{SEPARATOR})?(?:\s+(?P<m>.+))?$",
        # X ko Y bhej / X ko Y bol do  (the message before the verb)
        rf"^(?P<c>.+?)\s+ko\s+(?P<m>.+?)\s+(?:bhej(?:o|\s+do|\s+de|\s+dena)?|send\s+kar\w*|likh\s+do|bol\s+do)$",
    ]
    for pattern in patterns:
        match = re.match(pattern, clause)
        if match:
            message = match.groupdict().get("m")
            if message and re.fullmatch(MEDIUM, message.strip()):
                message = None  # "riya ko msg bhej": no text yet
            return _name(match.group("c")), _message(message)
    return None


def _open_clause(clause):
    """The contact of 'search X' / 'X ko search karo' / 'X ka chat khol' / 'open X's chat', or None."""
    patterns = [
        rf"^(?:{SEARCH_VERB})\s+(?:for\s+)?(?P<c>.+?)(?:\s+(?:ka|ki|ke)\s+chat)?$",
        rf"^(?P<c>.+?)\s+(?:ko\s+)?{SEARCH_VERB}(?:\s+(?:karo|kar|kar\s+do|kijiye|karna))?$",
        rf"^(?P<c>.+?)\s+(?:ka|ki|ke)\s+(?:chat|{WA})\s+{OPEN_VERB}(?:\s+(?:do|de|dena))?$",
        rf"^(?:open|khol(?:o)?)\s+(?:the\s+)?(?:chat\s+(?:with|of)\s+)?(?P<c>.+?)(?:'s)?(?:\s+chat)?$",
        rf"^(?:{OPEN_VERB})\s+(?P<c>.+?)\s+(?:ka|ki|ke)\s+chat$",
    ]
    for pattern in patterns:
        match = re.match(pattern, clause)
        if match:
            name = _name(match.group("c"))
            if name and not re.fullmatch(rf"{WA}|chat|chats", name):
                return name
    return None


def _fix_hi(request, verb_text):
    if request.message and request.message.strip(" .!").lower() in MISHEARD_HI and re.search(
            r"\b(?:likho|likh|bhejo|bhej|send|bol|bolo)\b", verb_text):
        request.misheard = request.message.strip(" .!").lower() != "hi"
        request.message = "hi"
    return request


def _who(name, previous):
    if name in PRONOUNS:
        return previous
    if name in SELF_WORDS or name in ("khud ko", "apne aap"):
        return SELF
    return name


def parse(command, previous=None):
    """A Request, or None if this isn't a WhatsApp request. previous: the last contact (for "unko")."""
    t = _clean(command)
    if not t or re.search(r"\b(?:e-?mail|mail|gmail|email\w*)\b", t):
        return None  # "Dhruv ko mail bhej" is an email
    t = re.sub(r"^(?:unko|usko|isko|inko|unhen|unhe|unhein|inhen)\s+", "unhen ko ", t)  # "unko hi bhej"
    # compound: "<search / open X> aur <send something to unhen>"
    compound = re.match(r"^(?P<a>.+?)\s+(?:aur|and|then|phir|fir)\s+(?P<b>.+)$", t)
    if compound:
        first = _open_clause(compound.group("a"))
        if first:
            first = _who(first, previous)
            second = _send_clause(compound.group("b"))
            if second:
                contact, message = second
                contact = first if contact in PRONOUNS else _who(contact, previous)
                return _fix_hi(Request(contact, message), compound.group("b"))
            # "X search karo aur unhen message likho hi" where the second part has no contact of its own
            loose = re.match(rf"^(?:(?:\w+)\s+)?(?:{MEDIUM}\s+)?{SEND_VERB}(?:\s+{SEPARATOR})?(?:\s+(?P<m>.+))?$",
                             compound.group("b"))
            if loose:
                return _fix_hi(Request(first, _message(loose.group("m"))), compound.group("b"))
    sent = _send_clause(t)
    if sent:
        contact, message = sent
        contact = _who(contact, previous)
        if contact:
            return _fix_hi(Request(contact, message), t)
    opened = _open_clause(t)
    if opened:
        return Request(_who(opened, previous), None, action="open")
    return None


def without_relation(name):
    """'riya didi' -> 'riya' (to search again when the full name finds nothing), or None."""
    words = name.split()
    if len(words) > 1 and words[-1] in RELATIONS:
        return " ".join(words[:-1])
    if len(words) > 1 and words[0] in RELATIONS:
        return " ".join(words[1:])
    return None
