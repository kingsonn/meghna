export type Language = 'hi' | 'mr' | 'en';

export type TurnStatus = 'idle' | 'listening' | 'thinking' | 'answer' | 'needs_confirmation' | 'saved' | 'cancelled' | 'error';

export type Copy = {
  skipToContent: string;
  brandTagline: string;
  eyebrow: string;
  headline: string;
  body: string;
  idleReply: string;
  modeMock: string;
  modeLive: string;
  modeMockHint: string;
  languageLabel: string;
  micIdle: string;
  micRecording: string;
  micHint: string;
  micUnsupported: string;
  typedLabel: string;
  typedPlaceholder: string;
  send: string;
  speakingOn: string;
  speakingOff: string;
  panelTitle: string;
  labels: { idle: string; listening: string; thinking: string; answer: string; needs_confirmation: string; saved: string; cancelled: string; error: string };
  transcriptLabel: string;
  ledgerTitle: string;
  ledgerTodayTotal: string;
  ledgerTodayCount: string;
  ledgerEmpty: string;
  ledgerRefresh: string;
  ledgerRecent: string;
  statsProducts: string;
  statsLowStock: string;
  statsCredit: string;
  invoiceLabel: string;
  invoiceHint: string;
  invoiceReading: string;
  invoiceFailed: string;
  dashboardTitle: string;
  dashboardDay: string;
  dashboardWeek: string;
  dashboardSales: string;
  dashboardPurchases: string;
  dashboardCredit: string;
  dashboardTop: string;
  dashboardLow: string;
  dashboardEmpty: string;
  payment: { cash: string; upi: string; credit: string };
  loading: string;
  retry: string;
  startFailed: string;
  footerNote: string;
};

export const copy: Record<Language, Copy> = {
  hi: {
    skipToContent: 'मुख्य सामग्री पर जाएँ',
    brandTagline: 'किराना बहीखाता, आवाज़ से',
    eyebrow: 'आवाज़ सत्र · हिंदी / मराठी / अंग्रेज़ी',
    headline: 'बोलिए बिक्री, मेघना लिखेगी बहीखाता।',
    body: 'माइक दबाकर रखिए, जो बेचा वह बोलिए। सहेजने से पहले मेघना पढ़कर सुनाएगी — आप "हाँ" कहिए, तब एंट्री लगेगी।',
    idleReply: 'अभी कुछ नहीं कहा गया। पहली एंट्री ऐसे बोलिए: "दो किलो चीनी बेच दी"।',
    modeMock: 'मॉक मोड',
    modeLive: 'लाइव मॉडल',
    modeMockHint: 'बिना API कुंजी चल रहा है। नीचे लिखकर बोलिए — जवाब वैसे ही मिलेगा।',
    languageLabel: 'भाषा चुनिए',
    micIdle: 'बोलने के लिए दबाकर रखिए',
    micRecording: 'सुन रहे हैं — छोड़िए जब बोल लें',
    micHint: 'कीबोर्ड से: Enter दबाकर रखिए और छोड़िए।',
    micUnsupported: 'इस ब्राउज़र में माइक रिकॉर्डिंग नहीं है — नीचे लिखिए।',
    typedLabel: 'या यहाँ लिखिए',
    typedPlaceholder: 'जैसे: दो किलो चीनी बेच दी',
    send: 'भेजिए',
    speakingOn: 'जवाब बोलकर सुनाइए',
    speakingOff: 'आवाज़ बंद है',
    panelTitle: 'मेघना क्या कह रही है',
    labels: {
      idle: 'तैयार',
      listening: 'सुन रहे हैं',
      thinking: 'समझ रहे हैं',
      answer: 'जवाब',
      needs_confirmation: 'पुष्टि बाकी',
      saved: 'सहेज दिया',
      cancelled: 'रद्द',
      error: 'गड़बड़',
    },
    transcriptLabel: 'आपने कहा',
    ledgerTitle: 'आज का हिसाब',
    ledgerTodayTotal: 'आज की बिक्री',
    ledgerTodayCount: 'एंट्री',
    ledgerEmpty: 'आज अभी कोई बिक्री दर्ज नहीं हुई। पहली एंट्री बोलिए।',
    ledgerRefresh: 'ताज़ा करें',
    ledgerRecent: 'हाल की एंट्री',
    statsProducts: 'सामान सूची में',
    statsLowStock: 'स्टॉक कम',
    statsCredit: 'उधार बाकी',
    invoiceLabel: 'बिल की फ़ोटो भेजिए',
    invoiceHint: 'सप्लायर का बिल खींचिए। मेघना पढ़कर सुनाएगी — "हाँ" कहने पर ही स्टॉक बढ़ेगा।',
    invoiceReading: 'बिल पढ़ रहे हैं…',
    invoiceFailed: 'बिल नहीं पढ़ा जा सका। साफ़ फ़ोटो दोबारा भेजिए।',
    dashboardTitle: 'दुकान का हाल',
    dashboardDay: 'आज',
    dashboardWeek: 'हफ़्ता',
    dashboardSales: 'बिक्री',
    dashboardPurchases: 'खरीद',
    dashboardCredit: 'उधार बाकी',
    dashboardTop: 'सबसे ज़्यादा बिका',
    dashboardLow: 'स्टॉक कम',
    dashboardEmpty: 'इस अवधि में कुछ दर्ज नहीं हुआ।',
    payment: { cash: 'नकद', upi: 'यूपीआई', credit: 'उधार' },
    loading: 'लोड हो रहा है…',
    retry: 'दोबारा कोशिश कीजिए',
    startFailed: 'सर्वर से बात नहीं हो पा रही। जाँचिए कि बैकएंड चल रहा है।',
    footerNote: 'चरण 4: आवाज़, स्टॉक, उधार, बिल की फ़ोटो और दुकान का हाल।',
  },
  mr: {
    skipToContent: 'मुख्य सामग्रीवर जा',
    brandTagline: 'किराणा हिशोब, आवाजाने',
    eyebrow: 'आवाज सत्र · हिंदी / मराठी / इंग्रजी',
    headline: 'विक्री सांगा, मेघना वही नोंदवेल.',
    body: 'माइक दाबून धरा, काय विकले ते सांगा. जतन करण्यापूर्वी मेघना वाचून दाखवेल — तुम्ही "हो" म्हणा, मग नोंद होईल.',
    idleReply: 'अजून काही सांगितले नाही. पहिली नोंद अशी सांगा: "दोन किलो साखर विकली".',
    modeMock: 'मॉक मोड',
    modeLive: 'लाइव्ह मॉडेल',
    modeMockHint: 'API की शिवाय चालू आहे. खाली लिहून सांगा — उत्तर तसेच मिळेल.',
    languageLabel: 'भाषा निवडा',
    micIdle: 'बोलण्यासाठी दाबून धरा',
    micRecording: 'ऐकत आहोत — बोलून झाल्यावर सोडा',
    micHint: 'कीबोर्डने: Enter दाबून धरा आणि सोडा.',
    micUnsupported: 'या ब्राउझरमध्ये माइक रेकॉर्डिंग नाही — खाली लिहा.',
    typedLabel: 'किंवा इथे लिहा',
    typedPlaceholder: 'उदा.: दोन किलो साखर विकली',
    send: 'पाठवा',
    speakingOn: 'उत्तर बोलून दाखवा',
    speakingOff: 'आवाज बंद आहे',
    panelTitle: 'मेघना काय म्हणते',
    labels: {
      idle: 'तयार',
      listening: 'ऐकत आहोत',
      thinking: 'समजून घेत आहोत',
      answer: 'उत्तर',
      needs_confirmation: 'पुष्टी बाकी',
      saved: 'नोंद झाली',
      cancelled: 'रद्द',
      error: 'अडचण',
    },
    transcriptLabel: 'तुम्ही म्हणालात',
    ledgerTitle: 'आजचा हिशोब',
    ledgerTodayTotal: 'आजची विक्री',
    ledgerTodayCount: 'नोंदी',
    ledgerEmpty: 'आज अजून एकही विक्री नोंदली नाही. पहिली नोंद सांगा.',
    ledgerRefresh: 'ताजे करा',
    ledgerRecent: 'अलीकडील नोंदी',
    statsProducts: 'यादीत वस्तू',
    statsLowStock: 'साठा कमी',
    statsCredit: 'उधारी बाकी',
    invoiceLabel: 'बिलाचा फोटो पाठवा',
    invoiceHint: 'पुरवठादाराचे बिल काढा. मेघना वाचून दाखवेल — "हो" म्हटल्यावरच साठा वाढेल.',
    invoiceReading: 'बिल वाचत आहोत…',
    invoiceFailed: 'बिल वाचता आले नाही. स्पष्ट फोटो पुन्हा पाठवा.',
    dashboardTitle: 'दुकानाची स्थिती',
    dashboardDay: 'आज',
    dashboardWeek: 'आठवडा',
    dashboardSales: 'विक्री',
    dashboardPurchases: 'खरेदी',
    dashboardCredit: 'उधारी बाकी',
    dashboardTop: 'सर्वाधिक विकले',
    dashboardLow: 'साठा कमी',
    dashboardEmpty: 'या कालावधीत काही नोंदले नाही.',
    payment: { cash: 'रोख', upi: 'यूपीआय', credit: 'उधारी' },
    loading: 'लोड होत आहे…',
    retry: 'पुन्हा प्रयत्न करा',
    startFailed: 'सर्व्हरशी संपर्क होत नाही. बॅकएंड सुरू आहे का तपासा.',
    footerNote: 'टप्पा ४: आवाज, साठा, उधारी, बिलाचा फोटो आणि दुकानाची स्थिती.',
  },
  en: {
    skipToContent: 'Skip to main content',
    brandTagline: 'Kirana bookkeeping, by voice',
    eyebrow: 'Voice session · Hindi / Marathi / English',
    headline: 'Speak the sale. Meghna writes the ledger.',
    body: 'Hold the mic and say what was sold. Meghna reads the entry back — say yes and only then is it saved.',
    idleReply: 'Nothing said yet. Try the first entry: "sold two kilo sugar".',
    modeMock: 'Mock mode',
    modeLive: 'Live model',
    modeMockHint: 'Running with no API keys. Type your entry below — the flow is identical.',
    languageLabel: 'Choose language',
    micIdle: 'Hold to speak',
    micRecording: 'Listening — release when done',
    micHint: 'On a keyboard: hold Enter, then release.',
    micUnsupported: 'This browser cannot record audio — type below instead.',
    typedLabel: 'Or type it here',
    typedPlaceholder: 'e.g. sold two kilo sugar',
    send: 'Send',
    speakingOn: 'Speak replies aloud',
    speakingOff: 'Voice feedback off',
    panelTitle: 'What Meghna says',
    labels: {
      idle: 'Ready',
      listening: 'Listening',
      thinking: 'Thinking',
      answer: 'Answer',
      needs_confirmation: 'Awaiting your yes',
      saved: 'Saved',
      cancelled: 'Cancelled',
      error: 'Problem',
    },
    transcriptLabel: 'You said',
    ledgerTitle: "Today's ledger",
    ledgerTodayTotal: "Today's sales",
    ledgerTodayCount: 'entries',
    ledgerEmpty: 'No sales recorded today yet. Say the first one.',
    ledgerRefresh: 'Refresh',
    ledgerRecent: 'Recent entries',
    statsProducts: 'Products listed',
    statsLowStock: 'Low on stock',
    statsCredit: 'Credit outstanding',
    invoiceLabel: 'Send an invoice photo',
    invoiceHint: 'Photograph a supplier bill. Meghna reads it back — stock only changes after you say yes.',
    invoiceReading: 'Reading the invoice…',
    invoiceFailed: 'That invoice could not be read. Please send a clearer photo.',
    dashboardTitle: 'Shop overview',
    dashboardDay: 'Today',
    dashboardWeek: 'Week',
    dashboardSales: 'Sales',
    dashboardPurchases: 'Purchases',
    dashboardCredit: 'Credit',
    dashboardTop: 'Best sellers',
    dashboardLow: 'Low stock',
    dashboardEmpty: 'Nothing recorded in this period.',
    payment: { cash: 'Cash', upi: 'UPI', credit: 'Credit' },
    loading: 'Loading…',
    retry: 'Try again',
    startFailed: 'Cannot reach the server. Check that the backend is running.',
    footerNote: 'Phase 4: voice, stock, credit, invoice photos and the dashboard.',
  },
};

export const speechLang: Record<Language, string> = { hi: 'hi-IN', mr: 'mr-IN', en: 'en-IN' };
export const htmlLang: Record<Language, string> = { hi: 'hi', mr: 'mr', en: 'en' };
