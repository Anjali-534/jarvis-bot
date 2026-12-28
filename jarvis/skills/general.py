"""Small talk, time/date, exit/sleep, help, calculator and jokes."""
import logging
import ast
import math
import operator
import random
import re
from datetime import datetime

import config
from jarvis import language as reply_lang, persona
from jarvis.router import skill, speak_list
from jarvis.timeparse import NUMBER_WORDS

log = logging.getLogger(__name__)

PC_WORDS = re.compile(r"\b(?:laptop|pc|computer|system|windows)\b")


def time_of_day(now=None):
    hour = (now or datetime.now()).hour
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"


# ---------------------------------------------------------------- exit / sleep
@skill(
    "exit",
    r"^(?:please\s+)?(?:exit|quit|bye|bye bye|goodbye|good bye|see you|see you later|that's all|that is all)(?:\s+jarvis)?$",
    r"^(?:please\s+)?(?:turn off|shut ?down|stop|close|exit|quit|bye|goodbye)\s+(?:jarvis|yourself)$",
    r"^(?:बाय|बाय बाय|अलविदा)$",  # Hindi speech recognition writes "bye" in Devanagari
    category="general", help=["goodbye", "turn off Jarvis"],
)
def exit_skill(ctx, command, match):
    ctx.running = False
    return persona.line("goodbye")


@skill("sleep", r"\bgo to sleep\b", r"\bstop listening\b", r"\bsleep mode\b", r"\bpause listening\b", category='general', help=['go to sleep', 'stop listening'])
def sleep_skill(ctx, command, match):
    if PC_WORDS.search(command):
        return None  # "put the laptop to sleep" belongs to the system skill
    ctx.sleeping = True
    return persona.line("sleep")


# ---------------------------------------------------------------- help
# Help categories: key -> (spoken title, words people might use for it).
# Every @skill sets category= to one of these keys and help= to example phrases.
CATEGORIES = {
    "air quality": ("air quality", {"air quality", "air", "aqi", "pollution", "pm2.5", "pm 2.5", "smog", "red zones",
                                    "mask", "pollutants"}),
    "time and weather": ("time and weather", {"time and weather", "time", "weather", "rain", "date", "forecast",
                                              "temperature"}),
    "apps": ("apps", {"apps", "app", "applications", "application", "websites", "website", "open apps"}),
    "laptop": ("laptop controls", {"laptop", "laptop controls", "controls", "computer", "pc", "system", "volume",
                                   "brightness", "battery", "media", "music", "screenshot", "shutdown", "shut down",
                                   "undo", "history", "what's playing", "now playing"}),
    "windows": ("windows", {"windows", "window", "switch", "switching", "minimize", "maximize", "snap", "desktops",
                            "virtual desktops", "full screen", "screen", "screens", "monitor"}),
    "editing": ("editing", {"editing", "edit", "edit text", "delete text", "replace", "bold", "save as"}),
    "keyboard": ("typing and keyboard", {"typing and keyboard", "typing", "type", "keyboard", "keys", "shortcuts",
                                         "clipboard", "copy", "paste", "tabs", "scroll"}),
    "click": ("clicking anything", {"click", "clicking", "click anything", "mouse", "numbers", "show numbers", "grid",
                                    "buttons"}),
    "files": ("files", {"files", "file", "folders", "folder", "documents", "downloads", "resume", "find files",
                        "delete", "rename", "zip"}),
    "settings": ("settings", {"settings", "wifi", "wi-fi", "bluetooth", "dark mode", "theme", "do not disturb", "dnd",
                              "focus", "battery saver", "power mode", "sound", "audio", "mic", "microphone",
                              "headphones", "recycle bin", "temp files"}),
    "memory": ("memory", {"memory", "memories", "remember", "remembering", "yaad", "forget", "birthdays",
                          "birthday", "what you know about me"}),
    "routines": ("routines", {"routines", "routine", "work mode", "movie mode", "break time", "modes", "schedules",
                              "automation"}),
    "web": ("web", {"web", "internet", "youtube", "google", "news", "search", "browser", "browse", "online"}),
    "notes": ("notes, reminders and alarms", {"notes, reminders and alarms", "notes and reminders", "notes", "note",
                                              "reminders", "reminder", "timers", "timer", "alarms", "alarm"}),
    "contacts": ("contacts", {"contacts", "contact", "phone numbers", "numbers", "google contacts"}),
    "whatsapp": ("WhatsApp", {"whatsapp", "whats app", "messaging"}),
    "email": ("email", {"email", "emails", "e-mail", "e mail", "mail", "gmail", "inbox", "google", "drafts"}),
    "calendar": ("calendar", {"calendar", "google calendar", "meetings", "meeting", "events", "event", "schedule",
                              "agenda"}),
    "spotify": ("Spotify", {"spotify", "playlist", "playlists", "liked songs", "songs"}),
    "vs code": ("VS Code", {"vs code", "vscode", "visual studio code", "code", "coding", "projects", "project", "git",
                            "github"}),
    "briefing": ("daily briefing", {"briefing", "daily briefing", "morning briefing", "morning", "good morning",
                                    "good night", "night", "brief"}),
    "fun": ("fun voices", {"fun voices", "fun", "voices", "voice", "mimicry", "parrot", "parrot mode", "characters",
                           "character", "nakal", "my voice", "impressions"}),
    "general": ("general questions", {"general questions", "general", "questions", "maths", "math", "calculator",
                                      "jokes", "joke", "ai", "chat", "hindi", "language", "languages", "other",
                                      "personality", "friend mode", "mood", "feelings"}),
}

SHORT_HELP = (
    "I can help with air quality, time and weather, remembering things for you, apps (and doing things inside them), "
    "windows, typing, files, settings, routines, laptop controls, web, notes, reminders and alarms, contacts, WhatsApp, "
    "email, calendar, Spotify, VS Code, your daily briefing, fun voices, and general questions. Say 'help with' and a category to hear its commands."
)


# Never in the help list: the crisis response is there when it's needed, not advertised.
NOT_LISTED = {"crisis", "done venting", "i'm fine", "brush off check-in", "clone refusal", "roast not sent",
              "roast again"}  # replies to a check-in or listening mode

# Housekeeping skills: listed in the printed help, but not worth speaking as examples.
NOT_SPOKEN = {"exit", "sleep", "help", "help category", "greet", "who are you", "how are you", "thanks",
              "forget conversation", "connect google", "disconnect google", "connect spotify",
              "stop alarm", "snooze alarm", "stop app agent"}  # only while an alarm rings or the agent works


def examples_for(category, limit=None, spoken=False):
    """Example phrases for a category: each skill's first example, then their second ones, and so on."""
    from jarvis.router import skills_in

    lists = [s.examples for s in skills_in(category) if s.examples and not (spoken and s.name in NOT_SPOKEN)]
    ordered = [ex for depth in range(max(map(len, lists), default=0)) for exs in lists if depth < len(exs)
               for ex in [exs[depth]]]
    return ordered[:limit] if limit else ordered


def full_command_list():
    lines = ["", "=== What you can say (full list in COMMANDS.md) ==="]
    for key, (title, _) in CATEGORIES.items():
        lines.append(f"\n{title[:1].upper()}{title[1:]}:")
        lines.extend(f'  - "{example}"' for example in examples_for(key))
    return "\n".join(lines) + "\n"


def find_category(text):
    """Map 'whatsapp', 'the laptop', 'vs cod' ... to a category key, or None."""
    import difflib

    text = re.sub(r"[^\w\s.]", " ", (text or "").lower())
    text = re.sub(r"\b(?:the|my|your|a|commands?|skills?|features?|stuff|things|options|please|jarvis)\b", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    alias_to_key = {alias: key for key, (_, aliases) in CATEGORIES.items() for alias in aliases}
    if text in alias_to_key:
        return alias_to_key[text]
    for alias in sorted(alias_to_key, key=len, reverse=True):  # "help me with my notes"
        if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", text):
            return alias_to_key[alias]
    close = difflib.get_close_matches(text, list(alias_to_key), n=1, cutoff=0.75)
    return alias_to_key[close[0]] if close else None


@skill("help category", r"^(?:help|commands|options|examples)\s+(?:me\s+)?(?:with|on|for|about|in|of)?\s*(.+)$",
       r"\bwhat (?:all |else )?can (?:you|i) do (?:with|in|for|on|about)\s+(.+)$",
       r"\bhow (?:do|can) i use\s+(.+?)$", r"\bwhat (?:are the )?commands (?:for|of)\s+(.+)$",
       category="general", help=["help with laptop", "what can you do with VS Code"])
def help_category(ctx, command, match):
    if re.search(r"\b(?:write|draft|compose|send|make|create|plan|fix|solve|choose|pick|find)\b", match.group(1)):
        return None  # "help me write an email to my teacher" is a task for the AI, not the email commands
    key = find_category(match.group(1))
    if key is None:
        return None  # "help me write an email" goes to the AI
    title = CATEGORIES[key][0]
    examples = [e[:1].upper() + e[1:] for e in examples_for(key, spoken=True)]
    log.info(f"\n{title[:1].upper()}{title[1:]}:\n" + "\n".join(f'  - "{e}"' for e in examples_for(key)) + "\n")
    return speak_list(ctx, f"For {title}, you can say:", examples, join=". ".join, print_full=False)


@skill("help", r"^(?:help|help me|commands|options|menu)$", r"\bwhat (?:all |else )?can you do\b",
       r"\bwhat (?:are your|commands do you)\b", r"\b(?:list|show) (?:your )?(?:commands|features)\b",
       category="general", help=["help", "help with WhatsApp"])
def help_skill(ctx, command, match):
    log.info(full_command_list())
    return SHORT_HELP


# ---------------------------------------------------------------- speech language
LANGUAGE_WORDS = {
    "hindi": "hindi", "hinglish": "hindi", "हिंदी": "hindi", "हिन्दी": "hindi",
    "english": "english", "इंग्लिश": "english", "अंग्रेजी": "english", "अंग्रेज़ी": "english",
}
LANGUAGES = {"hindi": ("hi-IN", "Hindi"), "english": ("en-IN", "English")}
_LANG = "|".join(sorted(LANGUAGE_WORDS, key=len, reverse=True))


@skill("language",
       rf"\b(?:switch|change|set)\s+(?:the\s+)?(?:language\s+)?(?:back\s+)?(?:to|into)\s+({_LANG})",
       rf"^({_LANG})\s+(?:mode|please)$",
       rf"(?:स्विच|switch)\s*(?:टू|to)?\s*({_LANG})",  # Hindi recognition: "स्विच टू इंग्लिश"
       rf"({_LANG})\s*(?:में|मे)\s*(?:बात करो|बोलो|स्विच करो)",
       category="general", help=["switch to Hindi", "switch to English"])
def language_skill(ctx, command, match):
    """Speech recognition in Hindi or English (session only), and replies in that language too."""
    from jarvis import language

    word = match.group(1)
    key = LANGUAGE_WORDS[word]
    language.set_mode(language.target(word) or ("hindi" if key == "hindi" else "english"))
    code, label = LANGUAGES[key]
    current = getattr(ctx.voice, "language", None) or config.SPEECH_LANGUAGE
    if current == code:
        return f"I'm already listening in {label}."
    ctx.voice.language = code  # session only: .env is not changed
    ctx.state["speech_language"] = code
    if key == "hindi":
        return ("Okay, switched to Hindi. Ab aap Hindi ya Hinglish mein bol sakte hain. "
                "Say switch to English to go back.")
    return "Okay, switched back to English."


# ---------------------------------------------------------------- reply language (jarvis.language)
def _mode_reply(target, save):
    female = persona.voice_is_female()
    if target == "hindi":
        will = "करूँगी" if female else "करूँगा"
        return f"ठीक है, अब से {'हमेशा ' if save else ''}हिंदी में बात {will}।"
    if target == "hinglish":
        return f"Theek hai, ab se {'hamesha ' if save else ''}Hinglish mein baat {'karungi' if female else 'karunga'}."
    return "Okay, I'll always reply in English." if save else "Okay, English from now on."


@skill("reply language", *reply_lang.MODE_PATTERNS,
       category="general", help=["Hindi mein baat karo", "English mein bolo", "hamesha Hindi mein baat karna"])
def reply_language(ctx, command, match):
    """"Hindi mein baat karo": replies in Hindi until told otherwise; "hamesha ..." saves it in the profile. Anything
    else in the same breath ("... aur batao agar ...") is answered right away, in the new language. A one-off ("isko
    Hindi mein bata") is left to "say again in"."""
    asked = reply_lang.request(command)
    if not asked or asked[0] != "mode":
        return None
    _, target, save = asked
    reply_lang.set_mode(target, save=save)
    rest = re.sub(reply_lang.ALWAYS, " ", command[:match.start()] + " " + command[match.end():], flags=re.IGNORECASE)
    if len(re.findall(r"\w+", rest)) >= 4 and config.AI_API_KEY:
        from jarvis.skills import ai

        return ai.ai(ctx, command)
    return _mode_reply(target, save)


def last_answer(ctx):
    """The whole of Jarvis's last answer: the chat reply (all its sentences) or a skill's reply."""
    from jarvis.skills import ai

    turns = ctx.state.get("turns") or []
    history = ctx.state.get("ai_history") or []
    if history and history[-1]["role"] == "assistant" and (not turns or turns[-1]["skill"] in ai.CHAT_SKILLS
                                                            + ("say again in", "reply language")):
        return history[-1]["content"].replace(" [the user interrupted here]", "").strip()
    return (ctx.state.get("last_answer") or "").strip()


@skill("say again in", *reply_lang.ONCE_PATTERNS,
       category="general", help=["is baat ko Hindi mein bata", "say that in English"])
def say_again_in(ctx, command, match):
    """"Isko proper Hindi mein bata": the last answer again, translated (the same meaning, not a summary). The reply
    language stays as it was."""
    from jarvis import devanagari, grammar, language
    from jarvis.skills import ai

    asked = language.request(command)
    target = asked[1] if asked else "hindi"
    said = last_answer(ctx)
    if not said:
        return "Abhi tak maine kuch kaha hi nahi." if persona.hinglish() else "I haven't said anything yet."
    text = ""
    if config.AI_API_KEY:
        try:
            status, text = ai.complete(language.translate_prompt(target), [], said, max_tokens=500)
            text = text if status < 400 else ""
        except Exception as exc:
            log.warning("[language] translation failed: %s", exc)
            text = ""
    if not text and target != "english" and devanagari.is_hindi(said):
        text = devanagari.display(said, "devanagari")  # no AI: at least the Hindi in Hindi letters, for the Hindi voice
    if not text:
        return persona.line("ai_trouble")
    text = grammar.fix(ai.strip_markdown(text))
    for sentence in ai.sentences([text]):
        ctx.say(sentence, wait=False)
    wait = getattr(ctx.voice, "wait_idle", None)
    if wait:
        wait()
    history = ctx.state.setdefault("ai_history", [])
    history.extend([{"role": "user", "content": command}, {"role": "assistant", "content": text}])
    del history[:-ai.MAX_TURNS * 2]
    ctx.state["last_said"] = text
    return ""


@skill("ai model", r"\b(?:which|what)\b.*\b(?:ai|llm|language)?\s*models?\b.*\b(?:using|use|running|are you)\b",
       r"\bwhat(?:'s| is) your (?:ai |llm )?model\b", r"\bwhich ai (?:are you|is this)\b",
       category="general", help=["which AI model are you using"])
def ai_model(ctx, command, match):
    from jarvis.skills import ai

    if not config.AI_API_KEY:
        return "No AI is set up yet. Add a free key in Settings, AI brain."
    main = f"{ai.provider_name()}, with the model {ai.spoken_model()}"
    if not ai.has_backup():
        return f"I'm using {main}."
    backup = f"Google Gemini, {ai.spoken_model(config.GEMINI_MODEL)}"
    if ai.backup_until():
        return (f"I'm on my backup brain, {backup}, because {ai.provider_name()}'s daily limit is used up. "
                f"I'll go back to {ai.provider_name()} at midnight.")
    if ai._on_backup:
        return (f"I'm on my backup brain, {backup}, because {ai.provider_name()} didn't answer last time. "
                f"My main AI is {main}.")
    return f"I'm using {main}. My backup is {backup}, and it isn't in use right now."


# ---------------------------------------------------------------- small talk
@skill("greet", r"^(?:hi|hii|hello|hey|hey there|hi there|hello there|yo|hola|namaste|namaskar|"
                r"good (?:morning|afternoon|evening))(?:\s+jarvis)?$", category='general', help=['hello'])
def greet(ctx, command, match):
    if command.startswith("good morning"):
        return None  # "good morning jarvis" is the morning briefing
    hello = persona.line("hello", part_of_day=time_of_day())
    from jarvis.skills import wellbeing as friend  # after a low moment earlier: a gentle "how are you now?" (rare)

    check_in = friend.check_in_line(ctx)
    return f"{hello} {check_in}" if check_in else hello


@skill("who are you", r"\bwho are you\b", r"\bwhat(?:'s| is) your name\b", r"\bintroduce yourself\b", category='general', help=['who are you'])
def who_are_you(ctx, command, match):
    return persona.line("who_are_you")


@skill("how are you", r"^(?!(?:please\s+)?type\b).*\bhow are you\b", r"^(?!(?:please\s+)?type\b).*\bhow(?:'s| is) it going\b",
       r"^(?!(?:please\s+)?type\b).*\bhow do you do\b",  # "type hello, how are you" is typing
       category='general', help=['how are you'])
def how_are_you(ctx, command, match):
    return persona.line("how_are_you")


@skill("thanks", r"^(?:thanks?|thank you|thank you so much|thanks a lot|thx|shukriya|dhanyavaad|dhanyawad)(?:\s+jarvis)?$", category='general', help=['thank you'])
def thanks(ctx, command, match):
    return persona.line("thanks")


# ---------------------------------------------------------------- how you're feeling, and the personality
_FEELING = (r"\b(?:i'?m|i am|feeling|feel)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:tired|exhausted|sleepy|"
            r"drained|bored|stressed|anxious|tense|overwhelmed|worried|sad|low|down|upset|lonely|happy|great|awesome|"
            r"excited|amazing|hungry|starving)\b",
            r"\b(?:thak (?:gayi|gaya|gai|gya)|thaki (?:hui|hu)|neend aa rahi|bore ho (?:rahi|raha|rhi|rha)|"
            r"boring (?:lag|ho) raha|tension (?:ho rahi|hai)|stress (?:ho raha|hai)|udaas|mood (?:off|kharab)|"
            r"bahut khush|maza aa (?:gaya|raha)|bhook?h lagi)\b")
# big news she's sharing: excited, not a question to look up ("aaj mera interview clear ho gaya!!")
_GOOD_NEWS = (r"\b(?:interview|exam|test|paper|round|viva|driving test)\s+(?:bhi\s+)?(?:clear|crack|pass)\s+"
              r"(?:ho\s+)?(?:gaya|gayi|gya|gyi|kar\s+(?:liya|li|diya))\b",
              r"\b(?:job|naukri|offer|admission|internship|selection|promotion|visa)\s+(?:bhi\s+)?"
              r"(?:lag|mil|ho)\s+(?:gayi|gaya|gya|gyi)\b",
              r"\b(?:i|we)\s+(?:just\s+)?(?:got|cleared|passed|cracked|aced)\s+(?:the\s+|my\s+|an?\s+)?"
              r"(?:job|offer|interview|exam|test|admission|internship|promotion|visa)\b",
              r"\b(?:select|selected)\s+ho\s+(?:gayi|gaya|gya|gyi)\b")
GOOD_NEWS = re.compile("|".join(_GOOD_NEWS))


_CRISIS = (r"\b(?:kill myself|killing myself|end my life|end it all|suicid\w*|want to die|wanna die|don'?t want to "
           r"(?:live|be alive|exist)|no reason to live|better off dead|hurt myself|harm myself|self[- ]harm|"
           r"cut myself)\b",
           r"\b(?:marna chah(?:ti|ta) hoon|mar jaana chah(?:ti|ta)|mar jaun|mar jaaun|jeena nahi chah(?:ti|ta)|"
           r"jeene ka mann nahi|zindagi khatam|khud ko khatam|apne aap ko khatam|khudkushi|aatmhatya)\b",
           # Hinglish and indirect ways of saying it (live-tested phrasing; a task like "kaam khatam karna" isn't)
           r"^(?!.*\b(?:kaam|task|file|project|assignment|homework|episode|series|game|level|chapter|syllabus)\b)"
           r".*\bsab\s+(?:kuch\s+)?khatam\s+kar\s+(?:dena|dena|dun|doon|du)\s+chah(?:ti|ta)\s+(?:hoon|hu|hun)\b",
           r"\bjeene\s+ka\s+(?:mann|man|mn|dil)\s+nahi\b", r"\b(?:ab\s+)?jeena\s+(?:hi\s+)?nahi\s+(?:hai|chahti|chahta)\b",
           r"\bmarne\s+ka\s+(?:mann|man|dil|khayal)\s+(?:kar\s+raha|karta|aata|aa\s+raha)\b",
           r"\bkhud\s+ko\s+(?:hurt|nuksaan|nuksan|chot)\s+(?:pahunchana|karna|kar\s+lun|kar\s+loon)\b",
           r"\bzindagi\s+se\s+(?:thak|tang|haar)\s+(?:gayi|gaya|chuki|chuka)\b",
           r"\b(?:main|mai)\s+(?:na\s+)?rahun\s+toh\b", r"\bmere\s+bina\s+sab\s+(?:better|achha|accha|khush)\b",
           r"\b(?:no point (?:in )?living|can'?t go on anymore|don'?t want to wake up|want to disappear forever|"
           r"everyone would be better off without me)\b")


@skill("crisis", *_CRISIS, category="general")
def crisis(ctx, command, match):
    """Someone says they want to die or hurt themselves: care and the Tele-MANAS helpline, always, AI or not."""
    return persona.line("crisis")


_NOT_A_MOOD = re.compile(r"\b(?:low|down|great|happy)\s+(?:on|to|at|with|of|about|for)\b")


@skill("feeling", *_FEELING, *_GOOD_NEWS, category="general", help=["I'm tired", "I'm bored", "bore ho rahi hoon"])
def feeling(ctx, command, match):
    """Like a friend: short and caring (a break, music, a joke), not a lecture."""
    if "?" in command or command.startswith(("are you", "r u")) or _NOT_A_MOOD.search(command):
        return None  # "i'm low on battery", "i'm down to 10 percent", "i'm great at maths"
    if GOOD_NEWS.search(command):
        from jarvis import mood as moods

        moods.remember(ctx, moods.Mood("excited", 0.8))
        if config.AI_API_KEY:
            from jarvis.skills import ai

            return ai.ai(ctx, command)
        return persona.line("feel_happy")
    mood = persona.feeling(command)
    if mood is None or len(command.split()) > 12:  # a long sentence is probably asking something: the AI
        return None
    tag = {"tired": "tired", "stressed": "stressed", "sad": "sad", "happy": "happy"}.get(mood)
    if tag:
        from jarvis import mood as moods  # how replies sound for a while (slower and softer when low, no jokes)

        moods.remember(ctx, moods.Mood(tag, 0.7))
    if tag and config.AI_API_KEY:
        from jarvis.skills import ai  # a real, caring reply in that mood (the chat AI's good-friend rules)

        return ai.ai(ctx, command)
    return persona.line("feel_" + mood)



@skill("professional mode", r"^(?:please\s+)?(?:talk|speak|be)\s+(?:more\s+)?(?:professional(?:ly)?|formal(?:ly)?)$",
       r"^(?:switch to\s+|go\s+)?(?:formal|professional)(?:\s+mode)?$", category="general",
       help=["talk professionally", "formal mode"])
def professional_mode(ctx, command, match):
    if not persona.is_friend():
        return persona.line("already_professional")
    persona.set_mode(persona.PROFESSIONAL)
    return persona.line("mode_professional")


@skill("friend mode", r"^(?:please\s+)?be my (?:friend|dost|buddy) again$", r"^(?:please\s+)?be my (?:friend|dost)$",
       r"^(?:switch to\s+|go\s+)?(?:friend|friendly|dost|casual)(?:\s+mode)?$",
       r"^(?:talk|speak)\s+(?:like a friend|casually|normally)(?:\s+again)?$", category="general",
       help=["be my friend again", "friend mode"])
def friend_mode(ctx, command, match):
    if persona.is_friend():
        return persona.line("already_friend")
    persona.set_mode(persona.FRIEND)
    return persona.line("mode_friend")


@skill("time", r"\bwhat(?:'s| is)? (?:the )?time\b", r"\bwhat time\b", r"\btime (?:is it|now)\b", r"^(?:the )?time$",
       r"\bcurrent time\b", r"\btell me the time\b",
       r"\b(?:abhi\s+)?(?:kitne|kitna|kya)\s+(?:baje|baja|time)\s+(?:hain|hai|ho\s+gaye|ho\s+gaya|hua)\b",
       r"^(?:abhi\s+)?time\s+(?:kya|kitna)\s+(?:hua|hai|ho\s+gaya)\b",
       r"^(?:abhi\s+|zara\s+)?(?:ka\s+)?(?:time|samay)\s+(?:batao|bata\s+do|bata)$",
       category='time and weather', help=['what time is it', 'kitne baje hain'])
def time_skill(ctx, command, match):
    now = datetime.now()
    return f"It's {now.hour % 12 or 12}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}."


@skill("date", r"\bwhat(?:'s| is)? (?:the |today's )?date\b", r"\bwhat day is (?:it|today)\b", r"\btoday's date\b",
       r"^(?:the )?date$", r"\bwhich day is (?:it|today)\b", category='time and weather', help=["what's the date today"])
def date_skill(ctx, command, match):
    now = datetime.now()
    return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."


# ---------------------------------------------------------------- calculator
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
MAX_EXPONENT = 100
MAX_RESULT = 1e100

_WORD_OPS = [
    (r"\bto the power of\b|\braised to(?: the power of)?\b|\bpower\b|\^", " ** "),
    (r"\bdivided by\b|\bdivide by\b|\bover\b|÷", " / "),
    (r"\bmultiplied by\b|\btimes\b|\binto\b|×|(?<=\d)\s*x\s*(?=\d)", " * "),
    (r"\bplus\b|\band\b", " + "),
    (r"\bminus\b|\bless\b", " - "),
    (r"\bmod(?:ulo)?\b", " % "),
]


def to_expression(text):
    """Convert spoken maths to a Python expression string, or None if it isn't maths."""
    t = text.lower().strip().rstrip("?.! ")
    t = re.sub(r"^(?:the\s+)?(?:value of|answer to|result of|sum of)\s+", "", t)
    for word, value in sorted(NUMBER_WORDS.items(), key=lambda kv: -len(kv[0])):
        if word not in ("a", "an"):
            t = re.sub(rf"\b{word}\b", str(value), t)
    t = t.replace(",", "")
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:percent|per cent|%)\s*of\s*(\d+(?:\.\d+)?)", r"(\1 / 100 * \2)", t)
    t = re.sub(r"\b(?:the\s+)?square root of\s*(\d+(?:\.\d+)?)", r"sqrt(\1)", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*squared\b", r"(\1 ** 2)", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*cubed\b", r"(\1 ** 3)", t)
    for pattern, symbol in _WORD_OPS:
        t = re.sub(pattern, symbol, t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or not re.fullmatch(r"(?:sqrt|[\d\s.+\-*/%()])+", t):
        return None
    if not re.search(r"\d", t) or not re.search(r"[+\-*/%]|sqrt", t):
        return None
    return t


def safe_eval(expression):
    """Evaluate an arithmetic expression with ast (never eval). Raises ValueError on anything unsafe."""

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > MAX_EXPONENT or abs(left) > 1e6):
                raise ValueError("too big")
            result = _OPS[type(node.op)](left, right)
            if isinstance(result, complex) or abs(result) > MAX_RESULT:
                raise ValueError("too big")
            return result
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sqrt"
                and len(node.args) == 1 and not node.keywords):
            value = ev(node.args[0])
            if value < 0:
                raise ValueError("negative root")
            return math.sqrt(value)
        raise ValueError("unsupported")

    return ev(ast.parse(expression, mode="eval"))


def format_number(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        return f"{value:,}" if abs(value) < 10**15 else f"{value:.3e}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


@skill("calculator", r"^(?:what(?:'s| is)|calculate|compute|how much is|solve|evaluate|tell me)\s+(.+)$", category='general', help=['what is 25 times 4', 'what is 10 percent of 250', 'what is the square root of 144'])
def calculator(ctx, command, match):
    expression = to_expression(match.group(1))
    if expression is None:
        return None  # not maths: let Wikipedia / the AI answer "what is python"
    try:
        result = safe_eval(expression)
    except ZeroDivisionError:
        return "You can't divide by zero."
    except (ValueError, SyntaxError, OverflowError, TypeError) as exc:
        if "too big" in str(exc):
            return "That number is too big for me to calculate."
        if "negative root" in str(exc):
            return "I can't take the square root of a negative number."
        return None
    spoken = match.group(1).rstrip("?. ")
    return f"{spoken[:1].upper()}{spoken[1:]} is {format_number(result)}."


# ---------------------------------------------------------------- jokes
_BACKUP_JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I told my computer I needed a break, and it said: no problem, I'll go to sleep.",
    "Why did the developer go broke? Because he used up all his cache.",
]


_HINDI_JOKES = [
    "टीचर ने पूछा, बताओ सबसे ज़्यादा बर्फ़ कहाँ पाई जाती है? बच्चा बोला, सर, फ़्रिज में!",
    "मैंने अपने phone से कहा, मुझे थोड़ा space चाहिए। उसने storage full दिखा दिया।",
    "डॉक्टर बोले, रोज़ सुबह एक घंटा चलो। अब मैं रोज़ सुबह फ्रिज तक चलता हूँ, एक घंटा सोचता हूँ, और वापस आ जाता हूँ।",
]


def _hindi_joke():
    """A short Hindi joke, from the AI (a new one each time), else one of a few kept here."""
    if config.AI_API_KEY:
        try:
            from jarvis import language
            from jarvis.skills import ai

            status, text = ai.complete(
                "Tell one short, clean joke (2 or 3 sentences) in " + language.NATURAL_HINDI + language.DEVANAGARI +
                "No setup like 'here is a joke'; just the joke, as plain spoken text.", [], "ek joke sunao",
                max_tokens=150)
            text = ai.strip_markdown(text).strip() if status < 400 else ""
            if text:
                return text
        except Exception as exc:
            log.debug("[joke] Hindi joke from the AI failed: %s", exc)
    return random.choice(_HINDI_JOKES)


@skill("joke", r"\bjokes?\b", r"\bmake me laugh\b", r"\bsomething funny\b", category='general', help=['tell me a joke'])
def joke(ctx, command, match):
    if reply_lang.mode() == "hindi":
        return _hindi_joke()
    try:
        import pyjokes

        return pyjokes.get_joke(language="en", category="neutral")
    except Exception:
        return random.choice(_BACKUP_JOKES)
