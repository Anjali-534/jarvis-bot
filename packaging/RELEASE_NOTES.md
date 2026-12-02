**Jarvis is a free voice assistant for Windows 10 and 11.** Say "Hey Jarvis" (or press Ctrl+Alt+J) and talk in English or Hinglish: open apps, find files, switch windows, change settings, play music, set reminders and real alarms, save contacts, send WhatsApp messages, do things inside apps ("notepad mein likh shopping list"), check weather and air quality, search the web, or just chat. It can also be controlled from your phone through Telegram.

### What's new in 1.1.0: safer, more reliable WhatsApp messages
- **Saved numbers open the chat directly.** If Jarvis knows the number (your Jarvis contacts or Google Contacts), it opens the chat by number, with no searching. When it does have to search, it offers once to save the number for next time.
- **Nothing is sent without your yes.** The message is pasted into the box (your clipboard is put back afterwards) and read back. Then Jarvis asks "Riya ko bhejun: 'Main late hoon'?" and only sends on yes. After sending, it checks the message really arrived in that chat and says "Bhej diya ✓", or tells you what went wrong. On no, it clears the message box.
- **It stops if you start using the laptop.** Before every click, paste and Enter, WhatsApp must be in front with the right chat open. If not, Jarvis stops and asks "Phir bolun?" instead of typing into the wrong place.
- **Better Hinglish:** "Riya Didi ko message likho hi", "unko bhi bhej", "khud ko message bhej …". If the search finds several chats, it asks which one. If you pause, "Kya bolna hai?" waits longer before giving up.
- **Locked chats stay locked.** Jarvis never types a secret code. If WhatsApp was closed to the tray, Jarvis brings it back.
- Follow-ups go to the app you're using: after "open WhatsApp", saying "now search Riya" searches WhatsApp, not the web.

Already on 1.0.0? The next time Jarvis starts (it checks at most once a day), it shows **Update available** in the tray menu and a notification. Click it to download and run this installer; your settings and data are kept.

### Highlights
- **Contacts that sync:** "save contact Riya 98765 43210". With Google connected, the contact also goes to Google Contacts and appears on your phone.
- **Real alarms:** they ring even when Jarvis is closed. Say "band kar" to stop or "5 minute aur" to snooze.
- **Files and folders:** "open my Downloads folder", "where is my resume", "move resume to Documents", "zip the jarvis folder", "create folder Projects on desktop".
- **Voice stop:** say "Hey Jarvis, ruk" (or press Ctrl+Alt+J) to stop a long action: typing, a routine, or a task inside an app.

### Install
1. Download **JarvisSetup-1.1.0.exe** below and run it. It installs for your Windows user only (no admin rights needed).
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
