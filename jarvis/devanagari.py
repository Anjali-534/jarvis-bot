"""Hindi for the ear: Hinglish in Roman letters -> Devanagari, which script a sentence is mostly in, and the speech plan
(which voice says which sentence).

Microsoft's Hindi voice (hi-IN-MadhurNeural) reads Devanagari properly; given Roman letters, and the English voice
always, Hindi comes out with an English accent. So every mostly-Hindi sentence is spoken from Devanagari by the
Hindi voice, and every mostly-English one by the English voice (one voice per sentence, never mid-sentence).

    to_devanagari("Theek hai, file save kar di")  -> "ठीक है, file save कर दी"
    is_hindi("Paise nahi hain toh koi baat nahi") -> True
    plan("Okay, switched to Hindi. Ab Hindi mein baat karta hoon.")
        -> [Part("Okay, switched to Hindi.", "en"), Part("अब हिंदी में बात करता हूँ।"-ish, "hi")]

Conversion: a dictionary of common Hinglish words first (it knows ठीक is retroflex, which Roman spelling can't say);
English words stay in Latin letters (Madhur reads "phone", "file", "meeting" well); anything else that looks Hindi
goes through simple spelling rules. Words that are both ("main", "to", "is", "do") follow their neighbours.
"""
import re
import unicodedata

DEVANAGARI = re.compile(r"[ऀ-ॣॱ-ॿ]")
_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]+(?:'[A-Za-z]+)?(?![A-Za-z0-9])")  # "N95", "PM2.5" stay whole
_DEV_WORD = re.compile(r"[ऀ-ॣॱ-ॿ]+")

# ---------------------------------------------------------------- the dictionary: Devanagari <- Roman spellings
_HINDI_TABLE = """
मैं main mai | मैंने maine | मुझे mujhe muje | मुझको mujhko | मुझसे mujhse | मेरा mera | मेरी meri | मेरे mere
हम hum hm | हमें hamein hume humein hame | हमारा hamara humara | हमारी hamari humari | हमारे hamare humare
तू tu too | तूने tune | तुझे tujhe tuje | तुझको tujhko | तुझसे tujhse | तेरा tera | तेरी teri | तेरे tere
तुम tum | तुमने tumne | तुम्हें tumhe tumhein tumhen | तुमको tumko | तुमसे tumse | तुम्हारा tumhara | तुम्हारी tumhari
तुम्हारे tumhare | आप aap | आपने aapne | आपको aapko apko | आपसे aapse | आपका aapka apka | आपकी aapki apki | आपके aapke apke
वो wo woh vo voh | वह vah | ये ye | यह yeh yah | उस us | उसे use | उसको usko | उसने usne | उसका uska | उसकी uski
उसके uske | उनका unka | उनकी unki | उनके unke | उन्हें unhe unhen unhein | उनको unko | उन्होंने unhone unhonne
इसे ise | इसको isko | इसका iska | इसकी iski | इसके iske | इसमें isme ismein | इसलिए isliye | इसी isi | उसी usi
इस is | इसपे ispe | उसपे uspe | अपना apna | अपनी apni | अपने apne | खुद khud | सब sab | सबको sabko | सबका sabka
सबकी sabki | कोई koi | किसी kisi | कुछ kuch kuchh | कौन kaun | कौनसा kaunsa | कौनसी kaunsi | किस kis | किसको kisko
किसने kisne | जो jo | जिस jis | जिसे jise | जिसका jiska | जिसकी jiski | जिसके jiske | जिसमें jisme | जिससे jisse
का ka | की ki | के ke | को ko | से se | में mein me | पे pe | पर par pr | तक tak | ने ne | लिए liye | साथ saath sath
बिना bina | वाला wala waala | वाली wali waali | वाले wale waale | तो toh to | भी bhi | ही hi | ना na | नहीं nahi nahin nhi
मत mat | हाँ haan haa | जी ji | और aur | या ya | लेकिन lekin | मगर magar | क्योंकि kyunki kyuki kyonki | अगर agar
तब tab | जब jab | फिर phir fir | अब ab | अभी abhi | कभी kabhi | सभी sabhi | सिर्फ़ sirf | बस bas | बहुत bahut bohot bahot
थोड़ा thoda | थोड़ी thodi | थोड़े thode | ज़्यादा zyada jyada zyaada | कम kam | ज़रा zara | ज़रूर zaroor jaroor zarur
ज़रूरी zaroori jaruri zaruri | शायद shayad | पक्का pakka | सच sach | सच्ची sachchi | बिल्कुल bilkul | एकदम ekdam
वैसे waise vaise | ऐसे aise | ऐसा aisa | ऐसी aisi | जैसे jaise | जैसा jaisa | जैसी jaisi | कैसे kaise | कैसा kaisa
कैसी kaisi | क्या kya kia | क्यों kyun kyu kyon kyo | कब kab | कहाँ kahan | कहीं kahin | यहाँ yahan yaha | यहीं yahin
वहाँ wahan waha vahan | वहीं wahin | इधर idhar | उधर udhar | किधर kidhar | कितना kitna | कितनी kitni | कितने kitne
इतना itna | इतनी itni | इतने itne | जितना jitna | जितनी jitni | आज aaj | कल kal | परसों parson parso | सुबह subah
शाम shaam sham | रात raat | दिन din | दिनों dinon | दोपहर dopahar | हफ़्ते hafte | हफ़्ता hafta | महीना mahina | साल saal
घंटे ghante | घंटा ghanta | पहले pehle pahle | बाद baad | जल्दी jaldi | देर der | धीरे dheere dhire | आराम aaram araam
ऊपर upar | नीचे neeche niche | अंदर andar | बाहर bahar baahar | पास paas | दूर dur | सामने saamne samne | पीछे peeche piche
आगे aage | बीच beech | तरफ़ taraf | जगह jagah | हर har | रोज़ roz | रोज roj | दोबारा dobara | फिर से
है hai | हैं hain | हूँ hoon hun hu | हो ho | था tha | थी thi | थे the | होगा hoga | होगी hogi | होंगे honge | होंगी hongi
हुआ hua | हुई hui | हुए hue | होता hota | होती hoti | होते hote | होना hona | होने hone | रहा raha | रही rahi | रहे rahe
रह reh rah | रहना rehna rahna | रहो raho | रहेगा rahega | रहेगी rahegi | रहेंगे rahenge | रहता rehta rahta | रहती rehti rahti
रहते rehte rahte | रहूँगा rahunga | गया gaya | गयी gayi | गई gai | गए gaye | आया aaya aya | आयी aayi ayi | आई aai
आए aaye aye | आ aa | आओ aao | आना aana | आता aata | आती aati | आते aate | आएँगे aayenge | आऊँ aaun
जा ja jaa | जाओ jao | जाना jaana jana | जाता jaata jata | जाती jaati jati | जाते jaate jate | जाएगा jayega jaayega
जाएगी jayegi jaayegi | जाएँगे jayenge jaayenge | जाऊँ jaaun jaun | जाऊँगा jaunga | जाने jaane | जाए jaye jaaye
कर kar kr | करो karo kro | करना karna krna | करने karne | करनी karni | करता karta | करती karti | करते karte | करके karke
करूँ karun karoon | करूँगा karunga | करूँगी karungi | करेगा karega | करेगी karegi | करेंगे karenge | करोगे karoge
करोगी karogi | किया kiya | कीजिए kijiye | करें karein | करिए kariye | कराऊँ karaun | दे de | दो do | देना dena | दिया diya
दी di | दिए diye | दूँ doon dun | दूँगा dunga doonga | दूँगी dungi | देगा dega | देगी degi | देंगे denge | देता deta
देती deti | देते dete | दीजिए dijiye | ले le | लो lo | लेना lena | लेने lene | लिया liya | ली li | लूँ loon lun
लूँगा lunga | लूँगी lungi | लेगा lega | लेगी legi | लेंगे lenge | लेता leta | लेती leti | लेते lete | लें lein
सकता sakta | सकती sakti | सकते sakte | सकूँ sakun | सका saka | सकी saki | सके sake | सक sak | पाया paya | पायी payi
पाए paye | पाऊँगा paunga | पाऊँगी paungi | पता pata | बता bata | बताओ batao | बताना batana | बताया bataya | बताई batayi
बताऊँगा bataunga | बोल bol | बोलो bolo | बोलना bolna | बोला bola | बोली boli | बोलूँ bolun | बोलते bolte | कहा kaha
कही kahi | कहो kaho | कहना kehna kahna | कहूँ kahun | सुन sun | सुनो suno | सुना suna | सुनाऊँ sunaun | सुनाई sunai
सुनके sunke | देख dekh | देखो dekho | देखा dekha | देखना dekhna | देखता dekhta | देखते dekhte | दिख dikh | दिखा dikha
दिखाओ dikhao | दिखेगा dikhega | दिखाता dikhata | दिखाई dikhai | लग lag | लगा laga | लगी lagi | लगता lagta | लगती lagti
लगते lagte | लगे lage | लगाओ lagao | लगाऊँ lagaun | लगाया lagaya | लगेंगे lagenge | चल chal | चलो chalo | चला chala
चली chali | चलेगा chalega | चलते chalte | चलती chalti | चाहिए chahiye chahie | चाहता chahta | चाहती chahti | चाहते chahte
चाहो chaho | चाहे chahe | मिल mil | मिला mila | मिली mili | मिले mile | मिलेगा milega | मिलते milte | मिलता milta
मिलती milti | खा kha khaa | खाओ khao | खाना khana khaana | खाया khaya | खा लो | पी pi pee | पियो piyo | पीना peena
पीएगी piyegi | सोना sona | सोया soya | सो so | सोच soch | सोचो socho | सोचा socha | सोचता sochta | समझ samajh samjh
समझा samjha | समझो samjho | समझाओ samjhao | रख rakh | रखो rakho | रखा rakha | रखी rakhi | रखना rakhna | रखने rakhne
आएगा aayega | आएँगी aayengi | बोलोगे bologe | बोलूँगा bolunga | लगेगा lagega | मिटाने mitaane | नकल nakal naqal
पढ़ोगी padhogi | रोकने rokne | भेज bhej
भेजो bhejo | भेजा bheja | भेजूँ bhejun | भेजे bheje | जोड़ jod | खोल khol | खोलो kholo | खोलूँ kholun | खोला khola | खोली kholi | खोलते kholte
खोलती kholti | खोलता kholta | खुल khul | खुला khula | खुली khuli | खुलेगा khulega | बंद band | छोड़ chhod chod
छोड़ो chhodo chodo | छेड़ा chheda | ढूँढ dhoondh dhundh | ढूँढो dhundo dhoondho | लिख likh | लिखो likho | लिखा likha
लिखी likhi | लिखने likhne | पढ़ padh | पढ़ो padho | पढ़ा padha | बना bana | बनाओ banao | बनाया banaya | बनाता banata
बनी bani | बने bane | बन ban | बैठ baith | उठ uth | उठो utho | उठा utha | उठाना uthana | रुक ruk | रुको ruko | रुका ruka
रोका roka | मिटा mita | मिटाया mitaya | मिटाना mitana | मिटाओ mitao | हटा hata | हटाओ hatao | हटाया hataya | लौट laut
पहुँच pahunch | निकल nikal | निकाल nikaal | निकालो nikalo | निकलना nikalna | जाग jaag | जागना jaagna | भूल bhool bhul
भूला bhoola | याद yaad | ध्यान dhyan dhyaan | मदद madad | कोशिश koshish | काम kaam | बात baat | बातें baatein
पूछ pooch puch | पूछो poocho | पूछना poochna | पूछूँ poochun | जवाब jawab | सवाल sawal sawaal | ख़्याल khayal khayaal
बदला badla | बदल badal | बदलो badlo | डाल daal | डाला daala dala | डालो daalo | डालता daalta | डालूँ daalun | पकड़ pakad
पकड़ता pakadta | दबा daba | दबाओ dabao | दबाता dabata | खींचो khicho | भरो bharo | चुका chuka | पड़ेगा padega | पड़े pade
ठीक theek thik | अच्छा accha acha achha achchha | अच्छी acchi achhi achi | अच्छे acche achhe ache | बढ़िया badhiya
सही sahi | ग़लत galat | मस्त mast | बुरा bura | बड़ा bada | बड़ी badi | बड़े bade | छोटा chhota chota | छोटी chhoti choti
नया naya | नयी nayi | पुराना purana | ख़ाली khaali khali | पूरा poora pura | पूरी poori puri | आधा aadha | सारा saara sara
सारी saari | सारे saare | अकेला akela | अकेली akeli | अकेले akele | ख़ुश khush | उदास udaas udas | परेशान pareshan
नाराज़ naraz naaraz | थक thak | थका thaka | थकी thaki | थके thake | भूख bhookh bhukh bhook | प्यास pyaas pyas | नींद neend
दर्द dard | डर dar | चिंता chinta | फ़िक्र fikar fikr | दिल dil | मन mann | दिमाग़ dimaag dimag | जान jaan | ज़िंदगी zindagi
दोस्त dost | यार yaar yar | भाई bhai | भैया bhaiya | बहन behen | दीदी didi | माँ maa | मम्मी mummy | पापा papa | घर ghar
पानी paani pani | चाय chai | दूध doodh | हल्दी haldi | चावल chawal | दाल dal | रोटी roti | सब्ज़ी sabzi | मसाला masala
ज़हर zehar jahar zahar | दवा dawa | दवाई dawai | पैसे paise | पैसा paisa | जुगाड़ jugaad jugad | मौसम mausam
बारिश baarish barish | ठंड thand | गर्मी garmi | हवा hawa | धूप dhoop | गाना gaana gana | गाने gaane gane
आवाज़ awaaz aawaz awaz | नाम naam | ख़बर khabar | ख़बरें khabrein | मज़ा maza mazaa | मज़ेदार mazedar | शुक्रिया shukriya
धन्यवाद dhanyavaad | माफ़ maaf | माफ़ी maafi | अरे arre are | ओए oye | वाह wah waah | उफ़ uff | शाबाश shabash
ख़ास khaas khas | आसान aasaan asaan | मुश्किल mushkil | लंबा lamba | लंबी lambi | सीधा seedha sidha | सीधे seedhe
सीख seekh | सीखा seekha | सीखे seekhe | सीखूँगा seekhunga | सिखाओ sikhao | जानकारी jaankari | ज़रूरत zaroorat jarurat
तरीक़ा tarika tareeka | तरीक़े tareeke | वजह wajah | मतलब matlab | हिसाब hisaab hisab | कहानी kahani | मज़ाक mazaak mazak
चुटकुला chutkula | ग़लती galti | गड़बड़ gadbad garbar | ख़त्म khatam khatm | शुरू shuru | पहला pehla | पहली pehli
दूसरा doosra dusra | दूसरी doosri dusri | दूसरे doosre dusre | आख़िरी aakhri akhri aakhiri | अगला agla | अगली agli
अगले agle | पिछला pichhla | पिछली pichhli | पिछले pichhle | एक ek | तीन teen | चार chaar | पाँच paanch | छह chhe | सात saat
आठ aath | नौ nau | दस das | सौ sau | हज़ार hazaar | लाख lakh | बार baar | बजे baje | बज baj | बजा baja | बजेगा bajega
बाक़ी baaki baki | लोग log | लोगों logon | लड़का ladka | लड़की ladki | बच्चा baccha | बच्चे bacche | दुनिया duniya
देश desh | शहर shehar | गाड़ी gaadi gadi | रास्ता raasta rasta | सड़क sadak | दुकान dukaan dukan | कमरा kamra
खिड़की khidki | खिड़कियाँ khidkiyan | रोशनी roshni | साँस saans | आँख aankh | आँखें aankhein | हाथ haath | पेट pet
सर्दी sardi | बुख़ार bukhar | खाँसी khansi | साफ़ saaf | गंदा ganda | पूजा pooja | हँसी hansi | गुस्सा gussa | प्यार pyaar pyar
सपना sapna | हिम्मत himmat | भरोसा bharosa | इंतज़ार intezaar intezar | अंदाज़े andaaze | अंदाज़ा andaaza | ख़तरा khatra
तबीयत tabiyat tabiyet | सेहत sehat | हल्का halka | भारी bhaari bhari | गहरी gehri | हिंदी hindi | अंग्रेज़ी angrezi
हिंग्लिश hinglish | सलाह salah salaah | नसीहत nasihat naseehat | शक shak | सुरक्षित surakshit | जल्द jald | मुँह munh
चीज़ cheez chiz | चीज़ें cheezein | बहाना bahana | सोने sone | उठने uthne | पड़ा pada | पड़ी padi | जानता janta jaanta
जानती janti jaanti | जानते jaante jante | पाता pata | पहन pehen | पहनो pehno | चाहिये chahiye | शब्द shabd | शब्दों shabdon
भाव bhav | भेजना bhejna | सीखना seekhna | मिटा mita | बढ़ाओ badhao | बढ़ा badha | घटाओ ghatao | आवाज़ awaaz | ज़ोर zor
रुकिए rukiye | सुनिए suniye | बताइए bataiye | देखिए dekhiye | चलिए chaliye | बोलिए boliye | हुज़ूर huzoor | हाज़िर hazir
बुला bula | देते dete | उफ़्फ़ uff | ओह oh | अटक atak | अटका atka | ख़ैर khair | बेकार bekaar bekar | बेचारा bechara
बहार — | भला bhala | फ़िलहाल filhaal filhal | तुरंत turant | सीधी seedhi | ध्यान — | सावधान savdhaan | मिनटों minton
यही yahi yehi | वही wahi wohi | सा sa | सी si | उसमें usme usmein | खाने khane khaane | वापस wapas waapas | दिला dila
दिलाना dilana | रहने rehne rahne | चालू chalu chaalu | अजीब ajeeb ajib | एकदम ekdum | बारे baare bare | लायक layak laayak
वैसा waisa vaisa | वैसी waisi | सबसे sabse | लगभग lagbhag | बदलूँ badlun | ताकि taaki taki | माँगे maange mange | चुप chup
बोलके bolke | बोलकर bolkar | उड़ा uda | उड़ा दूँ — | भूलना bhoolna bhulna | हाल haal hal | रखूँ rakhun | सूझ soojh sujh
सूझा soojha sujha | ठाक thaak | रुकना rukna | ख़राब kharab kharaab | बच्चे bachche | पा pa | गिन gin | गिनो gino | शर्मा sharma
उठा — | ज़हरीला zehreela | चिल्ला chilla | मानो maano | मानना maanna | माना maana | मान maan | लाओ lao | लाया laya | लाना lana
कहते kehte kahte | कहती kehti kahti | बोलता bolta | बोलती bolti | सुनता sunta | सुनती sunti | सोचती sochti | समझती samajhti
समझता samajhta | सकोगे sakoge | सकोगी sakogi | पाओगे paoge | आपस aapas | वरना warna varna | जबकि jabki | तभी tabhi
कभी-कभी — | यानी yaani yani | मानलो maanlo | असल asal | असली asli | सचमुच sachmuch | बेहतर behtar | ज़रिए zariye
ख़ुद — | पहचान pehchaan pehchan | आदत aadat | आदतें aadatein | सुझाव sujhav sujhaav | तैयार taiyaar taiyar | शांत shaant shant
थोड़ासा — | बहुत-बहुत — | मुबारक mubarak | जन्मदिन janamdin | ख़ुशी khushi | दुख dukh | दुखी dukhi | रोज़ाना rozana | होगे hoge
होगी — | देखेंगे dekhenge | करेंगी karengi | चलें chalein | चलूँ chalun | मिलूँ milun | बैठो baitho | बैठा baitha | सोजा soja
सो जा — | उठ जा — | खाया-पिया — | पिया piya | पीया — | पीता peeta | पीती peeti | खाता khaata khata | खाती khaati khati
रखूँगा rakhunga | रखता rakhta | रखती rakhti | भूलता bhoolta | पूछता poochta | लगाता lagata | बाहर — | बैठना baithna | बैठे baithe | बैठी baithi | बैठा baitha | बैठकर baithkar | उठना uthna | उठे uthe | उठी uthi | उठा utha | उठकर uthkar | मीठा meetha mitha | झूठ jhooth jhoot | किताब kitaab kitab | पत्थर patthar pathar | पीठ peeth | घबरा ghabra ghabhra | घबराओ ghabrao | घबराना ghabrana | घबराहट ghabrahat | घूम ghoom | घूमने ghoomne | घूमना ghoomna | टहल tahal | पैदल paidal | ज़मीन zameen | आसमान aasmaan | पेड़ ped | आयेगी aayegi | बढ़ते badhte | बताऊँ bataun batau | बूँदों boondon | चादर chaadar chadar | चंदा chanda | छेड़ो chhedo chedo | छुपी chhupi chupi | चुपके chupke | ढंग dhang | धीमी dheemi | गाते gaate gate | घेरे ghere | हल्की halki | जागा jaaga | काफ़ी kaafi kafi | ख़ामोश khaamosh khamosh | ख़ुशियाँ khushiyan khushiyaan | मीठी meethi | मिलेंगे milenge | प्यारा pyaara pyara | रातें raatein raaten | रोशन roshan | रुकी ruki | सँभालें sambhalein | ताना taana | तारों taaron | तरह tarah | थामे thaame | यादें yaadein yaaden
आजकल aajkal | बच bach | बचा bacha | बोलने bolne | घड़ी ghadi | झाँक jhaank | खो kho | कोने kone | माँगा maanga | पसंद pasand
"""

# English words that stay in Latin letters (Madhur reads them as English inside a Hindi sentence)
_ENGLISH_WORDS = """
a an the i you he she it we they me my mine your yours his her hers its our ours their theirs this that these those
am is are was were be been being have has had having do does did doing done will would shall should can could may
might must ok okay yes no not and or but if then than so because while when where what which who whom whose why how
all any some every each both few more most less many much other another same such only just also very really too
quite again already still yet ever never always often sometimes here there now today tomorrow yesterday tonight
to of in on at by for with about from into onto over under up down out off through after before between during
without within against around near next last first second third new old good bad great nice fine best better
worse big small long short high low hot cold fast slow early late right wrong true false easy hard free busy ready
sure sorry please thanks thank welcome hello hi hey bye goodbye wow oh oops hmm yeah yep nope cool awesome amazing
aww haha hahaha feel genius pressure respond perfect done sorted got get gets getting give gives gave make makes made take takes took go goes went gone come
comes came see sees saw seen look looks looked find found keep kept let lets put say says said tell tells told ask
asks asked know knows knew think thinks thought want wants wanted need needs needed like likes liked love try
tried use used using call calls called open opens opened close closes closed send sends sent play plays played
stop stops stopped start starts started check checked search searched save saved delete deleted set turn turned
switch switched show showed shown read write wrote type typed click clicked copy copied paste pasted move moved
remove removed add added change changed update updated install installed uninstall restart shutdown shut lock
unlock mute unmute pause resume skip repeat cancel cancelled confirm remind reminded share shared connect connected
disconnect download downloaded upload loading load reload refresh run running works work worked working fix fixed
phone mobile file files folder folders meeting meetings app apps laptop computer pc screen window windows tab tabs
message messages msg number numbers contact contacts email emails mail internet online offline wifi bluetooth
battery charging charger volume brightness music song songs video videos movie photo photos picture camera alarm
alarms timer timers reminder reminders note notes chat chats ai bot google whatsapp youtube chrome edge spotify
gmail github linkedin instagram telegram zoom teams excel word powerpoint notepad calculator settings setting
system status update updates version password passwords otp otps code project projects website link page browser
keyboard mouse button buttons mic microphone speaker speakers headphones airpods voice mode dark light theme
desktop downloads documents document resume pdf data backup cloud account login sign signin logout app's
morning afternoon evening night day days week weeks month months year years hour hours minute minutes second
seconds time date birthday anniversary monday tuesday wednesday thursday friday saturday sunday january february
march april may june july august september october november december weekend weekday holiday
office school college class exam exams test tests homework assignment job interview boss team client
doctor hospital medicine emergency police ambulance helpline tele manas
coffee tea pizza burger maggi chocolate cake water lunch dinner breakfast snack order delivery
weather temperature aqi rain umbrella mask pollution news cricket match score scores price prices
special seasoning recipe plan plans idea ideas problem problems issue issues tension stress mood scene party
sleep tired bored boring happy sad angry upset nervous excited sick fever pain headache exercise gym walk diet
jarvis siri alexa assistant friend friends family mom dad sister brother sir madam
english hindi hinglish default wake grid startup sec payment undo replace text enter banking element model recycle
bin dialog edit taskbar device winget secret box logs care net service ding chill safe break joke professional
asthma terminal ui automation key release address bar combination allow digit transcript explorer select
characters learning writing wallpaper speed pair disk report personal attach one line control notifications
locked draft permission mention noted manager remember heads clear bore hug hang hit full side brain fresh
moderate poor severe purifier help web digital miss click double single scroll zoom left right top bottom front
back middle mute unmute focus mode modes beep sound audio mic's otp's n95 pm2 aqi's lofi beat beats chat's
point points list item items option options question questions answer answers reply replies topic detail details
step steps task tasks routine routines habit habits memory memories journal style quota limit server error
network signal internet's minute's track playlist album artist podcast channel subscribe
yes no maybe okay fine done fun funny serious honest simple simply exactly basically actually literally
seriously anyway anytime somewhere something someone everything everyone nothing nobody anything anyone
normal roast round
engine mb parrot sample samples train verify
""".split()

# Spelled the same in both: the neighbours decide (see _resolve)
_AMBIGUOUS_EXTRA = {"main", "to", "is", "me", "the", "do", "so", "use", "par", "ban", "jab", "mat", "log", "us", "hum",
                    "sun", "tab", "hi", "are", "pet", "hindi", "fir", "mile", "sake"}
# English grammar words: a sentence built on these is English even with Hindi words in it; one with none is a Hindi
# sentence with English nouns in it ("AI ka quota full ho gaya")
_ENGLISH_FUNCTION = set("""a an the is are was were be been am will would can could should shall do does did i you he
she it we they this that these those of to in on at for with from by and or but if then than not my your our their its
me him her them what which who when where why how there here have has had i'm i'll i've i'd you're it's that's don't
can't won't didn't isn't""".split())


def _build():
    table, seen = {}, set()
    for chunk in _HINDI_TABLE.replace("\n", " | ").split("|"):
        parts = chunk.split()
        if len(parts) < 2 or parts[1] == "—" or not DEVANAGARI.search(parts[0]):
            continue
        dev = parts[0]
        for roman in parts[1:]:
            if DEVANAGARI.search(roman) or roman == "—":
                continue  # "खा लो": phrases are written as their words
            if roman not in seen:
                table[roman] = dev
                seen.add(roman)
    return table


HINDI = _build()
ENGLISH = set(_ENGLISH_WORDS)
AMBIGUOUS = (set(HINDI) & ENGLISH) | (_AMBIGUOUS_EXTRA & set(HINDI))

# ---------------------------------------------------------------- spelling rules (words not in the dictionary)
_CONSONANTS = [("chh", "छ"), ("kh", "ख"), ("gh", "घ"), ("ch", "च"), ("jh", "झ"), ("th", "थ"), ("dh", "ध"),
               ("ph", "फ"), ("bh", "भ"), ("sh", "श"), ("k", "क"), ("g", "ग"), ("j", "ज"), ("t", "त"), ("d", "द"),
               ("n", "न"), ("p", "प"), ("b", "ब"), ("m", "म"), ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"),
               ("w", "व"), ("s", "स"), ("h", "ह"), ("f", "फ़"), ("z", "ज़"), ("q", "क़"), ("x", "क्स"), ("c", "क")]
_VOWELS = [("aa", "आ", "ा"), ("ai", "ऐ", "ै"), ("au", "औ", "ौ"), ("ee", "ई", "ी"), ("ii", "ई", "ी"),
           ("oo", "ऊ", "ू"), ("uu", "ऊ", "ू"), ("a", "अ", ""), ("i", "इ", "ि"), ("u", "उ", "ु"), ("e", "ए", "े"),
           ("o", "ओ", "ो")]
_VIRAMA, _ANUSVARA = "्", "ं"
_CLUSTER_SECOND = {"य", "र", "व"}  # "kya", "pradesh", "swad": written as a cluster
_NASAL_BEFORE = {"न": set("कखगघचछजझतथदधटठडढ"), "म": set("पफबभ")}  # "band" -> बंद, "kambal" -> कंबल


def _units(word):
    """'accha' -> [('V','a'), ('C','च्छ'), ('V','a')] (vowels as Roman keys, consonants as Devanagari)."""
    units, i = [], 0
    while i < len(word):
        if word.startswith("cchh", i) or word.startswith("cch", i):
            units.append(("C", "च्छ", True))
            i += 4 if word.startswith("cchh", i) else 3
            continue
        for roman, indep, matra in _VOWELS:
            if word.startswith(roman, i):
                units.append(("V", roman, (indep, matra)))
                i += len(roman)
                break
        else:
            for roman, dev in _CONSONANTS:
                if word.startswith(roman, i):
                    units.append(("C", dev, False))
                    i += len(roman)
                    break
            else:
                i += 1  # not a letter we know: dropped
    return units


def spell(word):
    """Spelling rules for a Roman Hindi word not in the dictionary ('kuhu' -> 'कुहू', 'dhruv' -> 'ध्रुव')."""
    w = word.lower()
    units = _units(w)
    out = []
    prev_c = None        # the consonant just written, still waiting for its vowel
    for n, unit in enumerate(units):
        kind = unit[0]
        last = n == len(units) - 1
        if kind == "C":
            dev = unit[1]
            if prev_c is not None:
                first_of_word = len(out) == 1
                nasal_next = prev_c in _NASAL_BEFORE and dev[0] in _NASAL_BEFORE[prev_c]
                if nasal_next and not first_of_word:
                    out[-1] = _ANUSVARA
                elif dev[0] in _CLUSTER_SECOND or dev == prev_c or first_of_word or unit[2]:
                    out.append(_VIRAMA)
                # otherwise the inherent vowel stays written: "matlab" -> मतलब, "karna" -> करना
            out.append(dev)
            prev_c = dev
            continue
        roman, (indep, matra) = unit[1], unit[2]
        before = units[n - 1] if n else None
        if prev_c is None and roman.startswith("a") and before and before[0] == "V" and before[1] in ("i", "ii", "ee", "e"):
            out.append("य")                  # "Sania", "Diana": a y glide, never सनिअ
            prev_c = "य"
        if last and roman == "a" and prev_c is not None:
            matra = "ा"                      # a final a is said: "riya" -> रिया, "meera" -> मीरा
        elif last and roman == "i":
            indep, matra = "ई", "ी"          # Hindi words end in a long i: "kabhi", "teri"
        elif last and roman == "u" and prev_c is not None:
            indep, matra = "ऊ", "ू"          # "kuhu", "tu"
        if prev_c is not None:
            out.append(matra)
        else:
            out.append(indep)
        prev_c = None
    text = "".join(out)
    if re.search(r"(?:ai|oo|[^aeiou]u)n$", w) and text.endswith("न"):
        text = text[:-1] + _ANUSVARA      # "karun" -> करूं, "jaun"
    return text


# ---------------------------------------------------------------- is it English, Hindi, or either?
_ENGLISH_SHAPE = re.compile(r"(?:tion|sion|ing|ness|ment|ly|ful|less|able|ible|ive|ize|ise|ism|ist|ity|ance|ence|"
                            r"ous|ght|ck|tch|ph[^aeiou]|ed|er|ers|ies|'s|'t|'re|'ll|'ve|'d|'m)$|[qx]|c(?!h)|"
                            r"^(?:wh|kn|wr)|[^aeiou]{4}")
_HINDI_SHAPE = re.compile(r"(?:unga|ungi|enge|engi|ega|egi|oge|ogi|iye|iyega|wala|wali|wale|kar|na|ne|ni|"
                          r"ta|ti|te|aa|ee|oo|ya|yi|ye|on|ein|aan)$|^(?:bh|chh|kh|gh|dh|jh)|aa|ee|oo")


def classify(word):
    """'H' Hindi, 'E' English, 'A' either (the neighbours decide), '' a number or name we can't tell."""
    w = word.lower()
    if len(w) == 1:
        return "E"  # "I", "a", "x"
    if w in AMBIGUOUS:
        return "A"
    if w in HINDI:
        return "H"
    if w in ENGLISH or w.rstrip("s") in ENGLISH:
        return "E"
    if _ENGLISH_SHAPE.search(w):
        return "E"
    if _HINDI_SHAPE.search(w):
        return "H"
    return ""


def _words(text):
    return [(m.start(), m.end(), m.group(0)) for m in _WORD.finditer(text or "")]


def _resolve(kinds):
    """Fill in the ambiguous words from their neighbours (two each side): English only if more of them are English."""
    out = list(kinds)
    for i, kind in enumerate(kinds):
        if kind != "A":
            continue
        around = [k for k in kinds[max(0, i - 2):i] + kinds[i + 1:i + 3]]
        english, hindi = around.count("E"), around.count("H") + around.count("D")
        out[i] = "E" if english > hindi else "H"
    return out


def hindi_share(text):
    """(Hindi words, English words, English grammar words) in a sentence. Devanagari words count as Hindi; a word
    spelled the same in both counts as what its neighbours are; names and numbers don't count."""
    hindi = len(_DEV_WORD.findall(text or ""))
    found = _words(text)
    kinds = [classify(word) for _, _, word in found]
    resolved = _resolve([k if k else "" for k in kinds])
    english = function = 0
    for (_, _, word), kind, before in zip(found, resolved, kinds):
        if kind == "H":
            hindi += 1
        elif kind == "E":
            english += 1
            function += word.lower() in _ENGLISH_FUNCTION
    return hindi, english, function


def is_hindi(text):
    """Is this sentence mostly Hindi (in either script)? A tie goes to Hindi, and so does a Hindi sentence with
    English nouns in it ("AI ka quota full ho gaya": no English grammar words, half its words Hindi)."""
    hindi, english, function = hindi_share(text)
    if not hindi:
        return False
    return hindi >= english or (function == 0 and hindi * 2 >= english)


def has_devanagari(text):
    return bool(DEVANAGARI.search(text or ""))


# "ki" is कि (that) after a verb or before a new clause, otherwise की (of): "kaha tha ki agar..." / "meri ki hui"
_KI_AFTER = set("hai hain tha thi the kaha kahi bola boli socha lagta lagti laga lagi pata maine chahta chahti chahte "
                "chahiye matlab bata batao bataya suna dekha ho hoon hun yaad samjha samjho dhyan rakhna "
                "rakho aisa aise taaki".split())
_KI_BEFORE = set("agar main mai tu tum aap wo woh vo ye yeh usme hum koi kuch kya jab abhi mujhe tujhe use aaj kal "
                 "ab tera teri mera meri kahin kisi kaise kab kyun sab".split())


def _word_dev(word, prev, nxt, name=False):
    """One Hindi-side word in Devanagari. name: a capitalised word we don't know (a name, a place, a brand): if it
    looks English it's written the way Hindi writes English (India -> इंडिया, never इंदिअ), else by Hindi rules."""
    from jarvis import english_dev

    w = word.lower()
    if w == "ki" and (prev in _KI_AFTER or nxt in _KI_BEFORE):
        return "कि"
    return (HINDI.get(w) or english_dev.standard(w) or (english_dev.english_name(word) if name else None)
            or spell(word))


def to_devanagari(text):
    """The Hindi words of a Hinglish sentence in Devanagari; English words, numbers and punctuation stay as they are.
    Text already in Devanagari passes through (its stray Roman Hindi words are converted too)."""
    if not text:
        return text
    found = _words(text)
    if not found:
        return text
    kinds, names = [], []
    for _, _, word in found:
        kind = classify(word)
        names.append(kind == "" and word[:1].isupper())
        if names[-1]:
            kind = "H"            # a name: "Meera", "Rohan", "India"
        kinds.append(kind or "E")
    kinds = _resolve(kinds)
    lowered = [w.lower() for _, _, w in found]
    out, last = [], 0
    for i, ((start, end, word), kind) in enumerate(zip(found, kinds)):
        out.append(text[last:start])
        if kind == "H":
            prev = lowered[i - 1] if i else ""
            nxt = lowered[i + 1] if i + 1 < len(lowered) else ""
            out.append(_word_dev(word, prev, nxt, name=names[i]))
        else:
            out.append(word)
        last = end
    out.append(text[last:])
    return "".join(out)


def _danda(sentence):
    """A Hindi sentence ends in । rather than a full stop."""
    return re.sub(r"(?<=[ऀ-ॿ])\.(?=[\"')\]]*\s*$)", "।", sentence)


# ---------------------------------------------------------------- what to say, in which voice
_SYMBOLS = re.compile(r"[✓✔✗✘☑★☆♥❤•·→←↑↓…]|[\U0001F000-\U0001FAFF]|[☀-➿]|[️‍]")
_SENTENCE_END = re.compile(r"(?<=[.!?।])[\"')\]]*\s+|\n+")
LONG_SENTENCE = 200    # characters: longer ones are split at a comma for the neural voice (fewer timeouts)


class Part:
    """One sentence to speak: the text for the voice, 'hi' or 'en', and how it came in (for the screen)."""
    __slots__ = ("text", "lang", "source")

    def __init__(self, text, lang, source=""):
        self.text, self.lang, self.source = text, lang, source or text

    def __repr__(self):
        return f"Part({self.text!r}, {self.lang!r})"

    def __eq__(self, other):
        return isinstance(other, Part) and (self.text, self.lang) == (other.text, other.lang)


def clean(text):
    """No symbols the voices can't say ('Bhej diya ✓'); None if nothing sayable is left (edge-tts sends no audio)."""
    text = _SYMBOLS.sub("", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    if not re.search(r"[A-Za-z0-9ऀ-ॣॱ-ॿ]", text):
        return None
    return text


def _split_long(sentence):
    if len(sentence) <= LONG_SENTENCE:
        return [sentence]
    pieces, current = [], ""
    for piece in re.split(r"(?<=[,;:—])\s+", sentence):
        if current and len(current) + len(piece) + 1 > LONG_SENTENCE:
            pieces.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    if current:
        pieces.append(current)
    return pieces


def sentences(text):
    out = []
    for sentence in _SENTENCE_END.split(text or ""):
        sentence = sentence.strip()
        if sentence:
            out.extend(_split_long(sentence))
    return out


_REVERSE = {}


def roman_word(word):
    """A Devanagari word in the usual Hinglish spelling: 'सकता' -> 'sakta' (the dictionary), else the rule-based
    romanizer ('ध्रुव' -> 'dhruv')."""
    from jarvis import english_dev, translit

    if not _REVERSE:
        for dev, english in english_dev.REVERSE.items():
            _REVERSE[translit.norm(dev)] = english          # इंडिया -> India, not "indiya"
        for roman, dev in HINDI.items():
            _REVERSE.setdefault(translit.norm(dev), roman)  # the first spelling listed is the usual one
    return _REVERSE.get(translit.norm(word)) or translit.romanize_word(word)


def to_roman(text):
    """Devanagari words in Roman letters (for an English voice, Roman display, or matching Roman patterns)."""
    if not has_devanagari(text):
        return text
    text = text.replace("।", ".")
    return _DEV_WORD.sub(lambda m: roman_word(m.group(0)), text)


# Sounds, not words: "Hmm...", "Mm-hmm", "Oh wow!" belong to no language, so they take the reply's voice
_SOUNDS = set("hmm hm mm mhm uh um umm uhh oh ohh ah aah wow oops huh haha hahaha".split())


def only_sounds(text):
    """Is this sentence only "hmm"-type sounds ("Hmm...", "Mm-hmm", "Hmmmm")?"""
    found = _words(text)
    return (bool(found) and not has_devanagari(text)
            and all(re.sub(r"(.)\1{2,}", r"\1\1", word.lower()) in _SOUNDS for _, _, word in found))


def plan(text, lean="en"):
    """[Part] for a reply: each sentence in Devanagari for the Hindi voice if it's mostly Hindi, else for the English
    voice (Devanagari words romanized: an English voice gives no audio for Devanagari). Unsayable bits are dropped.
    A sentence of only sounds ("Hmm...") goes with the sentence after it (else the one before), or alone `lean`: the
    reply language's voice ('hi' in Hindi or Hinglish), so a filler doesn't switch voices."""
    said_list = []
    for sentence in sentences(text):
        said = clean(sentence)
        if said is not None:
            said_list.append((said, sentence, None if only_sounds(said) else ("hi" if is_hindi(said) else "en")))
    known = [lang for _, _, lang in said_list if lang]
    parts = []
    for i, (said, sentence, lang) in enumerate(said_list):
        if lang is None:  # kept in Latin letters: both voices say "Hmm", "म्म" isn't a word
            after = [lg for _, _, lg in said_list[i + 1:] if lg]
            parts.append(Part(said, after[0] if after else (known[-1] if known else lean), sentence))
        elif lang == "hi":
            parts.append(Part(_danda(to_devanagari(said)), "hi", sentence))
        else:
            parts.append(Part(to_roman(said), "en", sentence))
    return parts


def display(text, script="devanagari"):
    """The reply as shown on screen: Hindi sentences in Devanagari (or Roman letters), the rest exactly as it was."""
    if script == "roman":
        return to_roman(text) if has_devanagari(text) else text
    out, changed = [], False
    for sentence in sentences(text):
        if is_hindi(sentence):
            new = _danda(to_devanagari(sentence))
            changed = changed or new != sentence
            out.append(new)
        else:
            out.append(sentence)
    return " ".join(out) if changed else text


def normal(text):
    return unicodedata.normalize("NFC", text or "")
