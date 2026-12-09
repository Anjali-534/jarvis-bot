"""The offline Windows voices: the classic SAPI ones and the newer OneCore ones (Settings > Time & language > Speech
> Add voices installs those, e.g. "Microsoft Hemant - Hindi (India)", male, and "Kalpana", female). SAPI.SpVoice can
speak with a OneCore voice when given its token (checked live with "Microsoft Mark", which is OneCore-only).

    hindi = sapi_voices.find("hi", male=True)   # Voice or None
    sapi.Voice = hindi.token
"""
import logging

log = logging.getLogger(__name__)

CATEGORIES = (r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices",
              r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices")
# Windows language ids (hex, as the voice tokens give them)
LANGUAGE_IDS = {"hi": {"439"}, "en": {"409", "809", "4009", "c09", "1009", "1409", "1809", "1c09", "2009", "2409",
                                      "2809", "2c09", "3009", "3409", "3c09", "4409", "4809"}}
INSTALL_HINT = ("I don't have an offline Hindi voice, so when the internet voice is down I'll show Hindi replies on "
                "screen instead. To add one: Windows Settings, Time and language, Speech, Add voices, Hindi.")


class Voice:
    def __init__(self, name, languages, gender, token=None, category=""):
        self.name, self.languages, self.gender, self.token, self.category = name, languages, gender, token, category

    @property
    def male(self):
        return (self.gender or "").lower() == "male"

    def speaks(self, language):
        return bool(self.languages & LANGUAGE_IDS.get(language, {language}))

    def __repr__(self):
        return f"Voice({self.name!r}, {sorted(self.languages)}, {self.gender!r})"


def installed():
    """Every voice SAPI can use, OneCore ones included. [] when SAPI isn't there (not Windows, no comtypes)."""
    try:
        import comtypes.client
    except Exception:
        return []
    voices, seen = [], set()
    for category_id in CATEGORIES:
        try:
            category = comtypes.client.CreateObject("SAPI.SpObjectTokenCategory")
            category.SetId(category_id, False)
            tokens = category.EnumerateTokens()
        except Exception as exc:
            log.debug("[voice] couldn't list %s: %s", category_id, exc)
            continue
        for i in range(tokens.Count):
            token = tokens.Item(i)
            try:
                name = token.GetAttribute("Name") or token.GetDescription()
                languages = {x.strip().lower() for x in (token.GetAttribute("Language") or "").split(";") if x.strip()}
                gender = token.GetAttribute("Gender") or ""
            except Exception:
                continue
            if name in seen:
                continue
            seen.add(name)
            voices.append(Voice(name, languages, gender, token, category_id.rsplit("\\", 2)[-2]))
    return voices


def pick(voices, language, male=True, wanted=""):
    """The best voice for `language` ('hi' / 'en'): `wanted` (part of its name) if installed, else the assistant's
    gender, else any. None if no voice speaks it."""
    speaking = [v for v in voices if v.speaks(language)]
    if wanted:
        named = [v for v in speaking if wanted.lower() in v.name.lower()]
        if named:
            return named[0]
    same = [v for v in speaking if v.male == male]
    return (same or speaking or [None])[0]


def find(language, male=True, wanted=""):
    return pick(installed(), language, male, wanted)
