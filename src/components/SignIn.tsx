/**
 * The door: one page, one orange ball, and a tap anywhere on the screen is the only control it has.
 *
 * A phone this shop already signed in goes straight to its PIN question. A new device or a new shop
 * hears the welcome before it touches anything (where the browser keeps sound shut until a gesture,
 * the first touch starts it), gives permission for microphone and camera, then says the language it
 * speaks, a second language, the mobile number, a name and a PIN — every one by voice, with no
 * second button to find. Each question is spoken in Sarvam's voice while the microphone is already
 * open, a beep marks the moment to speak, and every answer is read back before the door moves on. A
 * tap never answers a question, it says the question again: with one control, a person who did not
 * catch it has nowhere else to press.
 *
 * These screens carry their own token set (`ONBOARDING_CSS`): near-black espresso, cream ink, one
 * glowing orange orb, one 24px radius and a serif question. The counter behind the door keeps the
 * app's own paper sheet.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AuthError,
  finishSignUp,
  hearAnswer,
  lookupPhone,
  readDigitsByVoice,
  saveSignUpDetails,
  signIn,
  startSignUp,
  type AuthStatus,
} from '../api';
import { Microphone } from '../lib/capture';
import { copy as COPY } from '../i18n';
import { playListen, playTap, primeAudio } from '../lib/beep';
import { unlockAudioGraphs } from '../lib/live';
import { log } from '../lib/log';
import {
  LANGUAGE_OPTIONS,
  languageEntry,
  languageName,
  languageNames,
  matchSpokenLanguage,
  spokenDigits,
  type Language,
} from '../lib/languages';
import {
  askForVoiceAndCamera,
  micWasGranted,
  microphonePermission,
  rememberMic,
  type MediaAccess,
} from '../lib/permissions';
import { useSpeech } from '../lib/speech';

type Step = 'door' | 'open' | 'allow' | 'lang1' | 'lang2' | 'phone' | 'name' | 'pin' | 'pin2' | 'enter';

type Words = {
  welcome: string;
  opening: string;
  allowPrompt: string;
  allow: string;
  audioDenied: string;
  permissionsNeeded: string;
  cameraDenied: string;
  retry: string;
  somethingWentWrong: string;
  listening: string;
  heard: string;
  orTap: string;
  /** The page has not been touched since it loaded: the browser is holding the microphone shut. */
  wakeEar: string;
  askLanguage: string;
  /** The second question names only what is left: the first language is no longer on offer. */
  askSecond: (first: string, rest: string) => string;
  notUnderstood: (rest: string) => string;
  sameLanguage: (rest: string) => string;
  askPhone: string;
  askPhoneAfter: (first: string, second: string) => string;
  phoneBack: (digits: string) => string;
  phoneAgain: string;
  askName: string;
  nameBack: (name: string) => string;
  nameAgain: string;
  pin: string;
  pinHeard: string;
  pin2: string;
  pinAgain: string;
  enter: string;
  known: string;
  mismatch: string;
  back: string;
  next: string;
  change: string;
};

const WORDS: Record<Language, Words> = {
  hi: {
    welcome: 'नमस्ते! मेघना आपकी दुकान का हिसाब रखेगी। शुरू करने के लिए स्क्रीन पर कहीं भी छुएँ।',
    opening: 'एक मिनट…',
    allowPrompt: 'माइक और कैमरे की परमिशन दीजिए।',
    allow: 'परमिशन दीजिए',
    audioDenied: 'माइक की परमिशन नहीं मिली।',
    permissionsNeeded: 'माइक और कैमरे की परमिशन ज़रूरी है।',
    cameraDenied: 'कैमरे की परमिशन नहीं मिली। आवाज़ से काम चलेगा।',
    retry: 'फिर कोशिश कीजिए',
    somethingWentWrong: 'कुछ गड़बड़ हुई। फिर कोशिश कीजिए।',
    listening: 'सुन रही हूँ…',
    heard: 'आपने कहा',
    orTap: 'न सुनाई दे तो स्क्रीन दबाइए — फिर से सुनाऊँगी।',
    wakeEar: 'माइक शुरू नहीं हुआ। स्क्रीन दबाइए, फिर सुनती हूँ।',
    askLanguage: 'आप कौन सी भाषा बोलते हैं? हिंदी, मराठी या अंग्रेज़ी? बोलिए।',
    askSecond: (first, rest) => `अच्छा, ${first}। अब दूसरी भाषा बोलिए — ${rest}?`,
    notUnderstood: (rest) => `समझ नहीं आया। ${rest} में से बोलिए।`,
    sameLanguage: (rest) => `यह तो पहली भाषा है। ${rest} बोलिए।`,
    askPhone: 'अपना मोबाइल नंबर बोलिए — एक-एक अंक।',
    askPhoneAfter: (first, second) =>
      `${first} और ${second} — ठीक है। अब अपना मोबाइल नंबर बोलिए, एक-एक अंक।`,
    phoneBack: (digits) => `नंबर ${digits} — ठीक है।`,
    phoneAgain: 'नंबर समझ नहीं आया। एक-एक अंक बोलिए।',
    askName: 'अब अपना नाम बोलिए, या अपनी दुकान का नाम।',
    nameBack: (name) => `ठीक, ${name}।`,
    nameAgain: 'नाम समझ नहीं आया। फिर बोलिए।',
    pin: 'चार अंकों का नया पिन चुनिए — बोलिए।',
    pinHeard: 'ठीक। चार अंक मिल गए।',
    pin2: 'अब वही पिन फिर से बोलिए।',
    pinAgain: 'पिन समझ नहीं आया। चार अंक बोलिए।',
    enter: 'अपना पिन बोलिए।',
    known: 'यह नंबर पहले से है। अब अपना पिन बोलिए।',
    mismatch: 'दोनों पिन एक जैसे नहीं हैं। फिर बोलिए।',
    back: 'मिटाइए',
    next: 'आगे',
    change: 'दूसरा नंबर',
  },
  mr: {
    welcome: 'नमस्कार! मेघना तुमच्या दुकानाचा हिशोब ठेवेल. सुरू करण्यासाठी स्क्रीनवर कुठेही दाबा.',
    opening: 'एक मिनिट…',
    allowPrompt: 'माइक आणि कॅमेऱ्याची परवानगी द्या.',
    allow: 'परवानगी द्या',
    audioDenied: 'माइकची परवानगी मिळाली नाही.',
    permissionsNeeded: 'माइक आणि कॅमेऱ्याची परवानगी आवश्यक आहे.',
    cameraDenied: 'कॅमेऱ्याची परवानगी मिळाली नाही. आवाजाने काम चालेल.',
    retry: 'पुन्हा प्रयत्न करा',
    somethingWentWrong: 'काहीतरी चूक झाली. पुन्हा प्रयत्न करा.',
    listening: 'ऐकत आहे…',
    heard: 'तुम्ही म्हणालात',
    orTap: 'ऐकू आले नाही तर स्क्रीनवर दाबा — पुन्हा सांगेन.',
    wakeEar: 'माइक सुरू झाला नाही. स्क्रीनवर दाबा, मग ऐकते.',
    askLanguage: 'तुम्ही कोणती भाषा बोलता? हिंदी, मराठी की इंग्रजी? बोला.',
    askSecond: (first, rest) => `ठीक, ${first}. आता दुसरी भाषा बोला — ${rest}?`,
    notUnderstood: (rest) => `समजले नाही. ${rest} बोला.`,
    sameLanguage: (rest) => `ही तर पहिली भाषा आहे. ${rest} बोला.`,
    askPhone: 'तुमचा मोबाइल नंबर बोला — एक-एक अंक.',
    askPhoneAfter: (first, second) =>
      `${first} आणि ${second} — ठीक आहे. आता तुमचा मोबाइल नंबर बोला, एक-एक अंक.`,
    phoneBack: (digits) => `नंबर ${digits} — ठीक आहे.`,
    phoneAgain: 'नंबर समजला नाही. एक-एक अंक बोला.',
    askName: 'आता तुमचे नाव बोला, किंवा दुकानाचे नाव.',
    nameBack: (name) => `ठीक, ${name}.`,
    nameAgain: 'नाव समजले नाही. पुन्हा बोला.',
    pin: 'चार अंकांचा नवीन पिन निवडा — बोला.',
    pinHeard: 'ठीक. चार अंक मिळाले.',
    pin2: 'आता तोच पिन पुन्हा बोला.',
    pinAgain: 'पिन समजला नाही. चार अंक बोला.',
    enter: 'तुमचा पिन बोला.',
    known: 'हा नंबर आधीच आहे. आता पिन बोला.',
    mismatch: 'दोन्ही पिन जुळत नाहीत. पुन्हा बोला.',
    back: 'पुसा',
    next: 'पुढे',
    change: 'दुसरा नंबर',
  },
  en: {
    welcome: 'Hello! Meghna will keep the accounts of your shop. Touch anywhere on the screen to start.',
    opening: 'One moment…',
    allowPrompt: 'Give permission for the microphone and the camera.',
    allow: 'Give permission',
    audioDenied: 'Microphone permission was not granted.',
    permissionsNeeded: 'Microphone and camera permission is required.',
    cameraDenied: 'Camera permission was not granted. Voice still works.',
    retry: 'Try again',
    somethingWentWrong: 'Something went wrong. Please try again.',
    listening: 'Listening…',
    heard: 'You said',
    orTap: 'If you did not hear it, press the screen and I will say it again.',
    wakeEar: 'The microphone has not started. Press the screen and I will listen.',
    askLanguage: 'Which language do you speak? Hindi, Marathi or English? Say it.',
    askSecond: (first, rest) => `Good, ${first}. Now say your second language — ${rest}?`,
    notUnderstood: (rest) => `I did not catch that. Say ${rest}.`,
    sameLanguage: (rest) => `That is your first language. Say ${rest}.`,
    askPhone: 'Say your mobile number — one digit at a time.',
    askPhoneAfter: (first, second) =>
      `${first} and ${second} — good. Now say your mobile number, one digit at a time.`,
    phoneBack: (digits) => `The number ${digits} — good.`,
    phoneAgain: 'I could not catch the number. Say one digit at a time.',
    askName: 'Now say your name, or the name of your shop.',
    nameBack: (name) => `Good, ${name}.`,
    nameAgain: 'I did not catch the name. Say it again.',
    pin: 'Choose a new four-digit PIN — say it.',
    pinHeard: 'Good. Four digits.',
    pin2: 'Now say the same PIN again.',
    pinAgain: 'I did not catch the PIN. Say four digits.',
    enter: 'Say your PIN.',
    known: 'That number is already a shop. Now your PIN.',
    mismatch: 'The two PINs are not the same. Say it again.',
    back: 'Erase',
    next: 'Next',
    change: 'Another number',
  },
};

/**
 * The language the door opens in, before anyone has told it one: what this phone chose last time,
 * else the phone's own language, else Hindi. Without this an English or Marathi shop heard the whole
 * welcome and the first question in Hindi, and only the PIN came back in its own language.
 */
function doorLanguage(): Language {
  try {
    const saved = window.localStorage.getItem('meghna.lang');
    if (saved === 'hi' || saved === 'mr' || saved === 'en') return saved;
  } catch {
    // Storage can be shut; the phone's own language still answers.
  }
  const browser = (navigator.language || '').toLowerCase();
  if (browser.startsWith('mr')) return 'mr';
  if (browser.startsWith('en')) return 'en';
  return 'hi';
}

/**
 * The door's screen copy, always Hindi: it is the first thing a new owner sees, and it is written for
 * the shopkeeper the door is built for. The voice follows `doorLanguage()` instead, so what is heard
 * is in the language this phone already uses.
 */
const DOOR = {
  name: 'मेघना',
  eyebrow: 'आवाज़ से शुरू · फिर कुछ नहीं छूना',
  headline: 'एक बार छूओ, फिर बस बोलते जाओ',
  body: 'नीचे बड़ा नारंगी बटन दबाओ। माइक और कैमरा की अनुमति दो — उसके बाद दीदी बोलकर भाषा, नंबर और दुकान का नाम पूछेंगी।',
  cta: 'शुरू करने के लिए स्क्रीन छुएँ',
  steps: [
    'स्क्रीन पर सिर्फ़ एक बड़ा नारंगी बटन',
    'उसके बाद कोई बटन नहीं — सिर्फ़ आवाज़',
    'हिंदी, English या मराठी — बोलकर चुनो',
  ],
  allow: 'माइक और कैमरे की परमिशन दीजिए।',
  retry: 'फिर कोशिश कीजिए',
  audioMissing: 'माइक की परमिशन नहीं मिली।',
  permissionNeeded: 'माइक और कैमरे की परमिशन ज़रूरी है।',
  cameraMissing: 'कैमरे की परमिशन नहीं मिली। आवाज़ से काम चलेगा।',
  tapAgain: 'स्क्रीन दबाइए।',
};

/**
 * The door's own system ("Ember Night"): near-black espresso, cream ink, one glowing orange orb
 * with halo rings and bottom ribbons, one radius, and a serif for the question. It lives here rather
 * than in the app sheet because the counter keeps its own paper tokens; the class prefix `dw`
 * keeps the two from ever meeting.
 */
const ONBOARDING_CSS = `
.dw {
  --dw-bg: #120805;
  --dw-bg-top: #1d0d06;
  --dw-ink: #fff3e6;
  --dw-muted: #d6bca8;
  --dw-accent: #ff7a14;
  --dw-accent-hot: #ffb14a;
  --dw-accent-deep: #e2540c;
  --dw-accent-ink: #ffb067;
  --dw-line: rgb(255 233 214 / 15%);
  --dw-radius: 24px;
  --dw-serif: 'Newsreader Variable', 'Noto Sans Devanagari Variable', Georgia, serif;
  --dw-sans: 'Noto Sans Devanagari Variable', 'Inter Variable', system-ui, sans-serif;
  position: relative;
  overflow-x: clip;
  min-height: 100svh;
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: max(clamp(18px, 3.5vw, 40px), env(safe-area-inset-top)) clamp(18px, 4vw, 48px) max(clamp(96px, 14vh, 150px), env(safe-area-inset-bottom));
  background:
    radial-gradient(70% 54% at 50% 40%, rgb(168 62 14 / 42%) 0%, rgb(83 29 6 / 26%) 42%, rgb(18 8 5 / 0%) 72%),
    radial-gradient(44% 34% at 50% 42%, rgb(255 134 44 / 20%) 0%, rgb(18 8 5 / 0%) 76%),
    linear-gradient(180deg, var(--dw-bg-top) 0%, var(--dw-bg) 46%, #0b0402 100%);
  color: var(--dw-ink);
  font-family: var(--dw-sans);
  text-align: center;
  -webkit-tap-highlight-color: transparent;
  overscroll-behavior: none;
}
/* The page behind the door (URL bar, overscroll, safe areas) is the same night, never the paper. */
html.dw-open,
html.dw-open body {
  background: #0d0502;
}
html.dw-open body::before { display: none; }

/* The silk ribbons that close the page along the bottom, as in the reference. Decoration only. */
.dw-waves {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  width: 100%;
  height: clamp(120px, 24vh, 240px);
  z-index: 0;
  pointer-events: none;
}

/* The one control, and it is the whole screen. */
.dw-press {
  position: fixed;
  inset: 0;
  z-index: 2;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  touch-action: manipulation;
}
.dw-press:focus-visible { outline: none; }
.dw-press:disabled { cursor: progress; }

.dw-stack, .dw-panel {
  position: relative;
  z-index: 1;
  display: grid;
  justify-items: center;
  gap: clamp(10px, 2.2vh, 18px);
  width: min(36rem, 100%);
  pointer-events: none;
}

.dw-eyebrow {
  margin: 0;
  font-size: clamp(0.76rem, 2.5vw, 0.86rem);
  font-weight: 600;
  letter-spacing: 0.14em;
  color: var(--dw-accent-ink);
}
.dw-headline {
  margin: 0;
  font-family: var(--dw-serif);
  font-size: clamp(1.7rem, 5.4vw, 2.9rem);
  font-weight: 600;
  line-height: 1.18;
  letter-spacing: -0.01em;
  color: var(--dw-ink);
  text-wrap: balance;
}

/* The orb: the one lit thing on the page, from the reference — an amber crown, an orange body, a hot
   rim along the lower edge, a wide halo glow and two hairline rings around it. The white mic and
   its cream sound waves sit on the glass and are decoration to a reader. */
.dw-orb-wrap {
  position: relative;
  display: grid;
  place-items: center;
  width: var(--dw-orb, clamp(170px, 34vmin, 300px));
  aspect-ratio: 1;
  margin: clamp(2px, 1.2vh, 10px) 0;
}
.dw-orb-door { --dw-orb: clamp(240px, 48vmin, 400px); }
.dw-orb-gate { --dw-orb: clamp(160px, 32vmin, 220px); }
.dw-orb-glow {
  position: absolute;
  inset: -64%;
  border-radius: 50%;
  background: radial-gradient(circle, rgb(255 128 36 / 34%) 0%, rgb(255 110 26 / 14%) 38%, rgb(255 100 20 / 0%) 68%);
  pointer-events: none;
}
.dw-orb-halo {
  position: absolute;
  inset: -13%;
  border: 1px solid rgb(255 160 90 / 22%);
  border-radius: 50%;
  box-shadow: 0 0 26px rgb(255 130 46 / 22%);
  pointer-events: none;
}
.dw-orb-halo::before {
  content: '';
  position: absolute;
  inset: -16%;
  border: 1px solid rgb(255 160 90 / 11%);
  border-radius: 50%;
}
.dw-orb {
  position: relative;
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  border-radius: 50%;
  background-color: var(--dw-accent);
  background-image:
    radial-gradient(circle at 50% 112%, #ffe1a3 0%, #ffc056 11%, rgb(255 192 86 / 0%) 40%),
    radial-gradient(circle at 54% 96%, #ffb240 0%, rgb(255 178 64 / 0%) 46%),
    radial-gradient(circle at 34% 22%, #ffd27a 0%, #ffa336 20%, #ff7f1c 44%, #f2610c 68%, #d44c06 88%, #ff9c3c 100%);
  box-shadow:
    inset 0 2px 2px rgb(255 244 214 / 60%),
    inset 0 -22px 44px rgb(255 166 66 / 28%),
    inset 0 0 0 1.5px rgb(255 200 130 / 46%),
    0 0 0 1px rgb(255 138 52 / 40%),
    0 0 38px 8px rgb(255 122 24 / 52%),
    0 0 110px 34px rgb(255 96 16 / 34%),
    0 30px 80px -20px rgb(255 110 20 / 40%);
  animation: dw-breathe 5s ease-in-out infinite;
  transition: transform 220ms cubic-bezier(0.2, 0.8, 0.2, 1), box-shadow 220ms ease;
}
.dw-orb::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: 50%;
  background-image:
    radial-gradient(ellipse 40% 24% at 32% 15%, rgb(255 255 255 / 46%) 0%, rgb(255 255 255 / 0%) 74%),
    radial-gradient(ellipse 20% 10% at 24% 32%, rgb(255 255 255 / 18%) 0%, rgb(255 255 255 / 0%) 80%);
  box-shadow: inset 0 0 0 2px rgb(255 226 180 / 24%);
  pointer-events: none;
}
.dw-orb-mic {
  position: relative;
  z-index: 1;
  width: 58%;
  height: 58%;
  filter: drop-shadow(0 3px 8px rgb(96 26 4 / 34%));
}
/* While the microphone is open, the halo rings travel outward so the orb visibly listens. */
.dw-orb-wrap[data-listening='true'] .dw-orb { animation-duration: 2.2s; }
.dw-orb-wrap[data-listening='true'] .dw-orb-halo {
  border-color: rgb(255 190 130 / 55%);
  animation: dw-ring 1.6s ease-out infinite;
}
.dw-orb-wrap[data-listening='true'] .dw-orb-halo::before {
  animation: dw-ring 1.6s ease-out 0.55s infinite;
}

/* The door's call to action sits under the orb as the one orange pill; the whole screen is the
   control behind it, so the pill carries no handler of its own. */
.dw-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 48px;
  margin: 0;
  padding: 11px 26px;
  border-radius: 999px;
  background: linear-gradient(180deg, #ffb54d 0%, #ff8a22 46%, #f2630c 100%);
  color: #1c0a03;
  font-size: clamp(0.98rem, 3.4vw, 1.1rem);
  font-weight: 700;
  line-height: 1.25;
  text-wrap: balance;
  box-shadow:
    inset 0 1px 0 rgb(255 236 200 / 65%),
    0 12px 34px -10px rgb(255 122 24 / 72%),
    0 0 0 6px rgb(255 122 24 / 12%);
}
.dw-body {
  margin: 0;
  max-width: 34ch;
  font-size: clamp(0.95rem, 2.8vw, 1.04rem);
  line-height: 1.6;
  color: var(--dw-muted);
}

/* What the voice will do, as a short ledger under the body: three hairline rows, left aligned, so a
   helper beside the owner can read the whole promise at a glance. Nothing here is a control. */
.dw-steps {
  display: grid;
  width: min(28rem, 100%);
  margin: clamp(2px, 1vw, 8px) 0 0;
  padding: 3px 0 0;
  border-top: 1px solid var(--dw-line);
  list-style: none;
  text-align: left;
}
.dw-steps li {
  display: grid;
  grid-template-columns: 2.1rem 1fr;
  align-items: baseline;
  padding: 7px 0;
  border-bottom: 1px solid var(--dw-line);
  font-size: clamp(0.82rem, 2.6vw, 0.9rem);
  line-height: 1.45;
  color: var(--dw-muted);
}
.dw-step-mark {
  font-family: var(--dw-serif);
  font-size: 0.8em;
  font-style: italic;
  letter-spacing: 0.08em;
  color: var(--dw-accent-ink);
}

/* The press is heard on the orb, the way a thumb expects a control to answer. */
.dw-press:hover + .dw-stack .dw-orb { transform: translateY(-2px); }
.dw-press:active + .dw-stack .dw-orb { transform: scale(0.975); animation-play-state: paused; }
.dw-press:focus-visible + .dw-stack .dw-orb { outline: 4px solid #ffe0bf; outline-offset: 12px; }

.dw-mark {
  margin: 0;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.32em;
  color: var(--dw-accent-ink);
}
.dw-prompt {
  display: grid;
  place-items: center;
  margin: 0;
  min-height: 2.9em;
  max-width: 20ch;
  font-family: var(--dw-serif);
  font-size: clamp(1.45rem, 4.4vw, 2.1rem);
  font-weight: 600;
  line-height: 1.34;
  color: var(--dw-ink);
  text-wrap: balance;
}
.dw-who { margin: 0; font-size: 0.9rem; color: var(--dw-muted); }
.dw-listen {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 6px 14px;
  border: 1px solid rgb(255 160 90 / 30%);
  border-radius: 999px;
  background: rgb(255 132 40 / 16%);
  color: #ffd2a6;
  font-size: 0.9rem;
  font-weight: 600;
}
.dw-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #ff9a3e;
  box-shadow: 0 0 10px 2px rgb(255 128 36 / 70%);
  animation: dw-beat 1.1s ease-in-out infinite;
}
.dw-heard { margin: 0; font-size: 0.95rem; color: var(--dw-muted); }
.dw-heard bdi { color: var(--dw-ink); }
.dw-note {
  margin: 0;
  max-width: 26ch;
  padding: 10px 16px;
  border: 1px solid rgb(255 160 90 / 36%);
  border-radius: var(--dw-radius);
  background: rgb(255 122 24 / 16%);
  color: #ffe0c2;
  font-size: 0.95rem;
  font-weight: 600;
  line-height: 1.4;
}
.dw-hint { margin: 0; font-size: 0.82rem; letter-spacing: 0.04em; color: var(--dw-muted); }

/* The door is a blind-friendly, text-free surface: the voice carries every word. Copy stays in the
   tree as a visually hidden live region so screen readers still announce it. */
.dw-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}

@keyframes dw-breathe {
  0%, 100% { transform: scale(1); }
  50% { transform: scale(1.028); }
}
@keyframes dw-beat {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.45; transform: scale(0.8); }
}
@keyframes dw-ring {
  0% { transform: scale(0.94); opacity: 0.75; }
  100% { transform: scale(1.22); opacity: 0; }
}

/* A keyboard finds the whole-screen button, so the ring sits on the orb and the mark it owns. */
.dw-press:focus-visible + .dw-panel .dw-orb { outline: 4px solid #ffe0bf; outline-offset: 12px; }
.dw-press:focus-visible + .dw-panel .dw-mark {
  outline: 3px solid #ffe0bf;
  outline-offset: 6px;
  border-radius: 6px;
}

@media (max-height: 720px) {
  .dw { padding: 16px 16px clamp(84px, 16vh, 120px); }
  .dw-stack, .dw-panel { gap: 10px; }
  .dw-orb-door { --dw-orb: clamp(190px, 42vmin, 300px); }
  .dw-orb-gate { --dw-orb: clamp(132px, 28vmin, 180px); }
  .dw-headline { font-size: clamp(1.5rem, 4.6vw, 2.1rem); }
  .dw-steps li { padding: 6px 0; }
  .dw-waves { height: 110px; }
}

@media (prefers-reduced-motion: reduce) {
  .dw-orb { animation: none; transition: none; }
  .dw-dot, .dw-orb-halo, .dw-orb-halo::before,
  .dw-orb-wrap[data-listening='true'] .dw-orb-halo,
  .dw-orb-wrap[data-listening='true'] .dw-orb-halo::before { animation: none; }
}
`;

/** How many digits a mobile number and a PIN have. One place, so the door and the voice agree. */
const PHONE_DIGITS = 10;
const PIN_DIGITS = 4;
/** How long one question waits for an answer, and how long a pause ends it. */
const LISTEN_MS = 8000;
const PAUSE_MS = 750;
/** The steps that ask a question and open the ear. */
const ASKING: Step[] = ['lang1', 'lang2', 'phone', 'name', 'pin', 'pin2', 'enter'];

/**
 * The lit orb from the reference: a white microphone and cream sound-wave arcs on the glowing
 * sphere, with a wide halo and two hairline rings behind it. Decoration only — the words beside it
 * carry the meaning, so it is hidden from a reader.
 */
function VoiceOrb({ size, listening }: { size: 'door' | 'gate'; listening?: boolean }) {
  return (
    <span
      className={`dw-orb-wrap dw-orb-${size}`}
      data-listening={listening ? 'true' : undefined}
      aria-hidden="true"
    >
      <span className="dw-orb-glow" />
      <span className="dw-orb-halo" />
      <span className="dw-orb">
        <svg className="dw-orb-mic" viewBox="0 0 120 120" fill="none">
          <g stroke="#ffd8b2" strokeWidth="5.5" strokeLinecap="round" opacity="0.92">
            <path d="M45 41c-6 6-6 18 0 24" />
            <path d="M34 33c-11 11-11 31 0 42" />
            <path d="M75 41c6 6 6 18 0 24" />
            <path d="M86 33c11 11 11 31 0 42" />
          </g>
          <rect x="51" y="20" width="18" height="33" rx="9" fill="#fffaf2" />
          <path d="M41 55a19 19 0 0 0 38 0" stroke="#fffaf2" strokeWidth="6" strokeLinecap="round" />
          <path d="M60 74v10M50 86h20" stroke="#fffaf2" strokeWidth="6" strokeLinecap="round" />
        </svg>
      </span>
    </span>
  );
}

/** The flowing orange ribbons that close the bottom of every door and gate screen. Decoration only. */
function DoorWaves() {
  return (
    <svg
      className="dw-waves"
      viewBox="0 0 851 300"
      preserveAspectRatio="none"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id="dw-wave-a" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#ff7a14" stopOpacity="0" />
          <stop offset="0.28" stopColor="#ff8a22" stopOpacity="0.52" />
          <stop offset="0.62" stopColor="#ffb14a" stopOpacity="0.86" />
          <stop offset="1" stopColor="#ff7a14" stopOpacity="0.34" />
        </linearGradient>
        <linearGradient id="dw-wave-b" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#e2580c" stopOpacity="0" />
          <stop offset="0.34" stopColor="#ff7a14" stopOpacity="0.5" />
          <stop offset="0.8" stopColor="#ffa23e" stopOpacity="0.72" />
          <stop offset="1" stopColor="#c94708" stopOpacity="0.3" />
        </linearGradient>
        <filter id="dw-wave-glow" x="-10%" y="-40%" width="120%" height="180%">
          <feGaussianBlur stdDeviation="11" />
        </filter>
      </defs>
      <g filter="url(#dw-wave-glow)" opacity="0.55">
        <path d="M0 150C130 110 210 190 330 170S520 60 660 70s150 40 191 30v200H0Z" fill="url(#dw-wave-a)" />
      </g>
      <path d="M0 190C120 130 220 215 360 190S540 95 690 105s130 20 161 15v180H0Z" fill="url(#dw-wave-b)" />
      <path d="M0 228C150 182 260 252 400 232S600 162 740 152s90 5 111 10v138H0Z" fill="#0b0402" fillOpacity="0.6" />
      <path
        d="M0 190C120 130 220 215 360 190S540 95 690 105s130 20 161 15"
        fill="none"
        stroke="#ffc06a"
        strokeOpacity="0.66"
        strokeWidth="2"
      />
    </svg>
  );
}

/** The name as it is written: no full stop, no question mark, one line. */
function cleanName(heard: string): string {
  return heard
    .replace(/[।.?!,]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * A sentence that never ends must not hold the door shut: the question after it waits at most this
 * long, because a phone can pause the audio while it shows its own permission dialog.
 */
const WAIT_CAP_MS = 12000;
function capped<T>(promise: Promise<T>, ms = WAIT_CAP_MS): Promise<T | null> {
  return Promise.race([
    promise,
    new Promise<null>((resolve) => {
      window.setTimeout(() => resolve(null), ms);
    }),
  ]);
}

/** Paint the browser chrome and overscroll area in the door's night while a door screen is up. */
function useDoorChrome() {
  useEffect(() => {
    const root = document.documentElement;
    const meta = document.querySelector('meta[name="theme-color"]');
    const previous = meta?.getAttribute('content');
    root.classList.add('dw-open');
    meta?.setAttribute('content', '#120805');
    return () => {
      root.classList.remove('dw-open');
      if (previous != null) meta?.setAttribute('content', previous);
    };
  }, []);
}

export default function SignIn(props: { status: AuthStatus; onSignedIn: (status: AuthStatus) => void }) {
  useDoorChrome();
  // A phone this shop already signed in needs only the PIN: the binding supplies the number.
  const recognised =
    props.status.device.known && !props.status.device.revoked && props.status.device.has_owner;

  const speech = useSpeech();
  const mic = useRef<Microphone | null>(null);
  /** Every listening script is stamped; a later stamp means the earlier one must stop talking. */
  const run = useRef(0);
  /** The welcome is one sentence, held here so a touch anywhere and the button share it. */
  const greeting = useRef<Promise<boolean> | null>(null);
  /** Whether the browser still has its own permission dialog to show for this phone. */
  const willAsk = useRef(true);
  /**
   * A miss speaks this one line and listens again. The question is not repeated after it: hearing the
   * same mistake twice and then the whole question again is what made the door sound broken.
   */
  const retry = useRef('');
  /** Consecutive captures that could not open the ear at all. */
  const earMisses = useRef(0);
  /** A question parked because the microphone graph was suspended: the next touch resumes it. */
  const needsTap = useRef(false);

  const [step, setStep] = useState<Step>('door');
  const [language, setLanguage] = useState<Language>(doorLanguage);
  const [second, setSecond] = useState<Language | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [nudge, setNudge] = useState('');
  const [heard, setHeard] = useState('');
  const [note, setNote] = useState('');
  const [listening, setListening] = useState(false);
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [access, setAccess] = useState<MediaAccess | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [phone, setPhone] = useState('');
  const [name, setName] = useState('');
  const [firstPin, setFirstPin] = useState('');
  const [owner, setOwner] = useState('');
  const [shop, setShop] = useState('');

  const words = WORDS[language];

  /** One question, in the language it is asked in. */
  /** The languages still on offer at this step: once the first is picked, it is not one of them. */
  const onOffer = (at: Step): Language[] => {
    const all = LANGUAGE_OPTIONS.map((option) => option.value);
    return at === 'lang2' ? all.filter((code) => code !== language) : all;
  };
  const choiceList = (at: Step) => languageNames(language, onOffer(at));

  const question = (at: Step): string => {
    if (at === 'lang1') return words.askLanguage;
    if (at === 'lang2') {
      return words.askSecond(languageName(language, language), choiceList('lang2'));
    }
    if (at === 'phone') {
      return second
        ? words.askPhoneAfter(languageEntry(language).label, languageEntry(second).label)
        : words.askPhone;
    }
    if (at === 'name') return words.askName;
    if (at === 'pin') return words.pin;
    if (at === 'pin2') return words.pin2;
    return owner ? `${owner}, ${words.enter}` : words.enter;
  };

  /**
   * The welcome plays once, so a touch anywhere and the button share one sentence instead of starting
   * it over. A browser that refused to start it at all leaves it owed, and the next touch tries again.
   */
  const said = speech.speakAsync;
  const sayWelcome = useCallback(() => {
    if (!greeting.current) {
      const spoken = said(WORDS[language].welcome, language);
      greeting.current = spoken;
      void spoken.then((heard) => {
        if (!heard) greeting.current = null;
      });
    }
    return greeting.current;
  }, [said, language]);

  useEffect(() => {
    if (step !== 'door') return;
    // The two sentences the door needs first are downloaded now, so the press speaks at once.
    void speech.prefetch(WORDS[language].welcome, language);
    void speech.prefetch(WORDS[language].askLanguage, language);
    // Tried before any touch: a browser that already trusts this page plays the welcome as the door
    // appears, so a person who cannot see the screen is told what it is before finding it. Where the
    // browser refuses sound until a gesture, the attempt costs nothing and the first touch starts it.
    void sayWelcome();
    // Read here, before any dialog opens: a phone that already granted the microphone hears nothing
    // about permissions, and one that has not is told once, over the browser's own dialog.
    let alive = true;
    void microphonePermission().then((state) => {
      if (alive) willAsk.current = !(state === 'granted' || micWasGranted());
    });
    // One listener for the whole door: a touch anywhere starts the welcome, the button joins it.
    const wake = () => {
      // Unlocked synchronously, inside the gesture, before anything awaits: a phone grants an audio
      // graph the right to run only while the finger is down. The beep, the welcome and the ear each
      // own a graph, so a touch has to repair all three — this is what a reloaded page was missing.
      primeAudio();
      unlockAudioGraphs((mic.current ??= new Microphone()));
      void sayWelcome();
      // A question that gave up because the graph was suspended is waiting for exactly this touch.
      if (needsTap.current) {
        needsTap.current = false;
        setAttempt((count) => count + 1);
      }
    };
    window.addEventListener('pointerdown', wake);
    window.addEventListener('keydown', wake);
    return () => {
      alive = false;
      window.removeEventListener('pointerdown', wake);
      window.removeEventListener('keydown', wake);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sayWelcome, step]);

  const fail = (error: unknown) => {
    const message = error instanceof AuthError ? error.message : words.somethingWentWrong;
    setNote(message);
    setBusy(false);
    // Said, not only shown, and without the whole question behind it: the owner is listening.
    retry.current = message;
    setAttempt((count) => count + 1);
  };

  /** Stops whatever is listening, so a tap and a voice never race for the same answer. */
  const quieten = () => {
    run.current += 1;
    mic.current?.finishNow();
    setListening(false);
  };

  /**
   * The permission the door cannot work without. The browser only shows its own dialog from a real
   * call, so the door press and the retry button both come through here.
   */
  const openDoor = async () => {
    primeAudio();
    // Inside the press, before the first await: the ear's graph is created and resumed here so the
    // questions that follow have a microphone that is already running.
    unlockAudioGraphs((mic.current ??= new Microphone()));
    log('door: press', { step, language, recognised });
    setNote('');
    setHeard('');
    setNudge('');
    setAttempt(0);
    setStep('open');
    // The speaker is unlocked by this press, so the welcome starts here — at once, from the cache.
    const welcome = sayWelcome();
    // Asked for inside the gesture and not awaited before, or the browser keeps its dialog shut.
    const granting = askForVoiceAndCamera();
    void speech.prefetch(WORDS[language].askLanguage, language);
    const result = await granting;
    setAccess(result);
    rememberMic(result.audio);
    log('door: permissions', { audio: result.audio, video: result.blocked ?? 'ok' });
    if (!result.audio) {
      const line = `${words.audioDenied} ${words.permissionsNeeded}`;
      setNote(`${DOOR.audioMissing} ${DOOR.permissionNeeded} ${DOOR.tapAgain}`);
      await speech.speakAsync(line, language);
      setStep('allow');
      return;
    }
    // The welcome finishes before the next line is spoken, but never holds the door shut.
    await capped(welcome);
    // Said once, and only when the browser actually had a dialog to show.
    if (willAsk.current) {
      willAsk.current = false;
      await speech.speakAsync(words.allowPrompt, language);
    }
    if (result.blocked === 'video') {
      setNote(DOOR.cameraMissing);
      await speech.speakAsync(words.cameraDenied, language);
    }
    setAttempt(0);
    setStep(recognised ? 'enter' : 'lang1');
  };

  /** The retry control on the permission screen: the only way back from a refused microphone. */
  const askAgain = async () => {
    primeAudio();
    unlockAudioGraphs((mic.current ??= new Microphone()));
    setAsking(true);
    setNote('');
    const result = await askForVoiceAndCamera();
    setAsking(false);
    setAccess(result);
    rememberMic(result.audio);
    log('door: permissions retried', {
      audio: result.audio,
      video: result.blocked === 'video' ? 'blocked' : 'ok',
    });
    if (!result.audio) {
      const line = `${words.audioDenied} ${words.permissionsNeeded}`;
      setNote(`${DOOR.audioMissing} ${DOOR.permissionNeeded} ${DOOR.tapAgain}`);
      await speech.speakAsync(line, language);
      return;
    }
    setAttempt(0);
    setStep(recognised ? 'enter' : 'lang1');
  };

  const identify = async (number: string) => {
    setBusy(true);
    setNote('');
    try {
      const found = await lookupPhone(number);
      setBusy(false);
      if (found.language) setLanguage(found.language);
      if (found.exists) {
        setOwner(found.owner_name ?? '');
        setShop(found.shop_name ?? '');
        setStep('enter');
        return;
      }
      setStep('name');
    } catch (error) {
      fail(error);
    }
  };

  /** Both languages go in one write, the moment the second one is heard. */
  const keepLanguages = async (primary: Language, secondary: Language) => {
    setBusy(true);
    setNote('');
    try {
      const started = await startSignUp();
      setToken(started.token);
      await saveSignUpDetails({
        token: started.token,
        language: primary,
        secondary_language: secondary,
      });
      setBusy(false);
      setNudge('');
      setAttempt(0);
      setStep('phone');
    } catch (error) {
      fail(error);
    }
  };

  const keepName = async (said: string) => {
    if (!token) return;
    setBusy(true);
    setNote('');
    setName(said);
    try {
      await saveSignUpDetails({ token, name: said });
      setBusy(false);
      // The name is read back before the PIN, so a misheard name is heard before it is stored.
      await speech.speakAsync(words.nameBack(said), language);
      void speech.prefetch(question('pin'), language);
      setNudge('');
      setAttempt(0);
      setStep('pin');
    } catch (error) {
      fail(error);
    }
  };

  const keepNumber = async (digits: string) => {
    setPhone(digits);
    if (!token) return;
    try {
      await saveSignUpDetails({ token, phone: digits, language, secondary_language: second });
    } catch {
      // The number is asked again at the PIN step; losing this write must not stop the door.
    }
  };

  /** One answer, from the voice, and the read-back that follows it. */
  const acceptDigits = async (at: Step, digits: string) => {
    setHeard('');
    setNote('');
    setNudge('');
    if (at === 'phone') {
      await keepNumber(digits);
      const back = words.phoneBack(spokenDigits(digits, language));
      await speech.speakAsync(back, language);
      await identify(digits);
      return;
    }
    if (at === 'pin') {
      setFirstPin(digits);
      setNudge(words.pinHeard);
      setAttempt(0);
      setStep('pin2');
      return;
    }
    if (at === 'pin2') {
      await finishPin(digits);
      return;
    }
    await doLogin(digits);
  };

  /** The language the voice named is the answer, and it closes the question like a spoken word. */
  const chooseLanguage = async (picked: Language) => {
    if (busy || step === 'door') return;
    quieten();
    playTap();
    setHeard('');
    setNote('');
    if (step === 'lang1') {
      setLanguage(picked);
      setNudge('');
      setAttempt(0);
      setStep('lang2');
      return;
    }
    if (picked === language) {
      // One line for the mistake, then the ear again: the question is not put behind it.
      again(words.sameLanguage(choiceList(step)));
      return;
    }
    setSecond(picked);
    await keepLanguages(language, picked);
  };

  /** A miss speaks one short line and the ear opens again; the whole question is not put behind it. */
  const again = (line: string) => {
    setNote(line);
    retry.current = line;
    setAttempt((count) => count + 1);
  };

  /**
   * A tap anywhere says the question again, whole: the screen is the only control the door has, so a
   * thumb that is not sure what it just heard can ask once more without hunting for a button.
   */
  const retap = () => {
    if (busy || step === 'door' || step === 'open' || step === 'allow') return;
    playTap();
    quieten();
    retry.current = '';
    setHeard('');
    setNote('');
    setNudge('');
    setAttempt((count) => count + 1);
  };

  /**
   * The ear, reopened: a stream that died or was refused once is thrown away and asked for again, so
   * one bad capture never leaves the owner with a microphone that quietly stopped listening.
   */
  const reopenEar = async (): Promise<boolean> => {
    if (mic.current?.refused || mic.current?.dead) {
      mic.current?.close();
      mic.current = null;
    }
    mic.current ??= new Microphone();
    return Boolean(await mic.current.open());
  };

  /**
   * Counts an ear that would not open. Two in a row means the browser has taken the microphone away
   * and the permission screen is the only way back; anything less is retried. True means stop asking.
   */
  const earLost = async (): Promise<boolean> => {
    if (await reopenEar()) {
      earMisses.current = 0;
      return false;
    }
    if ((earMisses.current += 1) < 2) return false;
    earMisses.current = 0;
    setStep('allow');
    const line = `${words.audioDenied} ${words.permissionsNeeded}`;
    setNote(line);
    await speech.speakAsync(line, language);
    return true;
  };

  /**
   * One line per screen, so the log reads as the walk the owner took — door, language, name, PIN —
   * instead of a pile of events with no order.
   */
  useEffect(() => {
    log('door: step', { step, language });
  }, [step, language]);

  /**
   * One question, spoken, then the ear opens by itself and a beep marks the moment to speak. A miss
   * is answered with its own short line and the ear opens again: the question itself is not repeated,
   * because hearing the same thing twice is what made the door sound broken.
   */
  useEffect(() => {
    if (!ASKING.includes(step)) return;
    const mine = ++run.current;
    const ask = question(step);
    // The language question itself is asked in the language the door already speaks — the phone's,
    // or Hindi when it has nothing to go on — so an English phone is not asked in Hindi.
    const said = language;
    const next = ASKING[ASKING.indexOf(step) + 1];

    void (async () => {
      // A voice that cannot speak must never close a door the owner can only hear: the line is lost,
      // the ear still opens, and the miss path asks again. Throwing here looped forever silently.
      const say = async (line: string) => {
        try {
          await speech.speakAsync(line, said);
        } catch (error) {
          console.warn('[door] line could not be spoken', { line, language: said, error });
        }
      };
      const miss = retry.current;
      retry.current = '';
      // The step and which line was spoken, never what the owner says: a name and a phone number stay
      // out of the container log, the stage they were heard at does not.
      log('door: asking', { step, language: said, attempt, miss: Boolean(miss) });
      if (miss) {
        await say(miss);
      } else {
        if (nudge) {
          await say(nudge);
          if (run.current !== mine) return;
        }
        await say(ask);
      }
      if (run.current !== mine) return;
      // The next question is downloaded while this one is answered, so it never opens with silence.
      if (next) void speech.prefetch(question(next), language);

      playListen();
      setListening(true);
      mic.current ??= new Microphone();
      const clip = await mic.current.capture({ maxMs: LISTEN_MS, silenceMs: PAUSE_MS });
      if (run.current !== mine) return;
      setListening(false);

      if (!clip) {
        if (mic.current?.needsGesture) {
          // The browser is holding the microphone graph shut because this page has not been touched
          // since it loaded. Say that once and wait for the touch: the handler above resumes the
          // graph and asks this question again. Repeating "not understood" here was the stuck
          // onboarding — a question asked into a microphone that was never open.
          earMisses.current = 0;
          retry.current = '';
          setNote(words.wakeEar);
          needsTap.current = true;
          await say(words.wakeEar);
          return;
        }
        // Nothing was heard, or the stream under us died. The ear is reopened rather than sent back to
        // the permission screen, and the same short line is not the whole question over again.
        if (await earLost()) return;
        if (run.current !== mine) return;
        if (step === 'phone' || step === 'pin' || step === 'pin2' || step === 'enter') {
          again(step === 'phone' ? words.phoneAgain : words.pinAgain);
        } else {
          again(step === 'name' ? words.nameAgain : words.notUnderstood(choiceList(step)));
        }
        return;
      }
      earMisses.current = 0;

      try {
        if (step === 'phone' || step === 'pin' || step === 'pin2' || step === 'enter') {
          const result = await readDigitsByVoice(clip.blob, language);
          if (run.current !== mine) return;
          if (result.heard) setHeard(result.heard.trim());
          const want = step === 'phone' ? PHONE_DIGITS : PIN_DIGITS;
          const digits = result.digits.replace(/\D/g, '');
          if (digits.length < want) {
            again(step === 'phone' ? words.phoneAgain : words.pinAgain);
            return;
          }
          quieten();
          await acceptDigits(step, digits.slice(0, want));
          return;
        }

        const answer = await hearAnswer(clip.blob, language);
        if (run.current !== mine) return;
        log('door: heard', { step, chars: answer.length });
        if (answer) setHeard(answer);

        if (step === 'name') {
          const clean = cleanName(answer);
          if (!clean) {
            again(words.nameAgain);
            return;
          }
          quieten();
          await keepName(clean);
          return;
        }

        const picked = matchSpokenLanguage(answer);
        if (!picked) {
          again(words.notUnderstood(choiceList(step)));
          return;
        }
        quieten();
        await chooseLanguage(picked);
      } catch (error) {
        if (run.current !== mine) return;
        setListening(false);
        // A capture that broke is treated like one that heard nothing: the ear is reopened, counted
        // the same way, and the message is said once instead of the question being repeated behind it.
        if (await earLost()) return;
        if (run.current !== mine) return;
        fail(error);
      }
    })();

    return () => {
      run.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, attempt]);

  const finishPin = async (chosen: string) => {
    if (chosen !== firstPin) {
      setFirstPin('');
      setStep('pin');
      // The mismatch is the whole answer: the PIN question is not repeated behind it.
      again(words.mismatch);
      return;
    }
    if (!token) return;
    setBusy(true);
    setNote('');
    try {
      const next = await finishSignUp({ token, pin: chosen, shop_name: name || undefined });
      props.onSignedIn(next);
    } catch (error) {
      setFirstPin('');
      fail(error);
      setStep('pin');
    }
  };

  const doLogin = async (code: string) => {
    setBusy(true);
    setNote('');
    try {
      // Empty number on a recognised phone: the cookie's device binding is the number.
      const next = await signIn(phone, code);
      props.onSignedIn(next);
    } catch (error) {
      fail(error);
    }
  };

  if (step === 'door') {
    return (
      <main className="dw dw-door">
        <style>{ONBOARDING_CSS}</style>
        <DoorWaves />
        {/* The one control, and it is the whole screen: a thumb finds the door from anywhere. */}
        <button
          type="button"
          className="dw-press"
          onClick={() => void openDoor()}
          aria-label={DOOR.cta}
        />
        <div className="dw-stack">
          <VoiceOrb size="door" />
          {/* One short visible cue under the orb for a helper beside the owner; the voice carries the rest. */}
          <p className="dw-cta">{DOOR.cta}</p>
          <div className="dw-sr">
            <h1>{DOOR.name}</h1>
            <p>{DOOR.headline}</p>
            <p>{DOOR.body}</p>
            <p>{DOOR.cta}</p>
          </div>
        </div>
      </main>
    );
  }

  if (step === 'open') {
    return (
      <main className="dw dw-gate" data-step={step} aria-busy="true">
        <style>{ONBOARDING_CSS}</style>
        <DoorWaves />
        <div className="dw-panel">
          <VoiceOrb size="gate" listening />
          <div className="dw-sr">
            <h1>{DOOR.name}</h1>
            <p aria-live="polite">{note || words.opening}</p>
          </div>
        </div>
      </main>
    );
  }

  if (step === 'allow') {
    const hint = access?.audio === false ? DOOR.retry : DOOR.allow;
    return (
      <main className="dw dw-gate" data-step={step}>
        <style>{ONBOARDING_CSS}</style>
        <DoorWaves />
        {/* The browser's own permission prompt needs a gesture: the whole screen is that gesture. */}
        <button
          type="button"
          className="dw-press"
          onClick={() => void askAgain()}
          disabled={asking}
          aria-label={hint}
        />
        <div className="dw-panel">
          <VoiceOrb size="gate" listening={asking} />
          <div className="dw-sr">
            <h1>{DOOR.name}</h1>
            <p aria-live="polite">{note || hint}</p>
          </div>
        </div>
      </main>
    );
  }

  const line = nudge || question(step);

  return (
    <main className="dw dw-gate" data-step={step}>
      <style>{ONBOARDING_CSS}</style>
      <DoorWaves />
      {/* One control, and it is the whole screen: a tap anywhere says the question again. */}
      <button
        type="button"
        className="dw-press"
        onClick={retap}
        disabled={busy}
        aria-label={`${line} ${words.orTap}`}
      />
      <div className="dw-panel">
        <VoiceOrb size="gate" listening={listening} />
        {/* Text-free by design: only the orb is shown; the voice asks, and a reader hears this live. */}
        <div className="dw-sr">
          <h1>{DOOR.name}</h1>
          <p aria-live="polite">{line}</p>
          {shop && step === 'enter' ? <p>{shop}</p> : null}
          {listening ? <p>{words.listening}</p> : null}
          {heard ? (
            <p>
              {words.heard}: <bdi>{heard}</bdi>
            </p>
          ) : null}
          {note ? (
            <p role="alert">{note}</p>
          ) : null}
          <p>{words.orTap}</p>
        </div>
      </div>
    </main>
  );
}

/**
 * The counter's door. A phone that reloads is already signed in, but no browser gives a page a
 * microphone or a socket until it is touched: this is that touch, and the counter it opens is the
 * same page with the ear already awake. Same one control — the whole screen — as the door above.
 */
export function Door({ language, onOpen }: { language: Language; onOpen: () => void }) {
  useDoorChrome();
  const words = COPY[language];
  return (
    <main className="dw dw-door" data-door="counter">
      <style>{ONBOARDING_CSS}</style>
      <DoorWaves />
      <button type="button" className="dw-press" onClick={onOpen} aria-label={words.doorStart} />
      <div className="dw-stack">
        <VoiceOrb size="door" />
        <div className="dw-sr">
          <p>{words.orbName}</p>
          <h1>{words.doorOnce}</h1>
          <p>{words.doorStart}</p>
        </div>
      </div>
    </main>
  );
}

/** The gate's wait, in the door's own paper: the mark, one line, nothing to press. */
export function DoorLoading() {
  useDoorChrome();
  return (
    <main className="dw dw-status" data-step="open" aria-busy="true">
      <style>{ONBOARDING_CSS}</style>
      <DoorWaves />
      <div className="dw-panel">
        <VoiceOrb size="gate" listening />
        <div className="dw-sr">
          <h1>{DOOR.name}</h1>
          <p aria-live="polite">एक मिनट…</p>
        </div>
      </div>
    </main>
  );
}

/** The gate did not answer. Same one control as the door: a tap anywhere tries again. */
export function DoorTrouble({ onRetry }: { onRetry: () => void }) {
  useDoorChrome();
  return (
    <main className="dw dw-status" data-step="trouble">
      <style>{ONBOARDING_CSS}</style>
      <DoorWaves />
      <button type="button" className="dw-press" onClick={onRetry} aria-label="फिर कोशिश करें" />
      <div className="dw-panel">
        <VoiceOrb size="gate" />
        <div className="dw-sr">
          <h1>{DOOR.name}</h1>
          <p role="alert">सर्वर से बात नहीं हो रही। फिर कोशिश कीजिए।</p>
          <p>स्क्रीन दबाइए — फिर कोशिश करूँगी।</p>
        </div>
      </div>
    </main>
  );
}
