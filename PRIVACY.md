# Privacy

Jarvis runs on your PC. It has no account and no server of its own, and it sends no analytics, crash reports or usage data anywhere. This page lists exactly what leaves your PC and when.

## Your microphone

* Jarvis listens for the wake word ("Hey Jarvis") **on your PC**, with an offline model. Nothing is sent while it waits.
* **After** the wake word (or the hotkey), what you say next is sent to **Google's speech recognition** to turn it into text, if you use the default online speech engine.
* **Live words in Jarvis's window:** while the window is open and you're talking to him, what you've said so far is sent to the same speech recognition about every 1.5 seconds, so your words appear as you speak. That's the same audio as above, sent more than once. `CHAT_LIVE_TRANSCRIPT=false` turns it off; with offline recognition it's never done.
* If you choose **Offline** speech recognition (Settings > Voice, after downloading the offline engine), your voice never leaves the PC.
* **Near misses:** when something sounds almost like "Hey Jarvis" (or a plain "Jarvis" only your trained voice model caught), the last second or so is sent for transcription once, to check whether it started with "Jarvis". The log counts how many such checks were sent each day; `WAKE_NEAR_MISS=0` turns them off.
* **Talking over Jarvis** (barge-in, on by default): while Jarvis is answering you, the microphone stays open so you can interrupt it. Its own voice is removed on your PC (echo cancellation). When it hears someone speaking about as loud as you usually are, that speech is sent for transcription like a command; quieter voices (others in the room, the TV) are ignored on the PC. To tell them apart Jarvis keeps one number per phrase you said after "Hey Jarvis" (how loud it was, `voice_level.json`), never the audio. Settings > Assistant > Talking over Jarvis: Off turns it off.
* **Voice training** ("train my voice", Settings > Hey Jarvis): the clips you record and the model trained from them stay in `%LOCALAPPDATA%\Jarvis\wake`. Nothing is uploaded.
* Recordings are not saved, except the test samples you make yourself with "record samples" and the *My voice* samples (below).

## Fun voices and your own voice

* **Parrot mode** ("meri nakal kar") records what you say next from the microphone, adds the effect on your PC and plays it back. The clip stays in memory only, is never saved or sent anywhere, and is gone 5 minutes later or when Jarvis closes. Short clips are sent to speech recognition like any command, so that "bas" and "ulta bol" work; longer clips are not.
* **Characters and "talk like me"** change how the AI writes its answer. For "talk like me", the style summary Jarvis already learned and a few of your recent messages go to your AI provider with that request, just as for any chat.
* **My voice is off by default** and needs your spoken consent on this PC. The engine is an optional download from Hugging Face; after that, nothing about your voice leaves the PC.
  * Stored in `%LOCALAPPDATA%\Jarvis\my_voice`: the consent record (your name, the sentence and what was heard, the date, the speaker-check score, and a code for this PC and Windows user; no audio), your samples (WAV), your voice model (256 numbers) and the lines made in your voice (the cache). The engine is in `%LOCALAPPDATA%\Jarvis\models\my_voice`.
  * The consent sentence goes to speech recognition (Google by default) to check the words. The speaker check compares the recording with your "Hey Jarvis" training clips **on your PC**; the comparison numbers are kept in memory only.
  * Your cloned voice only ever plays on this PC's speaker. It is never put into WhatsApp voice notes, Telegram, calls or anything sent to other people. It can't be made from files, links, calls or anyone else's recordings. Copying the folder to another PC or user doesn't work, because the consent is bound to where it was given.
  * **Deleting it:** say "delete my voice" or press **Delete my voice** in Settings > My voice. That removes the samples, the voice model, the cache, the consent and the engine, and turns the setting off.

## Photos, the camera and roasts

* **The camera** in Jarvis's window turns on only when you press the camera button, and off again when you take the photo or close it. A photo is treated like any file you share: it stays on your PC until you allow it to go to the AI.
* **Photo roasts** send the photo to your AI provider under that same permission. The AI is told to stop if anyone in it might be under 18.
* **"Roast me"** sends up to six short, harmless facts to your AI provider with the request (a like you mentioned, how often you opened an app, late nights, how many times you scolded him). `roast.json` keeps only a count of scoldings per day, for 30 days, on your PC.
* Roasts are never sent to other people.

## What you say and ask

* **The AI brain** (Groq, Gemini or OpenAI, only if you add a key) receives your questions, a few recent turns of the conversation, your profile (Settings > Profile, shortened to about 150 words), and memories and learned things relevant to the question, so it can answer. Each provider's own privacy policy applies.
* **Learning:** every few turns, your recent messages (not ones said in a sad or worrying moment) go to the AI once more so it can pick out lasting facts about you. Turn this off in Settings > Learned, or say "pause learning".
* **Web search** (DuckDuckGo by default, Tavily or Groq if set up) receives the search query.
* **Weather and air quality** (Open-Meteo, and WAQI if you add a token) receive your city's coordinates. Place names are looked up with OpenStreetMap Nominatim.
* **Jarvis's voice** (Microsoft's neural voices through edge-tts) receives the text it is about to say. The offline Windows voices send nothing.
* **Optional connections** only talk to their own service once you connect them: Gmail and Google Calendar (Google), Spotify, WhatsApp (opens the WhatsApp app), and your own Telegram bot.
* **Update check:** once a day the installed app reads the public list of releases on GitHub. Nothing about you is sent.

## What stays on your PC

* Settings, your profile and photo, memories, everything learned, chats, notes, reminders, contacts and routines are in `%APPDATA%\Jarvis` (or the repo's `data\` folder in developer mode).
* Voice training clips, uploads, the action log, file and app indexes (the names, folders, sizes and dates of the files on this PC and which ones you opened, never file contents), caches and crash logs are in `%LOCALAPPDATA%\Jarvis`, which OneDrive doesn't sync.
* API keys and tokens are in the **Windows Credential Manager**, not in plain-text files.
* Jarvis never saves passwords, OTPs, card or bank numbers, Aadhaar or PAN, even if you ask it to remember them.

## Clicking by voice and problem reports

* **"Show numbers" / "click Save"** read the names and positions of the buttons in the window in front, on your PC, and keep nothing.
* **The vision fallback** ("click Login" in an app that UI Automation can't see) sends a screenshot of **that one window** to your AI provider (Gemini or Groq) to find the button, and only when you asked for a click and nothing else found it. It's off without an AI key, and you can turn it off with `VISION_CLICK=false`. Clicks that look like sending, paying or deleting ask you first.
* **"Report a problem"** makes a zip on your Desktop. Nothing is uploaded: you decide whether to attach it to an issue. What you said and what Jarvis answered is replaced by "[N words redacted]", and names, phone numbers, emails, API keys, web-address queries and your Windows user name are removed from the rest. Settings are included only as "set" / "not set", except harmless ones like the speech engine. Open it and check before sharing.

## How you feel

* **Mood from your words** is read by the same AI call that answers you (a short tag in its reply). It isn't stored: it shapes the next few minutes of replies and is gone when Jarvis restarts.
* **Voice tone** (Settings > Wellbeing, on unless you turn it off) is measured on your PC from the audio you already spoke to Jarvis. The numbers of a recording are never stored; only your running averages are kept (`voice_baseline.json`: how many clips, means and spreads). Nothing about your tone is sent anywhere.
* **The mood journal is off by default.** If you turn it on, `mood_journal.json` keeps one line per day: the date, one mood word, and a one-line note only if you dictate one. It stays on your PC, is never sent anywhere and never appears in Telegram notifications unless you ask for it there. "Delete my mood history" (or the button in Settings > Wellbeing) wipes it.
* `wellbeing.json` holds dates only (when Jarvis last checked in or nudged you), never what you said or felt.
* **Feelings are never learned on their own:** a turn with a mood in it (happy or sad), listening mode and the journal commands are left out of automatic learning. Only an explicit "yaad rakhna" keeps something.

## What Jarvis learns about you

Jarvis learns from you over time, like ChatGPT's or Claude's memory. All of it is stored **only on your PC**, in `learning\` and `memory.json` in the data folder, and never in git:

* **Facts and preferences you mention** (people, places, routines, likes, work, how you like things done), saved as "learned" memories, separate from what you ask it to "yaad rakhna". It never learns on its own: passwords, OTPs, card, Aadhaar or PAN numbers, health, money, religion, caste, politics, other people's private details, or anything said in a low moment. Those are only kept if you explicitly say "yaad rakhna".
* **Corrections** ("nahi, mera matlab tha ...") and **your words** ("mummy" = a contact, "office folder" = a path; it asks once before using one).
* **Habits:** what you ask for and when (`learning\events.jsonl`), to rank choices, offer your usual alarm time, and at most once a week suggest a routine.
* **Reply style:** short or detailed, English or Hinglish.
* **Writing style (off unless you turn it on):** a short summary of how you write, from your own sent emails and WhatsApps sent through Jarvis. The messages themselves are never stored.
* **Profile photo:** `profile\photo.png`, shown in Settings and sent to your own Telegram bot chat when you type `/profile`.

**Your controls:** "what have you learned about me" (spoken summary, full list in the terminal), Settings > **Learned** (view, edit, delete, pin, switches), "forget that" / "ye mat yaad rakh", "pause learning", "resume learning", "reset everything you learned" (asks first), and "export what you learned" (a JSON copy in Documents).

## Deleting your data

* Settings > Startup & data > **Reset everything** deletes your settings, memories, notes, sign-ins and saved keys.
* "Delete my voice" removes everything of *My voice* (samples, voice model, cache, consent, engine).
* Uninstalling asks whether to keep or delete your data.
* Or delete the `%APPDATA%\Jarvis` and `%LOCALAPPDATA%\Jarvis` folders yourself, and remove the "Jarvis" entries in Credential Manager.
