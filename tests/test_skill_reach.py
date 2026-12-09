"""Every skill the AI can call is reachable by at least 3 natural phrasings, English and Hinglish.

"Reachable" = a regex skill handles the phrase directly, or (when no regex does) the local pre-filter puts the skill's
tool on the shortlist the AI chooses from. Before this, "Riya ka number save kar" reached neither, and Jarvis said
"contact save karna main abhi nahi kar sakta, koi tool nahi hai".
"""
import json

import pytest
from helpers import make_ctx

import config
from jarvis import intent, router

HINGLISH = {"ka", "ki", "ke", "ko", "kar", "karo", "kar do", "laga", "bhej", "khol", "hai", "mein", "baje", "kal",
            "padh", "bata", "do", "de", "chalu", "band", "rok", "badha", "hata", "kahan", "chala", "bajao", "rakh",
            "dila", "dilana", "uthana", "kitne", "kaunsa", "kaisa", "kaisi", "jao", "naam", "sab", "le", "hain", "karo", "pe"}

PHRASINGS = {
    "set_alarm": ["alarm laga 6:30 baje", "kal subah 7 baje uthana", "set an alarm for 5 pm called gym",
                  "har weekday 7 baje alarm", "wake me up at 6 am"],
    "list_alarms": ["list my alarms", "kaun se alarm lage hain", "show my alarms"],
    "cancel_alarm": ["cancel the 7 am alarm", "gym wala alarm hata do", "delete all alarms"],
    "remember": ["remember that dhruv's birthday is 12 feb", "yaad rakhna ki meri bike ki service march mein hai",
                 "remember my locker code is in the blue diary"],
    "recall_memory": ["dhruv ka birthday kab hai", "what do you know about me", "when is dhruv's birthday"],
    "forget_memory": ["forget that", "bhool ja ki meri bike ki service march mein hai", "forget my locker code"],
    "update_memory": ["update: dhruv's birthday is 14 feb", "update memory dhruv's birthday is 14 feb",
                      "dhruv ka birthday 14 feb hai, update kar"],
    "app_agent": ["notepad mein likh shopping list", "calculator mein 45 into 12 kar", "in chrome, open a new tab",
                  "settings mein bluetooth wala page khol"],
    "save_contact": ["save contact riya 98765 43210", "riya ka number save kar 98765 43210",
                     "contact add karo mummy 9876543210", "riya ka number save kar", "add riya to my contacts",
                     "naya contact bana riya 9876543210"],
    "contact_number": ["riya ka number kya hai", "what's dhruv's number", "tell me riya's phone number"],
    "update_contact": ["update riya's number", "riya ka number change kar 98765 00000", "change dhruv's number to 9876500000"],
    "delete_contact": ["delete contact riya", "riya ka contact delete kar", "remove riya's number"],
    "count_contacts": ["how many contacts do i have", "kitne contacts hain", "count my contacts"],
    "take_note": ["take a note buy milk", "note down the meeting is at 5", "ek note bana doodh lana hai"],
    "timer": ["set a timer for 5 minutes", "5 minute ka timer laga", "start a timer for 10 minutes"],
    "reminder": ["remind me in 10 minutes to drink water", "10 minute baad paani peene ki yaad dilana",
                 "remind me at 6 pm to call mom"],
    "now_playing": ["what's playing", "kaunsa gaana chal raha hai", "what song is this"],
    "whatsapp_call": ["call mom on whatsapp", "riya ko whatsapp call karo", "whatsapp video call dhruv"],
    "whatsapp_read": ["read my last whatsapp message from riya", "riya ka last message padh",
                      "what did riya say on whatsapp"],
    "whatsapp_message": ["send a whatsapp to mom saying i'll be late", "riya ko whatsapp kar ki main late hoon",
                         "mummy ko msg bhej khana kha liya", "open whatsapp and message riya that i'm late"],
    "email_draft": ["email dhruv saying the demo is at 5", "write an email to riya about the trip",
                    "dhruv ko email kar ki demo 5 baje hai"],
    "calendar_add": ["add meeting with dhruv tomorrow at 5 pm", "schedule dentist on monday at 11",
                     "kal 5 baje dhruv ke saath meeting rakh"],
    "calendar_cancel": ["cancel my 5 pm meeting", "5 baje wali meeting cancel kar", "delete the dentist event"],
    "wifi": ["turn off wifi", "wifi band kar", "wifi status"],
    "bluetooth": ["turn on bluetooth", "bluetooth chalu kar", "switch off bluetooth"],
    "theme": ["dark mode on", "switch to light mode", "dark mode chalu kar"],
    "do_not_disturb": ["do not disturb on", "dnd off", "dnd chalu kar"],
    "battery_saver": ["battery saver on", "battery saver chalu kar", "turn off battery saver"],
    "power_mode": ["best performance mode", "balanced power mode", "best performance mode laga"],
    "settings_page": ["open display settings", "display settings khol", "open bluetooth settings"],
    "web_search": ["search the web for the latest iphone", "look up petrol price in mumbai today",
                   "internet pe search karo latest iphone"],
    "routine": ["start work mode", "movie mode", "work mode chalu kar"],
    "type_text": ["type hello, how are you", "type kar hello kaise ho", "type in terminal git status"],
    "keyboard_shortcut": ["select all", "copy", "sab select kar"],
    "edit_text": ["delete last word", "ye line hata do", "replace hello with hi", "bold kar do"],
    "default_browser": ["make chrome my default browser", "chrome ko default browser bana do",
                        "default browser set kar do chrome"],
    "taskbar": ["move the taskbar to the left", "taskbar left mein kar", "taskbar center kar do"],
    "wallpaper": ["set my wallpaper to beach.jpg", "wallpaper badal do sunset", "sunset ko wallpaper bana do"],
    "screen_timeout": ["set the screen timeout to 10 minutes", "screen timeout 10 minute kar",
                       "sleep timeout 30 minute kar do"],
    "startup_app": ["remove spotify from startup", "startup se spotify hata do", "spotify ko startup se hata do"],
    "bluetooth_connect": ["connect my headphones on bluetooth", "bluetooth device boat connect kar",
                          "boat ko bluetooth se connect karo"],
    "settings_task": ["resolution ki setting badal do", "change the text size setting please",
                      "settings mein mouse pointer bada kar do"],
    "install_app": ["install vlc", "spotify install kar", "vlc install karo"],
    "uninstall_app": ["uninstall zoom", "zoom uninstall kar", "uninstall the zoom app"],
    "switch_window": ["switch to chrome", "chrome pe switch kar", "go to notepad window"],
    "window": ["minimize chrome", "maximize this window", "chrome chhota kar"],
    "open_file": ["open my resume", "meri resume khol", "open the acme pitch deck file"],
    "find_file": ["find the acme pitch deck", "where is my resume", "meri resume kahan hai"],
    "rename_file": ["rename notes.txt to ideas.txt", "notes.txt ka naam ideas.txt kar", "rename the file notes.txt to todo.txt"],
    "move_file": ["move resume to documents", "resume ko documents mein move kar", "move notes.txt to the desktop"],
    "delete_file": ["delete old notes.txt", "purani notes.txt delete kar", "delete the file notes.txt"],
    "volume": ["volume up", "awaaz badha do", "volume up by 20"],
    "media": ["pause the music", "gaana rok do", "resume"],
    "power": ["shut down the laptop", "laptop band kar do", "restart in 10 minutes"],
    "play": ["play arijit singh songs", "arijit ke gaane bajao", "play lofi beats on youtube"],
    "git_pull": ["pull jarvis", "jarvis ko pull kar", "git pull jarvis"],
    "run_project": ["run acme backend", "acme backend chala", "start the acme backend project"],
    "restart_app": ["restart spotify", "spotify restart kar", "restart chrome"],
    "open": ["open chrome", "chrome khol", "open vs code and notepad"],
    "close": ["close chrome", "chrome band kar", "close notepad"],
    "click": ["click the save button", "save pe click karo", "sign in par click kar"],
    "weather": ["what's the weather", "kal mumbai ka mausam kaisa hai", "weather in mumbai tomorrow"],
    "air_quality": ["what's the aqi", "noida ki hawa kaisi hai", "air quality in noida"],
    "sing": ["sing me a song", "mere liye ek gaana gaa do", "ek lori suna", "monday pe gaana bana"],
}


@pytest.fixture
def world(recorded_skills, monkeypatch):
    for sk in router.SKILLS:  # data-dependent skills: count them as reached when their regex takes the phrase
        if sk.name == "recall memory":
            monkeypatch.setattr(sk, "handler", lambda ctx, cmd, m, name=sk.name: f"<{name}>")
        if sk.name == "clear notes":  # the real one: it steps aside for "delete notes.txt" (a file)
            from jarvis.skills import notes

            monkeypatch.setattr(sk, "handler", notes.clear_notes)
    config.CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.CONTACTS_FILE.write_text(json.dumps({"mom": "919876543210", "riya": "919811112222"}), encoding="utf-8")


def reaches(tool, phrase):
    """How the phrase reaches the tool's skill: "regex", "shortlist", or None."""
    sk = next(t[3] for t in intent.tools() if t[0] == tool)
    handled = router.handle(make_ctx(), phrase)
    if handled in {sk.name, *sk.also}:
        return "regex"
    if handled == "ai" and tool in intent.shortlist(make_ctx(), phrase):
        return "shortlist"
    return None


def test_every_tool_has_phrasings():
    tools = {name for name, *_ in intent.tools()}
    assert tools - set(PHRASINGS) == set(), "add 3+ phrasings (English and Hinglish) for these tools"
    for tool, phrases in PHRASINGS.items():
        assert len(phrases) >= 3, tool
        assert any(set(p.split()) & HINGLISH for p in phrases), f"{tool}: needs a Hinglish phrasing"


@pytest.mark.parametrize("tool, phrase", [(t, p) for t, ps in PHRASINGS.items() for p in ps])
def test_phrasing_reaches_its_skill(world, tool, phrase):
    assert reaches(tool, phrase), f"{phrase!r} reaches neither the {tool} skill nor its shortlist"


@pytest.mark.parametrize("phrase", ["Riya ka number save kar 98765 43210", "contact add karo mummy 9876543210",
                                    "Riya ka number save kar"])
def test_the_reported_phrases_reach_save_contact_directly(world, phrase):
    assert router.handle(make_ctx(), phrase) == "save contact"
