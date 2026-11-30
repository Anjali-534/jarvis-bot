# Privacy

Jarvis runs on your PC. It has no account and no server of its own, and it sends no analytics, crash reports or usage data anywhere. This page lists exactly what leaves your PC and when.

## Your microphone

* Jarvis listens for the wake word ("Hey Jarvis") **on your PC**, with an offline model. Nothing is sent while it waits.
* **After** the wake word (or the hotkey), what you say next is sent to **Google's speech recognition** to turn it into text, if you use the default online speech engine.
* If you choose **Offline** speech recognition (Settings > Microphone, after downloading the offline engine), your voice never leaves the PC.
* Recordings are not saved, except the test samples you make yourself with "record samples".

## What you say and ask

* **The AI brain** (Groq, Gemini or OpenAI, only if you add a key) receives your questions, a few recent turns of the conversation, and memories relevant to the question, so it can answer. Each provider's own privacy policy applies.
* **Web search** (DuckDuckGo by default, Tavily or Groq if set up) receives the search query.
* **Weather and air quality** (Open-Meteo, and WAQI if you add a token) receive your city's coordinates. Place names are looked up with OpenStreetMap Nominatim.
* **Jarvis's voice** (Microsoft's neural voices through edge-tts) receives the text it is about to say. The offline Windows voices send nothing.
* **Optional connections** only talk to their own service once you connect them: Gmail and Google Calendar (Google), Spotify, WhatsApp (opens the WhatsApp app), and your own Telegram bot.
* **Update check:** once a day the installed app reads the public list of releases on GitHub. Nothing about you is sent.

## What stays on your PC

* Settings, memories, notes, reminders, contacts, routines, the action log, file and app indexes (names only, never file contents), caches and crash logs are all in `%APPDATA%\Jarvis` (or the repo's `data\` folder in developer mode).
* API keys and tokens are in the **Windows Credential Manager**, not in plain-text files.
* Jarvis never saves passwords, OTPs, card or bank numbers, Aadhaar or PAN, even if you ask it to remember them.

## Deleting your data

* Settings > Startup & data > **Reset everything** deletes your settings, memories, notes, sign-ins and saved keys.
* Uninstalling asks whether to keep or delete your data.
* Or delete the `%APPDATA%\Jarvis` folder yourself, and remove the "Jarvis" entries in Credential Manager.
