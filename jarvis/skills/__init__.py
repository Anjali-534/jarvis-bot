"""Importing a skill module registers its skills. ORDER MATTERS: earlier modules win ties.

gmail, calendar and spotify come before system and web so "search email for invoice" isn't a
Google search and "play X on spotify" isn't YouTube. whatsapp and vscode come before apps so
"open acme in vs code" isn't caught by the generic "open X" skill. browse comes before system and apps
so "search more about its battery" is a web search and "open the first source" opens the search result.
web_questions (the regex fast path to a web answer: "petrol price today") comes after weather, aqi and
web (news) and before knowledge, so "weather today" stays weather but "who is the current PM" is
searched.

memory ("remember that...", "Dhruv ka birthday kab hai?") comes right after general, before notes ("take a
note" stays a note).

mimicry comes right after alarms: "Arijit ki awaaz mein gaa" is a refusal (a real person), not a song, and "cricket
commentator ki tarah aaj ka weather bata" sets the character before the weather is routed.

alarms comes FIRST: while an alarm rings, "stop" / "band kar" / "snooze" / "5 minute aur" go to it (when nothing
rings those skills step aside). app_agent ("notepad mein likh hello", "In Chrome, open a new tab") comes after memory
and only takes known apps. contacts ("Riya ka number save kar", "what's Dhruv's number") comes before notes, whatsapp
and files ("delete contact Riya" isn't a file); it sits before memory so "update Riya's number" is a contact.

Laptop control:
* history ("undo that") comes before keyboard_control ("undo" = Ctrl+Z).
* media_session ("what's playing" in any app) comes before spotify, which keeps "what's playing on spotify".
* settings_control comes before spotify ("spotify volume 30" sets the app's own volume slider) and before
  windows ("switch to headphones" is audio, "switch to dark mode" is the theme).
* routines comes before keyboard, windows, files and apps; it only takes "start X" when X is a routine.
* keyboard_control comes before files ("find on this page" is Ctrl+F); windows before files ("move this to
  the other screen"); files before apps ("open my resume"); app_index before apps ("close all apps").

facts (who wrote / capital of / when was / how many: checked on the web, never answered from memory) comes before
web_questions, Wikipedia and the AI.

click_anything (show numbers, click Save, the grid, the mouse, key combos) comes after editing and before
keyboard_control and windows: "move mouse left" isn't snapping a window, "hide numbers" isn't hiding an app.

To add an integration, create jarvis/skills/<name>.py with @skill handlers and add it to this list before
"knowledge" and "ai".
"""
# whatsapp sits before gmail because gmail imports it (that's always been the effective order)
ORDER = [
    "alarms", "mimicry", "general", "roasts", "wellbeing", "songs", "support", "conversation", "learn", "contacts", "memory", "app_agent", "notes", "history", "media_session", "whatsapp", "gmail", "calendar", "settings_agent", "settings_control", "spotify",
    "browse", "routines", "editing", "click_anything", "keyboard_control", "windows", "files", "system", "web", "vscode", "winget", "app_index", "apps",
    "weather", "aqi", "facts", "web_questions", "knowledge", "ai",
    "briefing",  # last: "good morning" falls through from the plain greeting
]

from jarvis.skills import (  # noqa: E402,F401
    alarms, app_agent, contacts, general, memory, notes, history, media_session, gmail, calendar, settings_control, spotify, browse, routines,
    editing, settings_agent, winget, conversation, learn, click_anything, support, wellbeing,
    keyboard_control, windows, files, system, web, whatsapp, vscode, app_index, apps, weather, aqi, facts,
    web_questions, knowledge, ai, briefing, songs, roasts, mimicry,
)


def _order_skills():
    """Modules import each other (windows uses system), which would register them early: sort by ORDER.
    The sort is stable, so the order inside each module is kept."""
    from jarvis import router

    rank = {f"jarvis.skills.{name}": i for i, name in enumerate(ORDER)}
    router.SKILLS.sort(key=lambda sk: rank.get(sk.module, len(ORDER)))


_order_skills()
