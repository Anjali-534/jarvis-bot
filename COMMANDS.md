# Jarvis commands cheat sheet

## Start and stop

| Command | What it does |
|---|---|
| `python main.py` | Voice mode. Say "Jarvis" before each command. |
| `python main.py --no-wake` | Voice mode without the wake word. Every phrase is a command. |
| `python main.py --text` | Type commands instead of speaking. No wake word needed. |
| `python main.py --mute` | Print replies instead of speaking them. Combine with the others, e.g. `--text --mute`. |
| `python main.py --setup` / `--settings` | The setup wizard / the Settings window (also in the tray menu). |
| `python main.py --timing` | Print how long each step of every turn took (wake word, speech, speech-to-text, skill, voice). |
| `python -m jarvis.benchmark` | Compare Google and Whisper speech-to-text on your recorded samples. |

**Wake word:** say **"Hey Jarvis"**, wait for the **beep**, then say the command. The wake word is detected offline on your laptop. (If the offline detector can't load, it falls back to "Jarvis", "Hey Jarvis" or "OK Jarvis" at the start or end of the sentence.)
**Talk over it:** just start talking while Jarvis is speaking, like you would with a person. It stops within a fraction of a second and listens.
- **"ruk"**, "stop", "bas", "chup", "ek sec", "wait": it simply stops.
- Anything else ("chhota bata", "nahi, kal ka batao") is your next command.
- If it was only a cough or its own voice coming back, it carries on from where it paused.
- Other people talking further away, or the TV, don't stop it: after a few "Hey Jarvis" commands it knows how loud you usually are.

The microphone stays open while Jarvis talks, and its own voice is cancelled out of it (WebRTC echo cancellation, on the laptop). Sensitivity: Settings > Assistant > Talking over Jarvis (Low is the default on laptop speakers, Medium with headphones). **Ctrl+Alt+J** and the tray's **Stop talking** still stop it instantly.
**Interrupt a long action:** during the app agent, a routine or long typing, **"Hey Jarvis, ruk"** stops it: only the offline wake word listens all the time; the short "ruk" after it is checked with speech recognition (Google, or your offline engine if you chose one).
**Microphone:** "recalibrate mic" if it struggles to hear you, or keeps hearing noise. "Record samples" saves 5 test phrases for `python -m jarvis.benchmark`.
After Jarvis replies, a soft **tick** means it's your turn: you have **45 seconds** to carry on without the wake word, and every reply starts the 45 seconds again. A short pause to think ("umm...") doesn't cut you off; about 0.7 s of quiet ends your turn, and you can talk for up to 15 seconds in one go. When the 45 seconds end, a soft low tone plays: Jarvis is now waiting for "Hey Jarvis" (the tray tooltip says *Waiting for 'Hey Jarvis'*; *Listening...* means just talk; *Mic problem* means the microphone can't be opened, and Jarvis keeps trying).

**Chat mode:** "chat mode on" / "baat karte hain" / "baat karte raho": no wake word at all until you say "bas, bye" (or "bas" / "stop listening"), or after 2 minutes of quiet. The tray says *In conversation*. Command mode (wake word, then the 45-second follow-up) stays the default; turn chat mode on for every start in Settings.
If a reply takes more than about a second, Jarvis says a quick "Hmm..." or "Acha..." first, so you know it heard you.

**Teach it your voice:** "train my voice" / "meri awaaz seekh lo" (or Settings > Hey Jarvis > Train my voice): about 4 minutes. After each beep you say "Hey Jarvis" (20 times, in different ways) and plain "Jarvis" (4 times), then talk normally for a minute, say a few sound-alikes and stay quiet for half a minute. Jarvis learns your voice, sets its own threshold and tells you how much better it got. The recordings stay on this PC. Afterwards plain "Jarvis" works too. "Retrain my voice" does it again; Settings > Hey Jarvis > Sensitivity (Low / Medium / High) fine-tunes it.

**Wake word trouble?** "Test wake word": say "Hey Jarvis" a few times in 10 seconds and Jarvis tells you its score (the log shows it live). "Test wake word 10 times": say it 10 times and Jarvis counts how many it heard. A "Hey Jarvis" that comes close but not quite is checked once more from the transcript, so it still works (the log and heartbeat show how many such checks were sent today).

**Pause and resume:** "go to sleep" or "stop listening", then just "Jarvis" to wake it up.

**Stop:** "goodbye", "exit", "turn off Jarvis", or press **Ctrl+C**.

## Jarvis's window (talk, type, photos, documents, settings)
Open it from the tray menu (**Open chat**), with **Ctrl+Alt+Space** (opens it, or brings it back to the front), or start Jarvis with `python main.py --chat` / `Jarvis.exe --chat` (if Jarvis is already running, that just opens the window). New installs open it whenever Jarvis starts; change that in Settings, This window (`CHAT_OPEN_ON_START`). Closing it keeps Jarvis running in the tray. The hotkey is `CHAT_HOTKEY`. It opens as its own app window (Edge or Chrome, no tabs), or in your browser if neither is found. The address works only on this laptop and only while this Jarvis runs.

- **Same Jarvis:** typing and talking share one conversation, the same roasts, mood and memory. What you say out loud shows up in the chat too (🎤), and so does what you send from Telegram (📱). Replies appear sentence by sentence as he speaks them.
- **Mic button:** tap to talk, hold to talk for as long as you hold it, double-tap for **voice chat** (talk back and forth, no "Hey Jarvis"; the X, Esc or "bas" ends it). Your words appear while you speak (`CHAT_LIVE_TRANSCRIPT`; only with online speech recognition).
- **Stop:** while he is busy (thinking, searching, doing something, talking) the Send button is a Stop button (■). Esc, "ruk" / "stop" by voice and Ctrl+Alt+J do the same. Or just type or say the next thing: that stops the old one and is answered at once. Something already being sent, moved or deleted is finished, and he tells you. **Speaker button:** mutes his voice (replies still show). **Speak replies to typed messages** (Settings, This window, `CHAT_SPEAK`) off: typed questions are answered only on screen. The status at the top says Waiting for "Hey Jarvis", Listening, Thinking, Speaking or Mic problem.
- **Under each reply:** copy, say it again, and (on the last one) **Regenerate**. Actions like opening an app or sending a message are never repeated. Ask for code, a table or steps and the answer comes formatted; he doesn't read code out loud. **Pencil under your last message** (or the Up arrow in the empty box): change it and send it again.
- **Quick actions** above the message box: Roast me, Roast battle, Sing a song, Parrot mode, Characters, Hindi/English, Friend/Professional, Morning briefing, Open apps.
- **Keys:** Enter sends, Shift+Enter new line, Ctrl+N new chat, Ctrl+K search chats, Esc stop. Chats can be searched and pinned in the sidebar.
- **Photos** (png, jpg, webp, up to 10 MB): attach, drag in, paste (Ctrl+V), or take one with the camera button. Keep asking about the same picture until you close "asking about". Ask "what's in this?", "read the text", "explain this diagram", "solve this".
- **Documents** (pdf, docx, pptx, xlsx, csv, txt, md, up to 25 MB): "summarise this", "key points", or any question. Long files are read in pieces; he tells you when he only read part ("I only read pages 1 to 40 of 95"). Scanned PDFs and photos of text are read by the vision model, or by Windows' offline OCR (Hindi too, once Windows' Hindi OCR is added: Settings > Time & language > Language & region > Add a language > Hindi, with "Optical character recognition"; the window shows this tip once).
- **Before anything is sent** to Groq or Gemini, a card asks: *Send this time*, *Always send*, or *Keep it local* (then he can only read the text out). Change it in Settings, Files, or with `UPLOAD_SEND=ask|always|never`.
- **If the AI drops out:** a dropped connection or a busy server (5xx) is tried once more, then the other AI. If a reply breaks off half-way, the other AI finishes it from where it stopped.
- **Settings** are all in the window: profile, assistant, voice, Hey Jarvis training, My voice, roast, AI keys, connections, learned, my words, wellbeing, files, theme (light, dark or Windows'), system check, and startup & data.
- Files stay in `%LOCALAPPDATA%\Jarvis\uploads` (deleted after `UPLOAD_KEEP_DAYS`, 7 by default, or with Settings, Delete all). Chats are in `chats`. Turn the window off with `FRONTEND=false`; the port is `FRONTEND_PORT` (8765, or any free one).

## From your phone (Telegram)
Set `TELEGRAM_BOT_TOKEN` (from @BotFather), send `/start` to your bot, then send back the 6-digit code shown on the laptop. Only that one chat can control Jarvis.
- Text any command or question, exactly as you'd say it: "open chrome", "volume 30", "Dhruv ka birthday kab hai?", "petrol price today", or just chat. Replies come back as text.
- Add "laptop pe bol" / "say it out loud" to hear the answer on the laptop as well.
- Voice notes work too ("Heard: ..." shows what Jarvis understood).
- `/status`: battery, charging, CPU, RAM, disk, Wi-Fi network, what's playing, awake or asleep, the last action, uptime.
- `/lock`: locks the laptop at once, with no question.
- "Send me my resume" / "resume bhej do": finds the file, asks with buttons, then sends it (up to 50 MB; never system folders, folders, or key/token/password files).
- With `TELEGRAM_NOTIFY=true`: laptop reminders, timers, calendar alerts, memory dates, "battery below 15%" (once per drop) and "Jarvis started / stopped" also go to your phone.
- `/screenshot` or "screenshot bhej": asks first, then sends it.
- Risky things (shutdown, deleting or moving files, closing apps, messages, calendar changes, git pull) come with **Yes / No** buttons that expire after 60 seconds.
- Typing, keys and the clipboard are off from the phone unless `TELEGRAM_ALLOW_KEYBOARD=true`.
- `/unpair` stops that chat controlling the laptop. `/help` lists all this.

## Running in the background

| Command | What it does |
|---|---|
| Double-click `run_jarvis.pyw` (or `pythonw run_jarvis.pyw`) | Start Jarvis in the system tray, with no console window |
| `python install_startup.py` / say "start with Windows" | Start Jarvis in the tray every time you log in |
| `python uninstall_startup.py` / say "don't start with Windows" | Stop starting with Windows |
| **Ctrl+Alt+J** | Wake Jarvis instantly. You'll hear a beep, then just say the command, with no wake word. |
| **Ctrl+Alt+Space** | Open the chat window, or bring it back to the front |

**Tray icon** (orange "J"): a green dot means listening, grey means sleeping, red means the mic is muted. Hover over it for the status.
Right-click it for **Wake up, Open chat, Sleep, Mute mic, Open COMMANDS.md, Open notes, Open logs, Restart Jarvis, Quit**.
Reminders and timers also pop up a Windows notification, so you see them while you're muted or in a meeting.
Starting Jarvis a second time doesn't open a second copy; it wakes the one already running.

**Help:** "help" lists the categories; "help with WhatsApp", "help laptop" or "what can you do with VS Code" gives examples for one category.

---

**Long answers:** lists (help, news, calendar, email, notes, reminders, projects) are spoken 3 at a time. Say "yes" to "Want more?" to hear the rest. The full list is printed in the terminal. The AI answers in 1 or 2 sentences unless you say "explain in detail".

## Air quality
Live Indian CPCB AQI for any area or pincode. Jarvis remembers your area for the session.

- "What's the AQI" / "air quality in Noida" / "pollution in 110085" / "is there smog"
- "PM2.5" / "PM 2.5 in Dwarka" / "PM2 point 5"
- "PM10" / "PM10 in Gurugram"
- "NO2 level" / "nitrogen dioxide in Anand Vihar"
- "Is it safe to go out" / "do I need a mask" / "is it safe for a morning walk"
- "Red zones" / "most polluted areas"
- "My area is Rohini" / "I live in Lajpat Nagar" / "110085"

## Time and weather
- "What time is it" / "what's the date today"
- "What's the weather" / "weather in Mumbai tomorrow" / "temperature"
- "Will it rain tomorrow" / "do I need an umbrella"

## Apps
- "Open Chrome" / "open VS Code and Notepad" / "open WhatsApp" / "open wifi settings"
- "Open GitHub" / "open Gmail" / "open github.com" / "open example dot com" / "open Gmail in Chrome"
- "Open Figma" / "open snipping tool": any installed app, Store apps included. Speech slips are fine: "what's app", "spotfy", "calculater". If two or three apps are equally close ("open visual studio"), Jarvis asks which one. Typing into the Start menu is only the last resort.
- "Close Chrome" / "quit Spotify" / "close this window" / "close this tab": closes like the X button. Apps that might have unsaved work (Notepad, Word, VS Code...) ask first.
- "Take a photo" / "photo khicho": opens the Camera app and takes one (saved in Pictures > Camera Roll)
- "Is Chrome open?" / "list open apps" / "what apps are open"
- "Restart Spotify" / "close all apps" (asks first; terminals are left alone)
- "Refresh apps" (rebuilds the installed-apps list; it also refreshes itself daily)
- "Install VLC" / "Spotify install kar": finds it with winget, tells you the exact app, installs on yes (in the background; Jarvis keeps listening and tells you when it's done)
- "Uninstall Zoom" / "update all my apps" / "saare apps update kar" (each asks first) / "is VLC installed?"

### Doing things inside an app (the app agent; needs the AI key)
- "Notepad mein likh 'shopping list'" / "In Notepad, write Hello" (always in a new tab; your open files are never changed)
- "Calculator mein 45 into 12 kar" (says the result)
- "Chrome mein new tab khol aur YouTube search kar lofi"
- "Settings mein Bluetooth wala page khol"

Jarvis reads the app's controls through Windows UI Automation and does **one step at a time** (at most 10), printing each step in the terminal. It asks before anything that sends, buys, deletes, submits or changes account settings; it never types passwords, OTPs, PINs or card/bank details; it refuses banking and payment apps and pages; and if an app shows nothing it can read, it says so instead of guessing where to click. **Stop it at once**: say **"Hey Jarvis, ruk"** (or stop / bas / cancel / rehne de), press **Ctrl+Alt+J**, send "ruk" from the phone, or answer "ruk" to its question. It stops between steps, and even halfway through typing. Works with Notepad, Calculator, Chrome, Edge, Firefox, Settings, Paint, File Explorer, Office, Teams and a few more (WhatsApp, Spotify and VS Code have their own commands).

## Laptop controls
- "Volume up" / "volume up by 20" / "turn down the volume" / "mute" / "volume 30"
- "Pause the music" / "resume" / "play" / "next song" / "previous song" (these go to whatever is playing: Spotify, YouTube in Chrome, VLC...; otherwise the media keys)
- "What's playing" / "what song is this" (any app)
- "What did you just do" / "undo that" (asks first)
- "Brightness 70" / "brightness up" / "dim the screen" / "brightness badhao" / "brightness kam karo"
- "Take a screenshot" (saved to Pictures\Jarvis Screenshots)
- "Battery status" / "system status" / "CPU usage"
- "Lock the laptop"
- "Shut down the laptop" / "restart in 10 minutes" / "turn off my computer" (always asks first)
- "Cancel shutdown"
- "Put the laptop to sleep" (asks first)
- "Start with Windows" / "don't start with Windows" (asks first)

## Windows
- "Switch to Chrome" / "go to Notepad" / "chrome pe switch kar" (if it isn't open, Jarvis offers to open it)
- "Minimize Chrome" / "maximize this window" / "restore Notepad"
- "Minimize everything" / "show desktop"
- "Snap Chrome left" / "snap this window right"
- "Close this window" (asks first if there might be unsaved work)
- "Full screen" / "exit full screen"
- "Move this to the other screen"
- "New desktop" / "next desktop" / "previous desktop" / "close this desktop"
- "What's on my screen right now" (the app in front and its window title)

## Typing and keyboard
- "Type hello comma see you at 5 full stop": types into the window in front, keeping your capitals. Says "comma", "full stop", "question mark" and "new line" as punctuation.
- "Type in terminal git status": the only way to type into a terminal. Jarvis never presses Enter for you there.
- Asks first before typing into a password box, or typing more than 200 characters. Never types on banking or payment sites.
- "Press enter" / "press escape" / "press tab 3 times" / "press F5"
- "Select all" / "copy" / "cut" / "paste" / "undo" / "redo" / "save"
- "New tab" / "close tab" / "reopen tab" / "next tab" / "go back" / "go forward" / "refresh"
- "Zoom in" / "zoom out" / "reset zoom" / "find on this page"
- "Scroll down" / "scroll up a lot" / "go to the top" / "thoda neeche scroll karo" / "zyada upar scroll karo"
- "Likho hello world" (types it) / "new tab kholo" / "tab band karo" / "refresh karo"
- "Read my clipboard" (text only, 2 sentences; passwords, OTPs and keys are never read out)
- "Copy that" (copies Jarvis's last answer)

## Click anything (any app, like Windows Voice Access)
- **"Show numbers"** / "number dikhao": a number on every button and link in the window in front. Then **"click 7"** / "7 dabao", "double click 7", "right click 7", "type hello in 7". **"Hide numbers"** / "numbers hatao".
- **"Click Save"** / "Save pe click kar" / "click on the cancel button": by name. If several match, only those get numbers: say one.
- **"Show grid"** / "grid dikhao": a 3×3 grid. Say a number to zoom in, then "click", "click 4", or "drag from 3 to 7". "Zoom out", "hide grid".
- **Mouse:** "move mouse left" / "mouse thoda upar" / "move the mouse to the center" / "click" / "right click" / "double click"
- **Keys:** "press ctrl shift t" / "ctrl a dabao" / "press alt tab" / "hold shift" ... "shift chhodo" / "go to the address bar" / "address bar pe jao"
- With an AI key, "click X" in an app that hides its buttons looks at a screenshot of that window. It asks before anything that sends, pays or deletes.
- **Something wrong?** "Report a problem" (or tray > Report a problem) makes a redacted zip on your Desktop for a GitHub issue. "Run a system check" tests mic, speakers, app control and more.

## Editing
- "Delete last word" / "delete last 3 words" / "ye word mita do"
- "Delete this line" / "last line hata do" / "delete everything" / "sab delete kar do" (asks first when it's a lot)
- "Backspace 5 times" / "new line" / "make this bold" / "italic" / "underline"
- "Replace hello with hi" / "isme hello ko hi kar de": checks the text afterwards; in Word and similar apps the app agent does it
- "Save as shopping list" / "shopping list naam se save karo" (asks before replacing a file)
- "Undo that" undoes any of these.

## Files
Jarvis knows the **name** of every file and folder on your fixed drives, at any depth (never the contents), and keeps up as you create, rename and delete things. Just say the name, or part of it, in English, Hinglish or Hindi; close is close enough ("akme pich deck", "v two", "family photo album").
- "Open the acme folder" / "meri resume kholo" / "acme pitch deck ppt kholo": add "folder", "file", "pdf", "photo", "video", "excel" or "app" to say what kind. When several match, Jarvis reads out the top 3 and where they are: answer "pehla", "the second one", "D drive wala" or "desktop wala", and next time he knows. If he isn't sure he heard the name right, he asks first
- "Find the bogie pitch deck" / "where is my resume" / "meri resume kahan hai" / "open the folder of my resume": says where it is and shows it selected in Explorer
- "Open the latest download" (programs and installers ask before running)
- "Show files I downloaded today" / "yesterday" / "this week"
- "Open my Downloads folder" / "open documents"
- "Create folder Receipts on desktop" / "rename notes.txt to ideas.txt" / "move resume to Documents" / "zip the jarvis folder" (each asks first)
- "Delete old notes.txt" / "delete the file budget": Recycle Bin only, asks first, never a permanent delete
- "Delete this file" / "ye file delete kar": the file selected in File Explorer
- "Edit notes.txt and change 5 to 6" / "notes.txt mein 5 ko 6 kar de": text files directly (a backup is kept; "undo that" restores it); Word, Excel and PowerPoint files through the app agent
- "Undo that": puts it back (moves, renames, deletes, new folders, zips)
- "Refresh files" (checks for changes now) / "file index status" (how far the first pass is, and which sources are used)
- Windows, Program Files, ProgramData, AppData and other system folders are never touched.

## Settings
- "Turn off wifi" / "wifi on" / "wifi status" / "yaar wifi band kar de" (asks first if you're talking to Jarvis, since speech recognition needs the internet)
- "Connect to Home WiFi" (saved networks only)
- "Turn on Bluetooth" / "Bluetooth off" / "is Bluetooth on?" / "is airplane mode on?"
- "Dark mode on" / "switch to light mode" / "dark mode laga do"
- "Night light on" / "night light band kar" / "notifications off": switched for you, then checked
- "Chrome ko default browser bana do" / "make Firefox my default browser": asks, then presses Windows' own "Set default" button for you
- "Taskbar left mein kar" / "wallpaper badal do sunset" / "screen timeout 10 minute kar" / "startup se Spotify hata do" / "mouse speed badha" ("undo that" puts each back)
- "Language Hindi add kar" / "Bluetooth device boAt connect kar" / "Windows update check kar" / "storage kitna bacha hai"
- Anything else in Settings ("settings mein mouse pointer bada kar do"): Jarvis opens the right page and does it. If Windows insists on a click from you, it opens the exact page and tells you which button to press.
- "Do not disturb on" / "DND off" / "focus mode off"
- "Battery saver on" / "battery saver off" / "best performance mode" / "balanced power mode"
- "Volume 30" / "Spotify volume 30" / "Chrome volume 50" / "mute Chrome" / "unmute Chrome"
- "Mute my mic" / "unmute mic" (asks first: Jarvis can't hear you while it's muted)
- "Switch to headphones" / "switch to speakers" / "switch audio to AirPods"
- "Empty the recycle bin" / "clear temp files" (both ask first; temp is your own temp folder only)
- "Open display settings" / "VPN settings kholo" / "startup apps settings khol"... any of about 150 Settings pages

## Routines
One phrase runs several commands. Say **"Hey Jarvis, ruk"** (or press Ctrl+Alt+J) to stop one halfway, even during a wait step. They're in `data/routines.json` (copied from `routines.example.json` the first time), so you can edit them by hand too.
- "Start work mode": VS Code with bogie, Gmail and GitHub in Chrome, your Spotify focus playlist, Do not disturb on, volume 30
- "Break time": pauses the music, Do not disturb off, reminds you in 15 minutes to get back to work
- "Movie mode": dark mode, brightness 40, volume 70, Netflix
- "Shutdown routine": a reminder to save your work, closes your apps (asks first), shuts down in 5 minutes (asks first)
- "Create a routine called study time": Jarvis asks for each step ("open notion", "do not disturb on", "wait 5 seconds"...). Say "done" to finish.
- "List my routines" / "delete routine study time" (asks first)
- "Every weekday at 9:30 start work mode" / "every day at 7 pm start movie mode" / "on weekends at 10 am start break time" / "cancel the work mode schedule". These run while Jarvis is running. A scheduled run never says yes for you, so a step that needs your yes is skipped and you're told.

## Web
- "Play Arijit Singh songs" / "play lofi beats on YouTube" / "lofi gaana chalao" / "Arijit ke gaane bajao"
- "Search lofi music on YouTube"
- "News" / "news about cricket" / "tech news"

## Web search (answered by voice)
Jarvis says "Checking online", searches, and answers in 1 or 2 sentences from the search results, with the date for prices, scores and news (usually 2 to 5 seconds). It reads the top pages only if the results don't answer it. The full answer and the numbered sources are printed in the terminal. If the pages don't clearly answer either, it says "I couldn't find a reliable answer" instead of guessing.
- "Search the web for the latest iPhone" / "look up petrol price in Delhi today" / "google Python decorators"
- "Who won the match yesterday" / "who is the current CEO of Twitter" / "latest iPhone" / "gold rate today" (no "search" needed; these skip the AI routing step)
- "Sensex internet pe dekho" / "aaj Delhi mein petrol ka rate kya hai" (answers in Hinglish, Hindi words in Devanagari)
- Then: "tell me more" (reads the pages for a longer answer), "which website said that" / "source?", "open the first source" / "open that in Chrome", "search more about its battery life"
- "Open best laptops under 60000 in browser" / "show me in Chrome": opens Google results instead

## Memory
Jarvis remembers things for good, like a friend. Memories are kept in `data/memory.json`, which is never committed to git.
- "Remember that Dhruv's birthday is 12 Feb" / "remember I like cold coffee" / "yaad rakhna ki meri bike ki service March mein hai" / "Dhruv ka birthday 12 Feb ko hai, yaad rakhna"
- A date in a memory sets a reminder: Jarvis says it and shows a toast at 9 am on that day (`MEMORY_REMINDER_HOUR`). Birthdays and anniversaries remind you every year, and the day before too. "March mein" means 1 March.
- "Dhruv ka birthday kab hai?" / "meri bike ki service kab hai?" / "what did I tell you about my bike?" / "tujhe yaad hai maine kya bola tha bike ke baare mein?" / "what do you know about me?"
- In normal chat Jarvis uses what it remembers when it's relevant: "kuch thanda peene ka mann hai" gets "Cold coffee bana le, tujhe toh pasand hai na!"
- "Forget that" / "bhool ja ki meri bike ki service March mein hai": Jarvis reads the memory back and asks first. A "no" keeps it.
- "Update: Dhruv's birthday is 14 Feb" replaces the old one. Saying a changed fact again also offers to update it.
- "List my memories": how many, plus the latest 5 (the full list is printed). "Export my memories" writes `Documents\Jarvis memories.txt`.
- Never saved: passwords, OTPs, PINs, card and bank numbers, Aadhaar, PAN ("Ye mat bata mujhe yaar, kahin safe jagah rakh").
- Health and sad personal memories are never brought up unless you bring the topic up first.

## Learning from you
- "What have you learned about me" / "tune mere baare mein kya seekha": a short summary out loud, the full list in the terminal (and Settings > Learned)
- "Forget that" / "ye mat yaad rakh": forgets what was just learned
- "Pause learning" / "learning band kar", "resume learning" / "learning chalu kar"
- "Reset everything you learned" (asks first; what you asked it to "yaad rakhna" stays), "export what you learned"
- Corrections: right after Jarvis does something, "nahi, mera matlab tha open notepad" / "I meant ..." / "galat" (then it asks). Next time the same words do the right thing.
- Your words: "jab main office folder bolun to D:\Work samajhna" / "when I say mummy I mean Mummy Ji"
- A name that's heard wrong: "galat, acme matlab mera project folder". Jarvis finds the folder, asks once, opens it, and knows it from then on. See and change them in Settings > My words
- Writing style (turn it on in Settings > Learned first): "update my writing style", "Riya ko mere style mein reply likh"
- Telegram: `/profile` shows your profile and photo

## Notes, reminders and alarms
- "Take a note buy milk" / "note down the meeting is at 5" / "ek note bana doodh lana hai"
- "Read my notes" / "clear my notes" (asks first)
- "Remind me in 10 minutes to drink water" / "remind me at 6 pm to call mom" / "remind me in an hour and 30 minutes to stretch"
- "Set a timer for 5 minutes"
- "What are my reminders" / "cancel my reminders"

Reminders only work while Jarvis is running. For something that must wake you, use an alarm:

- "Alarm laga 6:30 baje" / "kal subah 7 baje uthana" / "set an alarm for 5 pm called gym" / "wake me up at 6 am"
- "Har weekday 7 baje alarm" / "alarm for 6 am every day" / "every Monday and Friday at 8:15 am alarm"
- "List my alarms" / "kaun se alarm lage hain"
- "Cancel the 7 am alarm" / "gym wala alarm hata do" / "cancel all alarms" (asks first)
- While it rings: "snooze" / "5 minute aur", "band kar" / "stop"

Jarvis confirms the time first ("Kal subah 7:00 ka alarm lagaun?"). Each alarm is a Windows Task Scheduler task ("Jarvis Alarm 3"), so **it rings even when Jarvis is closed**, and it can wake the laptop from sleep where the hardware allows (not from shut down). Ringing: a loud alarm sound (volume raised to at least 60% and put back afterwards), a small always-on-top window with **Stop** and **Snooze 5 min**, "Uth ja! 7 baj gaye", and a Telegram message if the phone remote is paired. After 5 minutes it stops by itself and the alarm is logged as missed. Uninstalling Jarvis removes its alarm tasks.

## Contacts
- "Save contact Riya 98765 43210" / "Riya ka number save kar" (asks for the number) / "contact add karo mummy 9876543210"
- "Riya ka number kya hai?" / "what's Dhruv's number"
- "Update Riya's number" / "Riya ka number change kar 98765 00000"
- "Delete contact Riya" / "Riya ka contact delete kar" (asks first)
- "How many contacts do I have" / "list my contacts"

Numbers are saved as +91 numbers. Jarvis asks before saving, and if a similar name is already saved it asks whether to update that one. With Google connected (and the Contacts permission: say "connect google" once more if you connected before contacts existed), contacts also go to **Google Contacts**, which syncs to your phone, so they show up in WhatsApp too. Add "sirf Jarvis mein" / "only in Jarvis" to keep one on the laptop. Lookups (WhatsApp, email, calls) check Jarvis's contacts, then Google Contacts, then WhatsApp Desktop's own search.

## WhatsApp
- "Send a WhatsApp to mom saying I'll be late" / "open WhatsApp and message Riya that I'm late"
- "Riya ko WhatsApp kar ki main late hoon" / "mummy ko msg bhej khana kha liya"
- "Message Dhruv on WhatsApp that the demo is at 5"
- "WhatsApp mom" (asks what to say)
- "Call Riya on WhatsApp" / "Riya ko WhatsApp video call karo" (asks, then presses the call button)
- "Read my last WhatsApp message from Riya" / "Riya ka last message padh" (text only)

**Message anyone:** when Jarvis knows the number (your contacts or Google Contacts) it opens the chat directly. Otherwise it uses **WhatsApp Desktop** itself: it searches the name, opens the one clear match (or reads the top 3 and asks which), types into the message box (found through UI Automation, never typed blindly), then reads it back ("Riya ko bhejun: 'main late hoon'?") and presses Enter only on yes. On no, it clears the box. It then checks the message appears in the chat. If WhatsApp isn't logged in, or its layout isn't one Jarvis recognises, it stops and says so.

## Email (Gmail)
Say "connect google" once first (setup steps are in the README).
- "Check my email" / "any new emails": the unread count in your Primary inbox, plus the sender and subject of the latest 5. Bodies are never read out.
- "Read the email from Dhruv": a short summary (an AI summary if `AI_API_KEY` is set, otherwise the first two sentences)
- "Search email for invoice": the top 3 matches
- "Email Dhruv saying the demo is at 5" / "write an email to Riya about the trip": reads the draft back, asks first, then saves a **draft** in Gmail. Jarvis never sends email.
- "Connect google" / "disconnect google" (asks first)

Email addresses come from `data/contacts.json` (`"dhruv": {"phone": "...", "email": "dhruv@example.com"}`) or from people in your recent mail.

## Calendar (Google Calendar)
Times are in IST. Uses the same "connect google".
- "What's on my calendar today" / "tomorrow" / "on Friday" / "my meetings this week"
- "My next meeting" / "when is my next meeting"
- "Add meeting with Dhruv tomorrow at 5 pm for 30 minutes" / "schedule dentist on Monday at 11" (reads it back and asks first; 30 minutes if you don't say how long)
- "Cancel my 5 pm meeting" / "cancel the meeting with Dhruv" (asks first)
- While Google is connected, Jarvis says a reminder and shows a toast 10 minutes before each event.

"At 11" on another day means a working hour: 1 to 7 is PM, 8 to 11 is AM.

## Spotify
Say "connect spotify" once first (setup steps are in the README). Playback control needs Spotify Premium.
- "Play Believer on Spotify" / "play my liked songs" / "play playlist workout" / "play my chill playlist on Spotify"
- "Pause Spotify" / "resume Spotify" / "next song on Spotify" / "previous song on Spotify"
- "What's playing" / "Spotify volume 50"
- If Spotify isn't open, Jarvis opens the app and tries again.
- If Spotify isn't connected, "play X on Spotify" opens a Spotify search, and pause and next use the media keys.
- Plain "next song" and "pause the music" always use the media keys, which work with Spotify too.

## Daily briefing
- "Good morning Jarvis" / "morning briefing" / "brief me": date, weather, AQI and mask advice, first 3 events, unread email, today's reminders, top headline. Under 40 seconds; the full version is printed.
- "Good night Jarvis": tomorrow's first event and weather, tomorrow's reminders, offers a wake-up reminder, sets the volume to 20%.
- Set `BRIEFING_TIME=08:30` in `.env` to get the briefing automatically each morning (once a day, when you've been idle). `BRIEFING_SECTIONS` picks the sections and their order; `BRIEFING_MUSIC` plays something on Spotify afterwards.

## VS Code
- "Open jarvis in VS Code" / "open bogie admin project" / "work on bogie backend"
- "New VS Code window" / "open VS Code here"
- "Open file main dot py in jarvis"
- "List my projects" / "rescan projects"
- "Git status of jarvis"
- "Pull jarvis" (asks first; Jarvis never pushes, commits or resets)
- "Run bogie backend" (asks first, opens a new terminal)

## Personality
Jarvis talks like a close friend by default (casual Hinglish: "Ho gaya!", "Kya bola? Phir se bol na"). Set `PERSONALITY=professional` in `.env` for the polite assistant, and `NICKNAME` for what it calls you.
- "Talk professionally" / "formal mode": polite assistant for this session
- "Be my friend again" / "friend mode": back to friend mode
- "I'm tired" / "I'm bored" / "bore ho rahi hoon" / "I'm stressed" / "I'm so happy": a short, friendly reply (a break, music, a joke)

Who Jarvis is and how he talks in friend mode is one editable file: `jarvis/personality.txt` (saved changes apply to the next reply). About one reply in four or five ends with a short, playful roast after the answer ("Your hands were busy, I assume."): never twice in a row, never when you sound stressed, sad, angry or rushed, and never about safety, health, money or emergencies.
- "Roast off" / "no more roasts" / "roast band karo": no roasts (saved); "roast on" brings them back
- "Serious mode": no roasts until you say "roast on" or "serious mode off"
- "..., no roast" after any question: that answer comes without one
- "Roast me" / "mujhe roast karo": a light roast on request (not right after a rough moment)
- "Roast level mild / medium / spicy" (also Settings, Roast). Whatever the level: nothing about body, skin colour, disability, caste, religion, gender or sexuality, no slurs, and no swearing unless you turn on mild swearing there
- "Roast battle karte hain": you roast, he answers, a judge scores it, best of five. "Battle khatam" ends it
- "Roast jarvis": your turn; he takes it and fires back
- "Roast my photo" in the window: you, your desk, room, outfit, code or food
- A friend only if they're in on it ("ye mera dost hai, usne bola roast kar"). Never children, never strangers, and a roast is never sent to anyone
- "Bas" / "hurt ho gaya": he stops at once, says something kind and offers compliments. "Meri tareef kar" any time

## How you feel (friend mode)
- "Aaj bahut thak gayi hoon" / "I'm stressed": Jarvis answers softer and slower, no jokes; a task still comes first, then one caring line
- "Bas sun le" / "just listen" / "mujhe vent karna hai ...": listening mode (short reflections, no advice); "bas ho gaya" ends it
- "Meri dost se ladai ho gayi, kya karun?": honest advice, both sides, one or two small steps
- "Mera mood kaisa raha is hafte?" / "how was my mood this week": the week from the mood journal
- "Mood journal on" / "mood journal band karo": the opt-in journal (date + one mood word, on this PC)
- "Mood note: interview achha gaya": today's one-line note (journal on only)
- "Delete my mood history": wipes the journal (asks first)
- "I'm fine" / "main theek hoon": no check-in today; "chhodo" after a check-in: not brought up again for a week

## Talking to Jarvis (its acted feelings)
- "You're the best" / "shabaash": Jarvis is happy
- "Kya bakwas kar raha hai" / "dimag kharab hai tera" / "useless": it owns a real mistake, asks what you wanted and does it (and remembers it); if it did what you said, it calmly says so
- "Useless, notepad khol do": sorry, and done right away
- "Waah, kya kaam kiya hai" / "haan haan, tu toh genius hai": it gets the sarcasm, jokes back, then helps
- "Sorry yaar": "Koi baat nahi, chal kaam karte hain"
- "Do you really feel sad?" / "tujhe bura laga?": an honest answer (it's an AI)

## Songs
- "Gaana suna" / "sing me a song" / "mere liye ek chhota sa gaana gaa": a short original song
- "Monday pe gaana bana" / "sing a song about rain" / "song bana jo mood theek kar de": about that
- "Ek lori suna": a lullaby; "sad song suna": a sad one
- "Happy birthday gaa mere liye": the traditional birthday tune with your name
- "Kesariya gaa": it won't sing an existing song, and offers to play it on YouTube
- Right after a song: "ek aur", "fast wala", "sad wala", "slow wala"; "ruk" stops it

## General questions
- "What is 25 times 4" / "what is 10 percent of 250" / "what is the square root of 144"
- "Who is Sachin Tendulkar" / "tell me about the Taj Mahal"
- Facts are checked online before Jarvis answers: "who wrote Godaan" / "godaan kisne likha", "capital of Australia" / "australia ki rajdhani kya hai", "when was the Taj Mahal built" / "taj mahal kab bana", "how many states are there in India". The answer comes only from what the search found. If it can't confirm one, it says "Pakka nahi hoon yaar" and offers Google instead of guessing.
- "Tell me a joke" / "who are you" / "how are you" / "thank you"
- Anything else goes to the AI, which answers like a friend: "tu kaisa hai", "mujhe neend nahi aa rahi", "explain recursion simply", "tu kya sochta hai, mujhe MBA karna chahiye?", "kaunsa better hai iPhone ya Pixel"
- Follow-ups: "aur?", "kyun?", "uska kya?", "explain karo" / "detail mein bata" (a longer answer)
- Things it can't do yet get an alternative: "order me a pizza" -> "Swiggy khol doon?", then "haan" opens it (or "nahi"). If nothing closer fits, it offers Google.
- Sensible advice: "mujhe neend nahi aa rahi", "sar dard ho raha hai", "kya main saara paisa crypto mein daal doon?" get safe, practical answers (doctor or CA when it matters). If you're feeling really low, it's there for you, and the free Tele-MANAS helpline is 14416.
- Unclear questions get one short question back ("Kaunsa match? India wala?")
- "Forget our conversation" (clears the AI's memory)
- "Which AI model are you using" (if a model is retired, Jarvis switches to a newer one by itself and tells you once; it also says whether the Gemini backup is in use)
- **Hindi / Hinglish:** talk to the AI in Hinglish and it replies in Hinglish. Hindi words are written in Devanagari and spoken by the Hindi voice (hi-IN-MadhurNeural); English sentences keep the English voice.
- **Reply language:** "Hindi mein baat karo" / "proper Hindi mein bolo" / "pure Hindi" -> natural spoken Hindi (like a friend from Delhi, not textbook Hindi) until you change it. "English mein bolo" and "Hinglish mein baat karo" switch back. "Hamesha Hindi mein baat karna" also saves it in your profile.
- **Just this answer:** "is baat ko Hindi mein bata" / "say that in English" says the last answer again in that language, with the same meaning (a translation, not a summary).
- "Switch to Hindi" makes Jarvis listen for Hindi. "Switch to English" switches back. This lasts for the current session only.

## Say it your way
You don't need the exact phrases above. If no command matches, the AI works out the action and Jarvis prints what it understood:

| You say | Jarvis does |
|---|---|
| "yaar thoda sound badha do" / "I can't hear anything" | volume up |
| "ping Dhruv that I'm running late" | WhatsApp Dhruv (asks first) |
| "kal subah 9 baje yaad dilana gym jaana hai" | reminder tomorrow at 9 AM |
| "how's the air outside" / then "what about Gurgaon?" | AQI, then AQI in Gurgaon |
| "is it going to be cold tomorrow" / "and tomorrow?" | tomorrow's weather |
| "put on some chill music" | plays it on YouTube (or Spotify if you say so) |
| "make it 5 minutes instead" (after a timer) | a new 5-minute timer |
| "who won the match yesterday" / "petrol price in delhi today" | searches the web and answers |
| "tell me a fun fact" | just answers |
| "yaar wifi band kar de" / "bluetooth chalu karo" | Wi-Fi off / Bluetooth on (no AI needed) |
| "chrome pe switch kar" / "meri resume khol" / "notepad khol do" | switch to Chrome / open your resume / open Notepad (no AI needed) |
| "laptop band kar do" | shut down (asks first) |
| "chrome window pe le chal" | switch to Chrome |

Anything that sends, deletes, moves, renames, shuts down or closes apps always asks first. Needs `AI_API_KEY` (the "no AI needed" rows work without it).

Every laptop action is logged in `%LOCALAPPDATA%\Jarvis\logs\actions.log`: "what did you just do" reads it back.

## Hindi commands (after "switch to Hindi")
In Hindi mode you can give commands in natural Hindi. Jarvis rewrites them into English and prints what it understood, for example `(understood as: open chrome)`. Messages, notes and reminder texts are kept exactly as you said them. Anything that isn't a command goes to the AI unchanged, so you can chat in Hindi too.

| Say | Jarvis does |
|---|---|
| "जार्विस, क्रोम खोलो" / "क्रोम और नोटपैड खोल दो" | open Chrome / open Chrome and Notepad |
| "क्रोम बंद करो" | close Chrome |
| "अरिजीत सिंह के गाने बजाओ" | play on YouTube |
| "यूट्यूब पर लोफी म्यूज़िक सर्च करो" / "गूगल पर बेस्ट लैपटॉप सर्च करो" | search YouTube / search the web and answer |
| "आवाज़ बढ़ाओ" / "आवाज़ कम करो" / "म्यूट करो" | volume up / down / mute |
| "अगला गाना" / "गाना रोको" | next song / pause |
| "अभी क्या टाइम है" / "आज की तारीख क्या है" | time / date |
| "दिल्ली का मौसम कैसा है" / "कल बारिश होगी क्या" | weather / rain |
| "रोहिणी में एक्यूआई क्या है" / "प्रदूषण कितना है" / "पीएम 2.5 कितना है" | AQI / PM2.5 |
| "क्या बाहर जाना सुरक्षित है" / "मास्क चाहिए" | is it safe to go out / do I need a mask |
| "10 मिनट में पानी पीने के लिए याद दिलाना" | remind me in 10 minutes |
| "शाम 6 बजे मम्मी को कॉल करने के लिए याद दिलाना" | remind me at 6 pm |
| "नोट करो कि दूध लाना है" / "मेरे नोट्स पढ़ो" | take a note / read notes |
| "माँ को व्हाट्सएप पर मैसेज भेजो कि मैं लेट हूँ" | WhatsApp Mom "मैं लेट हूँ" (asks first) |
| "माँ को व्हाट्सएप पर कॉल करो" | open Mom's chat to call |
| "स्क्रीनशॉट लो" / "बैटरी कितनी है" / "लैपटॉप लॉक करो" | screenshot / battery / lock |
| "लैपटॉप बंद करो" | shut down (asks first) |
| "जार्विस प्रोजेक्ट वीएस कोड में खोलो" / "जार्विस का गिट स्टेटस बताओ" | open in VS Code / git status |
| "मेरे प्रोजेक्ट्स दिखाओ" | list my projects |
| "क्रिकेट की खबरें सुनाओ" / "एक चुटकुला सुनाओ" | news / joke |
| "मदद" / "सो जाओ" / "अलविदा" | help / sleep / goodbye |
| "हाँ" / "नहीं" | yes / no when Jarvis asks to confirm |
| "स्विच टू इंग्लिश" | back to English |
