**Jarvis is a free voice assistant for Windows 10 and 11.** Say "Hey Jarvis" (or press Ctrl+Alt+J) and talk in English or Hinglish: open apps, find files, switch windows, change settings, play music, set reminders and real alarms, save contacts, send WhatsApp messages, do things inside apps ("notepad mein likh shopping list"), check weather and air quality, search the web, or just chat. It can also be controlled from your phone through Telegram.

### What's new in 1.1.2: Jarvis never stops listening
- **It keeps listening, however long you're quiet.** If the microphone stalls (sleep, a glitch, a driver hiccup), errors, or you plug in a different mic, Jarvis reopens it by itself within seconds. Nothing in a command can stop the listening loop any more: errors are logged and it carries on, and if the loop ever got stuck it starts a fresh one (and tells you if that keeps happening).
- **You can tell what it's doing.** When the 45-second follow-up window ends, a soft low tone plays: Jarvis is waiting for "Hey Jarvis". The tray icon and tooltip say *Listening...*, *Waiting for 'Hey Jarvis'* or *Mic problem*.
- **"Hey Jarvis" is heard more often.** No audio is thrown away while Jarvis waits, and a "Hey Jarvis" that comes close but not quite is checked once more from what you said. Say "test wake word" to see how well it hears you.
- **Conversation mode.** "Conversation mode on" or "baat karte raho": talk without the wake word until you say "bas", or after 2 minutes of quiet. It can also be switched on in Settings.

### Also new since 1.1.0: Jarvis does it instead of explaining it
- **Any Windows setting, done for you.** "Chrome ko default browser bana do", "taskbar left mein kar", "night light on kar", "notifications band kar", "startup se Spotify hata do", "mouse speed badha", "screen timeout 10 minute kar", "wallpaper badal do sunset", "language Hindi add kar", "Bluetooth device boAt connect kar", "Windows update check kar", "storage kitna bacha hai". Jarvis opens the right page, changes the setting and checks that it worked. It asks first before bigger changes (default browser, startup apps, timeouts, adding a language), and "undo that" puts things back. If Windows insists on doing something itself, Jarvis opens that exact page and tells you which button to press.
- **Every Settings page by name.** "Display settings kholo", "VPN settings", "startup apps settings khol"... about 150 pages, in English or Hinglish.
- **Install and remove apps.** "Install VLC", "Spotify install kar", "uninstall Zoom", "update all my apps", "is VLC installed?". Jarvis shows you the exact app before installing it and keeps listening while it installs.
- **Editing by voice.** In any app: "delete last word", "ye line hata do", "sab delete kar do", "backspace 5 times", "replace hello with hi", "make this bold", "save as shopping list". For files: "delete this file" (the one selected in File Explorer, to the Recycle Bin), "notes.txt mein 5 ko 6 kar de" (a backup is kept). "Undo that" reverses any of it.
- **No more "main nahi kar sakta".** If the AI says it can't do something Jarvis can, Jarvis does it anyway (after asking, when it matters). Commands the AI garbled now still get done, and Jarvis uses Groq and Gemini in turns so it runs out of free AI less often.
- **Typing is exact.** "Type ..." now pastes the text in one go (your clipboard is put back), so no more missing or repeated letters in Notepad.
- Hinglish replies use "tu" forms consistently ("Tu delete kar le", not "Tu delete kar lo").

1.1.0 made WhatsApp messages safer: saved numbers open the chat directly, and nothing is sent without your "haan".

Already have Jarvis? The next time Jarvis starts (it checks at most once a day), it shows **Update available** in the tray menu and a notification. Click it to download and run this installer; your settings and data are kept.

### Highlights
- **Contacts that sync:** "save contact Riya 98765 43210". With Google connected, the contact also goes to Google Contacts and appears on your phone.
- **Real alarms:** they ring even when Jarvis is closed. Say "band kar" to stop or "5 minute aur" to snooze.
- **Files and folders:** "open my Downloads folder", "where is my resume", "move resume to Documents", "zip the jarvis folder", "create folder Projects on desktop".
- **Voice stop:** say "Hey Jarvis, ruk" (or press Ctrl+Alt+J) to stop a long action: typing, a routine, or a task inside an app.

### Install
1. Download **JarvisSetup-1.1.2.exe** below and run it. It installs for your Windows user only (no admin rights needed).
2. Windows may show **"Windows protected your PC"**, because the installer isn't code-signed yet. Click **More info**, then **Run anyway**.
3. The setup wizard asks your name and city, lets you pick a voice and personality, and checks your microphone. Every extra is optional.

### Works without any keys
Time and date, opening apps and websites, windows, files, Windows settings (Wi-Fi, Bluetooth, dark mode, volume...), notes, reminders, timers, alarms that ring even when Jarvis is closed, contacts, WhatsApp messages, routines, long-term memory, maths, weather, air quality and web search.

### Free keys for more (add them in the wizard or tray > Settings)
- **AI brain** (chat about anything, understand any phrasing, do things inside apps): a free **Groq** key from https://console.groq.com/keys or a **Gemini** key from https://aistudio.google.com/apikey
- **Air quality from real stations:** a free WAQI token from https://aqicn.org/data-platform/token/
- **Better web answers:** a free Tavily key from https://app.tavily.com
- **Phone remote:** a Telegram bot from @BotFather
- **Gmail, Calendar, Google Contacts, Spotify:** your own free developer app (steps in the README)

Keys are stored in the Windows Credential Manager. Privacy: see PRIVACY.md. Uninstall from Windows Settings > Apps; it asks whether to keep your data.
