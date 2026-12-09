/**
 * The door: one button that fills the screen, then number, PIN, and — only for a number nobody
 * used before — a name and a new PIN.
 *
 * The screen works out who is knocking: a phone this shop already signed in goes straight to its
 * PIN pad, and a number that exists in the records does the same. Nothing is written until the
 * last step, and every prompt is spoken so nothing here needs reading.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AuthError,
  finishSignUp,
  lookupPhone,
  readPhoneByVoice,
  saveSignUpDetails,
  signIn,
  startSignUp,
  type AuthStatus,
} from '../api';
import { localeFor } from '../api';
import { Microphone } from '../lib/capture';
import { LANGUAGE_OPTIONS, type Language } from '../lib/languages';
import { askForVoiceAndCamera, type MediaAccess } from '../lib/permissions';

type Step = 'door' | 'allow' | 'phone' | 'confirm' | 'language' | 'name' | 'pin' | 'pin2' | 'enter';

const WORDS = {
  hi: {
    start: 'दुकान शुरू करने के लिए स्क्रीन पर दबाइए।',
    allowPrompt: 'अब हमें आवाज़ और कैमरे की अनुमति चाहिए।',
    allow: 'अनुमति दीजिए',
    audioDenied: 'आवाज़ (माइक) की अनुमति नहीं मिली।',
    permissionsNeeded: 'आवाज़ और कैमरे की अनुमति ज़रूरी है, तभी दुकान चलेगी।',
    cameraDenied: 'कैमरे की अनुमति नहीं मिली। आवाज़ से काम चलेगा, कैमरा बाद में चालू कर सकते हैं।',
    listen: 'बोलकर नंबर दीजिए',
    listening: 'सुन रहे हैं…',
    heard: 'आपने कहा',
    retry: 'फिर कोशिश कीजिए',
    notHeard: 'नंबर समझ नहीं आया। फिर बोलिए या कीपैड से डालिए।',
    phone: 'अपना दस अंकों का मोबाइल नंबर डालिए।',
    confirm: 'यही नंबर है?',
    language: 'आप कौन सी भाषा बोलते हैं?',
    name: 'आपका नाम क्या है?',
    nameHint: 'नाम लिखिए',
    next: 'आगे',
    pin: 'चार अंकों का नया पिन चुनिए।',
    pin2: 'पिन दोबारा डालिए।',
    enter: 'अपना पिन डालिए।',
    known: 'यह नंबर मिल गया। अब अपना पिन डालिए।',
    fresh: 'यह नंबर नया है। आगे बढ़िए।',
    yes: 'हाँ, सही है',
    no: 'नहीं, दोबारा',
    change: 'दूसरा नंबर',
    opening: 'दुकान खुल रही है…',
    mismatch: 'दोनों पिन एक जैसे नहीं हैं। फिर से डालिए।',
    back: 'पीछे',
  },
  mr: {
    start: 'दुकान सुरू करण्यासाठी स्क्रीनवर दाबा.',
    allowPrompt: 'आता आम्हाला आवाज आणि कॅमेऱ्याची परवानगी हवी.',
    allow: 'परवानगी द्या',
    audioDenied: 'आवाजाची (माइक) परवानगी मिळाली नाही.',
    permissionsNeeded: 'आवाज आणि कॅमेऱ्याची परवानगी आवश्यक आहे, तरच दुकान चालेल.',
    cameraDenied: 'कॅमेऱ्याची परवानगी मिळाली नाही. आवाजाने काम चालेल, कॅमेरा नंतर सुरू करू शकता.',
    listen: 'बोलून नंबर द्या',
    listening: 'ऐकत आहोत…',
    heard: 'तुम्ही म्हणालात',
    retry: 'पुन्हा प्रयत्न',
    notHeard: 'नंबर समजला नाही. पुन्हा बोला किंवा कीपॅडने टाका.',
    phone: 'तुमचा दहा अंकी मोबाइल नंबर टाका.',
    confirm: 'हा नंबर बरोबर आहे?',
    language: 'तुम्ही कोणती भाषा बोलता?',
    name: 'तुमचे नाव काय आहे?',
    nameHint: 'नाव लिहा',
    next: 'पुढे',
    pin: 'चार अंकी नवीन पिन निवडा.',
    pin2: 'पिन पुन्हा टाका.',
    enter: 'तुमचा पिन टाका.',
    known: 'हा नंबर सापडला. आता तुमचा पिन टाका.',
    fresh: 'हा नंबर नवीन आहे. पुढे जा.',
    yes: 'हो, बरोबर',
    no: 'नाही, पुन्हा',
    change: 'दुसरा नंबर',
    opening: 'दुकान उघडत आहे…',
    mismatch: 'दोन्ही पिन जुळत नाहीत. पुन्हा टाका.',
    back: 'मागे',
  },
  en: {
    start: 'Press the screen to start your shop.',
    allowPrompt: 'Now we need permission for the microphone and the camera.',
    allow: 'Allow',
    audioDenied: 'Microphone permission was not granted.',
    permissionsNeeded: 'Microphone and camera permission is required for the shop to run.',
    cameraDenied: 'Camera permission was not granted. Voice still works; the camera can be turned on later.',
    listen: 'Say your number',
    listening: 'Listening…',
    heard: 'You said',
    retry: 'Try again',
    notHeard: 'I could not catch the number. Say it again, or use the keypad.',
    phone: 'Type your ten-digit mobile number.',
    confirm: 'Is this the number?',
    language: 'Which language do you speak?',
    name: 'What is your name?',
    nameHint: 'Type your name',
    next: 'Next',
    pin: 'Choose a new four-digit PIN.',
    pin2: 'Type the PIN again.',
    enter: 'Type your PIN.',
    known: 'That number is already a shop. Now your PIN.',
    fresh: 'That number is new. Carry on.',
    yes: 'Yes, that is right',
    no: 'No, again',
    change: 'Another number',
    opening: 'Opening the shop…',
    mismatch: 'The two PINs are not the same. Try again.',
    back: 'Back',
  },
} as const;

/** How many digits a mobile number and a PIN have. One place, so the keypad and the guards agree. */
const PHONE_DIGITS = 10;
const PIN_DIGITS = 4;

const LANGUAGES = LANGUAGE_OPTIONS;

/** Say a prompt with the phone's own voice. Never the PIN. */
function speak(text: string, language: Language): void {
  if (typeof window === 'undefined' || !window.speechSynthesis) return;
  try {
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = localeFor(language);
    utterance.rate = 0.95;
    window.speechSynthesis.speak(utterance);
  } catch {
    // a phone without speech still shows every prompt in words
  }
}

/** Two sentences the owner must hear in order: "not granted", then "it is required". */
function speakLines(lines: string[], language: Language): void {
  if (typeof window === 'undefined' || !window.speechSynthesis) return;
  try {
    window.speechSynthesis.cancel();
    for (const line of lines) {
      const utterance = new SpeechSynthesisUtterance(line);
      utterance.lang = localeFor(language);
      utterance.rate = 0.95;
      window.speechSynthesis.speak(utterance);
    }
  } catch {
    // same fallback as speak()
  }
}

/** The number as a person hears it: one digit at a time. */
function spokenDigits(number: string): string {
  return number.split('').join(' ');
}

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

function Keypad(props: {
  value: string;
  length: number;
  onDigit: (digit: string) => void;
  onBack: () => void;
  onDone: () => void;
  doneLabel: string;
  backLabel: string;
}) {
  const { value, length, onDigit, onBack, onDone, doneLabel, backLabel } = props;
  const full = value.length === length;
  return (
    <div className="gate-pad">
      <div className="gate-keys">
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
          disabled={!full}
          aria-label={doneLabel}
        >
          ✓
        </button>
      </div>
    </div>
  );
}

export default function SignIn(props: { status: AuthStatus; onSignedIn: (status: AuthStatus) => void }) {
  // A phone this shop already signed in needs only the PIN: the binding supplies the number.
  const recognised =
    props.status.device.known && !props.status.device.revoked && props.status.device.has_owner;
  const [step, setStep] = useState<Step>('door');
  const [language, setLanguage] = useState<Language>(
    props.status.language ?? props.status.device.language ?? 'hi',
  );
  const [name, setName] = useState('');
  const [phone, setPhone] = useState('');
  const [pin, setPin] = useState('');
  const [firstPin, setFirstPin] = useState('');
  const [owner, setOwner] = useState(recognised ? props.status.device.owner_name ?? '' : '');
  const [shop, setShop] = useState(recognised ? props.status.device.shop_name ?? '' : '');
  const [token, setToken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [access, setAccess] = useState<MediaAccess | null>(null);
  const [asking, setAsking] = useState(false);
  const [listening, setListening] = useState(false);
  const [heard, setHeard] = useState('');
  const words = WORDS[language];
  const nameInput = useRef<HTMLInputElement>(null);
  const spoken = useRef('');
  const mic = useRef<Microphone | null>(null);

  const prompt = useMemo(() => {
    switch (step) {
      case 'allow':
        return '';
      case 'phone':
        return words.phone;
      case 'confirm':
        return words.confirm;
      case 'language':
        return words.language;
      case 'name':
        return words.name;
      case 'pin':
        return words.pin;
      case 'pin2':
        return words.pin2;
      case 'enter':
        return phone ? words.known : owner ? `${owner}, ${words.enter}` : words.enter;
      default:
        return '';
    }
  }, [step, words, phone, owner]);

  /** What the phone says: the number is read back digit by digit on the confirm screen. */
  const spokenPrompt = useMemo(
    () => (step === 'confirm' ? `${prompt} ${spokenDigits(phone)}` : prompt),
    [prompt, step, phone],
  );

  const say = useCallback(
    (text: string) => {
      if (!text || spoken.current === text) return;
      spoken.current = text;
      speak(text, language);
    },
    [language],
  );

  useEffect(() => {
    say(spokenPrompt);
  }, [say, spokenPrompt]);

  useEffect(() => {
    if (step === 'name') nameInput.current?.focus();
  }, [step]);

  useEffect(() => {
    if (step === 'enter') setPin('');
  }, [step]);

  const fail = (error: unknown) => {
    const message = error instanceof AuthError ? error.message : 'कुछ गड़बड़ हुई। फिर कोशिश कीजिए।';
    setNote(message);
    setBusy(false);
    speak(message, language);
  };

  /**
   * The permission the door cannot work without. The browser only shows its own dialog from a real
   * call, so the door press and the retry button both come through here. A refused microphone stops
   * the shop — it is spoken, not a form — and a refused camera is named and let go, because the
   * counter still runs on voice.
   */
  const askToUse = async (announce: boolean) => {
    setStep('allow');
    setAsking(true);
    setNote('');
    if (announce) speak(words.allowPrompt, language);
    const result = await askForVoiceAndCamera();
    setAsking(false);
    setAccess(result);
    if (!result.audio) {
      setNote(`${words.audioDenied} ${words.permissionsNeeded}`);
      speakLines([words.audioDenied, words.permissionsNeeded], language);
      return;
    }
    if (result.blocked === 'video') {
      setNote(words.cameraDenied);
      speak(words.cameraDenied, language);
    }
    setStep(recognised ? 'enter' : 'phone');
  };

  /** The one button. It decides where the door goes — nobody is asked "new shop or old?". */
  const openDoor = () => {
    setNote('');
    setHeard('');
    setPhone('');
    speakLines([words.start, words.allowPrompt], language);
    void askToUse(false);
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
      setStep('confirm');
    } catch (error) {
      fail(error);
    }
  };

  const beginWithLanguage = async (chosen: Language) => {
    setBusy(true);
    setNote('');
    try {
      const started = await startSignUp();
      setToken(started.token);
      await saveSignUpDetails({ token: started.token, language: chosen, phone });
      setBusy(false);
      setStep('name');
    } catch (error) {
      fail(error);
    }
  };

  const keepName = async () => {
    if (!token || !name.trim()) return;
    setBusy(true);
    setNote('');
    try {
      await saveSignUpDetails({ token, name: name.trim() });
      setBusy(false);
      setStep('pin');
    } catch (error) {
      fail(error);
    }
  };

  const finishPin = async (chosen: string) => {
    if (chosen !== firstPin) {
      setPin('');
      setFirstPin('');
      setNote(words.mismatch);
      speak(words.mismatch, language);
      setStep('pin');
      return;
    }
    if (!token) return;
    setBusy(true);
    setNote('');
    try {
      const next = await finishSignUp({ token, pin: chosen });
      props.onSignedIn(next);
    } catch (error) {
      setPin('');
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
      setPin('');
      fail(error);
    }
  };

  /** One reducer for both the keypad and a typed number: taps or keys reach the same path. */
  const applyPhone = (raw: string) => {
    const digits = raw.replace(/\D/g, '').slice(0, PHONE_DIGITS);
    setPhone(digits);
    if (digits.length !== PHONE_DIGITS || step !== 'phone' || busy) return;
    void identify(digits);
  };

  /** Say the number: one recording, the backend hears digits, and the keypad fills itself. */
  const hearNumber = async () => {
    if (listening || busy) return;
    setListening(true);
    setNote('');
    setHeard('');
    try {
      mic.current ??= new Microphone();
      const clip = await mic.current.capture({ maxMs: 12000, silenceMs: 900 });
      if (!clip) {
        setListening(false);
        if (mic.current.refused) {
          void askToUse(true);
          return;
        }
        setNote(words.notHeard);
        speak(words.notHeard, language);
        return;
      }
      const result = await readPhoneByVoice(clip.blob, language);
      setListening(false);
      if (result.heard) setHeard(result.heard.trim());
      if (result.digits.length < PHONE_DIGITS) {
        if (result.digits) setPhone(result.digits);
        setNote(words.notHeard);
        speak(words.notHeard, language);
        return;
      }
      applyPhone(result.digits);
    } catch (error) {
      setListening(false);
      fail(error);
    }
  };

  const applyPin = (raw: string) => {    const digits = raw.replace(/\D/g, '').slice(0, PIN_DIGITS);
    setPin(digits);
    if (digits.length !== PIN_DIGITS || busy) return;
    if (step === 'enter') {
      void doLogin(digits);
      return;
    }
    if (step === 'pin') {
      setFirstPin(digits);
      setPin('');
      setStep('pin2');
      return;
    }
    if (step === 'pin2') void finishPin(digits);
  };

  if (step === 'door') {
    return (
      <main className="door">
        <button type="button" className="door-press" onClick={openDoor} aria-label={words.start}>
          <span className="door-orb" aria-hidden="true" />
        </button>
      </main>
    );
  }

  if (step === 'allow') {
    return (
      <main className="gate" data-step={step}>
        <p className="gate-mark">मेघना</p>
        <p className="gate-prompt" aria-live="polite">
          {words.allowPrompt}
        </p>
        <div className="gate-allow">
          <p className="gate-note" role="status" aria-live="assertive">
            {note}
          </p>
          <button
            type="button"
            className="gate-hear"
            onClick={() => void askToUse(true)}
            disabled={asking}
          >
            <MicGlyph />
            {access?.audio === false ? words.retry : words.allow}
          </button>
        </div>
      </main>
    );
  }

  return (
    <main className="gate" data-step={step}>
      <p className="gate-mark">मेघना</p>
      <p className="gate-prompt" aria-live="polite">
        {step === 'enter' && owner ? `${owner}, ${words.enter}` : prompt}
      </p>
      {shop && step === 'enter' ? <p className="gate-who">{shop}</p> : null}
      {note ? (
        <p className="gate-note" role="alert">
          {note}
        </p>
      ) : null}

      {step === 'phone' || step === 'confirm' ? (
        <div className="gate-inline" aria-busy={busy}>
          <input
            className="gate-input gate-digits"
            inputMode="numeric"
            autoFocus
            autoComplete="tel"
            aria-label={words.phone}
            value={phone}
            onChange={(event) => applyPhone(event.target.value)}
          />
        </div>
      ) : null}

      {step === 'phone' ? (
        <>
          {heard ? (
            <p className="gate-heard">
              {words.heard}: {heard}
            </p>
          ) : null}
          <button
            type="button"
            className="gate-hear"
            onClick={() => void hearNumber()}
            disabled={listening || busy}
            aria-live="polite"
          >
            <MicGlyph />
            {listening ? words.listening : words.listen}
          </button>
          <Keypad
            value={phone}
            length={PHONE_DIGITS}
            onDigit={(digit) => applyPhone(phone + digit)}
            onBack={() => setPhone(phone.slice(0, -1))}
            onDone={() => applyPhone(phone)}
            doneLabel={words.next}
            backLabel={words.back}
          />
        </>
      ) : null}

      {step === 'confirm' ? (
        <div className="gate-choices">
          <button
            type="button"
            className="gate-choice"
            onClick={() => setStep('language')}
            disabled={busy}
          >
            {words.yes}
          </button>
          <button
            type="button"
            className="gate-choice is-quiet"
            onClick={() => {
              setPhone('');
              setStep('phone');
            }}
          >
            {words.no}
          </button>
        </div>
      ) : null}

      {step === 'language' ? (
        <div className="gate-choices">
          {LANGUAGES.map((option) => (
            <button
              key={option.value}
              type="button"
              className="gate-choice gate-choice-lang"
              onClick={() => {
                setLanguage(option.value);
                void beginWithLanguage(option.value);
              }}
              disabled={busy}
            >
              <span>{option.label}</span>
              <small>{option.hint}</small>
            </button>
          ))}
        </div>
      ) : null}

      {step === 'name' ? (
        <form
          className="gate-form"
          onSubmit={(event) => {
            event.preventDefault();
            void keepName();
          }}
        >
          <label className="gate-label" htmlFor="gate-name">
            {words.nameHint}
          </label>
          <input
            id="gate-name"
            ref={nameInput}
            className="gate-input"
            autoComplete="name"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          <button type="submit" className="gate-choice" disabled={!name.trim() || busy}>
            {words.next}
          </button>
        </form>
      ) : null}

      {step === 'pin' || step === 'pin2' || step === 'enter' ? (
        <>
          <div className="gate-dots" aria-hidden="true">
            {Array.from({ length: PIN_DIGITS }, (_, index) => (
              <span key={index} className={index < pin.length ? 'is-set' : ''} />
            ))}
          </div>
          <Keypad
            value={pin}
            length={PIN_DIGITS}
            onDigit={(digit) => applyPin(pin + digit)}
            onBack={() => setPin(pin.slice(0, -1))}
            onDone={() => applyPin(pin)}
            doneLabel={words.next}
            backLabel={words.back}
          />
          {step === 'enter' && phone ? (
            <button
              type="button"
              className="gate-link"
              onClick={() => {
                setPhone('');
                setPin('');
                setOwner('');
                setShop('');
                setStep('phone');
              }}
            >
              {words.change}
            </button>
          ) : null}
        </>
      ) : null}
    </main>
  );
}
