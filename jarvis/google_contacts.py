"""Google Contacts (People API): save, find, update and delete contacts in the user's Google account.

Contacts saved here sync to the phone (Android, or iPhone with Google contacts on), so they show up in WhatsApp too.
Needs the contacts scope: Google accounts connected before it existed say "connect google" once more.
"""
import logging
import re

from jarvis import google_auth

log = logging.getLogger(__name__)

SCOPE = google_auth.CONTACTS_SCOPE
FIELDS = "names,phoneNumbers,emailAddresses"
_warmed = {"done": False}


def connected():
    """Google is connected AND the sign-in allows contacts."""
    return google_auth.is_connected() and google_auth.has_scope(SCOPE)


def needs_reconnect():
    """Connected to Google, but from before the contacts permission was added."""
    return google_auth.is_connected() and not google_auth.has_scope(SCOPE)


def _people():
    return google_auth.service("people", "v1").people()


def _digits(phone):
    return re.sub(r"\D", "", phone or "")


def _plain(person):
    names = person.get("names") or [{}]
    phones = person.get("phoneNumbers") or []
    emails = person.get("emailAddresses") or []
    return {
        "name": (names[0].get("displayName") or names[0].get("unstructuredName") or "").strip(),
        "phone": _digits(phones[0].get("canonicalForm") or phones[0].get("value")) if phones else "",
        "email": (emails[0].get("value") or "").strip() if emails else "",
        "resource": person.get("resourceName", ""),
        "etag": person.get("etag", ""),
    }


def search(query, limit=10):
    """Contacts whose name, number or email matches query: [{"name", "phone", "email", "resource", "etag"}]."""
    people = _people()
    if not _warmed["done"]:  # Google's search cache needs one empty request first
        people.searchContacts(query="", readMask="names", pageSize=1).execute()
        _warmed["done"] = True
    result = people.searchContacts(query=query, readMask=FIELDS, pageSize=limit).execute()
    return [_plain(r.get("person") or {}) for r in result.get("results") or [] if r.get("person")]


def _name_parts(name):
    words = name.strip().split()
    given = words[0].title() if words else name
    family = " ".join(w.title() for w in words[1:])
    return {"givenName": given, **({"familyName": family} if family else {})}


def create(name, phone):
    """Save a new contact. phone: digits with the country code ("919876543210"). Returns its resource name."""
    body = {"names": [_name_parts(name)], "phoneNumbers": [{"value": "+" + _digits(phone), "type": "mobile"}]}
    person = _people().createContact(body=body, personFields=FIELDS).execute()
    return person.get("resourceName", "")


def update_phone(contact, phone):
    """Replace the first phone number of a contact found by search()."""
    body = {"etag": contact["etag"], "phoneNumbers": [{"value": "+" + _digits(phone), "type": "mobile"}]}
    _people().updateContact(resourceName=contact["resource"], updatePersonFields="phoneNumbers",
                            body=body, personFields=FIELDS).execute()


def delete(contact):
    _people().deleteContact(resourceName=contact["resource"]).execute()


def count():
    result = _people().connections().list(resourceName="people/me", personFields="names", pageSize=1).execute()
    return int(result.get("totalPeople") or result.get("totalItems") or 0)


def best_match(name, results):
    """The result whose name is exactly `name` (any case), else the only result, else None."""
    exact = [r for r in results if r["name"].lower() == name.lower()]
    if exact:
        return exact[0]
    return results[0] if len(results) == 1 else None
