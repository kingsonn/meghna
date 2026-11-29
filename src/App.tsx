import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { resumeSession, sendTurn, startSession, type TraceInfo, type Turn } from './api';
import { copy as COPY, htmlLang, type Language, type TurnStatus } from './i18n';
import { CameraError, attach, grabFrame, openCamera } from './lib/camera';
import { Microphone } from './lib/capture';
import { Ear, isEarSupported } from './lib/ear';
import { playNudge, playSleep, playWake, primeAudio } from './lib/beep';
import { useSpeech } from './lib/speech';
import { startWatching, type Scene, type Watcher } from './lib/vision';

const LANG_KEY = 'meghna.lang';
/** Where the live session id is parked, so a reload continues the same conversation. */
const SESSION_KEY = 'meghna.session';

/** How long the assistant waits for an answer to "anything else?" before it goes quiet itself. */
const FOLLOWUP_WINDOW_MS = 9000;

type Phase = 'sleeping' | 'listening' | 'thinking' | 'speaking' | 'followup';

const SPEECH_LANG = { hi: 'hi-IN', mr: 'mr-IN', en: 'en-IN' } as const;

function fromBrowser(): Language {
  if (typeof navigator === 'undefined') return 'hi';
  const tags = [...(navigator.languages ?? []), navigator.language];
  for (const tag of tags) {
    const base = tag?.toLowerCase().split('-')[0];
    if (base === 'mr') return 'mr';
    if (base === 'hi') return 'hi';
    if (base === 'en') return 'en';
  }
  return 'hi';
}

function readLanguage(): Language {
  const stored = typeof window === 'undefined' ? null : window.localStorage.getItem(LANG_KEY);
  return stored === 'hi' || stored === 'mr' || stored === 'en' ? stored : fromBrowser();
}

/** Draw what MediaPipe found, mapped from the video's pixels onto the covered preview. */
function paint(canvas: HTMLCanvasElement, video: HTMLVideoElement, scene: Scene) {
  const rect = canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(rect.width * ratio);
  canvas.height = Math.round(rect.height * ratio);
  const context = canvas.getContext('2d');
  if (!context || !video.videoWidth) return;
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, rect.width, rect.height);
  // object-fit: cover — the video is scaled to fill the stage and cropped evenly on both sides.
  const scale = Math.max(rect.width / video.videoWidth, rect.height / video.videoHeight);
  const shownWidth = video.videoWidth * scale;
  const shownHeight = video.videoHeight * scale;
  const offsetX = (rect.width - shownWidth) / 2;
  const offsetY = (rect.height - shownHeight) / 2;
  context.lineWidth = 3;
  context.strokeStyle = 'rgba(255, 209, 102, 0.9)';
  context.fillStyle = 'rgba(255, 209, 102, 0.95)';
  context.font = '600 13px "Space Grotesk", system-ui, sans-serif';
  for (const object of scene.objects) {
    const x = offsetX + object.box.x * shownWidth;
    const y = offsetY + object.box.y * shownHeight;
    const w = object.box.w * shownWidth;
    const h = object.box.h * shownHeight;
    context.strokeRect(x, y, w, h);
    context.fillText(object.label, x + 2, Math.max(14, y - 6));
  }
}

export default function App() {
  const [language, setLanguage] = useState<Language>(readLanguage);
  const [phase, setPhase] = useState<Phase>('sleeping');
  const [lastStatus, setLastStatus] = useState<TurnStatus>('idle');
  const [reply, setReply] = useState<string | null>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [cameraNote, setCameraNote] = useState<string | null>(null);
  const [micNote, setMicNote] = useState<string | null>(null);
  const [seen, setSeen] = useState<string[]>([]);
  const [earBlocked, setEarBlocked] = useState(false);
  /** Words as the ear is picking them up, shown live under the orb while the owner speaks. */
  const [hearing, setHearing] = useState('');
  /** The transcript the server settled on for the last turn. */
  const [words, setWords] = useState('');
  /** What the agent did last: model, task, tool, memory. */
  const [trace, setTrace] = useState<TraceInfo | null>(null);
  /** A typed sentence, for phones with no microphone permission and for testing the agent. */
  const [draft, setDraft] = useState('');
  const copy = COPY[language];
  const speech = useSpeech();
  const earSupported = useRef(isEarSupported()).current;
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const watcherRef = useRef<Watcher | null>(null);
  const sessionRef = useRef<Promise<string> | null>(null);
  const microphoneRef = useRef<Microphone | null>(null);
  const earRef = useRef<Ear | null>(null);
  const speechRef = useRef(speech);
  const phaseRef = useRef<Phase>('sleeping');
  const followupTimer = useRef(0);
  const turnRef = useRef<(producer: (sessionId: string) => Promise<Turn>) => Promise<void>>(async () => undefined);
  const languageRef = useRef(language);
  languageRef.current = language;
  phaseRef.current = phase;
  speechRef.current = speech;

  useEffect(() => {
    window.localStorage.setItem(LANG_KEY, language);
    document.documentElement.lang = htmlLang[language];
  }, [language]);

  const ensureSession = useCallback((): Promise<string> => {
    if (!sessionRef.current) {
      const saved = window.localStorage.getItem(SESSION_KEY) ?? '';
      sessionRef.current = (saved ? resumeSession(saved) : Promise.resolve(null))
        .then((resumed) => resumed ?? startSession(languageRef.current))
        .then((session) => {
          window.localStorage.setItem(SESSION_KEY, session.session_id);
          languageRef.current = session.language;
          setLanguage(session.language);
          return session.session_id;
        })
        .catch((error: unknown) => {
          sessionRef.current = null;
          throw error;
        });
    }
    return sessionRef.current;
  }, []);

  // The camera is the app's eye: opened once, kept running, restarted if the phone takes it back.
  const startCamera = useCallback(async () => {
    try {
      const stream = await openCamera();
      streamRef.current = stream;
      const video = videoRef.current;
      if (!video) return;
      await attach(video, stream);
      setCameraOn(true);
      setCameraNote(null);
      const [track] = stream.getVideoTracks();
      track?.addEventListener('ended', () => {
        setCameraOn(false);
        window.setTimeout(() => void startCamera(), 1500);
      });
      void startWatching(video, (scene) => {
        setSeen(scene.objects.map((object) => object.label));
        if (canvasRef.current) paint(canvasRef.current, video, scene);
      }).then(
        (watcher) => {
          watcherRef.current = watcher;
        },
        (error: unknown) => {
          console.warn('on-device detector unavailable', error);
          setCameraNote(COPY[languageRef.current].seesUnavailable);
        },
      );
    } catch (error) {
      const fault = error instanceof CameraError ? error.fault : 'unsupported';
      const text = COPY[languageRef.current];
      setCameraOn(false);
      setCameraNote(
        fault === 'denied' ? text.cameraDenied : fault === 'missing' ? text.cameraMissing : text.cameraUnsupported,
      );
    }
  }, []);

  const captureFrame = useCallback(async () => {
    const video = videoRef.current;
    if (!video || !video.videoWidth) return null;
    return grabFrame(video).catch(() => null);
  }, []);

  /** Stop talking, close the ear's window, go back to waiting for the name. */
  const goQuiet = useCallback((announce: boolean) => {
    window.clearTimeout(followupTimer.current);
    speechRef.current.stop();
    earRef.current?.setMode('wake');
    setPhase('sleeping');
    if (announce) playSleep();
  }, []);

  /** Nothing to listen with: say why out loud and on screen, so the owner is never left guessing. */
  const refuseMic = useCallback(() => {
    const text = COPY[languageRef.current].micBlocked;
    setMicNote(text);
    setLastStatus('error');
    void speechRef.current.speakAsync(text, languageRef.current);
    goQuiet(false);
  }, [goQuiet]);

  const listenForCommand = useCallback(async () => {
    window.clearTimeout(followupTimer.current);
    setPhase('listening');
    setHearing('');
    // The ear keeps running as a dictation peek: it shows the words on screen while the real clip
    // is recorded and sent to the server, which owns the transcript that is acted on.
    if (earSupported) earRef.current?.setMode('dictate');
    else earRef.current?.setMode('off');
    const microphone = microphoneRef.current;
    if (!microphone) {
      refuseMic();
      return;
    }
    const clip = await microphone.capture();
    if (!clip) {
      if (phaseRef.current === 'listening') {
        if (microphone.refused) refuseMic();
        else {
          playNudge();
          goQuiet(false);
        }
      }
      return;
    }
    setMicNote(null);
    const frame = await captureFrame();
    const labels = watcherRef.current?.labels() ?? [];
    await turnRef.current((sessionId) =>
      sendTurn({ sessionId, audio: clip.blob, language: languageRef.current, frame: frame ?? undefined, labels }),
    );
  }, [captureFrame, goQuiet, refuseMic]);

  /** One turn: say the answer, ask "anything else?", then do whatever the reply asked for. */
  const handleTurn = useCallback(
    async (producer: (sessionId: string) => Promise<Turn>) => {
      setPhase('thinking');
      earRef.current?.setMode('off');
      setHearing('');
      window.clearTimeout(followupTimer.current);
      const asked = languageRef.current;
      let body: Turn;
      try {
        body = await producer(await ensureSession());
      } catch {
        const text = COPY[languageRef.current].startFailed;
        setLastStatus('error');
        setReply(text);
        setPhase('speaking');
        await speechRef.current.speakAsync(text, languageRef.current);
        goQuiet(false);
        return;
      }

      setLastStatus(body.status);
      setReply(body.reply);
      if (body.language !== asked) setLanguage(body.language);
      if (body.transcript) setWords(body.transcript);
      setTrace(body.trace);
      setHearing('');
      setPhase('speaking');

      const spoken = [body.reply, body.followup].filter(Boolean).join(' ');
      await speechRef.current.speakAsync(spoken, body.language);

      if (body.next === 'sleep') {
        goQuiet(true);
        return;
      }
      if (body.next === 'command') {
        await listenForCommand();
        return;
      }
      if (!earSupported || earBlocked) {
        // No wake-word ear means no way to hear "no": stop instead of waiting for nothing.
        goQuiet(false);
        return;
      }

      // A few words back ("nahi" / "haan" / the next order) cost one model call and no upload.
      setPhase('followup');
      earRef.current?.setMode('listen');
      followupTimer.current = window.setTimeout(() => {
        if (phaseRef.current !== 'followup') return;
        playNudge();
        goQuiet(false);
      }, FOLLOWUP_WINDOW_MS);
    },
    [earBlocked, earSupported, ensureSession, goQuiet, listenForCommand],
  );
  turnRef.current = handleTurn;

  const awake = useCallback(async () => {
    if (phaseRef.current !== 'sleeping') return;
    primeAudio();
    playWake();
    setReply(null);
    setLastStatus('listening');
    await listenForCommand();
  }, [listenForCommand]);

  // One ear for the whole session: it hears the name, and it hears the answer to "anything else?".
  useEffect(() => {
    if (!earSupported) {
      setEarBlocked(true);
      return;
    }
    const ear = new Ear({
      lang: () => SPEECH_LANG[languageRef.current],
      onWake: () => {
        void awake();
      },
      onUtterance: (text) => {
        window.clearTimeout(followupTimer.current);
        void turnRef.current((sessionId) => sendTurn({ sessionId, text, language: languageRef.current }));
      },
      onHearing: (text) => {
        // Only while listening: the ear also hears the name itself, which is not a transcript.
        if (phaseRef.current === 'listening') setHearing(text);
      },
      onBlocked: () => setEarBlocked(true),
    });
    earRef.current = ear;
    ear.setMode('wake');
    return () => {
      ear.dispose();
      earRef.current = null;
    };
  }, [awake, earSupported]);

  useEffect(() => {
    const microphone = new Microphone();
    microphoneRef.current = microphone;
    // Ask for the phone's eye and ear up front, so the first "Meghna" is answered at once.
    void startCamera();
    void microphone.open();
    void ensureSession().catch(() => undefined);
    return () => {
      microphone.close();
      microphoneRef.current = null;
      watcherRef.current?.stop();
      streamRef.current?.getTracks().forEach((track) => track.stop());
      window.clearTimeout(followupTimer.current);
    };
  }, [ensureSession, startCamera]);

  const onTap = useCallback(() => {
    const now = phaseRef.current;
    if (now === 'listening') {
      microphoneRef.current?.finishNow();
      return;
    }
    if (now === 'followup') {
      // A tap here means "here is my next instruction as a full sentence": record it properly.
      window.clearTimeout(followupTimer.current);
      earRef.current?.setMode('off');
      void listenForCommand();
      return;
    }
    if (now === 'sleeping') {
      // Browsers only start audio and speech from a gesture, so a tap also unlocks them.
      primeAudio();
      if (speechRef.current.supported) window.speechSynthesis.resume();
      void awake();
    }
  }, [awake, listenForCommand]);

  /**
   * The typed path: the same turn endpoint the microphone uses, minus the audio. It is how the agent
   * is exercised where a browser has no microphone or camera (a desktop preview, a headless check),
   * and how an owner talks to the shop when the phone refuses the microphone.
   */
  const onType = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      const text = draft.trim();
      if (!text || phaseRef.current === 'thinking') return;
      setDraft('');
      setMicNote(null);
      window.clearTimeout(followupTimer.current);
      earRef.current?.setMode('off');
      await handleTurn((sessionId) => sendTurn({ sessionId, text, language: languageRef.current }));
    },
    [draft, handleTurn],
  );

  const effective: TurnStatus =
    phase === 'listening'
      ? 'listening'
      : phase === 'thinking'
        ? 'thinking'
        : phase === 'speaking'
          ? 'speaking'
          : lastStatus;
  const live = phase === 'listening' || phase === 'followup';
  const hint =
    reply ??
    micNote ??
    cameraNote ??
    (earBlocked
      ? copy.wakeUnsupported
      : phase === 'followup'
        ? copy.wakeAwaiting
        : phase === 'listening'
          ? copy.wakeListening
          : copy.wakeHint);
  // What to print as the owner's own words: the live peek while listening, the settled transcript
  // after the turn, and nothing at all before the first word.
  const transcript = phase === 'listening' ? hearing || (earSupported ? copy.hearing : '') : words;
  const thinking = phase === 'thinking';
  const action = thinking
    ? copy.status.thinking
    : trace
      ? trace.task
        ? `${trace.task} → ${trace.tool}`
        : trace.tool
      : '';
  const memory = trace ? `${trace.memory} · ${trace.history}×` : '';
  const latency = trace?.latency_ms != null ? `${trace.latency_ms} ms` : '';
  // Always name the mode in words: sleeping, listening, thinking (looking a tool up) or speaking.
  const phaseLabel =
    phase === 'sleeping'
      ? copy.status.idle
      : phase === 'followup'
        ? copy.status.needs_confirmation
        : copy.status[phase];

  return (
    <main className={`one-button${cameraOn ? ' is-camera' : ''}`} data-phase={phase}>
      <video ref={videoRef} className="camera" playsInline muted autoPlay aria-hidden="true" hidden={!cameraOn} />
      <canvas ref={canvasRef} className="camera-boxes" aria-hidden="true" hidden={!cameraOn} />

      {cameraOn && (
        <p className="camera-chip">
          {seen.length ? `${copy.seesWhat}: ${[...new Set(seen)].slice(0, 3).join(', ')}` : copy.seesNothing}
        </p>
      )}

      <button
        type="button"
        className={`orb${live ? ' is-live' : ''}`}
        aria-label={live ? copy.micRecording : copy.orbHint}
        aria-pressed={live}
        disabled={phase === 'thinking' || phase === 'speaking'}
        onClick={onTap}
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <path
            d="M4 8.5A2.5 2.5 0 0 1 6.5 6h1.9l1.3-2h4.6l1.3 2h1.9A2.5 2.5 0 0 1 20 8.5v9A2.5 2.5 0 0 1 17.5 20h-11A2.5 2.5 0 0 1 4 17.5v-9Z"
            strokeLinejoin="round"
          />
          <circle cx="12" cy="12.5" r="3.4" />
          <path d="M7 12.5a5 5 0 0 0 10 0" strokeLinecap="round" />
        </svg>
        <span className="orb-name">Meghna</span>
        <span className="orb-label">
          {phase === 'listening' ? copy.tapFinish : phase === 'followup' ? copy.wakeAwaiting : copy.micIdle}
        </span>
      </button>

      <p className="phase-badge" data-phase={phase} aria-live="polite">
        {phaseLabel}
      </p>

      <p className="orb-say" data-status={effective} role="status" aria-live="polite">
        {hint}
      </p>

      <form className="type-row" onSubmit={onType}>
        <label className="type-label" htmlFor="meghna-type">
          {copy.typePlaceholder}
        </label>
        <div className="type-field">
          <input
            id="meghna-type"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            autoComplete="off"
            enterKeyHint="send"
            inputMode="text"
          />
          <button type="submit" disabled={!draft.trim() || phase === 'thinking'}>
            {copy.typeSend}
          </button>
        </div>
      </form>

      <p className="orb-heard" data-live={phase === 'listening'}>
        <span className="orb-heard-label">{phase === 'listening' ? copy.hearing : copy.yourWords}</span>
        <span className="orb-heard-text" data-empty={!transcript}>
          {transcript || '—'}
        </span>
      </p>

      <aside className="thought" data-live={thinking} aria-label={copy.thoughtTitle}>
        <p className="thought-title">{copy.thoughtTitle}</p>
        <dl className="thought-rows">
          <div>
            <dt>{copy.thoughtModel}</dt>
            <dd>{thinking ? '…' : trace?.model ?? '—'}</dd>
          </div>
          <div>
            <dt>{copy.thoughtAction}</dt>
            <dd>{action || '—'}</dd>
          </div>
          <div>
            <dt>{copy.thoughtMemory}</dt>
            <dd>{memory || '—'}</dd>
          </div>
          <div>
            <dt>{copy.thoughtSpeech}</dt>
            <dd>
              {trace?.speech ?? '—'}
              {latency ? ` · ${latency}` : ''}
            </dd>
          </div>
        </dl>
      </aside>
    </main>
  );
}
