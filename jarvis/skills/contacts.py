"""Contacts: save, look up, update, delete and count, in Jarvis (data/contacts.json) and Google Contacts.

"save contact Riya 98765 43210", "Riya ka number save kar" (asks for the number), "Riya ka number kya hai?",
"update Riya's number", "delete contact Riya", "how many contacts do I have".

With Google connected (and the contacts permission), a saved contact also goes to Google Contacts, which syncs to
the phone, so it shows up in WhatsApp too. "...sirf Jarvis mein" / "only in Jarvis" keeps it on the laptop.
Lookups for WhatsApp, email and calls go: Jarvis contacts -> Google Contacts -> (WhatsApp Desktop's own search).
"""
import difflib
import json
import logging
import re

import config
from jarvis import google_contacts, persona, turns
from jarvis.google_auth import friendly_errors
from jarvis.router import SpokenError, skill, speak_list
from jarvis.skills import whatsapp

log = logging.getLogger(__name__)

NUMBER = re.compile(r"\+?\d[\d\s-]{7,}\d")
LOCAL_ONLY = re.compile(r"\b(?:(?:only|sirf|just)\s+(?:in\s+|to\s+)?jarvis(?:\s+(?:mein|me|main|pe))?|jarvis\s+(?:only|mein\s+hi|"
                        r"me\s+hi)|not\s+(?:in\s+|to\s+|on\s+)?google|google\s+(?:mein|me|pe)\s+(?:nahi|mat))\b")
FILE = re.compile(r"\bcontacts?\.\w{2,5}\b|\bcontacts?\s+(?:file|folder|dot\s+json)\b")
# words that are never part of a name in "Riya ka number save kar", "add contact Riya", "save Riya's number"
FILLER = set("""
save saved add create store new naya nayi a an the contact contacts number numbers phone mobile cell no nambar ka ki
ke ko kar karo kardo karde kr krdo do de dena dijiye lo le lena please plz yaar zara bhai only sirf just in on to
of for with named called as my mere mera meri mein me main hi hai is it this that whatsapp google bana banao daal dal
daalo likh likho number's what whats what's tell give find show batao bata bolo kya kitna update change edit correct badal
badlo badal delete remove erase hata hatao mita mitao it's isko usko ye yeh wo woh
""".split())
ORDINALS = {"first": 0, "1": 0, "one": 0, "pehla": 0, "pehli": 0, "pahla": 0, "second": 1, "2": 1, "two": 1,
            "doosra": 1, "dusra": 1, "doosri": 1, "third": 2, "3": 2, "three": 2, "teesra": 2, "tisra": 2}
ASKED_FILE = "google_contacts_asked"


def hl(hinglish, english):
    return hinglish if persona.hinglish() else english


def clean_name(text, number_span=None):
    """The name in 'riya ka number save kar 98765 43210' -> 'riya'."""
    if number_span:
        text = text[:number_span[0]] + " " + text[number_span[1]:]
    text = LOCAL_ONLY.sub(" ", text.lower())
    text = re.sub(r"'s\b|’s\b", " ", text)
    words = [w for w in re.findall(r"[a-zऀ-ॿ][a-zऀ-ॿ.'-]*", text) if w not in FILLER]
    return " ".join(words).strip(" .'-")


def title(name):
    return " ".join(w[:1].upper() + w[1:] for w in name.split())


def find_local(name):
    """(saved key, number) for a name in Jarvis's contacts (exact, then fuzzy), or None."""
    contacts = whatsapp.load_contacts()
    found = whatsapp.resolve_contact(name, contacts)
    if found and not found[2]:
        return found[0], found[1]
    return None


def similar_local(name):
    """Saved names close to `name`: the same, one containing the other ('riya' / 'riya sharma'), or a near spelling."""
    name = name.lower()
    names = list(whatsapp.load_contacts())
    hits = [n for n in names if n == name]
    hits += [n for n in names if n not in hits and (re.search(rf"\b{re.escape(name)}\b", n)
                                                    or re.search(rf"\b{re.escape(n)}\b", name))]
    hits += [n for n in difflib.get_close_matches(name, names, n=3, cutoff=0.8) if n not in hits]
    return hits


def google_search(name):
    """Google Contacts matches (when connected with the contacts permission), or []."""
    if not google_contacts.connected():
        return []
    try:
        return google_contacts.search(name)
    except SpokenError:
        raise
    except Exception as exc:
        log.warning("[contacts] Google search failed: %s", exc)
        return []


def lookup(name):
    """(display name, number digits, "jarvis" | "google") for a name, or None: Jarvis first, then Google."""
    local = find_local(name)
    if local:
        return title(local[0]), local[1], "jarvis"
    match = google_contacts.best_match(name, [r for r in google_search(name) if r["phone"]])
    if match:
        return match["name"] or title(name), whatsapp.normalize_number(match["phone"]) or match["phone"], "google"
    return None


def lookup_email(name):
    """(display name, address) from Google Contacts, or None."""
    match = google_contacts.best_match(name, [r for r in google_search(name) if r["email"]])
    return (match["name"] or title(name), match["email"]) if match else None


def delete_local(key):
    data = whatsapp.raw_contacts()
    real = next((k for k in data if str(k).strip().lower() == key.lower()), None)
    if real is None:
        return False
    del data[real]
    config.CONTACTS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def reconnect_hint():
    """Once ever: Google is connected from before contacts were added, so say how to allow them."""
    if not google_contacts.needs_reconnect():
        return ""
    flag = config.DATA_DIR / ASKED_FILE
    if flag.exists():
        return ""
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("asked", encoding="utf-8")
    except OSError:
        pass
    return hl(" Phone pe bhi chahiye to ek baar 'connect google' bolo aur Contacts allow karo.",
              " To put contacts on your phone too, say 'connect google' once more and allow Contacts.")


def _ask_number(ctx, name):
    answer = ctx.ask(hl(f"{title(name)} ka number bolo.", f"What's {title(name)}'s number?"))
    return whatsapp.normalize_number(answer) if answer else None


def _google_save(name, number):
    """Create the Google contact; returns '' or a short note about what went wrong."""
    try:
        google_contacts.create(name, number)
        return ""
    except SpokenError as exc:
        return f" {exc}"
    except Exception as exc:
        log.warning("[contacts] Google create failed: %s", exc)
        return hl(" Google Contacts mein save nahi hua, baad mein try karna.", " Google Contacts didn't take it, though.")


def _google_update(name, number):
    results = [r for r in google_search(name) if r["phone"] or r["name"]]
    match = google_contacts.best_match(name, results)
    if match is None:
        return _google_save(name, number)
    try:
        google_contacts.update_phone(match, number)
        return ""
    except Exception as exc:
        log.warning("[contacts] Google update failed: %s", exc)
        return hl(" Google Contacts update nahi hua.", " Google Contacts didn't update, though.")


def _update(ctx, key, number, google):
    with turns.finish(f"{title(key)} ka number badal diya tha", f"{title(key)}'s number had already been changed"):
        whatsapp.save_contact(key, number)
        note = _google_update(key, number) if google else ""
    return hl(f"Ho gaya, {title(key)} ka number ab {whatsapp.spoken_number(number)} hai.",
              f"Done. {title(key)} is now {whatsapp.spoken_number(number)}.") + note


# ---------------------------------------------------------------- skills
SAVE_VERB = r"(?:save|add|store|create|bana\w*|daal\w*|dal\b|likh\w*)"
THING = r"(?:contacts?|number|nambar)\b"


@skill("save contact",
       rf"^(?:please\s+)?(?:{SAVE_VERB})\b.*\b{THING}",
       rf"\b{THING}\b.*\b(?:{SAVE_VERB})\b",
       r"^(?:please\s+)?(?:add|save)\s+.+\s+to\s+(?:my\s+)?contacts\b",
       r"^(?:naya|nayi|new)\s+contact\b",
       category="contacts", help=["save contact Riya 98765 43210", "Riya ka number save kar", "add contact mummy 9876543210"],
       params={"name": "the person's name", "number?": "phone number digits, if said"},
       command="save contact {name}[ {number}]", confirms=True,
       keywords=("number save", "contact save", "contact add", "naya contact", "number add", "number daal",
                 "save contact", "add contact", "number likh"))
@friendly_errors
def save_contact(ctx, command, match):
    if FILE.search(command) or re.search(r"\b(?:what|kya|kitne|kitna|how many|delete|remove|hata\w*|update|"
                                          r"change|badal\w*|send|bhej\w*)\b", command):
        return None
    local_only = bool(LOCAL_ONLY.search(command))
    found = NUMBER.search(command)
    name = clean_name(command, found.span() if found else None)
    if not name:
        name = clean_name(ctx.ask(hl("Kis naam se save karun?", "What name should I save it under?")))
        if not name:
            return persona.line("never_mind")
    number = whatsapp.normalize_number(found.group()) if found else _ask_number(ctx, name)
    if not number:
        return hl("Ye number sahi nahi lag raha. 10 digit ka mobile number bolo.",
                  "That doesn't look like a valid phone number. Say the 10-digit mobile number.")
    google = not local_only and google_contacts.connected()
    for existing in similar_local(name)[:1]:
        old = whatsapp.load_contacts()[existing]
        if old == number and existing == name.lower():
            return hl(f"{title(existing)} pehle se isi number pe saved hai.",
                      f"{title(existing)} is already saved with that number.")
        if ctx.confirm(hl(f"{title(existing)} pehle se saved hai, {whatsapp.spoken_number(old)}. Usko update karun?",
                          f"You already have {title(existing)} as {whatsapp.spoken_number(old)}. Update it?")):
            return _update(ctx, existing, number, google)
        if existing == name.lower():
            return hl(f"Theek hai, {title(existing)} ko waisa hi rehne diya.", f"Okay, I left {title(existing)} as it is.")
    where = hl(" Jarvis aur Google Contacts mein", " in Jarvis and Google Contacts") if google else ""
    if not ctx.confirm(hl(f"{title(name)} ko {whatsapp.spoken_number(number)}{where} save karun?",
                          f"Save {title(name)} as {whatsapp.spoken_number(number)}{where}?")):
        return hl("Theek hai, save nahi kiya.", "Okay, I didn't save it.")
    with turns.finish(f"{title(name)} save ho gaya tha", f"{title(name)} had already been saved"):
        whatsapp.save_contact(name, number)
        note = _google_save(name, number) if google else ""
    phone = hl(" Phone pe bhi aa jayega.", " It'll sync to your phone too.") if google and not note else ""
    return hl(f"Saved! {title(name)} ab contacts mein hai.", f"Saved {title(name)}.") + phone + note + \
        ("" if google or local_only else reconnect_hint())


@skill("contact number",
       r"^(?:please\s+)?(?:what(?:'s| is)|tell me|give me|find|show me|read(?: me)?)\s+(?:me\s+)?(.+?)(?:'s|s)\s+"
       r"(?:phone\s+|mobile\s+|whatsapp\s+)?number\??$",
       r"^(?!.*\b(?:update|change|edit|correct|delete|remove|erase|save|add|store|send|share)\b)"
       r"(.+?)(?:'s|s)\s+(?:phone\s+|mobile\s+)?number\??$",
       r"^(.+?)\s+(?:ka|ki|ke)\s+(?:phone\s+|mobile\s+)?(?:number|no|nambar)\s*(?:kya|kitna|bata\w*|bol\w*|do|de|dikha\w*)?"
       r"(?:\s+(?:hai|h|he|tha))?\s*\??$",
       category="contacts", help=["Riya ka number kya hai?", "what's Dhruv's number"],
       params={"name": "whose number"}, command="what is {name}'s number",
       keywords=("number kya", "ka number", "whose number", "number bata"))
@friendly_errors
def contact_number(ctx, command, match):
    if re.search(r"\b(?:my|mera|meri)\s+(?:phone\s+)?number\b|\bwrong number\b|\bnumber of\b", command):
        return None
    name = clean_name(command)
    if not name:
        return None
    found = lookup(name)
    if not found:
        return hl(f"{title(name)} ka number mere paas nahi hai. 'Save contact {title(name)}' bolo aur number batao.",
                  f"I don't have a number for {title(name)}. Say save contact {title(name)} and the number.")
    display, number, source = found
    where = hl(" (Google Contacts se)", " (from Google Contacts)") if source == "google" else ""
    return f"{display}: {whatsapp.spoken_number(number)}{where}."


@skill("update contact",
       rf"\b(?:update|change|edit|correct|badal\w*|badl\w*)\b.*\b{THING}",
       rf"\b{THING}\b.*\b(?:update|change|badal\w*|badl\w*|edit)\b",
       category="contacts", help=["update Riya's number", "Riya ka number change kar 98765 00000"],
       params={"name": "whose contact", "number?": "the new number, if said"},
       command="update {name}'s number[ to {number}]", confirms=True,
       keywords=("number update", "number change", "number badal", "contact update"))
@friendly_errors
def update_contact(ctx, command, match):
    if FILE.search(command):
        return None
    found = NUMBER.search(command)
    name = clean_name(command, found.span() if found else None)
    if not name:
        return None
    local = find_local(name)
    key = local[0] if local else None
    google = not LOCAL_ONLY.search(command) and google_contacts.connected()
    if key is None and not google:
        return hl(f"{title(name)} contacts mein nahi hai. Pehle save karo.",
                  f"I don't have {title(name)} in your contacts. Say save contact {title(name)} first.")
    number = whatsapp.normalize_number(found.group()) if found else _ask_number(ctx, key or name)
    if not number:
        return hl("Ye number sahi nahi lag raha.", "That doesn't look like a valid phone number.")
    who = title(key or name)
    if not ctx.confirm(hl(f"{who} ka number {whatsapp.spoken_number(number)} kar dun?",
                          f"Change {who}'s number to {whatsapp.spoken_number(number)}?")):
        return hl("Theek hai, kuch nahi badla.", "Okay, I didn't change it.")
    return _update(ctx, key or name, number, google)


@skill("delete contact",
       r"\b(?:delete|remove|erase)\s+(?:the\s+|my\s+)?contact\b",
       r"\b(?:delete|remove|erase)\s+.+?(?:'s)?\s+(?:number|contact)\b",
       r"\b(?:contact|number)\b.*\b(?:delete|remove|hata\w*|mita\w*|nikal\w*)\b",
       category="contacts", help=["delete contact Riya", "Riya ka contact delete kar"],
       params={"name": "whose contact"}, command="delete contact {name}", risky=True, confirms=True,
       keywords=("contact delete", "contact hata", "number delete", "delete contact"))
@friendly_errors
def delete_contact(ctx, command, match):
    if FILE.search(command):
        return None
    name = clean_name(command)
    if not name:
        return None
    local = find_local(name)
    google_match = None
    if not LOCAL_ONLY.search(command):
        google_match = google_contacts.best_match(name, google_search(name))
    if not local and not google_match:
        return hl(f"{title(name)} naam ka koi contact nahi mila.", f"I couldn't find a contact called {title(name)}.")
    who = title(local[0]) if local else google_match["name"]
    number = local[1] if local else whatsapp.normalize_number(google_match["phone"]) or google_match["phone"]
    places = [p for p, there in (("Jarvis", local), ("Google Contacts", google_match)) if there]
    where = " aur ".join(places) if persona.hinglish() else " and ".join(places)
    shown = f" ({whatsapp.spoken_number(number)})" if number else ""
    if not ctx.confirm(hl(f"{who}{shown} ko {where} se delete kar dun?", f"Delete {who}{shown} from {where}?")):
        return hl("Theek hai, delete nahi kiya.", "Okay, I kept it.")
    note = ""
    with turns.finish(f"{who} delete ho gaya tha", f"{who} had already been deleted"):  # from both places, or neither
        if local:
            delete_local(local[0])
        if google_match:
            try:
                google_contacts.delete(google_match)
            except Exception as exc:
                log.warning("[contacts] Google delete failed: %s", exc)
                note = hl(" Google se delete nahi hua.", " Google Contacts didn't delete it, though.")
    return hl(f"{who} delete ho gaya.", f"Deleted {who}.") + note


@skill("count contacts",
       r"\bhow many contacts\b", r"\b(?:kitne|kitna)\s+contacts?\b", r"\bcontacts?\s+(?:kitne|kitna)\b",
       r"\bcount (?:my |all )?contacts\b", r"\bnumber of contacts\b",
       category="contacts", help=["how many contacts do I have"], params={}, command="how many contacts do i have",
       keywords=("kitne contacts", "contacts count", "how many contacts"))
@friendly_errors
def count_contacts(ctx, command, match):
    local = len(whatsapp.load_contacts())
    text = hl(f"Jarvis mein {local} contact{'s' if local != 1 else ''} hain.",
              f"You have {local} contact{'s' if local != 1 else ''} in Jarvis.")
    if google_contacts.connected():
        try:
            total = google_contacts.count()
            text += hl(f" Google Contacts mein {total}.", f" Google Contacts has {total}.")
        except Exception as exc:
            log.warning("[contacts] Google count failed: %s", exc)
    return text


@skill("list contacts", r"\b(?:list|show|read|dikha\w*|bata\w*)\b.*\b(?:my\s+|saare\s+|all\s+)?contacts\b(?!\.)",
       r"^(?:my\s+)?contacts(?:\s+list)?$",
       category="contacts", help=["list my contacts"])
def list_contacts(ctx, command, match):
    if FILE.search(command) or re.search(r"\bhow many|kitne\b", command):
        return None
    names = sorted(title(n) for n in whatsapp.load_contacts())
    if not names:
        return hl("Abhi koi contact saved nahi hai.", "You haven't saved any contacts yet.")
    return speak_list(ctx, hl(f"{len(names)} contacts:", f"You have {len(names)} contacts:"), names)


def pick(answer, options):
    """'the second one' / 'doosra' / 'riya sharma' -> an index into options, or None."""
    answer = (answer or "").lower().strip()
    for word in re.findall(r"[a-z0-9]+", answer):
        if word in ORDINALS and ORDINALS[word] < len(options):
            return ORDINALS[word]
    lowered = [o.lower() for o in options]
    if answer in lowered:
        return lowered.index(answer)
    close = difflib.get_close_matches(answer, lowered, n=1, cutoff=0.6)
    if close:
        return lowered.index(close[0])
    hits = [i for i, o in enumerate(lowered) if answer and answer in o]
    return hits[0] if len(hits) == 1 else None
