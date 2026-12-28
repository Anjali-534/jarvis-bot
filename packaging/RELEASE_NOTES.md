**Jarvis is a free voice assistant for Windows 10 and 11.** Say "Hey Jarvis" (or press Ctrl+Alt+J) and talk in English, Hinglish or Hindi: open apps, find files, switch windows, change settings, play music, set reminders and real alarms, save contacts, send WhatsApp messages, do things inside apps ("notepad mein likh shopping list"), check weather and air quality, search the web, or just chat. It can also be controlled from your phone through Telegram.

### What's new in 1.4.10
- **Stop him any time.** While Jarvis is thinking, searching, doing something or talking, the Send button is a Stop button (■). Esc does the same, and so do "ruk" / "stop" by voice and Ctrl+Alt+J. The AI request, the web search and the voice all end there.
- **No more waiting for your turn.** You can type and use the mic while he's busy. A new message, typed or spoken, stops the old one and is answered straight away. What he had already said stays in the chat, marked "(stopped)", and he remembers he was cut off.
- **Nothing is left half-done.** A WhatsApp message, a file move or delete, or a calendar event that has already started is finished, and he tells you: "Message bhej diya tha, uske baad roka." If it hadn't started, it doesn't happen.
- **Edit and Regenerate.** The pencil under your last message (or the Up arrow in the empty box) lets you change it and send it again. *Regenerate* on his last reply gives you another answer. Actions are never repeated by Regenerate.
- **The chat window is now the main window.** Tap the mic to talk, hold it to talk while held, double-tap for voice chat. Quick-action buttons, webcam photos, formatted code and tables, chat search and pins, all the settings, and light and dark themes.
- **Roast mode.** Mild, medium or spicy, photo roasts, and best-of-five roast battles. Some topics are always off limits, and "bas" stops it at once.

### Also new in 1.4.9
- **Train "Hey Jarvis" on every mic you use.** Train once with the laptop's mic and once with your earphones: each training adds to your earlier clips instead of replacing them. For each mic, Jarvis tests one shared model, a model of that mic's own and the old way on clips it didn't learn from. It keeps whichever wakes up least by mistake, but never one that catches fewer of your "Hey Jarvis" than before. Then it switches by itself when you plug in or unplug.
- **Silence and hiss can't wake him any more.** Every training now also learns from a minute of your room (recorded in the session) and a minute of generated silence, hiss and hum. On held-out tests, hiss went from hundreds of false wake-ups an hour to none, and your "Hey Jarvis" was caught at least as often.
- **No more deaf start in a noisy room.** If Jarvis starts while it's loud, he used to keep a strict "is that speech?" level for 10 minutes. Now he checks the room every 45 seconds while idle and relaxes as soon as it's quieter (never below the mic's floor).

### Also new in 1.4.8
- **Far fewer "was that Hey Jarvis?" checks.** When something sounds a bit like the wake word, Jarvis can send a short clip to speech recognition to check. With a Bluetooth headset that happened every few seconds, because your personal wake word model mistook the headset's quiet hiss for a near miss. Now a clip is checked only when the score is just under the threshold, there's real speech in it (at least 0.4 s, at your usual level on that mic), and fewer than 10 were checked in the last 10 minutes. After a few that weren't "Jarvis", it pauses, for longer each time. Saying "Hey Jarvis" is exactly as easy as before.
- **The personal wake word adjusts to each mic.** After two minutes on a mic, Jarvis measures how its room scores and sets that mic's threshold, checked against your own training clips so every one of them still wakes him.
- **The heartbeat in the log shows checks per hour**, and the log warns if there are more than 30 in an hour.

### Also new in 1.4.7
- **Switching mics just works.** Plug earphones in or out mid-conversation and Jarvis takes a second to listen to the room on the new mic, then sets everything for it: how loud speech must be, how loud *your* voice usually is on that mic (each mic keeps its own), and the echo canceller for the new speakers. Each mic is opened at its own sample rate and converted cleanly, so the laptop mic no longer drops bits of audio. The log says which mic, its rate and the room level on every change.
- **No more words-less "phrases" from fan or typing noise.** The speech threshold now sits above the room's noise peaks, not just its average. And if three things in a row come back with no words, Jarvis re-measures the room and tells you once ("Mic badla hai, ek second… ab bol").
- **No more copied example lines.** Asked "where were you?", he once asked "Kaunsa match? India wala?", a line copied from his own instructions. The instructions now describe what to do instead of giving sample replies, a reply that copies one is redone, and small talk about him ("kahan the?", "miss me?", "what were you doing?") always goes straight to a friendly chat.
- **English words written properly in Hindi replies.** India is इंडिया, not इंदिअ; match, phone, file, WhatsApp and laptop are spelled the standard way. Names he doesn't know are spelled by how they sound (using the CMU pronouncing dictionary), not letter by letter.

### Also new in 1.4.6
- **My voice setup shows every step.** 'Set up my voice' now downloads the engine first if it's missing, with the MB and a moving progress bar, then the consent sentence, then the sentences ("Step 1 of 3"...). Stop works during the download. If something fails you see why (no internet, timed out, not enough disk space, a broken download), not a silent stop.
- **A failed consent try tells you why:** how close your voice was to your Hey Jarvis training, or exactly what was heard.
- **Everything is in the log** (tray > Open logs): each consent try's voice score and both transcripts, and every download step or error.

### Also new in 1.4.5
- **My voice: your name is heard more kindly.** Speech recognition sometimes runs "Main" and your name together into one word, and the consent failed. Now the consent is heard in both Hindi and English, and when the voice is clearly yours, a name that *sounds* right is accepted. Everything else in the sentence, including today's date, still has to match exactly, and someone else reading it is still refused.

### Also new in 1.4.4: fun voices
- **Parrot mode.** "Meri nakal kar" or "repeat after me": Jarvis repeats what you say in a chipmunk, giant, robot, echo, hall, radio, alien, slow-mo or fast voice. Then "robot wali awaaz mein", "aur patli", "ulta bol" (backwards), and "bas" to stop. It uses only your live voice from the mic, and nothing is saved.
- **Characters.** "Cricket commentator ki tarah aaj ka weather bata", "dadi ki tarah samjha recursion kya hai", news anchor, filmy villain, pirate, robot, dramatic narrator, excited YouTuber. Each one has the same facts, its own words and its own voice. "Normal ho ja" ends it.
- **"Meri tarah bol".** He answers the way you talk: your Hinglish, your fillers, your length.
- **Never real people.** "Modi ki awaaz mein bol" or "Shah Rukh jaisa bol" gets a friendly no, and a dramatic hero instead if you like.
- **My voice (optional, off by default).** Short lines in *your own* voice, played on this PC only. You read a consent sentence, which is checked against your Hey Jarvis voice training, then about a minute of sentences. The engine is a separate ~86 MB download. It's slow on a basic laptop (about 9x real time on a Pentium), so only short lines are used, made ahead in the background. It's never used for WhatsApp, Telegram or calls, and "Delete my voice" removes everything. Set it up in **Settings > My voice**.

### Also new in 1.4.3: faster search, your own words
- **Search stays quick on a busy PC.** The file index now runs in a process of its own at low priority, and pauses while you talk or search. On a laptop with every core at 100%, the slowest of 60 test searches took 0.2 seconds; in 1.4.2 it was 1.5. The last 50 searches are remembered.
- **Teach him the words he hears wrong.** "Galat, acme matlab mera project folder": he finds the folder, asks once, opens it, and knows both the word you said and the one he heard. In file and folder search your words win over everything else. See and change them in **Settings > My words**.
- **Nothing heavy in a synced folder.** The file index, caches, logs, uploads and voice clips now live in `%LOCALAPPDATA%\Jarvis`, which OneDrive doesn't sync. They're moved once, at the first start; your settings, memory and chats stay where they were.
- **Telegram in the chat window.** What you send from your phone shows up there too, marked 📱; what you say out loud is marked 🎤.
- **One link for the newest version:** [JarvisSetup.exe](https://github.com/Anjali-534/jarvis-bot/releases/latest/download/JarvisSetup.exe).
- Fixed: replies no longer start with the name of your file in brackets, "google folder kholo" is no longer a web search, and the tray tooltip always shows one status.

### Also new in 1.4.2: find anything by name
- **Just say its name.** "Open the acme folder", "acme pitch deck kholo", "meri resume kholo": any folder, file or app on any fixed drive, however deep. No paths. Jarvis learns the names in the background after the update (names only, never what's inside), pausing while you talk to him, then keeps up as you create, rename and delete things.
- **Close is close enough.** Names are matched by spelling and by sound, in English, Hinglish or Hindi script: "akme pich deck" finds Acme_Pitch_Deck.pptx, "v two" is v2, "family photo album" finds familyphotoalbum. Add "folder", "pdf", "photo", "excel" or "app" to steer it.
- **He asks only when it's unclear** (or when he isn't sure he heard the name right), telling you where each one is. Answer "pehla", "the second one", "D drive wala" or "desktop wala", and next time he knows. What you open often comes first. If something is both an app and a folder, he asks once.
- **"Resume kahan hai?"** says where it is and shows it selected in Explorer. "Open the folder of X" does too.
- **Settings > File search** lists the folders that are left out (Windows, Program Files, AppData, node_modules, caches...); add your own.
- Fixed: answering "the second one" to a list picked the first.

### Also new in 1.4.0: a chat window that reads photos and documents
- **Type to Jarvis.** Open the chat window from the tray (**Open chat**), with **Ctrl+Alt+Space**, or with `Jarvis.exe --chat`. It's the same Jarvis: typing and talking share one conversation, the same memory, mood and jokes, and what you say out loud shows up in the chat too. Replies appear sentence by sentence as he speaks them. A mic button listens like "Hey Jarvis", a speaker button mutes him, and the top bar shows Listening, Thinking or Speaking. Past chats are in the sidebar. Light and dark mode; it fits a small laptop window too.
- **Show him a photo.** Attach, drag in or paste (Ctrl+V) a png, jpg or webp and ask "what's in this?", "read the text", "explain this diagram" or "solve this".
- **Hand him a document.** pdf, docx, pptx, xlsx, csv, txt or md: "summarise this", "key points", or any question. Long files are read in pieces, and he tells you when he only read part ("I only read pages 1 to 40 of 95"). Scanned pages are read by the AI, or by Windows' own offline text recognition (Hindi too, once you add Windows' Hindi OCR; the window tells you how).
- **Your files stay yours.** The window only works on this laptop. Files are read on your PC and kept in Jarvis's data folder, deleted after 7 days or whenever you click *Delete all*. Before anything from a file goes to Groq or Gemini, a card asks: *Send this time*, *Always send*, or *Keep it local*.
- **Settings in the window:** roasts on/off, serious mode, Hinglish or English, friend or professional, voice on/off, speak replies to typed messages, open the window when Jarvis starts.
- **A personality you can edit.** Friend mode's personality lives in one file (`jarvis/personality.txt`): answer first and completely, short spoken sentences, polite. Now and then a light roast (about one reply in four), never about anything serious, never when you're low, and never about anything inside your files. "Roast off", "roast on", "serious mode", "roast me".
- **Steadier answers.** If the connection drops or the AI is busy, Jarvis tries again once, then the other AI. If a reply breaks off half-way, the other AI finishes it from where it stopped, so the end of the answer isn't lost. Replies start with the answer itself, not "Sure, let me summarise that". When he isn't sure about something online, he offers to look it up by voice.

### Also new in 1.3.4: feelings, a livelier voice, and songs
- **It gets your tone.** Praise, a scolding ("kya bakwas kar raha hai", "useless"), a taunt ("waah, kya kaam kiya hai", "haan haan, tu toh genius hai"), teasing or "sorry yaar", in English or Hinglish, typed or spoken in Hindi. Taunts are taken as taunts, never with a "thank you".
- **It reacts like a friend, within limits.** Scolded after a mistake, it owns it and fixes it right away, and remembers the fix for next time. If it did what you asked, it calmly says so. Taunted, it jokes back and helps. Praised, it's happy; after "sorry", it's straight back to normal. The feeling fades within a few turns. It never refuses or slows a task, never guilt-trips, sulks or insults you, and when you're stressed it looks after you instead. Asked "do you really feel?", it says honestly that it's an AI.
- **Its voice follows the feeling**, subtly: softer and slower when hurt, quicker and brighter when excited. At most one small sound per reply: a soft sigh, a short laugh, an "Arre!".
- **It sings.** "Gaana suna", "ek lori suna", "Monday pe gaana bana", "happy birthday gaa mere liye": short original songs on a melody, over a backing tune made on your laptop. It never sings existing songs ("Kesariya gaa" gets an offer to play it on YouTube instead). "Ek aur", "fast wala", "sad wala"; "ruk" stops it. It's honest that it's no singer.
- "Hmm..." now uses the Hindi voice when Jarvis is talking Hindi or Hinglish, and a sentence the online voice occasionally sends back silent is asked for once more instead of switching to the robot voice.

### Also new in 1.3.3: proper Hindi
- **Hindi in a Hindi voice.** Hindi sentences are now spoken by Microsoft's Hindi voice (Madhur, male, or Swara with a female voice), from Devanagari. They no longer come out in an English accent. English sentences keep the English voice, chosen sentence by sentence and never switched halfway through. Replies show in Devanagari on screen; *Display script* on the Profile page of Settings can switch that to English letters.
- **Talk in the language you want.** "Hindi mein baat karo" (or "proper Hindi", "pure Hindi") gets natural spoken Hindi, the way friends talk, not textbook Hindi, until you say "English mein bolo" or "Hinglish mein baat karo". "Hamesha Hindi mein baat karna" makes it permanent. Time, date, "notepad kholo" and jokes come in Hindi too.
- **"Is baat ko Hindi mein bata"** says the last answer again in Hindi, with the same meaning, not a summary.
- **Better Hindi grammar.** Verb forms are right in Devanagari too ("तू कैसी है", "मैं कर दूँगा"), and a reply sticks to one way of saying "you" (tu, tum or aap) instead of mixing them.
- **Fewer drops to the robot voice.** Each sentence gets 6 seconds and two quick retries before the offline voice takes over, the next sentence downloads while one plays, and common phrases are cached in both voices. If the internet voice is down, Hindi goes to a Windows Hindi voice if you have one. If you don't, Jarvis tells you once how to add one (Settings > Time & language > Speech > Add voices > Hindi) and shows Hindi on screen rather than reading it in an English accent.
- **No false interruptions when the voice switches.** The offline voice now feeds the echo canceller too, at the same level as the online one, and Jarvis re-measures its own echo when the voice changes.

### Also new in 1.3.2: talk to Jarvis like a person
- **Interrupt it by voice.** Just start talking while Jarvis is speaking. It stops about a third of a second after you start. "Ruk", "bas", "chup", "stop", "ek sec" or "wait" simply stop it; anything else ("chhota bata", "nahi, kal ka batao") becomes your next question. It remembers where you cut it off, so it doesn't repeat itself.
- **Works on laptop speakers.** Jarvis removes its own voice from the microphone (echo cancellation, about 6-13% of one core on a Pentium laptop), so it doesn't interrupt itself. With headphones it's even quicker. A cough, the TV or someone across the room doesn't cut it off: only a voice about as loud as yours, which it learns from your "Hey Jarvis" commands.
- **Keeps listening after it answers.** A soft tick means it's your turn: just reply, no "Hey Jarvis", for 45 seconds after every answer. A short "umm" doesn't cut you off, and a quick "haan" / "nahi" is heard faster.
- **Chat mode.** "Chat mode on" or "baat karte hain": talk back and forth until "bas, bye" or 2 minutes of quiet. The tray shows *In conversation*.
- **Feels faster.** If a reply takes more than a second, a quick "Hmm..." or "Acha..." first.
- Settings > Assistant > *Talking over Jarvis*: Low, Medium, High or Off. **Ctrl+Alt+J** and the tray's new **Stop talking** still stop it instantly.

### Also new in 1.3.1: a friend who notices how you feel
- **It hears how you're doing.** Say "aaj bahut thak gayi hoon" or "I'm stressed" and Jarvis answers softer and slower, with short sentences and no jokes. A task still comes first, then one caring line. No extra AI call: the mood comes with the normal reply.
- **Just listening.** "Bas sun le" / "just listen" / "mujhe vent karna hai": short reflections, no advice, until "bas ho gaya" or "ab tum batao kya karun". Asked for advice, it's honest, looks at both sides and ends with one or two small steps.
- **Gentle check-ins**, at most once a day after a low moment, never after "I'm fine" or something you brushed off ("chhodo").
- **Real help when it matters.** Crisis words in English or Hinglish always get Tele-MANAS (14416) and 112. Jarvis is a friend, not a therapist, and after several heavy days it nudges you towards real people (at most once a week).
- **Your privacy.** The mood journal is off by default ("mood journal on"): only the date, one mood word and an optional note, on this PC. "Mera mood kaisa raha is hafte?" reads the week; "delete my mood history" wipes it. Nothing emotional is learned unless you say "yaad rakhna".

### Also new in 1.3.0: click anything, and a full check-up
- **Click anything, in any app.** Say "show numbers" and every button, link and box in the front window gets a number: "click 7", "double click 3", "type hello in 4". Or just name it: "click Save", "Settings pe click karo". For places without a button there's a grid ("show grid", "5", "click"), plus "move the mouse left", "scroll down", key combos ("press ctrl shift t") and holds. If it still can't find something and you have an AI key, it looks at the screen, and asks before clicking anything that sends, buys or deletes.
- **Works on any Windows PC.** Sharp on high-DPI screens, a system check in the setup wizard and by voice ("check my system": mic, speakers, app control, internet, AI key; fixes that need admin use the normal Windows prompt, never your password), and **Report a problem** in the tray (a zip with personal details removed, and a ready-to-fill GitHub issue).
- **Tested command by command.** A new capability audit (`python -m jarvis.audit`) tries 279 commands, in English and Hinglish, on a real laptop. The safe ones run for real with everything put back afterwards, and the rest are routed only (no messages sent, nothing deleted or bought). It also opens every Settings page by voice.

  | | Before | After |
  |---|---|---|
  | Safe commands, run for real | 249 / 374 (67%) | 345 / 366 (94%) |
  | All commands | 287 / 418 (69%) | 389 / 410 (95%) |

  (Totals differ because commands blocked by something missing on the test laptop, like a second monitor, are left out.)

- **Fixes the audit found:**
  - Hinglish for volume, mute, lock, sleep, time and brightness ("brightness badhao").
  - "Lofi gaana chalao" plays on YouTube.
  - "Take a photo" / "photo khicho".
  - Drives and named folders, VS Code folders.
  - Browser tabs, scrolling, page titles.
  - Keyboard combos with Shift and the arrow keys ("delete this line" selected nothing).
  - Settings pages vs switches ("background settings" no longer changes your wallpaper).
  - Every Settings page now opens by its own name ("microphone permissions" opened Privacy, "HDR" opened Display).
  - WhatsApp opens even right after you closed it.
  - "Maximize" now checks properly.
  - Notes, routines and weather in Hinglish.
  - Faster WhatsApp: reading its window takes one call instead of dozens.
  - "What is the X" answered from memory.
  - Leftover wake-word words no longer confuse commands.

### Also new since 1.1.2 (in 1.2.0)
- **A profile and learning from you**, on your PC only: Jarvis remembers people, places and your words, learns from corrections, and you can see, edit or forget all of it (Settings > Learned).
- **"Hey Jarvis" that knows your voice**: say "train my voice" (about 4 minutes).

Already have Jarvis? The next time Jarvis starts (it checks at most once a day), it shows **Update available** in the tray menu and a notification. Click it to download and run this installer; your settings and data are kept.

### Highlights
- **Contacts that sync:** "save contact Riya 98765 43210". With Google connected, the contact also goes to Google Contacts and appears on your phone.
- **Real alarms:** they ring even when Jarvis is closed. Say "band kar" to stop or "5 minute aur" to snooze.
- **Files and folders:** "open my Downloads folder", "where is my resume", "move resume to Documents", "zip the jarvis folder", "create folder Projects on desktop".
- **Voice stop:** say "Hey Jarvis, ruk" (or press Ctrl+Alt+J) to stop a long action: typing, a routine, or a task inside an app.

### Install
1. Download **JarvisSetup.exe** below and run it (JarvisSetup-1.4.4.exe is the same file). It installs for your Windows user only (no admin rights needed).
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
