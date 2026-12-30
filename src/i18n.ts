import { LANGUAGES, htmlLangFor, localeFor } from './lib/languages';

export type { Language } from './lib/languages';
export type { Language as SpeechCode } from './lib/languages';

import type { Language } from './lib/languages';

export type TurnStatus =
  | 'idle'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'answer'
  | 'needs_confirmation'
  | 'saved'
  | 'cancelled'
  | 'closed'
  | 'error';

export type Panel = 'hisaab' | 'aaj' | 'models';

export type Copy = {
  skipToContent: string;
  brandTagline: string;
  eyebrow: string;
  headline: string;
  body: string;
  idleReply: string;
  languageLabel: string;
  soundOn: string;
  soundOff: string;
  micIdle: string;
  micRecording: string;
  micDenied: string;
  orbName: string;
  doorStart: string;
  doorOnce: string;
  toastWaiting: string;
  orbHint: string;
  orbAsleep: string;
  wakeHint: string;
  wakeListening: string;
  wakeAwaiting: string;
  wakeUnsupported: string;
  tapFinish: string;
  micHint: string;
  micUnsupported: string;
  micMock: string;
  cameraDenied: string;
  cameraMissing: string;
  cameraUnsupported: string;
  cameraOff: string;
  micBlocked: string;
  retryVoice: string;
  connectingVoice: string;
  typePlaceholder: string;
  typeSend: string;
  typeHint: string;
  photoHint: string;
  seesWhat: string;
  seesNothing: string;
  seesUnavailable: string;
  status: { idle: string; asleep: string; listening: string; thinking: string; speaking: string; followup: string; answer: string; needs_confirmation: string; saved: string; cancelled: string; closed: string; error: string };
  typedToggle: string;
  typedLabel: string;
  typedPlaceholder: string;
  send: string;
  confirmYes: string;
  confirmNo: string;
  yourWords: string;
  tryLabel: string;
  tries: string[];
  inboxTitle: string;
  inboxEmpty: string;
  inboxApprove: string;
  inboxDismiss: string;
  inboxApproved: string;
  inboxDismissed: string;
  inboxFailed: string;
  windowsLabel: string;
  /** Local word for the skill book this turn used, e.g. sale → बिक्री. */
  skillNames: Record<string, string>;
  /** "2 और काम बाकी" — the rest of a multi-intent queue waiting behind a confirmation. */
  queueLeft: (count: number) => string;
  tabs: { hisaab: string; aaj: string; models: string };
  ledgerTitle: string;
  ledgerSub: string;
  ledgerTodayTotal: string;
  ledgerTodayCount: string;
  ledgerRecent: string;
  ledgerEmpty: string;
  ordersTitle: string;
  ordersEmpty: string;
  ordersStatus: { placed: string; ready: string; delivered: string; cancelled: string };
  auditTitle: string;
  auditEmpty: string;
  refresh: string;
  dayTitle: string;
  daySub: string;
  sales: string;
  purchases: string;
  credit: string;
  stockValue: string;
  topTitle: string;
  lowTitle: string;
  expiryTitle: string;
  reorderTitle: string;
  noneYet: string;
  modelsTitle: string;
  modelsSub: string;
  budgetTitle: string;
  creditsLeft: string;
  callsToday: string;
  creditsUsed: string;
  modelStatus: { healthy: string; key_missing: string; cooling: string; exhausted: string; idle: string };
  callsLabel: string;
  tokensLabel: string;
  latencyLabel: string;
  rulesTitle: string;
  rulesSub: string;
  recentCalls: string;
  modeMock: string;
  modeLive: string;
  unlimited: string;
  resetsIn: string;
  loading: string;
  retry: string;
  payment: { cash: string; upi: string; credit: string };
  startFailed: string;
  footerNote: string;
  hearing: string;
  heardNothing: string;
  thoughtTitle: string;
  thoughtModel: string;
  thoughtAction: string;
  thoughtTool: string;
  thoughtMemory: string;
  thoughtLatency: string;
  thoughtSpeech: string;
};

const STATUS_EN = {
  idle: 'Ready',
  asleep: 'Asleep',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  followup: 'Anything else?',
  answer: 'Answer',
  needs_confirmation: 'Waiting for your yes',
  saved: 'Saved',
  cancelled: 'Cancelled',
  closed: 'Quiet',
  error: 'Problem',
};

export const copy: Record<Language, Copy> = {
  hi: {
    skipToContent: 'मुख्य सामग्री पर जाएँ',
    brandTagline: 'किराना का आवाज़ वाला बैक ऑफ़िस',
    eyebrow: 'आवाज़ से चलने वाला बैक दफ़्तर',
    headline: 'एक बटन. पूरा बैक ऑफ़िस.',
    body: 'दबाइए और बोलिए — बिक्री, स्टॉक, उधार, ऑर्डर, हिसाब. मेघना सुनता है, लिखता है और याद दिलाता है. कोई टाइपिंग नहीं, कोई फ़ॉर्म नहीं.',
    idleReply: 'पहली बात ऐसे कहिए: "दो किलो चीनी बेच दी" या "शर्मा जी के लिए पाँच किलो चावल का ऑर्डर".',
    languageLabel: 'भाषा',
    soundOn: 'जवाब बोलकर सुनाओ',
    soundOff: 'आवाज़ बंद',
    micIdle: 'दबाइए और बोलिए',
    micRecording: 'सुन रहे हैं — ख़त्म करने के लिए दबाइए',
    micDenied: 'माइक की अनुमति नहीं मिली. ब्राउज़र में माइक चालू कीजिए.',
    orbName: 'मेघना',
    doorStart: 'शुरू करने के लिए स्क्रीन छुएँ',
    doorOnce: 'एक बार छूओ, फिर बस बोलते जाओ',
    toastWaiting: '{n} बातें आपके जवाब का इंतज़ार कर रही हैं',
    orbHint: 'बटन दबाइए — कैमरा खुलेगा और मेघना सुनने लगेगा.',
    orbAsleep: 'मेघना सो रहा है — जगाने के लिए बटन दबाइए या "मेघना" कहिए.',
    micHint: 'माइक नहीं है? नीचे "लिखकर भेजिए" दबाइए.',
    micUnsupported: 'इस ब्राउज़र में आवाज़ रिकॉर्ड नहीं होती — कैमरा खुला रहेगा, फिर दबाकर फ़ोटो भेजिए.',
    photoHint: 'कैमरा खुला है — जो दिखाना है सामने रखिए और फिर बटन दबाइए.',
    micMock: 'डेमो मोड: बोलने के बजाय नीचे लिखिए, जवाब वैसा ही मिलेगा.',
    cameraDenied: 'कैमरे की अनुमति नहीं मिली — सिर्फ़ आवाज़ से काम चलेगा.',
    cameraMissing: 'इस फ़ोन में कैमरा नहीं मिला — सिर्फ़ आवाज़ से काम चलेगा.',
    cameraUnsupported: 'इस ब्राउज़र में कैमरा नहीं चलता — सिर्फ़ आवाज़ से काम चलेगा.',
    cameraOff: 'कैमरा चालू नहीं है, तस्वीर नहीं ले सका. कैमरा चालू करके फिर कहिए.',
    retryVoice: 'आवाज़ रुकी। फिर दबाएँ',
    connectingVoice: 'जुड़ रही हूँ',
    micBlocked: 'सुनने के लिए माइक चाहिए — ब्राउज़र में माइक की अनुमति दीजिए, फिर बटन दबाइए.',
    typePlaceholder: 'माइक न हो तो यहाँ लिखिए…',
    typeSend: 'भेजें',
    typeHint: 'लिखकर भी बात हो सकती है — माइक या कैमरा ज़रूरी नहीं.',
    seesWhat: 'फ़ोन को दिख रहा है',
    seesNothing: 'कैमरा देख रहा है — सामने रखिए',
    seesUnavailable: 'कैमरा चालू है, पर पहचान यंत्र नहीं चला — फ़ोटो फिर भी भेजेगा.',
    status: { idle: 'तैयार', asleep: 'सो रहा है', listening: 'सुन रहे हैं', thinking: 'समझ रहे हैं', speaking: 'बोल रहा है', followup: 'और कुछ?', answer: 'जवाब', needs_confirmation: 'हाँ का इंतज़ार', saved: 'सहेज दिया', cancelled: 'रद्द', closed: 'चुप', error: 'गड़बड़' },
    wakeHint: '“मेघना” कहिए — या बटन दबाइए.',
    wakeListening: 'सुन रहे हैं — अब बोलिए.',
    wakeAwaiting: 'कुछ और चाहिए? बोलिए, या “नहीं” कहिए.',
    wakeUnsupported: 'यह ब्राउज़र नाम सुनकर नहीं जागता — बटन दबाइए.',
    tapFinish: 'ख़त्म करने के लिए दबाइए',
    typedToggle: 'लिखकर भेजिए',
    typedLabel: 'अपनी बात यहाँ लिखिए',
    typedPlaceholder: 'जैसे: दो किलो चीनी बेच दी',
    send: 'भेजिए',
    confirmYes: 'हाँ, सहेजिए',
    confirmNo: 'नहीं',
    yourWords: 'आपने कहा',
    tryLabel: 'ऐसे भी कह सकते हैं',
    tries: ['दो किलो चीनी बेच दी', 'शर्मा जी के लिए पाँच किलो चावल का ऑर्डर', 'सप्लायर को कितना देना है'],
    inboxTitle: 'दुकान की खबरें',
    inboxEmpty: 'अभी कोई नई खबर नहीं.',
    inboxApprove: 'हाँ, कर दो',
    inboxDismiss: 'अभी नहीं',
    inboxApproved: 'हो गया.',
    inboxDismissed: 'ठीक है, छोड़ दिया.',
    inboxFailed: 'अभी नहीं हो पाया. फिर कोशिश करें.',
    windowsLabel: 'दुकान की खिड़कियाँ',
    skillNames: { sale: 'बिक्री', khata: 'उधार', order: 'ऑर्डर', stock: 'स्टॉक', supplier: 'सप्लायर', catalogue: 'दाम', inbox: 'इनबॉक्स', setup: 'सेटअप', general: 'सामान्य' },
    queueLeft: (count: number) => `${count} और काम बाकी`,
    tabs: { hisaab: 'हिसाब', aaj: 'आज', models: 'मॉडल' },
    ledgerTitle: 'आज का हिसाब',
    ledgerSub: 'हर बिक्री, ऑर्डर और आख़िरी बदलाव — जो बोला गया वही लिखा गया.',
    ledgerTodayTotal: 'आज की बिक्री',
    ledgerTodayCount: 'एंट्री',
    ledgerRecent: 'हाल की बिक्री',
    ledgerEmpty: 'आज अभी कोई बिक्री दर्ज नहीं हुई. पहली एंट्री बोलिए.',
    ordersTitle: 'बाकी ऑर्डर',
    ordersEmpty: 'कोई ऑर्डर बाकी नहीं.',
    ordersStatus: { placed: 'तैयार करना है', ready: 'तैयार', delivered: 'दे दिया', cancelled: 'रद्द' },
    auditTitle: 'आख़िरी बदलाव',
    auditEmpty: 'अभी कोई बदलाव नहीं हुआ.',
    refresh: 'ताज़ा करें',
    dayTitle: 'दुकान का हाल',
    daySub: 'बिक्री, खरीद, उधार और जल्दी खराब होने वाला माल.',
    sales: 'बिक्री',
    purchases: 'खरीद',
    credit: 'उधार बाकी',
    stockValue: 'स्टॉक की कीमत',
    topTitle: 'सबसे ज़्यादा बिका',
    lowTitle: 'स्टॉक कम',
    expiryTitle: 'जल्दी खराब होगा',
    reorderTitle: 'मंगवाइए',
    noneYet: 'अभी कुछ नहीं.',
    modelsTitle: 'मॉडल और खर्च',
    modelsSub: 'तीन मुफ़्त मॉडल, काम के हिसाब से बाँटे गए. कोई बिल नहीं — सिर्फ़ दैनिक सीमा.',
    budgetTitle: 'आज का बजट',
    creditsLeft: 'क्रेडिट बाकी',
    callsToday: 'आज की कॉल',
    creditsUsed: 'खर्च',
    modelStatus: { healthy: 'चालू', key_missing: 'कुंजी नहीं', cooling: 'रुका हुआ', exhausted: 'सीमा पूरी', idle: 'आराम में' },
    callsLabel: 'कॉल',
    tokensLabel: 'टोकन',
    latencyLabel: 'रफ़्तार',
    rulesTitle: 'कौन सा काम किस मॉडल पर',
    rulesSub: 'जवाब मिलता है सबसे अच्छे मॉडल से; गड़बड़ हो तो अगला अपने आप ले लेता है.',
    recentCalls: 'हाल की कॉल',
    modeMock: 'डेमो मोड',
    modeLive: 'लाइव मॉडल',
    unlimited: 'कोई सीमा नहीं',
    resetsIn: 'सुबह फिर पूरा',
    loading: 'लोड हो रहा है…',
    retry: 'दोबारा कोशिश',
    payment: { cash: 'नकद', upi: 'यूपीआई', credit: 'उधार' },
    startFailed: 'सर्वर से बात नहीं हो पा रही. जाँचिए कि बैकएंड चल रहा है.',
    footerNote: 'मेघना — आवाज़ वाला बैक ऑफ़िस, हर किराने के लिए.',
    hearing: 'सुन रहे हैं',
    heardNothing: 'कुछ सुनाई नहीं दिया',
    thoughtTitle: 'मेघना क्या कर रहा है',
    thoughtModel: 'मॉडल',
    thoughtAction: 'काम',
    thoughtTool: 'औज़ार',
    thoughtMemory: 'याददाश्त',
    thoughtLatency: 'समय',
    thoughtSpeech: 'सुनने का मॉडल',
  },
  mr: {
    skipToContent: 'मुख्य सामग्रीवर जा',
    brandTagline: 'किराणाचे आवाजाने चालणारे बॅक ऑफिस',
    eyebrow: 'आवाजाने चालणारे बॅक ऑफिस',
    headline: 'एक बटण. संपूर्ण बॅक ऑफिस.',
    body: 'दाबा आणि सांगा — विक्री, साठा, उधारी, ऑर्डर, हिशोब. मेघना ऐकते, नोंदवते आणि आठवण करून देते. टायपिंग नाही, फॉर्म नाही.',
    idleReply: 'पहिले वाक्य असे सांगा: "दोन किलो साखर विकली" किंवा "शर्मा यांच्यासाठी पाच किलो तांदूळाची ऑर्डर".',
    languageLabel: 'भाषा',
    soundOn: 'उत्तर बोलून दाखवा',
    soundOff: 'आवाज बंद',
    micIdle: 'दाबा आणि बोला',
    micRecording: 'ऐकत आहोत — थांबवण्यासाठी दाबा',
    micDenied: 'माइकची परवानगी मिळाली नाही. ब्राउझरमध्ये माइक सुरू करा.',
    orbName: 'मेघना',
    doorStart: 'सुरू करण्यासाठी स्क्रीनला स्पर्श करा',
    doorOnce: 'एकदा स्पर्श करा, मग बोलत राहा',
    toastWaiting: '{n} गोष्टी तुमच्या उत्तराची वाट पाहत आहेत',
    orbHint: 'बटण दाबा — कॅमेरा उघडेल आणि मेघना ऐकू लागेल.',
    orbAsleep: 'मेघना झोपले आहे — जागे करण्यासाठी बटण दाबा किंवा "मेघना" म्हणा.',
    micHint: 'माइक नाही? खाली "लिहून पाठवा" दाबा.',
    micUnsupported: 'या ब्राउझरमध्ये आवाज रेकॉर्ड होत नाही — कॅमेरा उघडा राहील, मग दाबून फोटो पाठवा.',
    photoHint: 'कॅमेरा उघडा आहे — जे दाखवायचे आहे समोर धरा आणि मग बटण दाबा.',
    micMock: 'डेमो मोड: बोलण्याऐवजी खाली लिहा, उत्तर तसेच मिळेल.',
    cameraDenied: 'कॅमेर्‍याची परवानगी मिळाली नाही — फक्त आवाजाने काम चालेल.',
    cameraMissing: 'या फोनमध्ये कॅमेरा सापडला नाही — फक्त आवाजाने काम चालेल.',
    cameraUnsupported: 'या ब्राउझरमध्ये कॅमेरा चालत नाही — फक्त आवाजाने काम चालेल.',
    cameraOff: 'कॅमेरा सुरू नाही, फोटो घेता आला नाही. कॅमेरा सुरू करून पुन्हा सांगा.',
    retryVoice: 'आवाज थांबला. पुन्हा दाबा',
    connectingVoice: 'जोडत आहे',
    micBlocked: 'ऐकण्यासाठी माइक हवा — ब्राउझरमध्ये माइकची परवानगी द्या, मग बटण दाबा.',
    typePlaceholder: 'माइक नसेल तर इथे लिहा…',
    typeSend: 'पाठवा',
    typeHint: 'लिहूनही बोलता येते — माइक किंवा कॅमेरा गरजेचा नाही.',
    seesWhat: 'फोनला दिसत आहे',
    seesNothing: 'कॅमेरा पाहत आहे — समोर धरा',
    seesUnavailable: 'कॅमेरा सुरू आहे, पण ओळखणारे यंत्र चालले नाही — फोटो तरीही पाठवेल.',
    status: { idle: 'तयार', asleep: 'झोपले आहे', listening: 'ऐकत आहोत', thinking: 'समजून घेत आहोत', speaking: 'बोलत आहे', followup: 'आणखी काही?', answer: 'उत्तर', needs_confirmation: 'हो ची वाट', saved: 'नोंद झाली', cancelled: 'रद्द', closed: 'शांत', error: 'अडचण' },
    wakeHint: '“मेघना” म्हणा — किंवा बटण दाबा.',
    wakeListening: 'ऐकत आहोत — आता बोला.',
    wakeAwaiting: 'अजून काही हवं? बोला, किंवा “नाही” म्हणा.',
    wakeUnsupported: 'हा ब्राउझर नावाने जागा होत नाही — बटण दाबा.',
    tapFinish: 'संपवायला दाबा',
    typedToggle: 'लिहून पाठवा',
    typedLabel: 'तुमचे बोलणे इथे लिहा',
    typedPlaceholder: 'उदा.: दोन किलो साखर विकली',
    send: 'पाठवा',
    confirmYes: 'हो, नोंदवा',
    confirmNo: 'नाही',
    yourWords: 'तुम्ही म्हणालात',
    tryLabel: 'असेही म्हणू शकता',
    tries: ['दोन किलो साखर विकली', 'शर्मा यांच्यासाठी पाच किलो तांदूळाची ऑर्डर', 'सप्लायरला किती द्यायचे'],
    inboxTitle: 'दुकानच्या बातम्या',
    inboxEmpty: 'आत्ता नवीन काही नाही.',
    inboxApprove: 'हो, करा',
    inboxDismiss: 'आत्ता नको',
    inboxApproved: 'झाले.',
    inboxDismissed: 'ठीक आहे, सोडले.',
    inboxFailed: 'आत्ता झाले नाही. पुन्हा प्रयत्न करा.',
    windowsLabel: 'दुकानाच्या खिडक्या',
    skillNames: { sale: 'विक्री', khata: 'उधार', order: 'ऑर्डर', stock: 'साठा', supplier: 'पुरवठादार', catalogue: 'किंमत', inbox: 'इनबॉक्स', setup: 'सेटअप', general: 'सामान्य' },
    queueLeft: (count: number) => `${count} काम बाकी`,
    tabs: { hisaab: 'हिशोब', aaj: 'आज', models: 'मॉडेल' },
    ledgerTitle: 'आजचा हिशोब',
    ledgerSub: 'प्रत्येक विक्री, ऑर्डर आणि शेवटचा बदल — जे बोलले तेच नोंदले.',
    ledgerTodayTotal: 'आजची विक्री',
    ledgerTodayCount: 'नोंदी',
    ledgerRecent: 'अलीकडील विक्री',
    ledgerEmpty: 'आज अजून एकही विक्री नोंदली नाही. पहिली नोंद सांगा.',
    ordersTitle: 'बाकी ऑर्डर',
    ordersEmpty: 'कोणतीही ऑर्डर बाकी नाही.',
    ordersStatus: { placed: 'तयार करायची', ready: 'तयार', delivered: 'दिली', cancelled: 'रद्द' },
    auditTitle: 'शेवटचे बदल',
    auditEmpty: 'अजून कोणताही बदल नाही.',
    refresh: 'ताजे करा',
    dayTitle: 'दुकानाची स्थिती',
    daySub: 'विक्री, खरेदी, उधारी आणि लवकर खराब होणारा माल.',
    sales: 'विक्री',
    purchases: 'खरेदी',
    credit: 'उधारी बाकी',
    stockValue: 'साठ्याची किंमत',
    topTitle: 'सर्वाधिक विकले',
    lowTitle: 'साठा कमी',
    expiryTitle: 'लवकर खराब होईल',
    reorderTitle: 'मागवा',
    noneYet: 'अजून काही नाही.',
    modelsTitle: 'मॉडेल आणि खर्च',
    modelsSub: 'तीन मोफत मॉडेल, कामानुसार वाटलेली. बिल नाही — फक्त दैनिक मर्यादा.',
    budgetTitle: 'आजचा बजेट',
    creditsLeft: 'क्रेडिट बाकी',
    callsToday: 'आजच्या कॉल',
    creditsUsed: 'खर्च',
    modelStatus: { healthy: 'चालू', key_missing: 'की नाही', cooling: 'थांबलेले', exhausted: 'मर्यादा पूर्ण', idle: 'विश्रांतीत' },
    callsLabel: 'कॉल',
    tokensLabel: 'टोकन',
    latencyLabel: 'वेग',
    rulesTitle: 'कोणते काम कोणत्या मॉडेलवर',
    rulesSub: 'उत्तर सर्वोत्तम मॉडेलकडून येते; अडचण आली तर पुढचे आपोआप घेते.',
    recentCalls: 'अलीकडील कॉल',
    modeMock: 'डेमो मोड',
    modeLive: 'लाइव्ह मॉडेल',
    unlimited: 'मर्यादा नाही',
    resetsIn: 'सकाळी पुन्हा पूर्ण',
    loading: 'लोड होत आहे…',
    retry: 'पुन्हा प्रयत्न',
    payment: { cash: 'रोख', upi: 'यूपीआय', credit: 'उधारी' },
    startFailed: 'सर्व्हरशी संपर्क होत नाही. बॅकएंड सुरू आहे का तपासा.',
    footerNote: 'मेघना — आवाजाने चालणारे बॅक ऑफिस, प्रत्येक किराणासाठी.',
    hearing: 'ऐकत आहे',
    heardNothing: 'काही ऐकू आले नाही',
    thoughtTitle: 'मेघना काय करत आहे',
    thoughtModel: 'मॉडेल',
    thoughtAction: 'काम',
    thoughtTool: 'साधन',
    thoughtMemory: 'स्मरण',
    thoughtLatency: 'वेळ',
    thoughtSpeech: 'ऐकण्याचे मॉडेल',
  },
  en: {
    skipToContent: 'Skip to main content',
    brandTagline: 'The voice back office for every kirana',
    eyebrow: 'The back office that runs on your voice',
    headline: 'One button. Your whole back office.',
    body: 'Press and speak — sales, stock, credit, orders, the day’s numbers. Meghna listens, writes it down and reminds you. No typing, no forms.',
    idleReply: 'Try the first one: “sold two kilos of sugar” or “order five kilos of rice for Sharma ji”.',
    languageLabel: 'Language',
    soundOn: 'Read answers aloud',
    soundOff: 'Voice off',
    micIdle: 'Tap and speak',
    micRecording: 'Listening — tap to finish',
    micDenied: 'Microphone permission was refused. Allow the mic in your browser.',
    orbName: 'Meghna',
    doorStart: 'Tap the screen to start',
    doorOnce: 'One tap, then just keep talking',
    toastWaiting: '{n} waiting for your yes',
    orbHint: 'One button: the camera opens and Meghna starts listening.',
    orbAsleep: 'Meghna is asleep — tap the button or say her name to wake her.',
    micHint: 'No microphone? Tap “Type it instead” below.',
    micUnsupported: 'This browser cannot record audio — the camera stays on, tap again to send the photo.',
    photoHint: 'Camera is open — hold what you want shown in front of it, then tap again.',
    micMock: 'Demo mode: type below instead of speaking; the answer is the same.',
    cameraDenied: 'Camera permission was refused — voice alone still works.',
    cameraMissing: 'No camera on this phone — voice alone still works.',
    cameraUnsupported: 'This browser cannot open a camera — voice alone still works.',
    cameraOff: 'The camera is not on, so I could not take the photo. Turn it on and ask again.',
    retryVoice: 'Voice paused. Tap to retry',
    connectingVoice: 'Connecting',
    micBlocked: 'Listening needs the microphone — allow it in this browser, then tap again.',
    typePlaceholder: 'No microphone? Type here…',
    typeSend: 'Send',
    typeHint: 'Typing works too — no microphone or camera needed.',
    seesWhat: 'The phone sees',
    seesNothing: 'Camera is looking — hold it up',
    seesUnavailable: 'Camera is on, but the detector did not start — the photo is still sent.',
    status: STATUS_EN,
    wakeHint: 'Say “Meghna”, or tap the button.',
    wakeListening: 'Listening — speak now.',
    wakeAwaiting: 'Anything else? Say it, or say no.',
    wakeUnsupported: 'This browser cannot hear the wake word — tap the button.',
    tapFinish: 'Tap to finish',
    typedToggle: 'Type it instead',
    typedLabel: 'Write what you want to say',
    typedPlaceholder: 'e.g. sold two kilos of sugar',
    send: 'Send',
    confirmYes: 'Yes, save it',
    confirmNo: 'No',
    yourWords: 'You said',
    tryLabel: 'You can also say',
    tries: ['sold two kilos of sugar', 'order five kilos of rice for Sharma ji', 'how much do I owe the supplier'],
    inboxTitle: 'Shop notices',
    inboxEmpty: 'Nothing needs you right now.',
    inboxApprove: 'Yes, do it',
    inboxDismiss: 'Not now',
    inboxApproved: 'Done.',
    inboxDismissed: 'Left it for later.',
    inboxFailed: 'That did not go through. Try again.',
    windowsLabel: 'The shop windows',
    skillNames: { sale: 'Sale', khata: 'Khata', order: 'Order', stock: 'Stock', supplier: 'Supplier', catalogue: 'Prices', inbox: 'Inbox', setup: 'Setup', general: 'General' },
    queueLeft: (count: number) => `${count} more queued`,
    tabs: { hisaab: 'Accounts', aaj: 'Today', models: 'Models' },
    ledgerTitle: "Today's accounts",
    ledgerSub: 'Every sale, order and last change — written down exactly as spoken.',
    ledgerTodayTotal: "Today's sales",
    ledgerTodayCount: 'entries',
    ledgerRecent: 'Recent sales',
    ledgerEmpty: 'No sales today yet. Say the first one.',
    ordersTitle: 'Open orders',
    ordersEmpty: 'No open orders.',
    ordersStatus: { placed: 'To prepare', ready: 'Ready', delivered: 'Delivered', cancelled: 'Cancelled' },
    auditTitle: 'Latest changes',
    auditEmpty: 'No changes yet.',
    refresh: 'Refresh',
    dayTitle: 'How the shop is doing',
    daySub: 'Sales, purchases, credit and what spoils soon.',
    sales: 'Sales',
    purchases: 'Purchases',
    credit: 'Credit due',
    stockValue: 'Stock value',
    topTitle: 'Best sellers',
    lowTitle: 'Low stock',
    expiryTitle: 'Expiring soon',
    reorderTitle: 'Reorder',
    noneYet: 'Nothing yet.',
    modelsTitle: 'Models and spend',
    modelsSub: 'Three free models, split by task. No bill — just a daily cap.',
    budgetTitle: "Today's budget",
    creditsLeft: 'credits left',
    callsToday: 'calls today',
    creditsUsed: 'spent',
    modelStatus: { healthy: 'Serving', key_missing: 'No key', cooling: 'Cooling', exhausted: 'Cap reached', idle: 'Idle' },
    callsLabel: 'Calls',
    tokensLabel: 'Tokens',
    latencyLabel: 'Speed',
    rulesTitle: 'Which job goes to which model',
    rulesSub: 'Answers come from the strongest model; on failure the next one takes over automatically.',
    recentCalls: 'Recent calls',
    modeMock: 'Demo mode',
    modeLive: 'Live models',
    unlimited: 'no cap',
    resetsIn: 'resets at midnight UTC',
    loading: 'Loading…',
    retry: 'Try again',
    payment: { cash: 'Cash', upi: 'UPI', credit: 'Credit' },
    startFailed: 'Cannot reach the server. Check that the backend is running.',
    footerNote: 'Meghna — a voice back office for every kirana.',
    hearing: 'Hearing',
    heardNothing: 'Heard nothing',
    thoughtTitle: 'What Meghna is doing',
    thoughtModel: 'Model',
    thoughtAction: 'Action',
    thoughtTool: 'Tool',
    thoughtMemory: 'Memory',
    thoughtLatency: 'Time',
    thoughtSpeech: 'Ears',
  },
};

export const speechLang = Object.fromEntries(
  LANGUAGES.map((entry) => [entry.code, localeFor(entry.code)]),
) as Record<Language, string>;
export const htmlLang = Object.fromEntries(
  LANGUAGES.map((entry) => [entry.code, htmlLangFor(entry.code)]),
) as Record<Language, string>;
