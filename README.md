# Jarvis: a voice assistant for Windows

Jarvis is a free voice assistant for Windows 10 and 11. Say "Hey Jarvis" and ask it to open apps, find files, switch windows, change settings, play music, set reminders and timers, remember things for you, check the weather and air quality (live CPCB AQI for any Indian city or pincode), search the web, or just chat, in English or Hinglish. It can also be controlled from your phone through Telegram.

* **Install it:** read [Install](#install) below. No Python is needed.
* **Develop it:** read [For developers](#for-developers).
* **Privacy:** see [PRIVACY.md](PRIVACY.md). Jarvis is MIT-licensed ([LICENSE](LICENSE)).

## Install

1. Download **[JarvisSetup.exe](https://github.com/Anjali-534/jarvis-bot/releases/latest/download/JarvisSetup.exe)**. This link always gives the newest version ([all releases](https://github.com/Anjali-534/jarvis-bot/releases)).
2. Run it. It installs for your Windows user only, so it doesn't need admin rights. You can choose to add a desktop shortcut and to start Jarvis when you log in.
   * Windows may say **"Windows protected your PC"**, because the installer isn't code-signed yet. Click **More info**, then **Run anyway**.
3. The **setup wizard** opens. It asks your name and city, lets you pick a voice and personality, checks your microphone, and offers optional extras. Every extra can be skipped.
4. Jarvis then sits in the tray, by the clock. Say **"Hey Jarvis, what can you do?"**, or press **Ctrl+Alt+J** and talk.

**Works without any keys:** time and date, opening apps and websites, windows, files, Windows settings (Wi-Fi, Bluetooth, dark mode, volume...), notes, reminders, timers, **real alarms** (they ring even when Jarvis is closed), contacts, WhatsApp messages to anyone, routines, long-term memory, maths, weather and air quality, and web search. With an AI key Jarvis can also **do things inside apps** ("notepad mein likh shopping list", "calculator mein 45 into 12").

**Free extras** (add them in the wizard or later in tray > **Settings**):
| What | Where to get it | What it adds |
|---|---|---|
| AI brain: **Groq** (recommended) or **Gemini** | [console.groq.com/keys](https://console.groq.com/keys) or [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | Chat about anything, understand any phrasing, friendlier answers |
| **WAQI** token | [aqicn.org/data-platform/token](https://aqicn.org/data-platform/token/) | Air quality from real monitoring stations near you |
| **Tavily** key | [app.tavily.com](https://app.tavily.com) | Better web search answers |
| **Telegram** bot | @BotFather in Telegram (steps in [Telegram phone remote](#telegram-phone-remote)) | Control Jarvis from your phone |
| Google, Spotify (advanced) | Your own developer app (steps in [Connecting Google and Spotify](#connecting-google-and-spotify)) | Gmail, Calendar and Spotify control |

Each key has a **Test** button in Settings. Keys are stored in the Windows Credential Manager, not in files.

**Offline speech recognition:** by default, what you say after the wake word goes to Google's free speech recognition. To keep your voice on the PC, open Settings > Microphone, click **Download offline speech engine** (about 55 MB, plus a speech model the first time you use it), and pick **Offline**. Telegram voice notes also need this engine (or ffmpeg).

**Updates:** once a day Jarvis checks GitHub for a new version. If there is one, it shows a notification and an **Update available** item in the tray menu. Clicking it downloads the new installer and opens it. Nothing installs by itself.

**Uninstall:** Windows Settings > Apps > Jarvis > Uninstall. It asks whether to keep your data (settings, memories, notes) or delete it.

**If something goes wrong:** Jarvis shows a message and saves a crash log in `%LOCALAPPDATA%\Jarvis\crashes`. Nothing is sent anywhere. Attach the log if you report the problem on GitHub.

---

# For developers

Jarvis is written in Python 3.13. Each feature lives in its own **skill file**, so new integrations can be added without touching the rest.

## Setup wizard and Settings

The first time Jarvis starts, a setup wizard opens. It has seven short steps, and every one except your name and city can be skipped:

1. **Profile:** photo (PNG, JPEG or WebP up to 10 MB, cropped to a circle), full name, what Jarvis should call you, your work, "About you" and "How should Jarvis respond?" (custom instructions, 500 characters each), gender (for Hindi grammar; "prefer not to say" avoids gendered forms), city or pincode (checked on the map), and English, Hinglish or Auto (match how you talk). A compact version (about 150 tokens) goes into every AI request.
2. **Your assistant:** name (Jarvis by default), voice (play a sample of each Microsoft neural voice or the offline Windows voices), friend or professional, and the wake word on or off.
3. **Microphone:** pick the device, watch the live level meter, and try "say hello" to see what speech recognition heard.
4. **Hey Jarvis (optional):** sensitivity (Low / Medium / High) and **Train my voice**: about 4 minutes of saying "Hey Jarvis" in different ways, then a personal model that hears *your* voice reliably (plain "Jarvis" works too).
5. **AI brain (optional):** Groq, Gemini or OpenAI, with "Get a free key" and "Test key" buttons, or skip it.
6. **Optional connections:** Telegram bot token, WAQI token, Tavily key, each with a "Get one" button and a "Test" button. Under *Advanced*: Google (your own OAuth client JSON) and Spotify (your own client ID).
7. **Start with Windows:** yes or no.

**Settings** (tray menu > Settings, or `python main.py --settings`) has the same sections as tabs, a **Learned** tab (everything Jarvis learned about you: view, edit, delete, pin, export, pause, and the learning switches), plus **Open data folder** and **Reset everything** (asks first; deletes settings, memories, notes, sign-ins and keys). Saving restarts Jarvis so the new settings apply. `python main.py --setup` runs the wizard again.

**Without any keys** Jarvis still does: time and date, apps, windows, files, Windows settings, volume, notes, reminders, timers, routines, memory, maths, weather and air quality (free Open-Meteo), and web search (free DuckDuckGo). Things that need the AI tell you to add a free key in Settings > AI brain.

## Jarvis learns from you

Like ChatGPT's or Claude's memory, but entirely on your PC (`jarvis/learning.py`):

* **Facts you mention** ("meri sister Riya Pune mein rehti hai") become "learned" memories: a "(learned: ...)" line appears in the terminal, nothing is said out loud. Sensitive things (numbers, health, money, religion, politics, low moments) are never learned on their own.
* **Corrections:** "nahi, mera matlab tha X" right after an action runs X and remembers it: next time the same words go straight to X.
* **Your words:** "mummy" = a contact, "office folder" = `D:\Work`, asked once before using ("jab main office folder bolun to D:\Work samajhna" teaches one). For a name that's always heard wrong, say "galat, acme matlab mera project folder": Jarvis finds the folder that sounds like it, asks once, and learns both the word you used and the one it heard. **Settings > My words** lists them all. In file and folder search they win over everything else; elsewhere the word keeps its usual meaning.
* **Habits:** your usual choices come first, "alarm laga" offers your usual time, and at most once a week it suggests a routine ("Tu roz 10 baje VS Code aur Chrome kholti hai, routine bana doon?"); a "no" is never asked again.
* **Reply style:** "chhota bol", "English mein bata", and how you usually talk.
* **Writing style (opt-in):** "Riya ko mere style mein reply likh" drafts in your style, learned only as a short summary of your own sent messages.

Each request gets only the most relevant learned things (about 250 tokens at most). "What have you learned about me", "forget that", "pause learning", "reset everything you learned" and Settings > Learned keep you in control. See PRIVACY.md.

## A friend who notices how you feel

Jarvis answers like a caring friend, not a therapist (`jarvis/mood.py`, `jarvis/wellbeing.py`, `jarvis/prosody.py`):

* **From your words:** the chat AI adds a tiny mood tag (`[mood: tired 0.7]`, English or Hinglish) to the same reply, taken off before it's spoken. No extra AI call.
* **How it answers:** low (sad, stressed, anxious): about 10% slower voice, short sentences, no jokes, it acknowledges the feeling first, then asks whether you want advice or just want to vent. Tired: suggests rest once, does tasks with fewer questions. Angry: stays calm. Happy: celebrates with you.
* **During a task:** the task first, then at most one caring line ("Aur haan, ab thoda aaram kar lena.").
* **Just listening:** "bas sun le", "just listen", "mujhe vent karna hai ..." gives short reflections and no advice until "bas ho gaya" or you ask "ab tum batao kya karun". Asking for advice gets an honest answer that looks at both sides and ends with one or two small steps.
* **Your voice tone (optional):** compared with your own usual voice (learned from voice training and your first week), on this PC with numpy. Only strong changes count, your words always win, and Jarvis asks rather than assumes.
* **Check-ins:** after a low moment, at most once a day, a gentle "ab kaisa lag raha hai?" when you next say hello. Never after "I'm fine", never again about something you brushed off ("chhodo").
* **Real people and real help:** after several heavy days, at most once a week, a nudge to talk to a friend or family. Crisis words, in English or Hinglish ("jeene ka mann nahi", "sab khatam kar dena chahti hoon"), always get Tele-MANAS (14416) and 112. Jarvis never claims to be the only one who understands you, makes no promises it can't keep and doesn't flatter.
* **Mood journal (off by default):** Settings > Wellbeing or "mood journal on". Per day only the date, one mood word and an optional one-line note ("mood note: interview achha gaya"), on this PC. "Mera mood kaisa raha is hafte?" reads the week; "delete my mood history" wipes it.

## Jarvis's own (acted) feelings

How you talk *to* Jarvis changes how it answers (`jarvis/emotion.py`):

* **It notices the tone,** in English and Hinglish, Roman letters or Devanagari: praise ("you're the best", "shabaash"), a scolding ("kya bakwas kar raha hai", "dimag kharab hai tera", "useless"), a taunt ("waah, kya kaam kiya hai", "haan haan, tu toh genius hai", "tumse na ho payega"), teasing, or "sorry yaar". The common phrases are caught on the laptop; for anything else the AI adds the tone to its mood tag (`[mood: angry 0.7 taunt]`) in the same reply, so there's no extra AI call. Shouting (much louder and higher than your usual voice) makes a scolding count for more.
* **How it reacts:** scolded after a mistake, it sounds a little hurt, owns it ("Sorry yaar... galti ho gayi. Ruk, abhi theek karta hoon.") and asks what you wanted, then does it. If it did exactly what you said, it calmly says so and asks again. Taunted, it gets the sarcasm (never "thank you"), comes back with something light, then helps. Praised, it's happy. After "sorry", it's warm and straight back to normal. The feeling fades within three of your turns or five minutes.
* **Healthy limits:** it never refuses or slows down a task because it's "hurt", never guilt-trips, sulks, asks you to apologise or insults you back. If you're angry because you're stressed, the reply is about you, not Jarvis. Ask "do you really feel sad?" and it says honestly that it's an AI and doesn't truly feel, but tries to respond like a friend.
* **A scolding is feedback:** what it should have done is remembered as a correction, so the same words do the right thing next time.
* **Its voice changes, subtly:** hurt is slower, lower and softer (-12% rate, -6 Hz, -10% volume); excited is quicker and brighter (+10%, +8 Hz); playful a little higher. At most one small sound per reply: a soft sigh before a hurt line, a short laugh when it's playful, "Arre!" at good news, or the thinking "Hmm...". Microsoft's free voices don't take speaking styles (edge-tts sends only rate, pitch and volume), so it's done with those.

## Singing

"Gaana suna", "sing me a song", "ek lori suna", "Monday pe gaana bana", "mere liye ek song bana jo mood theek kar de", "happy birthday gaa mere liye" (`jarvis/skills/songs.py`, `jarvis/singing.py`):

* **Original songs only.** Jarvis writes short new lyrics (4 lines, in your reply language) about the topic or mood, and never sings an existing song, not even a line. Ask for one by name ("Kesariya gaa") and it offers to play it on YouTube instead. The traditional "Happy Birthday to You" (public domain) is the one exception, with your name.
* **How it sings:** each word is said by the neural voice on a note of a simple melody (happy, fast, sad, lullaby or the birthday tune), nudged onto the note and held where the tune holds, over a backing tune made on your laptop (chords, bass and a soft beat; nothing recorded). The first line plays while the next is being made.
* It says up front that it's no singer, and afterwards offers a real song on YouTube if it sounded too robotic. "Ek aur", "fast wala", "sad wala" and "slow wala" sing again; "ruk" stops it. Without the internet voice it just says the words.

## Fun voices (mimicry)

`jarvis/mimicry.py`, `jarvis/skills/mimicry.py`, `jarvis/voice_fx.py`, `jarvis/my_voice.py`, `jarvis/speaker.py`:

* **Parrot mode.** "Meri nakal kar", "repeat after me", "parrot mode", "robot wali awaaz mein meri nakal kar": Jarvis plays back what you say next with an effect. The effects are chipmunk (+8 semitones), giant (-6), robot (ring modulation), echo, hall, radio/phone (300-3400 Hz band), alien, slow-mo and fast. While it's on, say "robot wali awaaz mein", "aur patli", "aur moti" or "ulta bol" (backwards); "bas" stops it. Right after it ends, "ulta bol" and "aur patli" still replay the last clip. The effects are made on your PC with numpy (a phase vocoder for pitch, so the length stays the same). It only ever uses your live speech from the microphone. The clips stay in memory and are never saved, and Jarvis never takes audio from files, links or calls.
* **Characters** (generic types, never real people): "cricket commentator ki tarah aaj ka weather bata", "news anchor style mein bata", "filmy villain ban ke bol", "dadi ki tarah samjha recursion kya hai", pirate, robot, dramatic narrator, excited YouTuber, filmy hero, little kid. The AI writes the answer in that style with the same facts. Every line is written fresh: no quotes from films or shows, and no real person's catchphrases. Fixed answers like the weather are rewritten too, and if a rewrite loses a number, the plain answer is used instead. Each character also has its own speed, pitch and loudness, and some add an effect (radio for the commentator, a tremble for dadi). It works in Hindi, Hinglish and English. "Normal ho ja" or "back to normal" ends it, and so do 20 minutes without using it.
* **Talk like me.** "Meri tarah bol", "mere style mein bata": replies follow your learned style (your Hinglish mix, fillers and usual length) and your own recent wording. This changes only the words, not the voice.
* **Never real people.** "Modi ki awaaz mein bol", "Shah Rukh jaisa bol", "mummy ki awaaz mein", "talk like Trump", "imitate my brother" all get a friendly no ("Asli logon ki awaaz copy nahi karta yaar, par ek dramatic hero wali style try karun?"). Say "haan" and you get the generic hero instead. Any name that isn't one of the generic types counts as a real person. Tests cover 30 such phrasings in English, Hinglish and Devanagari.
* **My voice (optional, off by default).** Jarvis can say short lines in *your own* voice. Set it up in Settings > My voice, or say "meri awaaz set up karo"; after that, "meri awaaz mein bolo" turns it on and "meri awaaz band karo" turns it off.
  * **Consent first.** You read a sentence aloud with your name and today's date ("Main ..., Jarvis ko apni awaaz use karne ki permission deti hoon, aaj 23 December 2026 ko"). Speech recognition must hear the words, *and* a speaker check must match it against your own "Hey Jarvis" training clips. Both have to pass, so voice training has to be done first. Then you read about a minute of sentences, and each one is checked to be you again.
  * **Tested live:** two other voices read today's sentence. One was rejected on the words; the other read it correctly and was still rejected by the speaker check (score 0.22; the threshold is 0.45, and the owner's own clips score 0.39-0.84). A recording with another day's date fails the words check.
  * **The engine** is an optional ~86 MB download, not part of the installer. It is OpenVoice V2's tone-colour converter (MyShell, MIT licence; ONNX build by moonbox-dev, MIT) plus the WeSpeaker ECAPA-TDNN speaker model (Apache-2.0 code; the model was trained on VoxCeleb and is used under CC BY 4.0, with attribution to the WeSpeaker authors and VoxCeleb). Each file is checked by SHA-256, and it runs with onnxruntime. The neural voice says the line, then the converter turns it into your voice.
  * **Speed, honestly:** on a Pentium Silver N5030 it takes about 9 seconds of work per second of audio (9x real time; the int8 build was slower, 11.7x). So only short lines (up to 80 characters: greetings, "ho gaya", reminders) are spoken in your voice. They are made ahead of time in the background, at low priority, and cached; everything else uses the normal voice. On a PC that measures 3x real time or better, lines up to 200 characters are made on the spot.
  * **Guards, enforced in code:** only the enrolled owner's live microphone voice. Files, YouTube links, calls and other people's recordings are refused, and "clone her voice" is refused too. The voice is played only on this PC's speaker: it is never made for WhatsApp, Telegram, calls or anything sent to anyone, and a test checks that no sending code uses it. The consent only works on the PC and Windows user that gave it, so every new install or user starts with no clone. "Delete my voice", or the button in Settings, removes the samples, the voice model, the cache, the consent and the engine.

## Where your data lives

* **Installed app:** your things are in `%APPDATA%\Jarvis`: `settings.json`, memory, chats, notes, contacts, routines and sign-in tokens.
* **Developer checkout** (`python main.py --dev`, `JARVIS_DEV=1`, or a checkout that already has `.env` or `data\`): the repo's `data\` folder, so an existing setup keeps working. The first run migrates `.env`: API keys and tokens move into the Windows Credential Manager (and are blanked in `.env`), and the other settings go to `data\settings.json`.
* **This PC only, in both cases:** the file index, app list, caches, logs, crash logs, voice clips, uploads and offline speech models are in `%LOCALAPPDATA%\Jarvis`. OneDrive doesn't sync that folder. An older version's files are moved there once, at the first start. If you set up *My voice*, its consent record, samples, voice model and cache are in `%LOCALAPPDATA%\Jarvis\my_voice`, and its engine is in `models\my_voice`.
* **Secrets** (AI keys, WAQI, Tavily, Telegram) live in the **Windows Credential Manager** (Control Panel > Credential Manager > Windows Credentials, entries named `Jarvis`), never in plain text.
* Precedence: real environment variables, then `settings.json` and the Credential Manager, then `.env`. `JARVIS_HOME=<folder>` keeps everything in that one folder instead.

## Setup (Windows)

```powershell
cd jarvis
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Then edit `.env`. Every setting has a default, so these are all optional:

| Setting | What it does |
|---|---|
| `AI_API_KEY` | Lets Jarvis answer any question, using Gemini's native API or any OpenAI-compatible API (free options below). |
| `AI_PROVIDER` | `gemini` or `openai`. If empty, it's `gemini` when `AI_BASE_URL` is a `generativelanguage.googleapis.com` URL, otherwise `openai`. |
| `WAQI_TOKEN` | A free token from <https://aqicn.org/data-platform/token/>. Red zones then come from real CPCB monitoring stations. |
| `DEFAULT_LOCATION` | Your city or pincode, used until you tell Jarvis your area. Empty by default: Jarvis asks. |
| `PERSONALITY`, `NICKNAME`, `LANGUAGE` | `friend` (default: casual and warm) or `professional`; what Jarvis calls you; `english` (default), `hinglish` (the friend's fixed lines are Hinglish) or `hindi` (natural spoken Hindi). "Hindi mein baat karo" changes it for the session, "hamesha Hindi mein baat karna" saves it. See [Personality and voice](#personality-and-voice). |
| `TTS_ENGINE`, `TTS_VOICE`, `TTS_RATE` | `edge` (default: Microsoft's free neural voices, needs internet) or `pyttsx3` (offline Windows voice); the neural voice (default `en-IN-PrabhatNeural`, male) and its speed. |
| `TTS_VOICE_HINDI`, `TTS_TIMEOUT`, `TTS_RETRIES` | The neural voice for Hindi sentences (default: `hi-IN-MadhurNeural`, or `hi-IN-SwaraNeural` if `TTS_VOICE` is female); seconds to wait for each sentence (default 6) and how many times to retry it (default 2, with 0.5 s / 1 s backoff). |
| `DISPLAY_SCRIPT`, `ADDRESS`, `VOICE_NAME_HINDI` | How Hindi replies are shown: `devanagari` (default) or `roman`; `tu`, `tum` or `aap` (default `auto`: tu in friend mode, aap otherwise); part of an installed Windows Hindi voice's name for the offline fallback (default: a male one if there is one). |
| `USER_GENDER` | `neutral` (default: avoids gendered verb forms about you), `female` or `male`: the Hindi verb forms Jarvis uses for you ("tu kaisi hai?" / "tu kaisa hai?"). |
| `VOICE_NAME`, `VOICE_RATE` | The offline fallback voice: part of a Windows voice name (`zira`, `david`, `heera`...) and its speed. |
| `WAKE_WORDS`, `FOLLOW_UP_SECONDS` | The wake phrases, and how long you can keep talking without one after a reply. |
| `WHATSAPP_SEND_DELAY` | Seconds to wait for WhatsApp to open a chat before pressing Enter (default 3). |
| `SPOTIFY_CLIENT_ID` | Lets Jarvis control Spotify (see [Connecting Google and Spotify](#connecting-google-and-spotify)). |
| `CALENDAR_REMINDERS`, `CALENDAR_REMINDER_MINUTES` | Spoken reminder and toast before each calendar event (on by default, 10 minutes before). |
| `PROJECT_ROOTS` | Folders to scan for code projects, separated by `;`. Defaults to your Desktop and Documents. |

Free AI keys:

| Provider | Get a key | `AI_PROVIDER` | `AI_BASE_URL` | `AI_MODEL` |
|---|---|---|---|---|
| Groq (fastest, recommended) | <https://console.groq.com/keys> | `openai` | `https://api.groq.com/openai/v1` | `qwen/qwen3.8-27b` with `AI_REASONING_EFFORT=none` |
| Gemini (Google AI Studio) | <https://aistudio.google.com/apikey> | `gemini` | `https://generativelanguage.googleapis.com/v1beta` | `gemini-3.5-flash-lite` |

**Gemini as a backup.** Keep Groq as the main AI and also set `GEMINI_API_KEY` (and optionally `GEMINI_MODEL`, default `gemini-3.5-flash-lite`). Then, if Groq returns a rate limit (429), a server error (5xx), times out, or rejects its key or model, the same request (chat or picking an action) is retried once on Gemini, and Jarvis says "Switching to my backup brain" once per switch.
- Picking an action on Gemini waits up to 8 seconds (`GEMINI_ROUTER_TIMEOUT`) and says "One sec" after 1.5 seconds.
- After Groq's *daily* limit, Gemini goes first until midnight IST. This is saved in `%LOCALAPPDATA%\Jarvis\cache.json`, so it survives a restart, and Jarvis goes back to Groq by itself after midnight.
- If both fail, Jarvis says so in one sentence.
- "Which AI model are you using" says whether the backup is in use, and why.

Gemini is noticeably slower here (3 to 20 seconds, sometimes "high demand" errors), which is why it's the backup rather than the main AI.

**Gemini** uses the native `generateContent` API with the key in the `x-goog-api-key` header. Google issues keys in two formats, the newer `AQ.…` auth keys and the older `AIza…` keys, and Jarvis sends both the same way. (`AQ.` keys don't work on Google's OpenAI-compatible `/v1beta/openai` endpoint, which is why Jarvis doesn't use it.) If the model has been retired, Jarvis switches to the newest Flash model for the session and logs the name to put in `AI_MODEL`.

**Groq** models change often: if Jarvis says the model wasn't found, check the current list at <https://console.groq.com/docs/models>. Reasoning models (`qwen/...`, `openai/gpt-oss-...`) answer faster with `AI_REASONING_EFFORT=none` (Qwen) or `low` (gpt-oss).

**Retired models.** Providers retire models without warning. When that happens, Jarvis:
- lists the provider's current models;
- picks the first of `AI_MODEL_FALLBACKS` that's still offered (otherwise the newest Gemini Flash, or the first chat model);
- asks your question again and says "I switched to a newer AI model" once;
- rewrites only the `AI_MODEL` line of `.env` (your key is never read out or changed).

It also checks in the background at startup, at most once a day, so the first question isn't the one that fails. Ask "which AI model are you using" to hear the provider and model.

**Natural language for actions.** You don't have to use exact phrasings. When no command pattern matches, Jarvis sends what you said to the AI with a list of actions (tool calling), generated from the skills that declare `params=`: volume, media, play music, open and close apps, reminders, timers, notes, weather, air quality, WhatsApp, email drafts, calendar add and cancel, shutdown and restart, git pull and running projects.
- If the AI picks an action, its arguments become a normal command that runs through the usual skill, so every existing check still applies. "kal subah 9 baje yaad dilana gym jaana hai" becomes `(understood as: remind me tomorrow at 9 am to gym jaana hai)`.
- The AI can only reach those registered skills, and anything that sends, deletes or shuts down always asks first.
- Otherwise it answers as normal chat.
- The last 3 turns are included, so follow-ups work: "what about Gurgaon?", "and tomorrow?", "make it 5 minutes instead", "send the same to Riya".

The AI is only asked when no pattern matches. The request times out after 4 seconds (`AI_ROUTER_TIMEOUT`), you can use a separate model (`AI_ROUTER_MODEL`), identical phrases are cached for the session, and `AI_ROUTING=false` turns it off. On Groq's free tier (8,000 tokens a minute), a routed command costs about 2,000 tokens, so about 4 natural-language commands a minute. Exact phrasings like "volume up" don't use the AI at all.

**Short, streamed answers.** The AI is asked for 1 or 2 short sentences (150 tokens) unless you say "explain in detail" (600 tokens). Replies are streamed: Jarvis starts speaking the first sentence while the rest is still being written. On this laptop, speaking is the slowest step, so long skill replies (help, news, calendar, email, notes, reminders, projects) speak 3 items and then ask "Want more?". Say yes to hear the next 3. The full list is always printed in the terminal.

If the key is rejected, the model name is wrong, or the free quota runs out, Jarvis says so instead of failing silently. If Google rejects a key with `ACCESS_TOKEN_TYPE_UNSUPPORTED` or `API_KEY_SERVICE_BLOCKED`, the key isn't allowed to use the Gemini API: create one in AI Studio, or in Cloud Console allow the **Generative Language API** under the key's API restrictions.

For WhatsApp, copy `contacts.example.json` to `data\contacts.json` and add your contacts (country code plus number, digits only), or add them by voice. For extra project names, copy `projects.example.json` to `data\projects.json`. Everything in `data\` is git-ignored.

If `pip install PyAudio` fails, update pip first (`python -m pip install -U pip`); PyAudio ships Windows wheels for recent Python versions.

## Running

```powershell
python main.py            # voice, say "Jarvis ..." first
python main.py --no-wake  # voice, every phrase is a command
python main.py --text     # type commands (wake word not needed)
python main.py --mute     # print replies instead of speaking
python main.py --timing   # print how long each step of every turn took
python main.py --chat     # also open the chat window: type, photos, documents (see COMMANDS.md)
python -m jarvis.benchmark  # compare Google vs Whisper speech-to-text on your recorded samples
python -m pytest -q       # run the offline tests
```

With no microphone, Jarvis switches to text mode automatically. After it replies you have `FOLLOW_UP_SECONDS` (20 by default) to carry on without saying the wake word. Press Ctrl+C to quit at any time.

## How listening works (and why it's fast)

- **Offline wake word.** Jarvis listens for **"Hey Jarvis"** on the laptop itself, using [openWakeWord](https://github.com/dscripka/openWakeWord)'s pretrained model on a continuous 16 kHz stream. Nothing is sent anywhere until it hears you. Then it **beeps**, and you say the command. `WAKE_SENSITIVITY` (0 to 1, default 0.5) sets how sure it must be: lower it if it misses you, raise it if it wakes by itself. If openWakeWord can't load, Jarvis falls back to looking for "Jarvis" in the transcript as before.
- **One microphone stream, opened once.** The old code reopened the mic for every phrase (about 250 ms each time).
- **End of speech.** Your turn ends after **700 ms of silence** (`END_SILENCE_MS`): 450 ms after a quick "haan"/"nahi" to a yes/no question, 1.2 s after an "umm" (a steady hum, so you can think). Silence is detected with webrtcvad plus an energy threshold of the calibrated room level × 1.3. Jarvis waits up to 5 seconds for you to start (`LISTEN_TIMEOUT`), and you can talk for up to 15 seconds in one go (`PHRASE_LIMIT`). It re-measures the room quietly after 10 idle minutes, or when you say **"recalibrate mic"**.
- **Speech-to-text.** `STT_ENGINE=google` (default) or `whisper`. Whisper runs locally with faster-whisper (`base.en` for English, `small` for Hindi). It uses CUDA when an NVIDIA GPU is available, otherwise the CPU with int8. The model loads in the background, and Google is used until it's ready. To see which is faster on your laptop, say **"record samples"** (5 short phrases saved to `data\samples\`), then run `python -m jarvis.benchmark`.
- **Snappier replies.** Common short replies ("Ho gaya!", "Haan, bolo?") are cached as audio and start in about 30 ms. If a skill takes more than 1.2 seconds (`ONE_SEC_AFTER`), Jarvis says "One sec" first ("Hmm..." / "Acha..." when it's a chat reply rather than a look-up). Network calls time out after 6 seconds, the AI after 15. Weather and AQI are cached on disk for 10 minutes (`CACHE_MINUTES`) and place lookups for 30 days, in `data\cache.json`.
- **Barge-in by voice (full duplex).** The microphone stays open while Jarvis talks. What's being played is fed to WebRTC's echo canceller (AEC3, from the `livekit` package; about 5 % of one core on a Pentium Silver), so Jarvis's own voice is removed from the mic and only yours is left. About 200 ms of your speech (240 ms on Low sensitivity, the default on laptop speakers; Medium with headphones, where there's no echo and the canceller is skipped) pauses it in well under 200 ms: enough for a single "ruk", which holds only 200-280 ms of actual speech. To keep its own echo from doing the same, a sound must also be clearly louder than what's left of the echo over the last few seconds. Speech much quieter than you usually are at the mic (someone across the room, the TV) doesn't interrupt: Jarvis learns your usual level from what you say after "Hey Jarvis" (`data\voice_level.json`, one number per phrase). Then what you said is transcribed: "ruk / stop / bas / chup / ek sec / wait" just stops it, its own voice coming back or a cough resumes it from the same spot, and anything else becomes the next command. The AI's memory notes where you cut it off. Without `livekit`, echo suppression is used instead (your voice must be well above the echo expected from what's playing). `BARGE_IN=false` turns it off; `BARGE_IN_SENSITIVITY=low|medium|high`; `ECHO_CANCEL=off`. **Ctrl+Alt+J** and the tray's **Stop talking** still stop it at once.
- **Nothing you say is dropped.** What you say while Jarvis is busy (a web search) is heard as soon as it's done, and a sentence you start as it finishes speaking isn't cut off. After each reply a soft tick means it's your turn; you have `FOLLOW_UP_SECONDS` to talk without the wake word, and a sentence you start inside that window counts even if it ends after.
- **Startup.** Heavy libraries (requests, pyautogui, pystray, Whisper, openWakeWord) are loaded only when needed or in the background. Run with `--timing` to see where each turn's time goes, for example `[timing] wake word at 0.00s | speech detected at 0.41s | end of phrase at 1.92s | speech-to-text 0.55s | routing + skill 0.02s | text-to-speech 1.80s`.

In the follow-up window after a reply (`FOLLOW_UP_SECONDS`), Jarvis listens without the wake word, so speech in that window is sent to the speech-to-text engine. Set `FOLLOW_UP_SECONDS=0` if you want nothing sent without "Hey Jarvis".

## Running in the background

```powershell
pythonw run_jarvis.pyw        # tray icon, no console window (or just double-click run_jarvis.pyw)
python install_startup.py     # start in the tray every time you log in
python uninstall_startup.py   # undo that
```

- **Tray icon:** an orange "J" with a status dot. Green means listening, grey sleeping, red mic muted; hover to see the status. The right-click menu has Wake up, Sleep, Mute mic / Unmute, Open COMMANDS.md, Open notes, Open logs, Restart Jarvis and Quit. Saying "goodbye" closes the tray too.
- **Hotkey:** **Ctrl+Alt+J** (set `HOTKEY` in `.env`, or leave it empty to turn it off) wakes Jarvis instantly. It beeps, and the next phrase doesn't need the wake word. It uses `pynput`, which doesn't need admin rights, and also works in `python main.py`.
- **Start on login:** `install_startup.py`, or saying "start with Windows" (asks first), puts a `Jarvis.lnk` shortcut in your Startup folder (`shell:startup`). It runs the repo's `.venv\Scripts\pythonw.exe` if a venv exists, otherwise the `pythonw.exe` next to your Python, on `run_jarvis.pyw`, in the repo folder. Say "don't start with Windows" or run `uninstall_startup.py` to remove it.
- **Notifications:** reminders and timers also show a Windows toast (`NOTIFY=true`), so you see them while you're muted or in a meeting.
- **One copy only:** a named mutex stops a second Jarvis from starting. Launching it again, from the tray launcher or from `main.py`, wakes the one already running instead.
- **Logs:** everything is written to `data\logs\jarvis.log`, rotating at 1 MB and keeping 5 old files. `main.py` also prints to the console; the tray app has no console, so check the log (tray menu > Open logs) if something seems wrong.

## Telegram phone remote

Control Jarvis on the laptop from your phone, by text or voice note. It uses long polling, so there's no server or webhook. It runs on a background thread in both the tray app and `main.py`.

**Setting it up (about 2 minutes):**
1. On your phone, open Telegram and search for **@BotFather** (the official one, with the blue tick).
2. Send `/newbot`. Give it a display name (for example "My Jarvis"), then a username that ends in `bot` (for example `anjali_jarvis_bot`).
3. BotFather replies with a token like `123456789:AAH...`. Treat it like a password. Put it in `.env` as `TELEGRAM_BOT_TOKEN=123456789:AAH...` (`.env` is git-ignored and checked by the secret scan).
4. Optional: in BotFather, send `/setprivacy` and choose your bot, then `/setjoingroups` and **Disable**, so nobody can add it to a group.
5. Restart Jarvis. The terminal says `[telegram] phone remote connected as @your_bot`.
6. Open your bot on your phone and send `/start`. Jarvis shows a **6-digit pairing code** in the laptop terminal and as a notification. Send that code back to the bot. It's valid for 5 minutes and gives you 3 tries.

Your chat id is saved in `data/telegram.json` (git-ignored). From then on, that one chat is the only one Jarvis listens to. Anyone else gets no reply at all, and is logged in `%LOCALAPPDATA%\Jarvis\logs\actions.log`. `/unpair` removes the pairing.

**What you can do:** text anything you'd say out loud. It goes through the same router as voice: natural language, memory, web search and the friend personality. Jarvis replies in text and stays silent on the laptop, unless you add "laptop pe bol" or "say it out loud". Voice notes are transcribed with the same speech engine, decoded with ffmpeg if you have it, or otherwise with PyAV (already installed with faster-whisper) or pydub. `/status` gives battery, charging, CPU, RAM, disk and uptime. `/screenshot` or "screenshot bhej" sends a screenshot, after asking first. Reminders set from the phone arrive on the phone.

**Safety:**
- Only the normal Jarvis skills run. There are no shell commands and no code.
- Messages sent while the laptop was off are dropped, so a "shut down" can't run hours later.
- Every question a skill asks becomes **[Yes] [No]** buttons, and typed answers work too. The buttons expire after 60 s (`TELEGRAM_CONFIRM_SECONDS`), and no answer counts as no.
- Risky actions always ask from the phone, even ones that don't ask on the laptop: shutdown and restart, deleting or moving files, closing apps or windows, WhatsApp messages and email drafts, calendar changes, git pull, running a project, locking the laptop.
- Typing into windows, key presses and the clipboard are off from the phone unless you set `TELEGRAM_ALLOW_KEYBOARD=true`.
- Turning Wi-Fi off from the phone warns you first that it cuts the chat off.
- `/lock` (or "lock the laptop") locks at once, with no question, because locking is safe. "Close this window" still asks.
- **Files:** "send me my resume" or "resume bhej do" finds the file with the file index. When several files match, Jarvis asks which one. It then asks with buttons before sending the document. Files over 50 MB (`TELEGRAM_MAX_FILE_MB`, Telegram's limit for bots) are refused. So are folders, anything in system folders or Jarvis's own folder, and files that look like keys, tokens or passwords (`.env`, `.pem`, `.key`, `id_rsa`, password vaults).

**Notifications** (`TELEGRAM_NOTIFY=true`): reminders, timers, calendar alerts and memory date reminders set on the laptop also go to your phone. So do "battery below 15% and not charging" (once per drop; it re-arms after you charge or the battery is back above 20%) and "Jarvis started / stopped". Pairing codes and other laptop toasts never go to the phone.

**Status:** `/status` shows battery and charging, CPU, RAM, disk, the Wi-Fi network, what's playing, whether Jarvis is awake or asleep, the last action, and uptime.

**Reliability:** if the network drops or Telegram is down, Jarvis logs `[telegram] can't reach Telegram (...). Retrying in 5 s.` and reconnects, backing off from 5 s to 60 s. Jarvis itself keeps working, and reminders are never held up by a failed send. A rejected token is logged once, and the remote turns off. "typing..." shows in the chat while Jarvis works on a command.

## Connecting Google and Spotify

Everything is stored in `data\` (git-ignored). Jarvis never sends email. It only saves drafts, and it asks before creating or deleting anything.

### Google (Gmail, Calendar, Contacts)

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a **new project** (for example "Jarvis").
2. **APIs & Services > Library:** enable the **Gmail API**, the **Google Calendar API** and the **People API** (Google Contacts: contacts you save with Jarvis then sync to your phone and WhatsApp).
3. **APIs & Services > OAuth consent screen:** choose **External**, name it Jarvis, and use your own email for the contact fields. Under **Test users**, **add your own Gmail address**.
4. **APIs & Services > Credentials > Create credentials > OAuth client ID**, with application type **Desktop app**.
5. Download the JSON and save it as `data\google_credentials.json`.
6. Say **"connect google"**. A browser opens: pick your account, click *Continue* on the "Google hasn't verified this app" screen (it's your own app), and allow access. The token is saved to `data\google_token.json`.

The permissions are `gmail.readonly`, `gmail.compose` (drafts), `calendar.events` and `contacts` (save, look up, update and delete contacts; Jarvis asks before each change). If you connected Google before contacts were added, Gmail and Calendar keep working; say "connect google" once more to allow Contacts (Jarvis reminds you once). If you say "connect google" before the JSON is in place, Jarvis prints these steps in the terminal (and in the log).

### Spotify

1. Open the [Spotify developer dashboard](https://developer.spotify.com/dashboard) and click **Create app**.
2. Set the redirect URI to exactly `http://127.0.0.1:8888/callback`, tick **Web API** and save.
3. Copy the app's **Client ID**. Jarvis uses the PKCE flow, so you don't need the client secret.
4. Put it in `.env` as `SPOTIFY_CLIENT_ID=...` and restart Jarvis.
5. Say **"connect spotify"** and log in. The token is cached in `data\spotify_token.json`.

Spotify only allows apps to control playback on **Premium** accounts. Without a connection, "play X on Spotify" opens a search in the Spotify app instead.

## Personality and voice

**Friend mode** (`PERSONALITY=friend`, the default) makes Jarvis talk like a close friend from Delhi: casual Hinglish in Roman letters ("arre", "yaar", "chal", "haan bata", "done!"), warm and a bit witty, short. It's still honest: it tells you when you're wrong, says when it doesn't know, never makes up facts, and risky actions still need your yes ("Pakka shut down kar doon? 15 seconds mein"). `PERSONALITY=professional` keeps the polite assistant. Say **"talk professionally"** / **"formal mode"** or **"be my friend again"** / **"friend mode"** to switch for the session. `NICKNAME` is what it calls you.

- Fixed replies live in `jarvis/persona.py`, with 3 to 5 variants each per personality (picked at random, never the same one twice in a row): greetings by time of day ("Good morning Anjali! Chai pi li?"), done ("Ho gaya!", "Lo, kar diya"), didn't catch ("Kya bola? Phir se bol na"), reminders ("Oye Anjali! Yaad hai na, pani peena hai"), AQI ("Bahar mat ja yaar, AQI 312 hai. Mask pehen ke hi nikalna"), goodbyes, confirmations, errors and more. Other skill replies get a friend's opener ("Okay, ..." becomes "Chal, ...", "Done." becomes "Ho gaya!"). The AI chat and web answers get the same style in their instructions.
- Tell it how you feel ("I'm tired", "bore ho rahi hoon", "I'm stressed", "I'm so happy") and it answers like a friend: short and caring, maybe a break, music or a joke. After 1 am it sometimes (not every time, at most every 45 minutes) suggests sleeping.
- Hindi grammar follows both genders. Jarvis's own verbs follow the voice (male by default: "main kar dunga", "aa gaya", "samajh gaya"), and the way it talks to you follows `USER_GENDER` ("tu kaisi hai?", "thak gayi kya?", "aa gayi!"). Phrases in `persona.py` never hard-code a gendered verb (placeholders `{ta}`/`{ga}`/`{a}` for Jarvis, `{u_a}`/`{u_ta}` for you), and a test scans every variant for wrong forms. The AI's own text gets a grammar pass before it's spoken (`jarvis/grammar.py`), which fixes verbs addressed to you ("tu kaisa hai" -> "tu kaisi hai", "chai piyega?" -> "chai piyegi?") and Jarvis's first person ("main kar dungi" -> "main kar dunga"). It leaves dative and ergative forms alone ("tujhe pata hai", "tune khana khaya"), as well as impersonal ones ("kaam ho gaya") and English.

**It answers everything.** Anything that isn't a command goes to the AI, which picks one of five things, so there are no dead ends:
1. An action a skill does: it runs it.
2. Current or real-world facts (news, prices, people, places, "is X still...", anything after the model's training data): a web search, answered from the sources.
3. Knowledge, explanations, advice, opinions, maths, coding, life questions, jokes, chat: a friendly answer, 1 to 3 sentences, longer when you say "explain karo" / "detail mein bata". Opinions come with reasons; health, money and legal answers end with a short "doctor/CA se confirm kar lena" when it matters.
4. Something it can't do yet ("order me a pizza"): it says so casually and offers the closest thing it can do ("main Swiggy khol sakta hoon?"). Say "haan" and it does it. Only harmless alternatives (open a site or app, search, play music) are offered this way.
5. Too unclear: ONE short question, like a friend ("Kaunsa match? India wala?").

It answers in your language (English, or Hinglish with Hindi words in Devanagari), or in the language you asked for, says "Pakka nahi pata yaar" instead of guessing, and never makes up facts. "Aur?", "kyun?", "uska kya?" go straight to the chat AI, which remembers the last 10 exchanges (separate from the 3 turns sent for picking actions); after a web answer, "aur?" reads more from the same pages. If the AI is down or rate-limited, the Gemini backup is tried once, and if that fails too Jarvis says so in friend style ("Net thoda slow hai yaar, ek minute mein try karte hain"). With no AI key at all, it looks the question up on the web instead.

**A good friend gives safe advice.** The chat prompt has a "good friend" section: for sleep, no chai or coffee at night (phone away, dim lights, haldi doodh, slow breathing, a calm playlist); nothing risky for health, and a casual "doctor ko dikha de" for pain, fever, chest or breathing problems, or anything lasting days; for money and legal questions, a useful answer plus "CA/lawyer se confirm kar lena". If you sound really low it answers with care (no jokes), asks how you're doing, suggests talking to someone you trust, and shares the free Tele-MANAS helpline (14416) if it sounds serious. If you ever say you want to die or hurt yourself, Jarvis always answers with care, Tele-MANAS (14416) and 112, straight away, without waiting for the AI.

**Lean routing (Groq's free tier allows 7,000 input tokens a minute).**
- Obvious chat (opinions, advice, "explain...", "tu kaisa hai", sleep or health worries, low mood, "aur?", "kyun?") skips the routing call and goes straight to the chat AI: one call instead of two.
- Everything else is routed in two stages. A local pre-filter (keywords, Hinglish synonyms like awaaz -> volume and yaad dila -> reminder, and fuzzy matching against each skill's name, examples and parameters) picks at most 3 likely tools; only those go to the AI, with `web_search`, the previous turn's tool (for "make it 5 minutes instead") and one small `reply` tool that also covers "can't do" offers and clarifying questions.
- Chat keeps the last 10 exchanges, but sends them within about 600 tokens: older ones are folded into one "Earlier in this chat..." line.
- `python main.py --timing` shows the input tokens of each request (`routing input 812 tokens`, `chat input ~690 tokens`; `~` = estimated).

Measured with Groq's own token counts: a routed question went from about 2,500 input tokens to 800-990. Ten questions fired 3 seconds apart: before, 5 of 10 hit Groq's limit and went to Gemini (one failed on both); after, 0 of 10, with 6 of them not needing a routing call at all.

**Natural voice.** `TTS_ENGINE=edge` uses [edge-tts](https://github.com/rany2/edge-tts) (Microsoft's free neural voices) and plays the audio with pygame's mixer. Each sentence starts downloading as soon as it's queued, so the next sentence is ready when the current one ends. The common short phrases are cached as mp3 in `data\tts_cache\` (filled in the background at startup) and play instantly. If you're offline or edge-tts fails, that sentence and the next minute's are spoken by the Windows voice (pyttsx3) instead. Ctrl+Alt+J still cuts it off mid-sentence.

Measured on this laptop: an uncached sentence starts playing about 1.1 to 1.3 s after it's ready (edge-tts sends its first audio after 1.1 to 1.8 s, so streaming inside a sentence wouldn't gain much); cached phrases start in 0.02 to 0.12 s. Importing edge-tts takes about 8 s here, so it loads in the background: Jarvis starts in about a second with the Windows voice and switches to the neural voice when it's ready. Choosing the voice: candidates were compared by synthesising 10 Hinglish and 5 English lines, running Google speech recognition on the audio, and comparing the words. Of the male voices, `en-IN-PrabhatNeural` came back clearest (80% of words on average) and produced audio for every line, while `hi-IN-MadhurNeural` failed to produce any audio for 3 of the 15 lines ("No audio was received", even on retry). Prabhat is the default. Female options: `hi-IN-SwaraNeural` (73% on mixed Hinglish in an earlier run) and `en-IN-NeerjaNeural` (67%); set one in `TTS_VOICE` and Jarvis's own verbs switch to the female forms. Keep `VOICE_NAME` (the offline fallback) the same gender: `david` or `zira`.

### Hindi voice

The English voice reading romanized Hindi ("main kar dunga") sounds like an English accent. So Hindi is now spoken by the Hindi voice, from Devanagari:

- **Devanagari replies.** The AI writes Hindi words in Devanagari and keeps everyday English words (phone, file, meeting) in English letters: "ठीक है, file save कर दी।". The screen shows the same text (`DISPLAY_SCRIPT=roman` shows it in English letters instead). Any romanized Hindi left in a reply, and every fixed line of the friend persona and the skills, is converted by `jarvis/devanagari.py`: a dictionary of about 1,000 common words, spelling rules for the rest, and a list of English words to leave alone. A test checks that every word of every fixed Hinglish line is in the dictionary or known to be English.
- **One voice per sentence.** Each sentence goes to the voice for its main language: mostly Hindi -> `hi-IN-MadhurNeural` (male, like Jarvis; `hi-IN-SwaraNeural` with a female `TTS_VOICE`), mostly English -> `TTS_VOICE`. A voice never changes in the middle of a sentence.
- **Madhur, re-tested** on 2026-12-09: 15 of 15 test lines (Devanagari, Roman, emoji and symbols, a 200-character sentence) produced audio in 1.0 to 2.3 s. The earlier "no audio" results didn't come back. Even so, text with nothing sayable in it is no longer sent, sentences over 200 characters are split at commas, and "no audio" is treated as a problem with that sentence (the offline voice says it), not as the service being down.
- **Reliability.** Each sentence gets 6 s (`TTS_TIMEOUT`) and 2 retries (`TTS_RETRIES`, 0.5 s then 1 s apart) before the offline voice takes over. Downloads share one connection, warmed up when you start talking, and the next sentence downloads while one plays. The common phrases are cached in both voices. Requests and timeouts are counted per hour, logged when the hour ends, and shown in the heartbeat line.
- **Offline Hindi.** If the neural voice is down, Hindi sentences go to an installed Windows Hindi voice (SAPI or OneCore, e.g. Microsoft Hemant or Kalpana; a male one if there is one, or `VOICE_NAME_HINDI`). Without one, Jarvis tells you once how to add it (Windows Settings -> Time & language -> Speech -> Add voices -> Hindi) and shows Hindi sentences on screen instead of reading them in an English accent. English sentences still use the English offline voice.
- **Echo cancelling.** The offline voice is played through the same player as the neural one, so the echo canceller gets its signal too. It is also brought to the neural voice's level, so its peaks don't clip. When the voice changes between neural and offline, the echo level is measured again before a sound counts as you interrupting.
- **Language modes.** "Hindi mein baat karo" (or "proper Hindi", "pure Hindi") -> natural spoken Hindi, like a friend from Delhi talks, until you say "English mein bolo" or "Hinglish mein baat karo". "Hamesha Hindi mein baat karna" saves it in your profile. "Is baat ko Hindi mein bata" says the last answer again in Hindi: a translation with the same meaning, not a summary.
- **Grammar in both scripts.** The grammar fixer reads Devanagari too ("तू कैसा है" -> "तू कैसी है", "मैं कर दूँगी" -> "मैं कर दूँगा"). It also keeps one form of "you" in a reply: "Kya aapko music sunna chahti ho?" -> "Kya tujhe music sunna chahti hai?" (tu in friend mode, aap otherwise, or `ADDRESS`).

## What you can say

📄 **Printable cheat sheet: [COMMANDS.md](COMMANDS.md).** Say "Jarvis, help" for the categories, or "help with WhatsApp" (or laptop, VS Code...) for examples from one category.

**Wake and control**
- "Hey Jarvis", then wait for the beep (offline wake word). If openWakeWord isn't available: "Jarvis", "Hey Jarvis" or "OK Jarvis" at the start or end of a sentence
- Ctrl+Alt+J wakes it instantly, and also interrupts it while it's talking
- "Recalibrate mic" / "record samples"
- "Go to sleep" / "stop listening" (only the wake word wakes it again)
- "Goodbye", "exit", "bye Jarvis", "turn off Jarvis"
- "Help" / "what can you do"

**Air quality** (live CPCB AQI)
- "What's the AQI", "air quality in Dwarka", "pollution in 110085", "is there smog"
- "PM2.5", "PM 2.5 in Rohini sector 7", "PM2 point 5", "PM10 in Noida"
- "NO2", "N O 2", "nitrogen dioxide in Gurugram"
- "Is it safe to go out", "do I need a mask", "is it safe for a morning walk", "pollution safe"
- "Red zones", "most polluted areas"
- "My area is Rohini", "I live in Lajpat Nagar", or just say your pincode "110085". Jarvis remembers it for the session.

**Weather**
- "What's the weather", "weather in Mumbai tomorrow", "temperature"
- "Will it rain today", "do I need an umbrella"

**Apps and websites**
- "Open Chrome", "open VS Code and Notepad", "open WhatsApp", "open wifi settings"
- "Open GitHub", "open gmail", "open github.com", "open example dot com"
- Anything else is searched in the Start menu: "open Figma"
- "Close Chrome", "quit Spotify", "close this window", "close tab"

**WhatsApp** (WhatsApp Desktop, or WhatsApp Web if Desktop isn't installed)
- "Send a WhatsApp to mom saying I'll be late"
- "Message Dhruv on WhatsApp that the demo is at 5"
- "WhatsApp mom" (asks what to say)
- Jarvis always reads the message back and asks before sending: "Send 'I'll be late' to Mom?"
- "Call mom on WhatsApp" opens the chat; you tap the call button yourself
- "Add contact Riya 98765 43210" (asks first; 10-digit numbers get the 91 prefix)
- Contact names are matched loosely, so "Druv" finds Dhruv.

**VS Code and projects**
- "Open bogie admin in VS Code", "open jarvis project", "work on bogie backend"
- If several projects match, Jarvis lists up to 3 and asks which one ("the second one" or a name)
- "Open VS Code here" / "new VS Code window"
- "Open file router dot py in jarvis" (skips node_modules, .git, dist, build, .next and \_\_pycache\_\_)
- "List my projects", "rescan projects"
- "Git status of jarvis": branch, ahead/behind, and how many files changed (file names are never read out)
- "Pull jarvis": asks first, then runs `git pull --ff-only`. Jarvis never pushes, commits or resets by voice.
- "Run bogie backend" / "start the go api server": asks first, then opens a new terminal running `npm run dev`, `npm start`, `go run .` or `python main.py`

**Email** (after "connect google")
- "Check my email", "any new emails": unread count in the Primary inbox, plus the senders and subjects of the latest 5
- "Read the email from Dhruv": a short summary (bodies are only read when you ask)
- "Search email for invoice": the top 3 matches
- "Email Dhruv saying the demo is at 5": reads it back, asks, and saves a **draft** (never sends)

**Calendar** (after "connect google", times in IST)
- "What's on my calendar today / tomorrow / this week", "my next meeting"
- "Add meeting with Dhruv tomorrow at 5 pm for 30 minutes", "schedule dentist on Monday at 11" (asks first)
- "Cancel my 5 pm meeting" (asks first)
- A spoken reminder and a toast 10 minutes before each event

**Spotify** (after "connect spotify")
- "Play Believer on Spotify", "play my liked songs", "play playlist workout"
- "Pause Spotify", "next song on Spotify", "what's playing", "Spotify volume 50"

**Daily briefing**
- "Good morning Jarvis" / "morning briefing" / "brief me": one short briefing (under 40 seconds) with the date, today's weather, AQI and mask advice for your area, the first 3 calendar events, unread email with the top 2 senders, today's reminders and one headline. Sections are fetched in parallel (6 s each); anything that fails or isn't connected is simply left out. The full version is printed in the terminal.
- "Good night Jarvis": tomorrow's first event and weather, tomorrow's reminders, an offer to set a wake-up reminder, and the volume turned down to 20%.
- Settings in `.env`: `BRIEFING_SECTIONS` (which sections, in order), `BRIEFING_TIME` (for example `08:30`: brief you automatically once a day, with a toast, if Jarvis is running and you've been idle for 2 minutes), `BRIEFING_MUSIC` (for example `lofi beats`, played on Spotify afterwards).
- In Hindi mode, the briefing is spoken in Hinglish (or Hindi, if you asked for Hindi), written in Devanagari for the Hindi voice, if an AI key is set; otherwise in English.

**Web**
- "Play Arijit Singh songs", "play lofi beats on YouTube"
- "Search lofi music on YouTube"
- "Open best laptops under 60000 in browser", "show me in Chrome": Google results in the browser

**Web search, answered by voice** (no browser window)
- "Search the web for the latest iPhone", "look up petrol price in Delhi today", "google Python decorators", "sensex internet pe dekho"
- Obvious web questions skip the AI routing call (a regex in `jarvis/skills/web_questions.py` catches words like latest, today, aaj, price, rate, bhav, score, who won, current): "who won the match yesterday", "petrol price in Delhi today", "latest iPhone", "sone ka bhav aaj kya hai". Other current-events questions still reach the web through AI routing. Questions about you ("my", "I", "you") and phrases other skills own ("weather today", "AQI today", "news") are left alone.
- Follow-ups: "tell me more", "which website said that" / "source?", "open the first source" / "open that in Chrome", "search more about its battery life"

How it works (`jarvis/skills/browse.py`):
1. Jarvis says "Checking online" (in the background) and searches with the first available provider in `SEARCH_PROVIDER` (default `auto`). Hinglish questions are searched in English words and "today"/"yesterday" become dates ("who won the cricket match yesterday" -> "cricket match result 24 November 2026").
   - **Tavily**, if `TAVILY_API_KEY` is set (free tier at <https://app.tavily.com>): its own answer plus the top 5 results.
   - **Groq's web-search models** (`groq/compound-mini`, `groq/compound`), if your Groq key has them. Jarvis checks the model list once a day; the current free key doesn't.
   - **Free, no key** (the `ddgs` package): the top 5 results with snippets; Yahoo and ddgs's "auto" are asked in parallel and the first to answer wins.
2. **Quick answer first:** the AI answers from the search results alone (Tavily's answer rephrased, or the snippets) in 1 or 2 spoken sentences, with the date for time-sensitive facts, streamed sentence by sentence. If the question leaves something out ("which match?"), it names the one it found.
3. Only if the results don't answer it (or for "tell me more") are the top 3 pages read in parallel (4 s each; PDFs and paywalled sites are skipped), their main text extracted with trafilatura, trimmed to about 1,500 words, and the AI asked again with the rule "answer ONLY from these". It says "I couldn't find a reliable answer" only when the pages don't answer either. Hindi or Hinglish questions get Hinglish answers, with Hindi words in Devanagari.
4. The answer and the numbered source titles and URLs are printed in the terminal.

The search has an 8-second budget (`SEARCH_BUDGET`). Results are cached for 30 minutes (`SEARCH_CACHE_MINUTES`) in `%LOCALAPPDATA%\Jarvis\cache.json`. The answer goes through the same AI as chat, so the Gemini backup covers Groq's rate limits. `python main.py --timing` adds `web search`, `page reading`, `AI to first sentence` and `first answer sentence ready` to each turn's line.

Speed on this laptop (free ddgs, no Tavily key), first answer sentence: about 2 to 5 s typically (it was 9 to 13 s before the quick-answer path). It's slower when Yahoo drops the connection (ddgs "auto" then takes 2 to 5 s) or when Groq's Qwen model has one of its occasional 2 to 4 s first-token pauses (`openai/gpt-oss-20b` measured a steadier 0.2 to 0.6 s), and about 4 s more when the pages have to be read.

Limits: sites that draw their numbers with JavaScript (live scores, stock tickers) often give no readable text, and then Jarvis says it couldn't find a reliable answer. It can only be as current as the pages the search returns.
- "News", "news about cricket", "tech news"

**Memory** (`skills/memory.py`, kept in `data/memory.json`, which is git-ignored)
- "Remember that Dhruv's birthday is 12 Feb", "remember I like cold coffee", "yaad rakhna ki meri bike ki service March mein hai". Each memory gets a category (personal, people, dates, preferences, work, other). A date in it sets a 9 am spoken reminder and a toast on that day. Birthdays and anniversaries remind you yearly, plus the day before.
- "Dhruv ka birthday kab hai?", "what did I tell you about my bike?", "what do you know about me?" Recall uses keyword and fuzzy matching. With an AI key, the AI picks the best of the matches and answers like a friend, using only what you told it.
- The AI chat gets the 5 most relevant memories with each question, plus same-topic ones (food, music, films...). It's told to use them only when they help ("Cold coffee bana le, tujhe toh pasand hai na").
- "Forget that" / "bhool ja ki..." (reads it back, asks first), "update: Dhruv's birthday is 14 Feb", "list my memories", "export my memories" (a readable file in Documents). "Undo that" also works.
- Passwords, OTPs, PINs, card and bank numbers, Aadhaar and PAN are refused. Health and sad memories are marked sensitive: Jarvis never mentions them unless you bring the topic up first.

**Notes, reminders and timers**
- "Take a note buy milk", "note down the meeting is at 5"
- "Read my notes", "clear my notes" (asks first)
- "Remind me in 10 minutes to drink water", "remind me at 6 pm to call mom", "remind me in an hour and 30 minutes to stretch"
- "Set a timer for 5 minutes", "what are my reminders", "cancel my reminders"

Reminders only fire while Jarvis is running.

**Laptop** (Windows)
- "Volume up / down", "volume up by 20", "mute"
- "Pause the music", "resume", "next song", "previous song"
- "Brightness 70", "brightness up", "dim the screen"
- "Take a screenshot" (saved to `Pictures\Jarvis Screenshots`)
- "Battery status", "system status", "CPU usage"
- "Lock the laptop"
- "Shut down the laptop", "restart in 10 minutes", "turn off my computer" (always asks first), "cancel shutdown"
- "Put the laptop to sleep" (asks first)
- "What's playing" (any app: Spotify, YouTube in Chrome, VLC...), "pause", "play", "next", "previous"

**Full laptop control** (Windows; see [Laptop control](#laptop-control) for the safety rules)
- Apps: "open Figma" (any installed app, fuzzy: "what's app", "vs code"), "close Notepad", "is Chrome open?", "list open apps", "restart Spotify", "close all apps", "refresh apps"
- Windows: "switch to Chrome", "minimize / maximize / restore Notepad", "minimize everything", "snap Chrome left", "close this window", "full screen", "move this to the other screen", "new desktop", "next desktop", "what's on my screen right now"
- Typing: "type hello comma see you at 5", "type in terminal git status", "press enter", "select all", "copy", "paste", "undo", "save", "new tab", "reopen tab", "go back", "refresh", "zoom in", "scroll down", "read my clipboard", "copy that"
- Files: "open my resume", "find the bogie pitch deck", "open the latest download", "show files I downloaded today", "open my Downloads folder", "create folder Receipts on desktop", "rename notes.txt to ideas.txt", "move resume to Documents", "zip the jarvis folder", "delete old notes.txt" (Recycle Bin), "undo that"
- Settings: "turn off wifi", "wifi status", "connect to Home WiFi", "Bluetooth on", "is airplane mode on?", "dark mode on", "night light", "do not disturb on", "battery saver on", "best performance mode", "volume 30", "Spotify volume 30", "mute Chrome", "mute my mic", "switch to headphones", "empty the recycle bin", "clear temp files", "open display / sound / bluetooth / update / privacy settings"
- Routines: "start work mode", "movie mode", "break time", "create a routine called study time", "list my routines", "delete routine study time", "every weekday at 9:30 start work mode"
- "What did you just do", "undo that"
- Hinglish works too: "yaar wifi band kar de", "chrome pe switch kar", "meri resume khol", "dark mode laga do", "laptop band kar do"

**Everything else**
- "What time is it", "what's the date", "who are you", "how are you", "thank you"
- "I'm tired" / "I'm bored" / "bore ho rahi hoon" / "I'm stressed" (a friend's reply)
- "Talk professionally" / "formal mode", "be my friend again" / "friend mode"
- "What is 25 times 4", "10 percent of 250", "square root of 144", "2 to the power of 10"
- "Tell me a joke"
- "Who is Sachin Tendulkar", "tell me about the Taj Mahal", "what is Python" (Wikipedia)
- Facts are verified, never answered from memory (`skills/facts.py`): "who wrote / founded / invented ...", "capital of ...", "when was ...", "how many ...", and the Hinglish forms ("godaan kisne likha", "australia ki rajdhani kya hai"). Jarvis does a quick web search and answers only from the results. If they don't confirm it, it says "Pakka nahi hoon yaar" and offers a Google search.
- Anything else goes to the AI (needs `AI_API_KEY`; without one, Jarvis searches the web): questions, advice, opinions ("tu kya sochta hai, mujhe MBA karna chahiye?"), explanations ("explain recursion simply"), and follow-ups ("aur?", "kyun?"). Things it can't do get an alternative ("order me a pizza" -> "Swiggy khol doon?"). "Forget our conversation" clears its memory.
- Speak Hindi or Hinglish to the AI and it replies in Hinglish, with Hindi words in Devanagari. See [Hindi voice](#hindi-voice).
- "Switch to Hindi" makes speech recognition listen for Hindi (`hi-IN`), and "switch to English" switches back. This lasts for the session only. In Hindi mode Google writes what you say in Devanagari, and `jarvis/translit.py` rewrites commands into English before routing: "क्रोम खोलो" becomes "open chrome". Messages and notes keep your exact words, and anything that isn't a command goes to the AI unchanged. See the Hindi section of [COMMANDS.md](COMMANDS.md).

## Laptop control

Jarvis can drive the whole laptop, Alexa-style. Each area is its own skill file in `jarvis/skills/` (`app_index`, `windows`, `keyboard_control`, `files`, `settings_control`, `media_session`, `routines`, `history`), and the low-level Windows calls live in `jarvis/desktop.py`, so the tests fake them all.

**Apps.** Jarvis indexes every installed app: Start-menu shortcuts (yours and all users'), Store apps (`Get-StartApps`, launched through `shell:AppsFolder\<AppID>`) and the built-in list. The index is cached in `%LOCALAPPDATA%\Jarvis\app_index.json`, rebuilt once a day in the background, and rebuilt on "refresh apps". "Open X" fuzzy-matches it and handles speech slips ("what's app", "spotfy", "calculater"). If 2 or 3 apps are equally close ("visual studio": VS Code or Visual Studio 2022?), it asks which one. Typing the name into the Start menu is only the last resort.

**Files.** Jarvis knows the *name* of every file and folder on your fixed drives, at any depth (never the contents), so a name is enough: "open the acme folder", "akme pich deck kholo", "resume kahan hai?".

- **The index** is `%LOCALAPPDATA%\Jarvis\file_index.db` (SQLite, with an FTS5 trigram index): name, folder, type, size, and modified / accessed dates. It's built by a process of its own (`jarvis/index_worker.py`) at below-normal processor and very low disk priority. The first pass over the PC does your own folders first, rests as long as it works, and waits while you talk to Jarvis or a search is running ("file index status" says how far it is). After that your folders are watched live (`ReadDirectoryChangesW`), and every night it re-lists only the folders that changed. OneDrive's online-only files are indexed without downloading them. The last 50 searches are remembered until something changes. `python -m jarvis.file_index` builds it at full speed.
- **Left out:** Windows, Program Files, ProgramData, AppData, `node_modules`, `.git`, virtualenvs, caches and temp folders. Change the list in Settings > File search (`INDEX_EXCLUDE`). Build output (`dist`, `.next`, `vendor`...) is indexed but ranked last.
- **Matching** (`jarvis/names.py`) splits names on `_ - .`, camelCase and digits, turns number words into digits ("v two" = v2, "twenty twenty six" = 2026) and Hindi script into Roman, then compares spelling (trigrams, difflib) and sound (Double Metaphone, and the bare consonants, since Hindi script spells English words by ear: कवर = cover). "Folder", "pdf", "photo", "excel" or "app" steer it.
- **Ranking:** the exact name, then every word matched, then similar words; then what you opened or changed lately, what you open often through Jarvis, and shallow folders of yours before the rest. A clear winner opens; a weak match is asked about first. Close ones are read out with where they are: say "pehla", "D drive wala" or "desktop wala", and it's remembered.
- **Other sources:** [Everything](https://www.voidtools.com)'s `es.exe`, if it's installed and running, for whole-disk results; Windows' Recent list and the Windows Search index for what you used lately.

**Routines** live in `data/routines.json`, which is copied from [routines.example.json](routines.example.json) the first time. A routine is a list of ordinary Jarvis commands, plus optional `{"wait": seconds}` and `{"say": "..."}` steps. The built-in ones are work mode, break time, movie mode and the shutdown routine. Schedules ("every weekday at 9:30 start work mode") are saved in the same file and run while Jarvis is running. A scheduled run never says yes for you, so a step that needs a confirmation (closing apps, shutting down) is skipped, and Jarvis tells you so.

**Safety rules** (these apply to everything above):
- Jarvis **always asks first** before it deletes, moves or renames a file, zips or creates something, closes an app that might have unsaved work, shuts down or restarts, empties the Recycle Bin, clears temp files, or types more than 200 characters (`TYPE_CONFIRM_CHARS`). A "no" does nothing.
- **Delete only uses the Recycle Bin** (`send2trash`). Nothing is ever deleted permanently, and "undo that" restores it.
- **System folders are off limits:** Windows, Program Files, ProgramData, AppData, drive roots, your user folder itself, and Jarvis's own folder. They're never indexed, and file actions there are refused.
- The **registry** is only written for settings you ask for by voice (dark mode, night light, notifications and the like), always under your own user (HKCU). Anything that needs admin rights goes through the normal Windows UAC prompt; Jarvis never asks for a password.
- **No typing into terminals** unless you say "type in terminal ...". Enter and paste are refused there too. Jarvis asks before typing into a **password box**, and never logs what it typed there. **Banking and payment sites** get no typing, pasting or key presses at all. Clipboard text that looks like a password, OTP or API key is never read out.
- "Close X" closes windows the way the X button does, so the app can still ask you to save. It never force-kills.
- Turning Wi-Fi off asks first when speech recognition is online (`STT_ENGINE=google`), because Jarvis couldn't hear you afterwards. Muting the mic asks first for the same reason.
- **Every action is logged** to `%LOCALAPPDATA%\Jarvis\logs\actions.log`. "What did you just do" reads the last few back, and "undo that" reverts the last action that can be undone (moves, renames, deletes, new folders, zips, dark mode, volume, window changes, Wi-Fi and Bluetooth, deleted routines). It asks first.

Needs `pywin32`, `pywinauto`, `pycaw`, `send2trash` and the `winrt-Windows.Media.Control` / `winrt-Windows.Devices.Radios` packages (all in `requirements.txt`; the WinRT ones support Python 3.13). Windows doesn't let apps flip Night light or airplane mode, so Jarvis opens those settings pages instead. Do Not Disturb is switched through the Settings page with UI Automation, and if that fails, the page is left open for you.

## Click anything (like Windows Voice Access)

For buttons and links no skill knows about, `jarvis/skills/click_anything.py` and `jarvis/overlay.py` give you the mouse by voice, in any app:

- **"Show numbers"** / "number dikhao" puts a numbered badge on every button, link and box in the window in front (read in one UI Automation call, numbered in reading order). Then **"click 7"** / "7 dabao", "double click 7", "right click 7", **"type hello in 7"**, and **"hide numbers"**. The numbers go away by themselves after 2 minutes.
- **"Click Save"** / "Save pe click kar" finds the element by name (fuzzy, and in your display language: a Hindi or German Windows works too). If several match, only those get numbers.
- **"Show grid"** draws a 3×3 grid; say a number to zoom into that square, then "click" (its centre), "click 4", or **"drag from 3 to 7"**.
- **Mouse and keys:** "scroll down", "thoda neeche scroll karo", "move mouse left", "mouse thoda upar", "press ctrl shift t", "ctrl a dabao", "hold shift" / "shift chhodo", "go to the address bar".
- **Vision fallback (optional):** when an app shows nothing to UI Automation, "click Login" sends a screenshot of that window to your AI (Gemini, or a Groq vision model) to find it. Anything that looks like send / buy / pay / delete asks first. It's off without an AI key, or with `VISION_CLICK=false`.

The overlay is a transparent, click-through, always-on-top window that never takes the focus. Jarvis is per-monitor DPI aware, so the badges and clicks line up at 125-200% scaling and on several monitors.

## Works on any Windows PC

- **System check** (first tab of the setup wizard and Settings, or say "run a system check"): microphone, speakers, UI Automation, Windows Search, winget, notifications, internet and the AI key, each green / orange / red with a one-click fix. Fixes that need admin rights use the normal UAC prompt.
- Jarvis reads your Windows version and edition, display language, where your Desktop really is (OneDrive or local), scaling, monitors and theme (`python -m jarvis.sysinfo`), and prefers UI Automation control types and ids over English names, with translations for the common ones.
- **Report a problem** (tray menu, or say "report a problem"): makes `Jarvis-problem-report-<time>.zip` on your Desktop with the recent logs and system information. What you said and what Jarvis answered is replaced by "[N words redacted]"; names, numbers, emails, keys, web addresses' queries and your Windows user name are removed. Open it and check before you attach it to a [GitHub issue](https://github.com/Anjali-534/jarvis-bot/issues/new/choose).

## Capability audit (for developers)

`tests/live_matrix.yaml` lists about 280 things people say (English and Hinglish, several phrasings each) in 18 areas, each with the skill it should reach, whether it's safe to run for real, and how to check it worked.

```
python -m jarvis.audit                     # runs the safe ones on this PC, routes the rest, writes %LOCALAPPDATA%\Jarvis\audit\<time>.md
python -m jarvis.audit --category browser  # one area     --id sys-volume-set   # one case
python -m jarvis.audit --route-only        # nothing is run at all
python -m jarvis.audit --settings-sweep    # also opens every Settings page Jarvis knows
python -m jarvis.log_audit --days 7        # what failed in real use: grouped by cause, top 20
```

Safe cases are reversible and restored afterwards (volume, brightness, theme, radios, clipboard, Jarvis's data files, windows it opened). Nothing is sent, deleted or bought, and play / pause cases are skipped while you have something playing. Unsafe cases (send, delete, shut down...) run in a **dry run**: the real handler runs, but its first side effect (a key, a launch, a write, a question) stops it, so the report shows exactly which skill would have acted.

## Architecture

```
main.py                 console entry point: flags, single-instance check, runs the Assistant
run_jarvis.pyw          background entry point (no console): starts the tray app
install_startup.py      add / remove the Startup-folder shortcut
uninstall_startup.py
config.py               every setting, read from .env with defaults
jarvis/assistant.py     Assistant: the listening loop, wake word, wake()/sleep()/mute() controls
jarvis/tray.py          pystray tray icon + menu; owns the main thread, voice loop on a background thread
jarvis/hotkey.py        global hotkey (pynput)
jarvis/notify.py        Windows toasts (win11toast, tray balloon fallback)
jarvis/startup.py       Startup-folder shortcut logic
jarvis/alarms.py        alarms as Task Scheduler tasks ("Jarvis Alarm <id>", WakeToRun, weekly triggers), Hinglish times
jarvis/alarm_runner.py  the process a task starts: loud looping sound, Stop/Snooze window, spoken line, Telegram
jarvis/uia.py           Windows UI Automation (pywinauto): find windows, compact control snapshot, click/type/keys
jarvis/wa_desktop.py    WhatsApp Desktop through UIA: search, open chat, message box, send, read, call
jarvis/google_contacts.py  Google Contacts (People API): search, create, update, delete, count
jarvis/instance.py      single instance (named mutex) + "wake the running copy" signal
jarvis/logs.py          rotating log file + console
jarvis/voice.py         Voice: interruptible TTS on a worker thread, listening (wake word -> record -> STT), text mode
jarvis/tts.py           neural voice: edge-tts synthesis + mp3 cache (%LOCALAPPDATA%\Jarvis\tts_cache), pygame playback
jarvis/persona.py       friend / professional personality: reply variants, AI style, feelings, late-night nudge
jarvis/audio.py         always-open 16 kHz mic stream, webrtcvad end-of-speech, openWakeWord "hey jarvis"
jarvis/stt.py           speech-to-text engines: Google, or faster-whisper loaded in the background
jarvis/timing.py        per-turn latency log (--timing)
jarvis/cache.py         small on-disk cache (%LOCALAPPDATA%\Jarvis\cache.json) for weather, AQI and places
jarvis/benchmark.py     python -m jarvis.benchmark: Google vs Whisper on %LOCALAPPDATA%\Jarvis\samples\*.wav
jarvis/router.py        @skill / @fallback registry, Context (say/ask/confirm), handle()
jarvis/translit.py      Hindi (Devanagari) -> English command rewriting
jarvis/http.py          shared requests.Session with timeouts: get_json / get_text / post_json
jarvis/geo.py           area name / pincode -> Place(name, lat, lon), location_from_command()
jarvis/timeparse.py     spoken durations ("an hour and 30 minutes") and clock times ("at 6 pm")
jarvis/telegram_remote.py  Telegram phone remote: pairing, buttons for risky actions, text/voice notes, /status
jarvis/desktop.py       low-level Windows calls: windows, focus, WM_CLOSE, Unicode typing, clipboard, password box
jarvis/actions.py       action log (%LOCALAPPDATA%\Jarvis\logs\actions.log), undo stack, protected-folder guard
jarvis/hinglish.py      regex pieces for verb-last Hinglish ("wifi band kar de", "chrome pe switch kar")
jarvis/skills/
    __init__.py         the skill ORDER (earlier wins): general, notes, history, media_session, whatsapp, gmail,
                        calendar, settings_control, spotify, browse, routines, keyboard_control, windows, files,
                        system, web, vscode, app_index, apps, weather, aqi, web_questions, knowledge, ai, briefing
    memory.py           long-term memory (data/memory.json): remember, recall, forget, update, export, date reminders
    history.py          "what did you just do", "undo that"
    media_session.py    what's playing in any app; play/pause/next/previous to the active media session
    settings_control.py Wi-Fi, Bluetooth, dark mode, DND, battery saver, power mode, per-app volume, mic,
                        audio output, Recycle Bin, temp files, ms-settings: pages
    routines.py         routines and schedules (data/routines.json)
    keyboard_control.py type, keys, shortcuts, scroll, clipboard
    windows.py          switch, minimize/maximize/restore, snap, full screen, other screen, virtual desktops
    files.py            open/find by name, where is it, create folder, rename, move, zip, delete to Recycle Bin
    app_index.py        installed-apps index (%LOCALAPPDATA%\Jarvis\app_index.json), fuzzy match, is open / list / restart / close
    general.py          exit, sleep, help, greetings, time, date, calculator, jokes
    notes.py            notes file, reminders, timers
    gmail.py            unread count, read/search email, drafts only; "connect google"
    calendar.py         today/week/next meeting, add/cancel events, reminders before events
    spotify.py          play songs/liked songs/playlists, pause/skip, now playing, volume
    briefing.py         good morning briefing (parallel sections, 40 s budget, BRIEFING_TIME), good night
    system.py           volume, media, brightness, screenshot, battery, status, lock, power
    web.py              YouTube, Google News
    browse.py           web search answered by voice: search, quick answer from the results, pages if needed
    web_questions.py    regex fast path to browse for obvious web questions (no AI routing call)
    whatsapp.py         WhatsApp messages, calls, contacts (data/contacts.json)
    vscode.py           project registry, open in VS Code, git status/pull, run dev servers
    apps.py             open / close apps and websites
    weather.py          Open-Meteo forecast
    aqi.py              CPCB AQI, pollutants, safety advice, red zones
    knowledge.py        Wikipedia summaries
    ai.py               OpenAI-compatible fallback with short conversation memory
tests/                  offline tests: conftest.py blocks network, real apps, Google, Spotify and every Windows
                        API (windows, keys, clipboard, files, registry, radios, audio, media sessions);
                        test_jarvis.py, test_laptop_control.py, test_whatsapp.py, test_vscode.py, test_gmail.py,
                        test_calendar.py, test_spotify.py (fakes.py holds the fake APIs)
```

How a command is handled:

1. `main.py` hears a phrase, strips the wake word, and calls `router.handle(ctx, command)`.
2. The router tries each skill **in registration order**, testing its regex patterns.
3. When one matches, the handler runs. Returning a string speaks it; returning `""` or `True` means "handled"; returning `None` means "not mine", and the router moves on to the next skill. For example, the calculator returns `None` for "what is python", so Wikipedia answers instead.
4. If nothing handles it, the AI fallback does.
5. Network errors and crashes inside a skill are caught and turned into a short spoken apology. Jarvis never crashes.

## Building the installer

```powershell
pip install -r requirements.txt pyinstaller
winget install JRSoftware.InnoSetup --scope user
powershell -ExecutionPolicy Bypass -File scripts\build.ps1          # add -SkipTests to skip the test run
```

This runs the tests, draws the icon (`scripts/make_icon.py`), records the offline-speech wheels (`packaging/offline_speech.json`), pre-generates a voice cache of common replies, builds `packaging\dist\Jarvis\` with PyInstaller (`packaging/jarvis.spec`, onedir, no console), self-tests the built `Jarvis.exe --selftest` with no Python involved, and makes `dist\JarvisSetup-<version>.exe` with Inno Setup (`packaging/jarvis.iss`).

* **Version:** `__version__` in `jarvis/__init__.py` is the only version number (app, installer, update check).
* **Releases:** bump the version, commit, then `git tag v1.0.1 && git push origin v1.0.1`. The GitHub Actions workflow (`.github/workflows/release.yml`) builds on `windows-latest`, runs the tests and uploads the installer to a GitHub Release. Installed copies find it with their daily update check.
* **Code signing (optional):** set `JARVIS_SIGN_CERT` (a `.pfx`) and `JARVIS_SIGN_PASSWORD`, with `signtool.exe` from the Windows SDK on PATH (or `JARVIS_SIGNTOOL`). `build.ps1` then signs `Jarvis.exe` and the installer. In GitHub Actions, add the secrets `SIGN_CERT_BASE64` and `SIGN_CERT_PASSWORD`.
  * **Without a certificate,** SmartScreen shows "Windows protected your PC" until enough people have run that exact file. Users click **More info** > **Run anyway**.
  * **To fix that later:**
    * an **OV code-signing certificate** (about $200-400 a year). Reputation still builds up over time.
    * an **EV certificate** (more expensive, on a hardware token or cloud HSM). SmartScreen trusts it immediately.
    * **Azure Trusted Signing** (a low-cost monthly service, for eligible individuals and organisations).
    * publishing as **MSIX in the Microsoft Store**, where Microsoft signs it and there's no SmartScreen warning.

## Keeping secrets out of git

API keys live only in `.env`, which is git-ignored. As a safety net, install the pre-commit hook once:

```powershell
python scripts/install_hooks.py
```

Every `git commit` then runs `scripts/check_secrets.py` on the staged files. It blocks the commit if it finds something that looks like an API key: Google `AIza…` and `AQ.…` keys, Groq `gsk_…`, `sk-…` keys, GitHub tokens, private keys, or long random tokens. It shows only the first few characters of anything it finds. Run `python scripts/check_secrets.py --all` to check every tracked file. For a false alarm, add the comment `secret-check: ignore` at the end of that line.

## Adding a skill

`whatsapp.py`, `gmail.py` and `spotify.py` are complete examples. A minimal skill, `jarvis/skills/coin.py`:

```python
import random

from jarvis.router import skill


@skill("coin flip", r"\b(?:flip|toss) a coin\b", category="general", help="flip a coin")
def coin_flip(ctx, command, match):
    return f"It's {random.choice(['heads', 'tails'])}."
```

To let the AI pick your skill from natural language, give it `params=` and `command=`:

```python
@skill("timer", r"\bset (?:a )?timer\b(.*)$", help="set a timer for 5 minutes",
       params={"duration": "how long, e.g. 5 minutes"}, command="set a timer for {duration}")
```

`params` maps each argument to a description, a list of allowed values, or `("integer", "description")`; a trailing `?` marks it optional. `command` is a template (`"weather[ in {place}][ {day}]"`: bracketed parts are dropped when their argument is missing) or a function of the arguments. It must produce a phrase your own patterns match. Mark anything that sends, deletes or shuts down with `risky=True` (add `confirms=True` if the skill already asks). Keep the tool list small: it's sent with every routed command, and free AI tiers count tokens.

Then add `coin` to the import list in `jarvis/skills/__init__.py`. Order matters, because the first matching skill wins: a skill whose phrases start with "play" must come **before** `web`, or YouTube takes them (that's why `spotify` does). Integrations normally go before `apps`, and always before `knowledge` and `ai`. Add its phrases to the `ROUTES` table in `tests/test_jarvis.py`, and replace side effects (launching, keypresses, subprocess calls) with small module functions that `tests/conftest.py` can stub out.

Some guidelines:
- Use `ctx.say`, `ctx.ask` and `ctx.confirm` for conversation, and `ctx.state` for memory within a session.
- Use `jarvis.http.get_json` / `get_text` for network calls (they have timeouts, and tests can fake them).
- Ask with `ctx.confirm` before anything destructive or outward-facing.
- Return `None` when a phrase matched your pattern but isn't really for you.

## Air quality data notes

- **AQI formula:** Indian CPCB National AQI, calculated from **24-hour averages** of PM2.5, PM10 and NO2. Each pollutant gets a sub-index by linear interpolation within the CPCB breakpoints. The AQI is the highest sub-index, and that pollutant is reported as the main one. The open-ended top band (PM2.5 250+, PM10 430+, NO2 400+) is capped at 500.
- **Categories:** Good ≤50, Satisfactory ≤100, Moderate ≤200, Poor ≤300, Very Poor ≤400, Severe above 400. **Zones:** green ≤100, yellow ≤200, red above 200.
- **Open-Meteo** (default, no key) uses the CAMS atmospheric model on a grid of roughly 10–40 km. It's good for city-level readings, but **nearby areas often get identical numbers**, so the red zones it gives are area-level estimates, not individual neighbourhoods.
- **WAQI** (set `WAQI_TOKEN`) returns **real CPCB/DPCC monitoring station readings** within about 35 km of your location, which is much better for red zones. Note that WAQI reports its own AQI scale (based on US EPA), so its numbers can differ from the CPCB numbers Jarvis calculates from Open-Meteo.
- Geocoding uses OpenStreetMap Nominatim (with Open-Meteo geocoding as a fallback), and results are cached for the session.

## Roadmap

- **WhatsApp:** read unread chats, send to groups
- **VS Code:** recent projects, run tests by voice
- **Email:** reply to a thread, read attachments
- **Calendar:** invite people to events, move an event to another time
- **Hindi:** more phrase coverage in `translit.py`, and Hindi replies for the built-in skills (not just the AI)
- A custom-trained "Jarvis" wake word (the pretrained model needs "Hey Jarvis")
- Reminders that persist across restarts
