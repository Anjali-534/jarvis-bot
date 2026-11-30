"""Contacts: save / look up / update / delete / count, in Jarvis and (mocked) Google Contacts."""
import json

import pytest
from fakes import FakePeople, person
from helpers import make_ctx

import config
from jarvis import google_auth
from jarvis.router import handle
from jarvis.skills import contacts, whatsapp


def saved():
    return json.loads(config.CONTACTS_FILE.read_text(encoding="utf-8")) if config.CONTACTS_FILE.exists() else {}


def seed(data):
    config.CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CONTACTS_FILE.write_text(json.dumps(data), encoding="utf-8")


def connect(scopes=(google_auth.CONTACTS_SCOPE,)):
    config.GOOGLE_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.GOOGLE_TOKEN_FILE.write_text(json.dumps({"token": "t", "scopes": list(scopes)}), encoding="utf-8")


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setattr(config, "LANGUAGE", "english")


@pytest.fixture
def google(monkeypatch):
    """Google connected with the contacts permission; the People API is a fake."""
    connect()
    fake = FakePeople([person("Dhruv Mehta", "+91 98123 45678", "dhruv@example.com", "people/d")])
    monkeypatch.setattr(google_auth, "service", lambda name, version: fake)
    return fake


# ---------------------------------------------------------------- understanding the phrasing
@pytest.mark.parametrize("command, name", [
    ("riya ka number save kar 98765 43210", "riya"), ("contact add karo mummy 9876543210", "mummy"),
    ("save contact riya sharma 98765 43210", "riya sharma"), ("save riya's number", "riya"),
    ("naya contact bana riya", "riya"), ("add riya to my contacts", "riya"),
    ("riya ka number save kar sirf jarvis mein", "riya"),
])
def test_clean_name(command, name):
    found = contacts.NUMBER.search(command)
    assert contacts.clean_name(command, found.span() if found else None) == name


# ---------------------------------------------------------------- saving
def test_save_hinglish_with_number(english):
    ctx = make_ctx(["yes"])
    assert handle(ctx, "Riya ka number save kar 98765 43210") == "save contact"
    assert ctx.voice.said[0] == "Save Riya as +91 98765 43210?"
    assert saved() == {"riya": "919876543210"}


def test_save_asks_for_a_missing_number_and_normalises_it():
    ctx = make_ctx(["98765 43210", "haan"])
    assert handle(ctx, "Riya ka number save kar") == "save contact"
    assert ctx.voice.said[0] == "Riya ka number bolo."
    assert ctx.voice.said[1] == "Riya ko +91 98765 43210 save karun?"
    assert saved() == {"riya": "919876543210"}
    assert ctx.voice.last.startswith("Saved! Riya")


def test_save_contact_add_karo_mummy(english):
    ctx = make_ctx(["yes"])
    handle(ctx, "contact add karo mummy 9876543210")
    assert saved() == {"mummy": "919876543210"}


def test_save_bad_number(english):
    ctx = make_ctx(["twelve"])
    handle(ctx, "save contact riya")
    assert "doesn't look like a valid phone number" in ctx.voice.last
    assert saved() == {}


def test_save_refused_saves_nothing(english):
    ctx = make_ctx(["no"])
    handle(ctx, "save contact riya 9876543210")
    assert ctx.voice.last == "Okay, I didn't save it." and saved() == {}


def test_save_also_goes_to_google(english, google):
    ctx = make_ctx(["yes"])
    handle(ctx, "save contact riya sharma 98765 43210")
    assert ctx.voice.said[0] == "Save Riya Sharma as +91 98765 43210 in Jarvis and Google Contacts?"
    assert google.created == [{"names": [{"givenName": "Riya", "familyName": "Sharma"}],
                               "phoneNumbers": [{"value": "+919876543210", "type": "mobile"}]}]
    assert "sync to your phone" in ctx.voice.last


def test_only_in_jarvis_skips_google(english, google):
    ctx = make_ctx(["yes"])
    handle(ctx, "save contact jarvis test 98765 43210 only in jarvis")
    assert "Google" not in ctx.voice.said[0]
    assert google.created == [] and saved() == {"jarvis test": "919876543210"}


def test_old_google_sign_in_asks_to_reconnect_once(english, monkeypatch):
    connect(scopes=["https://www.googleapis.com/auth/gmail.readonly"])
    handle(make_ctx(["yes"]), "save contact riya 9876543210")
    first = make_ctx(["yes"])
    handle(first, "save contact dhruv 9876500000")
    assert "connect google" not in first.voice.last  # only once ever
    assert (config.DATA_DIR / contacts.ASKED_FILE).exists()


def test_reconnect_hint_wording(english):
    connect(scopes=["https://www.googleapis.com/auth/gmail.readonly"])
    ctx = make_ctx(["yes"])
    handle(ctx, "save contact riya 9876543210")
    assert "say 'connect google' once more and allow Contacts" in ctx.voice.last


# ---------------------------------------------------------------- duplicates
def test_similar_name_asks_to_update(english):
    seed({"riya sharma": "919811112222"})
    ctx = make_ctx(["yes"])
    handle(ctx, "save contact riya 98765 43210")
    assert ctx.voice.said[0] == "You already have Riya Sharma as +91 98111 12222. Update it?"
    assert saved() == {"riya sharma": "919876543210"}


def test_similar_name_no_saves_a_new_one(english):
    seed({"riya sharma": "919811112222"})
    ctx = make_ctx(["no", "yes"])
    handle(ctx, "save contact riya 98765 43210")
    assert ctx.voice.said[1] == "Save Riya as +91 98765 43210?"
    assert saved() == {"riya sharma": "919811112222", "riya": "919876543210"}


def test_same_name_no_keeps_it(english):
    seed({"riya": "919811112222"})
    ctx = make_ctx(["no"])
    handle(ctx, "save contact riya 98765 43210")
    assert ctx.voice.last == "Okay, I left Riya as it is." and saved() == {"riya": "919811112222"}


def test_same_number_already_saved(english):
    seed({"riya": "919876543210"})
    ctx = make_ctx()
    handle(ctx, "save contact riya 98765 43210")
    assert ctx.voice.last == "Riya is already saved with that number."


# ---------------------------------------------------------------- lookups, update, delete, count
def test_lookup_jarvis_then_google(english, google):
    seed({"riya": "919811112222"})
    ctx = make_ctx()
    assert handle(ctx, "riya ka number kya hai") == "contact number"
    assert ctx.voice.last == "Riya: +91 98111 12222."
    handle(ctx, "what's dhruv's number")
    assert ctx.voice.last == "Dhruv Mehta: +91 98123 45678 (from Google Contacts)."


def test_lookup_unknown(english):
    ctx = make_ctx()
    handle(ctx, "riya ka number kya hai")
    assert "I don't have a number for Riya" in ctx.voice.last


def test_whatsapp_and_email_use_google_contacts(english, google):
    assert whatsapp.find_number("dhruv") == ("Dhruv Mehta", "919812345678", "")
    assert contacts.lookup_email("dhruv") == ("Dhruv Mehta", "dhruv@example.com")


def test_update_number(english, google):
    seed({"riya": "919811112222"})
    ctx = make_ctx(["98765 00000", "yes"])
    assert handle(ctx, "update riya's number") == "update contact"
    assert ctx.voice.said[1] == "Change Riya's number to +91 98765 00000?"
    assert saved() == {"riya": "919876500000"}
    assert google.created  # not in Google yet: added there


def test_update_in_google_too(english, google):
    seed({"dhruv mehta": "919812345678"})
    handle(make_ctx(["yes"]), "change dhruv mehta's number to 9876500000")
    assert google.updated == [("people/d", "phoneNumbers", {"etag": "etag-people/d", "phoneNumbers": [
        {"value": "+919876500000", "type": "mobile"}]})]


def test_delete_confirms(english, google):
    seed({"dhruv mehta": "919812345678"})
    ctx = make_ctx(["no"])
    handle(ctx, "delete contact dhruv mehta")
    assert ctx.voice.said[0] == "Delete Dhruv Mehta (+91 98123 45678) from Jarvis and Google Contacts?"
    assert saved() and google.deleted == []
    handle(make_ctx(["yes"]), "delete contact dhruv mehta")
    assert saved() == {} and google.deleted == ["people/d"]


def test_delete_hinglish(english):
    seed({"riya": "919811112222"})
    handle(make_ctx(["yes"]), "riya ka contact delete kar")
    assert saved() == {}


def test_count(english, google):
    seed({"riya": "1", "mom": "2"})
    ctx = make_ctx()
    assert handle(ctx, "how many contacts do i have") == "count contacts"
    assert ctx.voice.last == "You have 2 contacts in Jarvis. Google Contacts has 1."


def test_pick():
    options = ["Riya Sharma", "Riya Gupta", "Riya K"]
    assert contacts.pick("the second one", options) == 1
    assert contacts.pick("doosra", options) == 1
    assert contacts.pick("riya gupta", options) == 1
    assert contacts.pick("nobody", options) is None
