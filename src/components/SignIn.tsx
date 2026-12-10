/**
 * The door: one orange button that fills the screen, and after it nothing but the voice.
 *
 * A phone this shop already signed in goes straight to its PIN pad. A new device or a new shop
 * hears the welcome once, gives permission for microphone and camera, then says — or taps — the
 * language it speaks, a second language, the mobile number, a name and a PIN. Every question is
 * spoken in Sarvam's voice while the microphone is already open, a beep marks the moment to speak,
 * and every answer is read back before the door moves on.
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
import { playListen, playTap, primeAudio } from '../lib/beep';
import {
  LANGUAGES,
  languageEntry,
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
  start: string;
  tapHint: string;
  welcome: string;
  opening: string;
  allowPrompt: string;
  allow: string;
  audioDenied: string;
  permissionsNeeded: string;
  cameraDenied: string;
  retry: string;
  listening: string;
  heard: string;
  orTap: string;
  askLanguage: string;
  askSecond: (first: string) => string;
  notUnderstood: string;
  sameLanguage: string;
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
    start: 'स्क्रीन पर दबाइए',
    tapHint: 'शुरू करने के लिए',
    welcome: 'नमस्ते! मेघना आपकी दुकान का हिसाब रखेगी। शुरू करने के लिए स्क्रीन पर दबाइए।',
    opening: 'एक मिनट…',
    allowPrompt: 'माइक और कैमरे की परमिशन दीजिए।',
    allow: 'परमिशन दीजिए',
    audioDenied: 'माइक की परमिशन नहीं मिली।',
    permissionsNeeded: 'माइक और कैमरे की परमिशन ज़रूरी है।',
    cameraDenied: 'कैमरे की परमिशन नहीं मिली। आवाज़ से काम चलेगा।',
    retry: 'फिर कोशिश कीजिए',
    listening: 'सुन रही हूँ…',
    heard: 'आपने कहा',
    orTap: 'बोलिए, या स्क्रीन पर दबाइए',
    askLanguage: 'आप कौन सी भाषा बोलते हैं? हिंदी, मराठी या अंग्रेज़ी? बोलिए, या नीचे दबाइए।',
    askSecond: (first) => `अच्छा, ${first}। अब दूसरी भाषा बोलिए — हिंदी, मराठी या अंग्रेज़ी? या नीचे दबाइए।`,
    notUnderstood: 'समझ नहीं आया। हिंदी, मराठी या अंग्रेज़ी में से बोलिए, या नीचे दबाइए।',
    sameLanguage: 'यह तो पहली भाषा है। दूसरी भाषा बोलिए।',
    askPhone: 'अपना मोबाइल नंबर बोलिए — एक-एक अंक। या नीचे अंक दबाइए।',
    askPhoneAfter: (first, second) =>
      `${first} और ${second} — ठीक है। अब अपना मोबाइल नंबर बोलिए, या नीचे अंक दबाइए।`,
    phoneBack: (digits) => `नंबर ${digits} — ठीक है।`,
    phoneAgain: 'नंबर समझ नहीं आया। एक-एक अंक बोलिए, या अंक दबाइए।',
    askName: 'अब अपना नाम बोलिए, या अपनी दुकान का नाम।',
    nameBack: (name) => `ठीक, ${name}।`,
    nameAgain: 'नाम समझ नहीं आया। फिर बोलिए।',
    pin: 'चार अंकों का नया पिन चुनिए — बोलिए या दबाइए।',
    pinHeard: 'ठीक। चार अंक मिल गए।',
    pin2: 'अब वही पिन फिर से बोलिए या दबाइए।',
    pinAgain: 'पिन समझ नहीं आया। चार अंक बोलिए, या दबाइए।',
    enter: 'अपना पिन बोलिए या दबाइए।',
    known: 'यह नंबर पहले से है। अब अपना पिन डालिए।',
    mismatch: 'दोनों पिन एक जैसे नहीं हैं। फिर डालिए।',
    back: 'मिटाइए',
    next: 'आगे',
    change: 'दूसरा नंबर',
  },
  mr: {
    start: 'स्क्रीनवर दाबा',
    tapHint: 'सुरू करण्यासाठी',
    welcome: 'नमस्कार! मेघना तुमच्या दुकानाचा हिशोब ठेवेल. सुरू करण्यासाठी स्क्रीनवर दाबा.',
    opening: 'एक मिनिट…',
    allowPrompt: 'माइक आणि कॅमेऱ्याची परवानगी द्या.',
    allow: 'परवानगी द्या',
    audioDenied: 'माइकची परवानगी मिळाली नाही.',
    permissionsNeeded: 'माइक आणि कॅमेऱ्याची परवानगी आवश्यक आहे.',
    cameraDenied: 'कॅमेऱ्याची परवानगी मिळाली नाही. आवाजाने काम चालेल.',
    retry: 'पुन्हा प्रयत्न करा',
    listening: 'ऐकत आहे…',
    heard: 'तुम्ही म्हणालात',
    orTap: 'बोला, किंवा स्क्रीनवर दाबा',
    askLanguage: 'तुम्ही कोणती भाषा बोलता? हिंदी, मराठी की इंग्रजी? बोला, किंवा खाली दाबा.',
    askSecond: (first) => `ठीक, ${first}. आता दुसरी भाषा बोला — हिंदी, मराठी की इंग्रजी? किंवा खाली दाबा.`,
    notUnderstood: 'समजले नाही. हिंदी, मराठी की इंग्रजी बोला, किंवा खाली दाबा.',
    sameLanguage: 'ही तर पहिली भाषा आहे. दुसरी भाषा बोला.',
    askPhone: 'तुमचा मोबाइल नंबर बोला — एक-एक अंक. किंवा खाली अंक दाबा.',
    askPhoneAfter: (first, second) =>
      `${first} आणि ${second} — ठीक आहे. आता तुमचा मोबाइल नंबर बोला, किंवा खाली अंक दाबा.`,
    phoneBack: (digits) => `नंबर ${digits} — ठीक आहे.`,
    phoneAgain: 'नंबर समजला नाही. एक-एक अंक बोला, किंवा अंक दाबा.',
    askName: 'आता तुमचे नाव बोला, किंवा दुकानाचे नाव.',
    nameBack: (name) => `ठीक, ${name}.`,
    nameAgain: 'नाव समजले नाही. पुन्हा बोला.',
    pin: 'चार अंकांचा नवीन पिन निवडा — बोला किंवा दाबा.',
    pinHeard: 'ठीक. चार अंक मिळाले.',
    pin2: 'आता तोच पिन पुन्हा बोला किंवा दाबा.',
    pinAgain: 'पिन समजला नाही. चार अंक बोला, किंवा दाबा.',
    enter: 'तुमचा पिन बोला किंवा दाबा.',
    known: 'हा नंबर आधीच आहे. आता पिन दाबा.',
    mismatch: 'दोन्ही पिन जुळत नाहीत. पुन्हा टाका.',
    back: 'पुसा',
    next: 'पुढे',
    change: 'दुसरा नंबर',
  },
  en: {
    start: 'Press the screen',
    tapHint: 'to start',
    welcome: 'Hello! Meghna will keep the accounts of your shop. Press the screen to start.',
    opening: 'One moment…',
    allowPrompt: 'Give permission for the microphone and the camera.',
    allow: 'Give permission',
    audioDenied: 'Microphone permission was not granted.',
    permissionsNeeded: 'Microphone and camera permission is required.',
    cameraDenied: 'Camera permission was not granted. Voice still works.',
    retry: 'Try again',
    listening: 'Listening…',
    heard: 'You said',
    orTap: 'Say it, or press the screen',
    askLanguage: 'Which language do you speak? Hindi, Marathi or English? Say it, or press below.',
    askSecond: (first) => `Good, ${first}. Now say your second language — Hindi, Marathi or English? Or press below.`,
    notUnderstood: 'I did not catch that. Say Hindi, Marathi or English, or press below.',
    sameLanguage: 'That is your first language. Say a second one.',
    askPhone: 'Say your mobile number — one digit at a time. Or press the digits below.',
    askPhoneAfter: (first, second) =>
      `${first} and ${second} — good. Now say your mobile number, or press the digits below.`,
    phoneBack: (digits) => `The number ${digits} — good.`,
    phoneAgain: 'I could not catch the number. Say one digit at a time, or press the digits.',
    askName: 'Now say your name, or the name of your shop.',
    nameBack: (name) => `Good, ${name}.`,
    nameAgain: 'I did not catch the name. Say it again.',
    pin: 'Choose a new four-digit PIN — say it or press it.',
    pinHeard: 'Good. Four digits.',
    pin2: 'Now say the same PIN again, or press it.',
    pinAgain: 'I did not catch the PIN. Say four digits, or press them.',
    enter: 'Say your PIN, or press it.',
    known: 'That number is already a shop. Now your PIN.',
    mismatch: 'The two PINs are not the same. Try again.',
    back: 'Erase',
    next: 'Next',
    change: 'Another number',
  },
};

/** How many digits a mobile number and a PIN have. One place, so the keypad and the guards agree. */
const PHONE_DIGITS = 10;
const PIN_DIGITS = 4;
/** How long one question waits for an answer, and how long a pause ends it. */
const LISTEN_MS = 8000;
const PAUSE_MS = 750;
/** The steps that ask a question and open the ear (the PIN steps listen alongside the keypad). */
const ASKING: Step[] = ['lang1', 'lang2', 'phone', 'name', 'pin', 'pin2', 'enter'];

function MicGlyph() {
  return (
    <svg viewBox="0 0 24 24" width="28" height="28" fill="none" aria-hidden="true">
      <rect x="9" y="3" width="6" height="11" rx="3" stroke="currentColor" strokeWidth="1.7" />
      <path
        d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M9 21h6"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
      />
    </svg>
  );
}

/** The pad: ten digits spread over the screen, erase and next, one equal cell each. */
function DigitPad(props: {
  dotCount: number;
  value: string;
  onDigit: (digit: string) => void;
  onBack: () => void;
  onDone: () => void;
  doneLabel: string;
  backLabel: string;
  groupLabel: string;
}) {
  const { dotCount, value, onDigit, onBack, onDone, doneLabel, backLabel, groupLabel } = props;
  return (
    <div className="gate-pad is-full">
      <div className="gate-dots" aria-hidden="true">
        {Array.from({ length: dotCount }, (_, index) => (
          <span key={index} className={index < value.length ? 'is-set' : ''} />
        ))}
      </div>
      <div className="gate-keys" role="group" aria-label={groupLabel}>
        {['1', '2', '3', '4', '5', '6', '7', '8', '9'].map((digit) => (
          <button key={digit} type="button" className="gate-key" onClick={() => onDigit(digit)}>
            {digit}
          </button>
        ))}
        <button type="button" className="gate-key is-quiet" onClick={onBack} aria-label={backLabel}>
          ⌫
        </button>
        <button type="button" className="gate-key" onClick={() => onDigit('0')}>
          0
        </button>
        <button
          type="button"
          className="gate-key is-go"
          onClick={onDone}
          disabled={value.length !== dotCount}
          aria-label={doneLabel}
        >
          ✓
        </button>
      </div>
    </div>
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

export default function SignIn(props: { status: AuthStatus; onSignedIn: (status: AuthStatus) => void }) {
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

  const [step, setStep] = useState<Step>('door');
  const [language, setLanguage] = useState<Language>('hi');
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
  const [entry, setEntry] = useState('');
  const [phone, setPhone] = useState('');
  const [name, setName] = useState('');
  const [firstPin, setFirstPin] = useState('');
  const [owner, setOwner] = useState('');
  const [shop, setShop] = useState('');

  const words = WORDS[language];

  /** One question, in the language it is asked in. */
  const question = (at: Step): string => {
    if (at === 'lang1') return WORDS.hi.askLanguage;
    if (at === 'lang2') return words.askSecond(languageEntry(language).label);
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
      const spoken = said(WORDS.hi.welcome, 'hi');
      greeting.current = spoken;
      void spoken.then((heard) => {
        if (!heard) greeting.current = null;
      });
    }
    return greeting.current;
  }, [said]);

  useEffect(() => {
    if (step !== 'door') return;
    // The two sentences the door needs first are downloaded now, so the press speaks at once.
    void speech.prefetch(WORDS.hi.welcome, 'hi');
    void speech.prefetch(WORDS.hi.askLanguage, 'hi');
    // Read here, before any dialog opens: a phone that already granted the microphone hears nothing
    // about permissions, and one that has not is told once, over the browser's own dialog.
    let alive = true;
    void microphonePermission().then((state) => {
      if (alive) willAsk.current = !(state === 'granted' || micWasGranted());
    });
    // One listener for the whole door: a touch anywhere starts the welcome, the button joins it.
    const wake = () => {
      void sayWelcome();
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
    const message = error instanceof AuthError ? error.message : 'कुछ गड़बड़ हुई। फिर कोशिश कीजिए।';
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
    setNote('');
    setHeard('');
    setEntry('');
    setNudge('');
    setAttempt(0);
    setStep('open');
    // The speaker is unlocked by this press, so the welcome starts here — at once, from the cache.
    const welcome = sayWelcome();
    // Asked for inside the gesture and not awaited before, or the browser keeps its dialog shut.
    const granting = askForVoiceAndCamera();
    void speech.prefetch(WORDS.hi.askLanguage, 'hi');
    const result = await granting;
    setAccess(result);
    rememberMic(result.audio);
    if (!result.audio) {
      const line = `${words.audioDenied} ${words.permissionsNeeded}`;
      setNote(line);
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
      setNote(words.cameraDenied);
      await speech.speakAsync(words.cameraDenied, language);
    }
    setAttempt(0);
    setStep(recognised ? 'enter' : 'lang1');
  };

  /** The retry control on the permission screen: the only way back from a refused microphone. */
  const askAgain = async () => {
    setAsking(true);
    setNote('');
    const result = await askForVoiceAndCamera();
    setAsking(false);
    setAccess(result);
    rememberMic(result.audio);
    if (!result.audio) {
      const line = `${words.audioDenied} ${words.permissionsNeeded}`;
      setNote(line);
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

  /** One answer, from a tap or from the voice, and the read-back that follows it. */
  const acceptDigits = async (at: Step, digits: string) => {
    setEntry('');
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

  const typeDigit = (digit: string) => {
    if (busy) return;
    playTap();
    // A person tapping is not a person speaking: the ear closes so the two answers cannot collide.
    quieten();
    const want = step === 'phone' ? PHONE_DIGITS : PIN_DIGITS;
    const next = (entry + digit).slice(0, want);
    setEntry(next);
    if (next.length === want) void acceptDigits(step, next);
  };

  const typeBack = () => {
    if (busy) return;
    playTap();
    quieten();
    setEntry(entry.slice(0, -1));
  };

  /** A tap on one third of the screen answers the language question, exactly as the voice does. */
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
      again(words.sameLanguage);
      return;
    }
    setSecond(picked);
    await keepLanguages(language, picked);
  };

  /** A miss speaks one short line and the ear opens again; the whole question is not put behind it. */
  const again = (line: string) => {
    setEntry('');
    setNote(line);
    retry.current = line;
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
   * One question, spoken, then the ear opens by itself and a beep marks the moment to speak. A miss
   * is answered with its own short line and the ear opens again: the question itself is not repeated,
   * because hearing the same thing twice is what made the door sound broken.
   */
  useEffect(() => {
    if (!ASKING.includes(step)) return;
    const mine = ++run.current;
    const ask = question(step);
    const said = step === 'lang1' ? 'hi' : language;
    const next = ASKING[ASKING.indexOf(step) + 1];

    void (async () => {
      const miss = retry.current;
      retry.current = '';
      if (miss) {
        await speech.speakAsync(miss, said);
      } else {
        if (nudge) {
          await speech.speakAsync(nudge, said);
          if (run.current !== mine) return;
        }
        await speech.speakAsync(ask, said);
      }
      if (run.current !== mine) return;
      // The next question is downloaded while this one is answered, so it never opens with silence.
      if (next) void speech.prefetch(question(next), next === 'lang1' ? 'hi' : language);

      playListen();
      setListening(true);
      mic.current ??= new Microphone();
      const clip = await mic.current.capture({ maxMs: LISTEN_MS, silenceMs: PAUSE_MS });
      if (run.current !== mine) return;
      setListening(false);

      if (!clip) {
        // Nothing was heard, or the stream under us died. The ear is reopened rather than sent back to
        // the permission screen, and the same short line is not the whole question over again.
        if (await earLost()) return;
        if (run.current !== mine) return;
        if (step === 'phone' || step === 'pin' || step === 'pin2' || step === 'enter') {
          again(step === 'phone' ? words.phoneAgain : words.pinAgain);
        } else {
          again(step === 'name' ? words.nameAgain : words.notUnderstood);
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

        const answer = await hearAnswer(clip.blob, step === 'lang1' ? 'hi' : language);
        if (run.current !== mine) return;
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
          again(words.notUnderstood);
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
      setEntry('');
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
      setEntry('');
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
      setEntry('');
      fail(error);
    }
  };

  if (step === 'door') {
    return (
      <main className="door">
        <h1 className="sr-only">मेघना</h1>
        <button
          type="button"
          className="door-press"
          onClick={() => void openDoor()}
          aria-label={`${WORDS.hi.start} — ${WORDS.hi.tapHint}`}
        >
          <span className="door-orb" aria-hidden="true" />
          <span className="door-face" aria-hidden="true">
            <span className="door-tap">{WORDS.hi.start}</span>
            <span className="door-hint">{WORDS.hi.tapHint}</span>
          </span>
        </button>
      </main>
    );
  }

  if (step === 'open') {
    return (
      <main className="gate" data-step={step}>
        <h1 className="gate-mark">मेघना</h1>
        <p className="gate-prompt" aria-live="polite">
          {note || words.opening}
        </p>
      </main>
    );
  }

  if (step === 'allow') {
    return (
      <main className="gate" data-step={step}>
        <h1 className="gate-mark">मेघना</h1>
        <p className="gate-prompt" aria-live="polite">
          {words.allowPrompt}
        </p>
        <div className="gate-allow">
          <p className="gate-note" role="status" aria-live="assertive">
            {note}
          </p>
          <button type="button" className="gate-hear" onClick={() => void askAgain()} disabled={asking}>
            <MicGlyph />
            {access?.audio === false ? words.retry : words.allow}
          </button>
        </div>
      </main>
    );
  }

  const picking = step === 'lang1' || step === 'lang2';
  const pinning = step === 'pin' || step === 'pin2' || step === 'enter';
  const line = nudge || question(step);

  return (
    <main className={`gate${picking ? ' is-split' : ''}${pinning || step === 'phone' ? ' is-pad' : ''}`} data-step={step}>
      <div className="gate-head">
        <h1 className="gate-mark">मेघना</h1>
        <p className="gate-prompt" aria-live="polite">
          {line}
        </p>
        {shop && step === 'enter' ? <p className="gate-who">{shop}</p> : null}
        {listening ? <p className="gate-listen">{words.listening}</p> : null}
        {heard && !pinning ? (
          <p className="gate-heard">
            {words.heard}: {heard}
          </p>
        ) : null}
        {note ? (
          <p className="gate-note" role="alert">
            {note}
          </p>
        ) : null}
      </div>

      {picking ? (
        <div className="gate-thirds" role="group" aria-label={words.orTap}>
          {LANGUAGES.map(({ code, label, hint }) => (
            <button
              key={code}
              type="button"
              className="gate-third"
              onClick={() => void chooseLanguage(code)}
              disabled={busy}
            >
              <span className="gate-third-label">{label}</span>
              <span className="gate-third-hint">{hint}</span>
            </button>
          ))}
        </div>
      ) : null}

      {step === 'name' ? (
        <div className="gate-ear" data-listening={listening} aria-hidden="true">
          <span className="gate-ear-ring" />
          <MicGlyph />
        </div>
      ) : null}

      {pinning || step === 'phone' ? (
        <DigitPad
          dotCount={step === 'phone' ? PHONE_DIGITS : PIN_DIGITS}
          value={entry}
          onDigit={typeDigit}
          onBack={typeBack}
          onDone={() => void acceptDigits(step, entry)}
          doneLabel={words.next}
          backLabel={words.back}
          groupLabel={words.orTap}
        />
      ) : null}

      {step === 'enter' && phone ? (
        <button
          type="button"
          className="gate-link"
          onClick={() => {
            quieten();
            setPhone('');
            setEntry('');
            setOwner('');
            setShop('');
            setAttempt(0);
            setNudge('');
            setStep('lang1');
          }}
        >
          {words.change}
        </button>
      ) : null}
    </main>
  );
}
