"""How Jarvis talks: PERSONALITY=friend (casual, warm, a bit witty) or professional, in LANGUAGE=english or
hinglish. The fixed friend lines are Hinglish, so they're used when the language is Hinglish; an English friend
gets the plain English lines with a casual AI tone.

    persona.line("done")                      -> "Ho gaya!" / "Done, yaar" / "Lo, kar diya" (friend, Hinglish)
    persona.line("reminder", message="...")   -> "Oye Meera! Yaad hai na, ..."
    persona.restyle("Okay, I've kept your notes.") -> "Theek hai, I've kept your notes." (friend; other replies)

Every phrase has 3-5 variants per personality, picked at random without saying the same one twice in a row.
The professional ones start with Jarvis's original wording. "talk professionally" / "friend mode" switch for
the session (set_mode); PERSONALITY and NICKNAME in .env set the default.

Hindi grammar follows both genders. Jarvis's verbs follow the voice (TTS_VOICE; a male voice says "main kar
dunga", "aa gaya", a female one "kar dungi", "aa gayi"), and the user's follow USER_GENDER ("tu kaisi hai?",
"thak gayi kya?" for female; "kaisa", "thak gaya" for male; neutral avoids gendered forms about the user: a
variant without {u_a}/{u_ta} is chosen, or the NEUTRAL wording). Never write a gendered verb form literally in a
phrase; use the placeholders:
    Jarvis:   {ta} ta/ti (karta hoon)   {ga} ga/gi (dunga)   {a} a/i (gaya, raha)
    the user: {u_a} a/i (gayi, rahi, kaisi)   {u_ta} ta/ti (sakti)
    {name} the nickname, {assistant} Jarvis's name.
"""
import random
import re
from datetime import datetime

import config

FRIEND, PROFESSIONAL = "friend", "professional"
# Gender-neutral wording for phrases whose every variant has a gendered form about the user (none today; a test
# checks that every phrase still has a neutral variant or an entry here).
NEUTRAL = {}
_session_mode = None        # "talk professionally" / "friend mode" for this session
_last = {}                  # key -> the variant said last time, so it doesn't repeat
choose = random.choice      # tests pin this to the first variant
AVOID_REPEAT = True         # tests turn this off
MALE_VOICES = ("prabhat", "madhur", "kunal", "rehaan", "aarav", "david", "mark", "ravi", "hemant", "guy", "davis",
               "andrew", "brian", "christopher", "eric", "roger", "steffan", "ryan", "william", "liam", "connor")

PHRASES = {
    # ---------------------------------------------------------------- greetings and the main loop
    "online_morning": {
        PROFESSIONAL: ["Good morning, {name}. {assistant} is online."],
        FRIEND: ["Good morning {name}! Chai pi li?", "Morning {name}! Aaj ka kya plan hai?",
                 "Uth gay{u_a}? Good morning {name}!", "Good morning! Bata {name}, aaj kya karna hai?"],
    },
    "online_afternoon": {
        PROFESSIONAL: ["Good afternoon, {name}. {assistant} is online."],
        FRIEND: ["Arre aa gay{u_a}! Bata kya scene hai", "Hey {name}! Lunch hua?", "Haan {name}, bol kya chal raha hai?"],
    },
    "online_evening": {
        PROFESSIONAL: ["Good evening, {name}. {assistant} is online."],
        FRIEND: ["Good evening {name}! Din kaisa raha?", "Arre aa gay{u_a}! Bata kya scene hai",
                 "Hey {name}! Shaam ho gayi, chai time?"],
    },
    "online_night": {
        PROFESSIONAL: ["Good evening, {name}. {assistant} is online."],
        FRIEND: ["Itni raat ko? Bata {name}, kya chahiye", "Arre, abhi tak jaag rah{u_a} hai? Bol {name}",
                 "Hey {name}! Late night mode on?"],
    },
    "hello": {
        PROFESSIONAL: ["Good {part_of_day}, {name}. How can I help?", "Hello, {name}. What can I do for you?",
                       "Hi {name}. How can I help?"],
        FRIEND: ["Haan {name}, bata!", "Hey! Kya scene hai?", "Haan bolo, kya karna hai?", "Arre {name}! Bol na"],
    },
    "yes": {
        PROFESSIONAL: ["Yes?", "I'm listening.", "Go ahead."],
        FRIEND: ["Haan, bolo?", "Haan bata", "Bolo bolo", "Haan ji?"],
    },
    "back": {
        PROFESSIONAL: ["I'm back. Yes?", "I'm awake. How can I help?", "Back again. What do you need?"],
        FRIEND: ["Aa gay{a} wapas! Bolo?", "Haan, jaag gay{a}. Bata", "Main hazir hoon! Kya karna hai?"],
    },
    "conversation_on": {
        PROFESSIONAL: ["Conversation mode is on. Just talk; say 'stop listening' when you're done."],
        FRIEND: ["Chal, baat karte hain! 'Hey Jarvis' ki zaroorat nahi. Bas bolna jab ho jaye."],
    },
    "conversation_off": {
        PROFESSIONAL: ["Okay. Say 'Hey Jarvis' when you need me."],
        FRIEND: ["Theek hai. Jab chahiye, 'Hey Jarvis' bol dena."],
    },
    "didnt_catch": {
        PROFESSIONAL: ["Sorry, I didn't catch that.", "Sorry, could you say that again?", "I didn't quite hear that."],
        FRIEND: ["Kya bola? Phir se bol na", "Sorry yaar, sunai nahi diya", "Ek baar aur bolna?",
                 "Hain? Phir se bolo na"],
    },
    "dont_know": {
        PROFESSIONAL: ["Sorry, I don't know how to do that yet.", "I can't do that yet, sorry.",
                       "That's not something I can do yet."],
        FRIEND: ["Yeh abhi mujhe nahi aata yaar. Kuch aur bol?", "Hmm, yeh toh nahi kar sak{ta} abhi.",
                 "Sorry yaar, yeh mere bas ka nahi hai abhi."],
    },
    "goodbye": {
        PROFESSIONAL: ["Goodbye, {name}. Stay safe!", "Goodbye, {name}. Take care.", "See you later, {name}."],
        FRIEND: ["Chal bye, take care!", "Milte hain, kuch chahiye toh bula lena", "Bye {name}! Apna khayal rakhna",
                 "Chalo, phir milte hain!"],
    },
    "goodbye_short": {
        PROFESSIONAL: ["Goodbye, {name}."],
        FRIEND: ["Chal bye, take care!", "Bye {name}!", "Milte hain!"],
    },
    "sleep": {
        PROFESSIONAL: ["Okay, going to sleep. Say {assistant} when you need me.",
                       "Going quiet. Say {assistant} when you need me."],
        FRIEND: ["Theek hai, so rah{a} hoon. {assistant} bolna jab zaroorat ho",
                 "Chal, thoda aaram. Bula lena!", "Okay, chup ho gay{a}. {assistant} bolke utha lena"],
    },
    "one_sec": {
        PROFESSIONAL: ["One sec."],
        FRIEND: ["Ek sec...", "Ruk, dekh{ta} hoon", "Haan, ek minute"],
    },
    "thinking": {  # the same pause in a conversation: no "let me check" when she's just talking
        PROFESSIONAL: ["Hmm...", "Mm-hmm..."],
        FRIEND: ["Hmm...", "Acha...", "Hmm, haan..."],
    },
    # ---------------------------------------------------------------- doing things
    "done": {
        PROFESSIONAL: ["Done.", "All done.", "That's done."],
        FRIEND: ["Ho gaya!", "Done, yaar", "Lo, kar diya", "Ho gaya, sahi hai!"],
    },
    "okay": {  # replaces a leading "Okay, " in other replies
        PROFESSIONAL: ["Okay, "],
        FRIEND: ["Theek hai, ", "Chal, ", "Haan, ", "Okay, "],
    },
    "sorry": {
        PROFESSIONAL: ["Sorry, "],
        FRIEND: ["Sorry yaar, ", "Arre sorry, ", "Oops, "],
    },
    "never_mind": {
        PROFESSIONAL: ["Okay, never mind.", "Okay, cancelled.", "No problem, never mind."],
        FRIEND: ["Koi nahi, chhodo.", "Theek hai, rehne do.", "Chal, cancel."],
    },
    "confirm_action": {
        PROFESSIONAL: ["Just to check: {action}. Shall I go ahead?", "Before I do it: {action}. Okay?",
                       "{action}. Should I go ahead?"],
        FRIEND: ["Ek sec, {action}. Pakka kar doon?", "{action}, sahi? Haan bolo toh kar dun{ga}",
                 "Confirm kar do: {action}. Kar doon?"],
    },
    "not_done": {
        PROFESSIONAL: ["Okay, I didn't do it.", "Okay, I've left it.", "Alright, cancelled."],
        FRIEND: ["Theek hai, nahi kiya.", "Chal, rehne dete hain.", "Okay, chhod diya."],
    },
    "confirm_power": {
        PROFESSIONAL: ["Are you sure you want to {action} the laptop in {delay}?"],
        FRIEND: ["Pakka {action} kar doon? {delay} mein", "Sach mein laptop {action} kar doon, {delay} mein?",
                 "{delay} mein {action}, pakka?"],
    },
    "confirm_clear_notes": {
        PROFESSIONAL: ["Are you sure you want to delete all {count}?"],
        FRIEND: ["Pakka saare {count} uda doon?", "Sab {count} delete? Sure ho na?", "Saare {count} hata doon, pakka?"],
    },
    "error": {
        PROFESSIONAL: ["Sorry, something went wrong while doing that."],
        FRIEND: ["Oops, kuch gadbad ho gayi yaar. Ek baar phir try karein?", "Arre, kuch toh garbar hai. Phir se bolo?",
                 "Sorry yaar, yeh atak gaya. Dobara try karte hain?"],
    },
    "network_error": {
        PROFESSIONAL: ["I couldn't reach the online service right now. Please check your internet and try again."],
        FRIEND: ["Internet se connect nahi ho pa raha yaar. Wifi check kar le?",
                 "Net nahi chal raha lagta hai. Ek baar wifi dekh lo?",
                 "Online service se baat nahi ho pa rahi. Internet theek hai na?"],
    },
    # ---------------------------------------------------------------- notes, reminders, timers
    "noted": {
        PROFESSIONAL: ["Noted: {text}."],
        FRIEND: ["Likh liya: {text}", "Note kar liya: {text}", "Done, note mein daal diya: {text}"],
    },
    "reminder": {
        PROFESSIONAL: ["Reminder, {name}: {message}"],
        FRIEND: ["Oye {name}! Yaad hai na, {message}", "Arre {name}, {message} ka time ho gaya!",
                 "{name}, reminder: {message}", "Hello {name}! {message}, bhoolna mat"],
    },
    "timer_done": {
        PROFESSIONAL: ["Time's up, {name}! Your {message} timer is done."],
        FRIEND: ["Time up {name}! {message} ka timer khatam", "Ding ding! {message} timer ho gaya",
                 "Oye {name}, {message} ka time ho gaya!"],
    },
    "reminder_set": {
        PROFESSIONAL: ["Okay, I'll remind you {when}: {message}."],
        FRIEND: ["Done, {when} yaad dila dun{ga}: {message}", "Pakka, {when} bol dun{ga}: {message}",
                 "Chal, {when} remind kar dun{ga}: {message}"],
    },
    "timer_set": {
        PROFESSIONAL: ["Timer set for {duration}."],
        FRIEND: ["Chal, {duration} ka timer laga diya", "{duration} ka timer on!", "Lo, {duration} ka timer chalu"],
    },
    # ---------------------------------------------------------------- small talk
    "thanks": {
        PROFESSIONAL: ["You're welcome!", "Happy to help.", "Any time, {name}."],
        FRIEND: ["Arre koi baat nahi!", "Anytime yaar", "Mention not!", "Bas kar, sharma jaun{ga}"],
    },
    "how_are_you": {
        PROFESSIONAL: ["I'm running smoothly, thanks for asking, {name}. How about you?",
                       "All systems online and feeling great. What can I do for you?"],
        FRIEND: ["Ekdum mast! Tu bata, tu kais{u_a} hai?", "Badhiya yaar, tu suna?", "Main toh chill hoon. Tera kya haal?",
                 "Mast hoon! Tune khana kha liya?"],
    },
    "who_are_you": {
        PROFESSIONAL: ["I'm {assistant}, your personal voice assistant. I can check air quality and weather, open apps, "
                       "set reminders and much more. Say help to hear it all."],
        FRIEND: ["Main {assistant}, tera digital dost! Reminders, weather, music, web search, sab kar le{ta} hoon. "
                 "Help bol, list suna dun{ga}.",
                 "{assistant} hoon yaar, tera apna assistant. Kuch bhi bol, try kar{ta} hoon."],
    },
    "checking_online": {
        PROFESSIONAL: ["Checking online."],
        FRIEND: ["Ruk, online dekh{ta} hoon", "Ek sec, internet pe check kar{ta} hoon", "Dekh{ta} hoon online"],
    },
    # ---------------------------------------------------------------- long-term memory (skills/memory.py)
    "memory_saved": {
        PROFESSIONAL: ["Got it, I'll remember that."],
        FRIEND: ["Done, yaad rahega!", "Pakka, yaad rakhun{ga}.", "Noted yaar, yaad rahega."],
    },
    "memory_will_remind": {
        PROFESSIONAL: ["I'll remind you on {day}{every}."],
        FRIEND: ["{day} ko yaad dila dun{ga}{every}.", "Aur {day} ko{every} yaad bhi dila dun{ga}."],
    },
    "memory_known": {
        PROFESSIONAL: ["I already know that."],
        FRIEND: ["Ye toh mujhe pehle se yaad hai!", "Haan haan, yaad hai mujhe."],
    },
    "memory_secret": {
        PROFESSIONAL: ["I won't save that. Passwords, OTPs and card, bank or ID numbers belong in a password manager."],
        FRIEND: ["Ye mat bata mujhe yaar, kahin safe jagah rakh. Password manager best hai.",
                 "Arre ye sab mujhe mat bata, ye kisi safe jagah rakh. Main ye save nahi kar{ta}."],
    },
    "memory_recall": {
        PROFESSIONAL: ["You told me: {memory}."],
        FRIEND: ["Tune bataya tha: {memory}.", "Haan yaad hai: {memory}."],
    },
    "memory_none": {
        PROFESSIONAL: ["You haven't told me anything about {topic} yet."],
        FRIEND: ["Tune {topic} ke baare mein abhi tak kuch nahi bataya yaar.",
                 "{topic} ke baare mein toh kuch yaad nahi, tune bataya hi nahi."],
    },
    "memory_empty": {
        PROFESSIONAL: ["I don't have any memories yet. Say remember that, and something to remember."],
        FRIEND: ["Abhi tak tune kuch yaad rakhne ko bola hi nahi! Bol 'remember that...'."],
    },
    "memory_confirm_forget": {
        PROFESSIONAL: ["Forget this: {memory}?"],
        FRIEND: ["Ye wali baat bhool jaun: {memory}?", "Pakka? Ye bhool jaun: {memory}?"],
    },
    "memory_kept": {
        PROFESSIONAL: ["Okay, I'll keep it."],
        FRIEND: ["Theek hai, yaad rakh{ta} hoon.", "Chal, nahi bhool{ta}."],
    },
    "memory_forgot": {
        PROFESSIONAL: ["Done, I've forgotten it."],
        FRIEND: ["Done, bhool gay{a}. Kya tha? Pata nahi!", "Ho gaya, mere dimaag se delete."],
    },
    "memory_updated": {
        PROFESSIONAL: ["Updated. It was: {old}. Now: {new}."],
        FRIEND: ["Update kar diya! Pehle tha: {old}. Ab: {new}.", "Theek hai, ab yaad rahega: {new}."],
    },
    "memory_exported": {
        PROFESSIONAL: ["I've saved your memories to a file in {folder}, called Jarvis memories."],
        FRIEND: ["Ho gaya, {folder} mein 'Jarvis memories' file bana di."],
    },
    "memory_today": {
        PROFESSIONAL: ["A reminder for today: {memory}."],
        FRIEND: ["Yaad dila dun{ga}, aaj ka hai: {memory}.", "Aaj yaad rakhna: {memory}."],
    },
    "memory_tomorrow": {
        PROFESSIONAL: ["Tomorrow: {memory}."],
        FRIEND: ["Kal ke liye yaad dila dun{ga}: {memory}.", "Heads up, kal hai: {memory}."],
    },
    "not_sure": {  # a factual question the web couldn't confirm, even on a second look: never guess, no offer
        PROFESSIONAL: ["I'm not sure, and I couldn't confirm it online."],
        FRIEND: ["Pakka nahi hoon yaar, online bhi confirm nahi mila.",
                 "Sach bolun toh pakka nahi hoon, aur online bhi clear nahi mila."],
    },
    "looking_further": {  # the quick web check didn't settle it: a second search, answered by voice
        PROFESSIONAL: ["Let me look a little further.", "One more look online."],
        FRIEND: ["Ruk, thoda aur dekh{ta} hoon", "Ek sec, aur dhang se dekh{ta} hoon"],
    },
    "nothing_found": {
        PROFESSIONAL: ["I couldn't find anything online about that right now. Please try again in a bit."],
        FRIEND: ["Yaar, online kuch mila nahi abhi. Thodi der mein try karein?",
                 "Hmm, internet pe kuch nahi mila. Baad mein dekhte hain?",
                 "Abhi online kuch haath nahi laga yaar. Ek minute baad phir poochna?"],
    },
    # ---------------------------------------------------------------- how you're feeling
    "feel_tired": {
        PROFESSIONAL: ["Sounds like a long day. Maybe take a short break and drink some water.",
                       "You've earned a rest. A short break might help."],
        FRIEND: ["Arre, thak gay{u_a} kya? Thoda break le le yaar, pani pi.", "Chal 10 minute aankh band kar le, main hoon na.",
                 "Bas, ab laptop band karke aaram kar thoda. Music laga doon?"],
    },
    "feel_bored": {
        PROFESSIONAL: ["Want me to play some music or tell you a joke?", "How about some music, or a joke?"],
        FRIEND: ["Bore ho rah{u_a} hai? Chal gaana lagaun ya joke sunaun?", "Boring scene hai? Ek joke sun, mood ban jayega.",
                 "Arre, music laga doon? Bas bol 'play' aur gaane ka naam."],
    },
    "feel_stressed": {
        PROFESSIONAL: ["That sounds stressful. Take a few slow breaths; one thing at a time.",
                       "Try a short break and a few deep breaths. You've got this."],
        FRIEND: ["Arre, tension mat le yaar. Ek gehri saans le, ek ek kaam karte hain.",
                 "Chill kar, sab ho jayega. 5 minute ka break le le?",
                 "Itna load mat le. Bata kya pareshan kar raha hai, saath mein dekhte hain."],
    },
    "feel_sad": {
        PROFESSIONAL: ["I'm sorry you're feeling low. Want some music, or to talk about it?",
                       "That's tough. I'm here if you want to talk."],
        FRIEND: ["Arre kya hua yaar? Bata, main sun{ta} hoon.", "Hug bhej rah{a} hoon. Kya chal raha hai, bata na?",
                 "Main yahin hoon yaar. Kya hua, kuch baat karni hai?"],
    },
    "feel_happy": {
        PROFESSIONAL: ["That's great to hear!", "Glad to hear it. Enjoy!"],
        FRIEND: ["Waah, sahi hai! Party kab hai?", "Arre wah! Aise hi khush reh.", "Badhiya yaar! Kya hua, bata bata?"],
    },
    "feel_hungry": {
        PROFESSIONAL: ["Maybe time for a snack.", "Sounds like it's time to eat something."],
        FRIEND: ["Toh kuch kha le yaar! Maggi bana le?", "Pet pooja ka time! Kuch order karein?",
                 "Bhookh lagi? Chal kuch kha ke aa, main yahin hoon."],
    },
    "late_night": {
        PROFESSIONAL: ["It's past {time}. Don't forget to get some sleep.", "It's getting late. Maybe call it a night?"],
        FRIEND: ["Waise {time} baj gaye, so ja ab. Kal baat karte hain", "Raat ke {time} ho gaye! Neend nahi aa rahi kya?",
                 "Oye, {time} baj gaye. Thoda so le yaar"],
    },
    # ---------------------------------------------------------------- when the AI can't answer
    "ai_down": {
        PROFESSIONAL: ["Sorry, my main AI and my backup AI are both unavailable right now. Please try again in a minute."],
        FRIEND: ["Net thoda slow hai yaar, ek minute mein try karte hain", "Arre, dimaag thoda hang ho gaya. Ek minute baad poochna?",
                 "Abhi mera AI jawab nahi de raha yaar. Thodi der mein phir try karte hain"],
    },
    "ai_busy": {  # rate limit / quota
        PROFESSIONAL: ["I've used up the free AI quota or hit the rate limit. Try again in a minute, "
                       "or tomorrow if the daily limit is used up."],
        FRIEND: ["Aaj bahut baatein ho gayi yaar, AI ki limit khatam. Ek minute baad try karte hain",
                 "Thoda saans lene de yaar, AI limit hit ho gayi. Ek minute ruk",
                 "AI ka quota full ho gaya. Thodi der mein phir pooch na"],
    },
    "rate_limited": {  # both AIs hit their per-minute limit, or a reply was cut off twice: short, no lecture
        PROFESSIONAL: ["Give me a second, I'm a little busy. Please ask me again."],
        FRIEND: ["Ek second yaar, thoda busy hoon, dobara bolna", "Ek sec yaar, abhi thoda busy hoon. Phir se bolna?"],
    },
    # ---------------------------------------------------------------- files shared in the chat window
    "partial_read": {  # a long document: said after the answer, so it's never missed
        PROFESSIONAL: ["Note: I only read {read} of {total}."],
        FRIEND: ["Waise maine sirf {read} padha, poora {total} nahi.", "Bata doon, maine bas {read} padha, {total} mein se."],
    },
    "local_only": {  # sending files to the AI is off (or declined): read out what local reading found
        PROFESSIONAL: ["Without sending it to the AI I can only read out its text: {text}"],
        FRIEND: ["AI ko bheje bina main bas iska text padh sak{ta} hoon: {text}"],
    },
    "ocr_fallback": {  # the vision model couldn't answer: Windows OCR read the text instead
        PROFESSIONAL: ["The AI couldn't look at it right now, but I read the text myself: {text}"],
        FRIEND: ["AI abhi busy hai, par maine khud padha: {text}"],
    },
    "local_only_empty": {
        PROFESSIONAL: ["Without sending it to the AI, I couldn't read any text in it on my own."],
        FRIEND: ["AI ko bheje bina isme se koi text nahi mila yaar."],
    },
    "file_gone": {
        PROFESSIONAL: ["That file isn't here any more. Please upload it again."],
        FRIEND: ["Wo file ab nahi hai yaar, ek baar phir upload kar de."],
    },
    "file_unreadable": {
        PROFESSIONAL: ["I couldn't read that file. It may be damaged or protected with a password."],
        FRIEND: ["Ye file nahi khuli yaar. Shayad kharab hai ya password lock hai."],
    },
    "ai_trouble": {  # 5xx
        PROFESSIONAL: ["The AI service is having problems right now. Please try again in a bit."],
        FRIEND: ["AI service mein abhi kuch gadbad hai yaar. Thodi der mein try karein?",
                 "Server ka mood off hai abhi. Ek minute baad poochna?", "Abhi AI side pe problem hai, thoda ruk ke try kar"],
    },
    "no_reply": {
        PROFESSIONAL: ["I'm not sure what to say to that."],
        FRIEND: ["Hmm, iska jawab nahi soojh raha yaar. Thoda aur bata?", "Pakka nahi pata yaar. Thoda aur detail de?",
                 "Ispe kuch nahi soojha. Doosre tareeke se pooch na?"],
    },
    "cant_do": {  # an action Jarvis has no skill for, when the AI didn't word it itself
        PROFESSIONAL: ["I can't do that yet. Shall I {alternative} instead?"],
        FRIEND: ["Ye toh abhi nahi kar sak{ta} yaar, par {alternative}, chalega?",
                 "Yeh abhi mere bas ka nahi hai. {alternative} kar doon?",
                 "Ye wala abhi nahi aata mujhe. Par {alternative}, bol toh kar dun{ga}"],
    },
    "offer_google": {  # added when the AI said "can't do" without offering anything
        PROFESSIONAL: ["Shall I look it up on Google instead?"],
        FRIEND: ["Google pe khol doon?", "Chahe toh Google pe dhoondh dun{ga}, bol?", "Google pe dekh lein?"],
    },
    "backup_switch": {
        PROFESSIONAL: ["Switching to my backup brain."],
        FRIEND: ["Backup dimaag se pooch{ta} hoon.", "Ek sec, backup AI laga{ta} hoon.", "Backup brain on!"],
    },
    "crisis": {  # someone says they want to die or hurt themselves: always this, never a joke, no AI needed
        PROFESSIONAL: ["I'm really sorry you're feeling this way, and I'm glad you told me. You don't have to go "
                       "through this alone. Please call Tele-MANAS on 14416, it's free and open 24 hours, or 112 if "
                       "you're in danger right now. Is there someone you trust you can talk to or be with right now?"],
        FRIEND: ["{name}, main sun rah{a} hoon, aur mujhe bahut fikar ho rahi hai. Tu akel{u_a} nahi hai is mein. Abhi "
                 "Tele-MANAS ko call kar, 14416, free hai aur 24 ghante khula hai; aur agar abhi khatra hai toh 112. "
                 "Koi hai jis pe tu bharosa kar{u_ta} hai, jisse abhi baat kar sake?",
                 "Yaar, yeh sunke mujhe tera bahut khayal aa raha hai. Please abhi Tele-MANAS pe baat kar, 14416, free "
                 "aur 24 ghante. Khatra ho toh 112. Kisi apne ko bhi abhi phone kar le, main yahin hoon. Bata, abhi tu "
                 "kahan hai?"],
    },
    # ---------------------------------------------------------------- roasts (jarvis/roast.py decides when)
    # Said after the answer of a fixed skill. Roasts are off in professional mode, so the PROFESSIONAL lists here are
    # the English friend's lines. Only the situation, never the person: no looks, family, health, money, religion,
    # studies or work.
    "roast_repeat": {
        PROFESSIONAL: ["That's the {nth} time you've asked me {what} today, by the way.",
                       "Asking me {what} for the {nth} time today. I'm starting to think you just like my voice."],
        FRIEND: ["Waise aaj {what} ke liye yeh {nth} time hai, bas bata rah{a} hoon.",
                 "Aaj {what} ka {nth} round hai yeh. Lagta hai meri awaaz pasand hai."],
    },
    "roast_time": {
        PROFESSIONAL: ["The clock in the corner of your screen works too, but I'm happy to be your watch.",
                       "You check the time more than I check my updates."],
        FRIEND: ["Waise screen ke kone mein bhi ghadi hai, par chal, main hi teri ghadi sahi.",
                 "Itni baar time dekhna, koi plan hai jo mujhe nahi pata?"],
    },
    "roast_date": {
        PROFESSIONAL: ["Lost track of the days again? Happens to the best of us.",
                       "One of those weeks where every day feels the same, I assume."],
        FRIEND: ["Dinon ka hisaab phir kho gaya? Hota hai.", "Saare din ek jaise lag rahe hain kya aajkal?"],
    },
    "roast_weather": {
        PROFESSIONAL: ["The window was right there, but sure.", "Planning to actually step outside today? Bold."],
        FRIEND: ["Khidki se jhaank ke bhi dekh sakte the, par chal.", "Bahar jaane ka plan hai, ya bas pooch liya?"],
    },
    "roast_joke": {
        PROFESSIONAL: ["Laugh a little, it's polite.", "Don't worry, I'm keeping my day job."],
        FRIEND: ["Has le yaar, dil rakhne ke liye hi sahi.", "Haan haan, pata hai, main comedian nahi hoon."],
    },
    "roast_maths": {
        PROFESSIONAL: ["Your phone has a calculator too, but I'm flattered you asked me.",
                       "Happy to be your calculator. Again."],
        FRIEND: ["Calculator phone mein bhi hai, par chal, main hi sahi.", "Calculator ki jagah mujhe, flattered hoon."],
    },
    "roast_open": {
        PROFESSIONAL: ["Your hands were busy, I assume.", "Saved you two whole clicks. You're welcome.",
                       "Next you'll ask me to scroll for you."],
        FRIEND: ["Haath busy the shayad, koi baat nahi.", "Do click bacha diye, mention not.",
                 "Agla kaam kya, scroll bhi main karun?"],
    },
    "roast_me": {  # "roast me" without an AI key
        PROFESSIONAL: ["You asked a voice assistant to roast you. Honestly, that says it all."],
        FRIEND: ["Khud roast maanga? Bas, yahi roast hai."],
    },
    "roast_on": {
        PROFESSIONAL: ["Roasts are back on. Consider yourself warned."],
        FRIEND: ["Roast mode on. Ab bach ke rehna!"],
    },
    "roast_off": {
        PROFESSIONAL: ["Okay, no more roasts. Say roast on if you miss them."],
        FRIEND: ["Theek hai, roast band. Wapas chahiye toh 'roast on' bol dena."],
    },
    "serious_on": {
        PROFESSIONAL: ["Okay, serious mode. No roasts until you say roast on."],
        FRIEND: ["Theek hai, serious mode. 'Roast on' bolne tak koi roast nahi."],
    },
    "serious_off": {
        PROFESSIONAL: ["Okay, back to normal."],
        FRIEND: ["Chal, wapas normal."],
    },
    # ---------------------------------------------------------------- personality switch
    "mode_professional": {
        PROFESSIONAL: ["Okay, I'll keep it professional."],
        FRIEND: ["Okay, I'll keep it professional."],
    },
    "mode_friend": {
        PROFESSIONAL: ["Arre wah, dost mode wapas on! Bol kya scene hai"],
        FRIEND: ["Arre wah, dost mode wapas on! Bol kya scene hai", "Haan yaar, wapas aa gay{a}! Bata"],
    },
    "already_professional": {PROFESSIONAL: ["I'm already in professional mode."],
                             FRIEND: ["I'm already in professional mode."]},
    "already_friend": {PROFESSIONAL: ["Main toh already tera dost hoon yaar!"],
                       FRIEND: ["Main toh already tera dost hoon yaar!", "Dost hi toh hoon, aur kya chahiye?"]},
}

# AQI by category (friend mode; professional keeps the original advice text)
AQI_FRIEND = {
    "Good": ["{place} mein AQI {aqi} hai, ekdum fresh hawa! Bahar ja sak{u_ta} hai.",
             "AQI {aqi} in {place}. Hawa mast hai aaj, walk pe nikal ja!"],
    "Satisfactory": ["{place} mein AQI {aqi} hai, theek-thaak. Bahar jaana chalega.",
                     "AQI {aqi}, {place}. Thik hai, bas zyada der bahar mat rukna agar asthma hai."],
    "Moderate": ["{place} mein AQI {aqi} hai, moderate. Bachche ya asthma wale mask pehen lein.",
                 "AQI {aqi} in {place}. Itna bura nahi, par mask saath rakh lo."],
    "Poor": ["Bahar mat ja yaar, AQI {aqi} hai. Mask pehen ke hi nikalna",
             "{place} mein AQI {aqi}, poor hai. N95 pehen ke jaana, exercise ghar pe kar le."],
    "Very Poor": ["Bahar mat ja yaar, AQI {aqi} hai. Mask pehen ke hi nikalna",
                  "AQI {aqi} in {place}, bahut kharab. Khidkiyan band rakh aur N95 ke bina mat nikalna."],
    "Severe": ["AQI {aqi} hai {place} mein, severe! Ghar pe hi reh yaar, purifier chala de.",
               "Bilkul bahar mat jaana, AQI {aqi} hai. Nikalna pade toh N95 pakka."],
}

_FEELINGS = {
    "tired": r"\b(?:i'?m|i am|feeling|feel|so|very)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:tired|exhausted|sleepy|drained)\b|"
             r"\bthak (?:gayi|gaya|gai|gya)\b|\bthaki (?:hui|hu)\b|\bneend aa rahi\b",
    "bored": r"\b(?:i'?m|i am|feeling|feel|so)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?bored\b|\bbore ho (?:rahi|raha|rhi|rha)\b|"
             r"\bboring (?:lag|ho) raha\b",
    "stressed": r"\b(?:i'?m|i am|feeling|feel|so)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:stressed|anxious|tense|overwhelmed|"
                r"worried)\b|\btension (?:ho rahi|hai)\b|\bstress (?:ho raha|hai)\b",
    "sad": r"\b(?:i'?m|i am|feeling|feel)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:sad|low|down|upset|lonely)\b|\budaas\b|"
           r"\bmood (?:off|kharab)\b",
    "happy": r"\b(?:i'?m|i am|feeling|feel)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:happy|great|awesome|excited|amazing)\b|"
             r"\bbahut khush\b|\bmaza aa (?:gaya|raha)\b",
    "hungry": r"\b(?:i'?m|i am|feeling)\s+(?:so\s+|very\s+|really\s+|a bit\s+|kinda\s+)?(?:hungry|starving)\b|\bbhook?h lagi\b",
}
FEELINGS = {name: re.compile(pattern) for name, pattern in _FEELINGS.items()}


# ---------------------------------------------------------------- settings
def mode():
    """FRIEND (the Hinglish friend lines) only for a friend personality in Hinglish; otherwise the English lines."""
    return FRIEND if casual() and hinglish() else PROFESSIONAL


def set_mode(new_mode):
    global _session_mode
    _session_mode = new_mode


def is_friend():
    return mode() == FRIEND


def nickname():
    return ((config.NICKNAME or config.USER_NAME) if casual() else config.USER_NAME) or ""


def voice_is_female():
    voice = (config.TTS_VOICE if config.TTS_ENGINE == "edge" else config.VOICE_NAME) or ""
    return not any(name in voice.lower() for name in MALE_VOICES)


def user_gender():
    gender = (config.USER_GENDER or "neutral").lower()
    return "female" if gender.startswith("f") else "male" if gender.startswith("m") else "neutral"


def user_is_female():
    return user_gender() == "female"


def user_is_neutral():
    return user_gender() == "neutral"


def hinglish():
    """The fixed lines in Hinglish (spoken in Devanagari by the Hindi voice)? Follows "Hindi/Hinglish/English mein
    baat karo" (jarvis.language), then LANGUAGE."""
    from jarvis import language as reply_language

    asked = reply_language.mode()
    if asked:
        return asked in ("hindi", "hinglish")
    language = (config.LANGUAGE or "english").lower()
    if language == "auto":  # follow the user's latest message (profile.note_language)
        from jarvis import profile

        return bool(profile.detected_hinglish())
    return language.startswith("hi")


def casual():
    """The friend personality (in either language): the AI talks casually."""
    chosen = _session_mode or (config.PERSONALITY or FRIEND).lower()
    return not (chosen.startswith("pro") or chosen == "formal")


def city():
    """The user's city, from DEFAULT_LOCATION ("Rohini, Mumbai" -> "Mumbai"), or ''."""
    place = (config.DEFAULT_LOCATION or "").strip()
    if not place or place.isdigit():
        return ""
    return place.split(",")[-1].strip()


def _verb_forms():
    me, you = voice_is_female(), user_is_female()
    return {"ta": "ti" if me else "ta", "ga": "gi" if me else "ga", "a": "i" if me else "a",
            "u_a": "i" if you else "a", "u_ta": "ti" if you else "ta"}


def part_of_day(now=None):
    hour = (now or datetime.now()).hour
    return "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17 else "evening"


# ---------------------------------------------------------------- picking a line
def _pick(key, options):
    if AVOID_REPEAT and len(options) > 1 and _last.get(key) in options:
        options = [o for o in options if o != _last[key]]
    picked = choose(options)
    _last[key] = picked
    return picked


def variants(key, which=None):
    entry = PHRASES[key]
    options = entry.get(which or mode()) or entry[PROFESSIONAL]
    if user_is_neutral():  # no gendered verb about the user: the variants without {u_a}/{u_ta}, or NEUTRAL's
        plain = [o for o in options if "{u_" not in o]
        options = plain or NEUTRAL.get(key, {}).get(which or mode()) or entry[PROFESSIONAL]
    return options


_EMPTY_NAME = [(re.compile(r"\s+([,.!?])"), r"\1"), (re.compile(r",\s*([.!?])"), r"\1"),
               (re.compile(r"^\s*,\s*"), ""), (re.compile(r"\s{2,}"), " ")]


def line(key, **values):
    """A random variant of phrase `key` in the current personality, filled in."""
    template = _pick(key, variants(key))
    fields = {"name": nickname(), "assistant": config.ASSISTANT_NAME, "part_of_day": part_of_day(), **_verb_forms(),
              **values}
    text = template.format(**fields)
    if not fields["name"] and "{name}" in template:  # no name set yet: "Good morning, !" -> "Good morning!"
        for pattern, new in _EMPTY_NAME:
            text = pattern.sub(new, text)
        text = text.strip()
        text = text[:1].upper() + text[1:]
    return text


def is_line(key, text):
    """True if `text` is one of phrase `key`'s variants (in either personality)."""
    fields = {"assistant": config.ASSISTANT_NAME, "part_of_day": part_of_day(), **_verb_forms()}
    return any(text == t.format(name=name, **fields) for options in PHRASES[key].values() for t in options
               for name in {config.USER_NAME, nickname()})


def online_greeting(now=None):
    now = now or datetime.now()
    if is_friend() and (now.hour >= 22 or now.hour < 5):
        return line("online_night")
    return line("online_" + part_of_day(now))


def aqi_line(place, aqi, category_name, advice):
    """The AQI reply: the original summary and advice, or a friend's take on it."""
    if not is_friend():
        return None
    options = AQI_FRIEND.get(category_name)
    if not options:
        return None
    return _pick("aqi_" + category_name, options).format(place=place, aqi=aqi, **_verb_forms())


def feeling(text):
    """'tired', 'bored', ... if the user says how they feel, else None."""
    for name, pattern in FEELINGS.items():
        if pattern.search(text or ""):
            return name
    return None


# ---------------------------------------------------------------- other replies, friend style
_OKAY = re.compile(r"^(?:okay|ok)[,.]\s+", re.IGNORECASE)
_DONE = re.compile(r"^done\.\s*", re.IGNORECASE)
_SORRY = re.compile(r"^sorry,\s+", re.IGNORECASE)


def restyle(text):
    """Give a fixed skill reply a friend's opener ("Okay, ..." -> "Chal, ...", "Done. X" -> "Ho gaya! X").
    Professional mode, or a reply without one of those openers, is returned unchanged."""
    if not text or not is_friend():
        return text
    if _DONE.match(text):
        rest = _DONE.sub("", text, count=1)
        return line("done") + (" " + rest if rest else "")
    if _OKAY.match(text):
        rest = _OKAY.sub("", text, count=1)
        if not re.match(r"I\b|[A-Z]{2}|[A-Z][a-z]*[A-Z]", rest):  # keep "I", "AQI", "WhatsApp" as they are
            rest = rest[:1].lower() + rest[1:]
        return line("okay") + rest
    if _SORRY.match(text):
        rest = _SORRY.sub("", text, count=1)
        return line("sorry") + rest
    return text


# ---------------------------------------------------------------- the AI's style
def _who():
    return nickname() or "the user"


def grammar_rule():
    """How Hindi verbs agree, for the AI: Jarvis's own gender and the user's."""
    me = "male" if not voice_is_female() else "female"
    mine = ("'main kar dunga', 'main aa gaya', 'samajh gaya', 'bata dunga'" if me == "male"
            else "'main kar dungi', 'main aa gayi', 'samajh gayi', 'bata dungi'")
    rule = f"Hindi grammar: you are {me}, so use {me} verb forms for yourself ({mine}); "
    if user_is_neutral():
        return rule + (f"{_who()} prefers gender-neutral address: never use gendered verb forms about them; rephrase "
                       "instead ('sab theek?', 'thakan ho rahi hai?', 'khana ho gaya?'). ")
    you = user_gender()
    yours = ("'tu kaisi hai?', 'thak gayi kya?', 'tune khana kha liya?', 'aa gayi!'" if you == "female"
             else "'tu kaisa hai?', 'thak gaya kya?', 'tune khana kha liya?', 'aa gaya!'")
    return rule + (f"{_who()} is {you}, so address {'her' if you == 'female' else 'him'} with {you} forms "
                   f"({yours}). ")


def _address():
    """'tu kaisi hai' / 'tu kaisa hai' / neutral, for the short routing prompt."""
    return {"female": "tu kaisi hai", "male": "tu kaisa hai"}.get(user_gender(), "neutral, e.g. 'sab theek?'")


def address_rule():
    """Which "you" to use, for the AI: one form per reply (grammar.fix_address mends a mix)."""
    from jarvis import grammar

    form = grammar.address_form()
    return f"Address {_who()} as '{form}' throughout; never mix tu, tum and aap in one reply. "


GOOD_FRIEND = (
    "Be a good friend: caring and casual, but your advice must be correct and safe. "
    "Sleep: never suggest chai, coffee or anything with caffeine at night; suggest putting the phone away, dim "
    "lights, a warm non-caffeinated drink like haldi doodh, slow breathing, a calm playlist. "
    "Health: never suggest anything risky (no medicine doses, no mixing medicines, no unproven remedies). For pain, "
    "fever, chest pain, breathing problems, or symptoms lasting days, casually tell them to see a doctor. "
    "Low mood: if the user sounds really low or says something worrying, no jokes in that moment: respond with care, "
    "ask how they're doing, suggest talking to someone they trust, and if it sounds serious share the free "
    "Tele-MANAS helpline, 14416. "
    "Money and legal: give a useful answer, plus 'CA/lawyer se confirm kar lena' when it matters. "
)
GOOD_FRIEND_BRIEF = ("Safe advice: no caffeine for sleep; doctor for pain, fever, chest or breathing trouble; really "
                     "low: care, no jokes, Tele-MANAS 14416 if serious; money/legal: 'CA/lawyer se confirm kar lena'. ")

def ai_style(brief=False):
    """Added to the AI's system prompts. brief: the short version for the routing call, which is sent with the whole
    tool list on every command (Groq's free tier allows 7,000 input tokens a minute)."""
    from jarvis import language

    if not casual():
        return ("Tone: polite, clear and professional, like a capable personal assistant. " + language.ai_rule(brief)
                + (GOOD_FRIEND_BRIEF if brief else GOOD_FRIEND.replace("Be a good friend: caring and casual, but",
                                                                        "Be caring, and")))
    friend_of = f"{_who()}'s close friend" + (f" from {city()}" if city() else "")
    if brief:
        me = "female" if voice_is_female() else "male"
        return (f"{friend_of}: casual, warm, 1-3 sentences, real opinions with reasons; "
                + language.ai_rule(brief=True) +
                f"You're {me} ({'main kar dunga' if me == 'male' else 'main kar dungi'}); {_who()}: {_address()}. "
                + GOOD_FRIEND_BRIEF + "Unsure? Say so ('Pakka nahi pata yaar'); never make up facts. ")
    from jarvis import personality  # who Jarvis is, the answer-first and roast rules, how he talks: one editable file

    return (
        personality.text() + " "
        + language.ai_rule() +
        "In Hinglish, talk the way Indian friends do (arre, yaar, chal, haan bata, sahi hai) without overdoing the "
        "slang; in English, keep the same casual, warm tone in plain English. "
        + grammar_rule() + address_rule() +
        "Opinions ('tu kya sochta hai?'): give a real take with your reasons, don't dodge; on serious topics stay "
        "honest and balanced. Advice: practical, no lectures. "
        + GOOD_FRIEND
    )


# ---------------------------------------------------------------- late at night
LATE_FROM, LATE_TO = 1, 5   # after 1 am, before 5 am
LATE_EVERY = 45 * 60        # at most once every 45 minutes
LATE_CHANCE = 0.35


def late_night_nudge(state, now=None, chance=None):
    """Sometimes, after 1 am, a gentle 'go to sleep'. Returns the line or None."""
    import time

    now = now or datetime.now()
    if not (LATE_FROM <= now.hour < LATE_TO):
        return None
    last = state.get("late_nudge_at", 0)
    if time.time() - last < LATE_EVERY:
        return None
    if random.random() >= (LATE_CHANCE if chance is None else chance):
        return None
    state["late_nudge_at"] = time.time()
    return line("late_night", time=f"{now.hour % 12 or 12}")
