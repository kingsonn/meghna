import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchAuthStatus,
  fetchMeta,
  resumeSession,
  sendCameraFrame,
  sendTurn,
  startSession,
  type AuthStatus,
  type Turn,
} from './api';
import SignIn from './components/SignIn';
import { copy as COPY, htmlLang, speechLang, type Language, type TurnStatus } from './i18n';
import { CameraError, attach, openCamera } from './lib/camera';
import { LiveVoice } from './lib/live';
import { Microphone } from './lib/capture';
import { Ear, isEarSupported } from './lib/ear';
import { playEntryBell, playNudge, playSleep, playWake, primeAudio } from './lib/beep';
import { useSpeech } from './lib/speech';
import { startWatching, type Scene, type Watcher } from './lib/vision';
import { countPeople, createPresenceBell, type PresenceBell } from './lib/presence';

const LANG_KEY = 'meghna.lang';
/** Whether the owner already picked a language, read before the first render persists a default. */
const hadStoredLanguage =
  typeof window !== 'undefined' && window.localStorage.getItem(LANG_KEY) !== null;
/** Where the live session id is parked, so a reload continues the same conversation. */
const SESSION_KEY = 'meghna.session';

/** How long the assistant waits for an answer to "anything else?" before it goes quiet itself. */
const FOLLOWUP_WINDOW_MS = 9000;

type Phase = 'sleeping' | 'listening' | 'thinking' | 'speaking' | 'followup';

const SPEECH_LANG = speechLang;

function readLanguage(): Language {
  // The owner of a kirana shop starts in Hindi; the shop's own preferred_language (from /api/meta)
  // takes over once it arrives, and a language the owner picked is kept across reloads.
  const stored = typeof window === 'undefined' ? null : window.localStorage.getItem(LANG_KEY);
  return stored === 'hi' || stored === 'mr' || stored === 'en' ? stored : 'hi';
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

function Counter() {
  const [language, setLanguage] = useState<Language>(readLanguage);
  const [phase, setPhase] = useState<Phase>('sleeping');
  const [lastStatus, setLastStatus] = useState<TurnStatus>('idle');
  const [cameraOn, setCameraOn] = useState(false);
  const [earBlocked, setEarBlocked] = useState(false);
  const copy = COPY[language];
  const speech = useSpeech();
  const earSupported = useRef(isEarSupported()).current;
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const watcherRef = useRef<Watcher | null>(null);
  /** The door bell: one chime each time a person who was not there steps into view. */
  const bellRef = useRef<PresenceBell | null>(null);
  if (!bellRef.current) bellRef.current = createPresenceBell(() => playEntryBell());
  const sessionRef = useRef<Promise<string> | null>(null);
  const microphoneRef = useRef<Microphone | null>(null);
  const earRef = useRef<Ear | null>(null);
  const speechRef = useRef(speech);
  const phaseRef = useRef<Phase>('sleeping');
  const followupTimer = useRef(0);
  const turnRef = useRef<(producer: (sessionId: string) => Promise<Turn>) => Promise<void>>(async () => undefined);
  /** The realtime socket, when the server offers one; null means the HTTP + Web Speech path. */
  const liveRef = useRef<LiveVoice | null>(null);
  /** The socket attempt in flight, so a double mount shares it instead of opening a second one. */
  const connectingRef = useRef<Promise<boolean> | null>(null);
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
        .then((resumed) => resumed ?? startSession(hadStoredLanguage ? languageRef.current : undefined))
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
      const [track] = stream.getVideoTracks();
      track?.addEventListener('ended', () => {
        setCameraOn(false);
        window.setTimeout(() => void startCamera(), 1500);
      });
      void startWatching(video, (scene) => {
        if (canvasRef.current) paint(canvasRef.current, video, scene);
        bellRef.current?.observe(countPeople(scene.objects), Date.now());
      }).then(
        (watcher) => {
          watcherRef.current = watcher;
        },
        (error: unknown) => {
          console.warn('on-device detector unavailable', error);
        },
      );
    } catch (error) {
      const fault = error instanceof CameraError ? error.fault : 'unsupported';
      const text = COPY[languageRef.current];
      setCameraOn(false);
      console.warn('camera unavailable', fault, text.cameraUnsupported);
    }
  }, []);

  /** Stop talking, close the ear's window, go back to waiting for the name. */
  const goQuiet = useCallback((announce: boolean) => {
    window.clearTimeout(followupTimer.current);
    speechRef.current.stop();
    liveRef.current?.stopCapture();
    liveRef.current?.hush();
    earRef.current?.setMode('wake');
    setPhase('sleeping');
    if (announce) playSleep();
  }, []);

  /** Nothing to listen with: say why out loud, so the owner is never left guessing. */
  const refuseMic = useCallback(() => {
    const text = COPY[languageRef.current].micBlocked;
    setLastStatus('error');
    void speechRef.current.speakAsync(text, languageRef.current);
    goQuiet(false);
  }, [goQuiet]);

  const listenForCommand = useCallback(async () => {
    window.clearTimeout(followupTimer.current);
    setPhase('listening');
    // The server's STT owns the transcript of the clip; a connected socket hears the mic directly.
    if (earSupported) earRef.current?.setMode('dictate');
    else earRef.current?.setMode('off');
    const live = liveRef.current;
    if (live?.connected) {
      // The socket hears the microphone itself: the server's STT decides when the sentence ended,
      // so there is no clip and no Web Speech ear competing for the mic.
      setPhase('listening');
      earRef.current?.setMode('off');
      if (await live.startCapture()) return;
    }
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
    await turnRef.current((sessionId) =>
      sendTurn({ sessionId, audio: clip.blob, language: languageRef.current }),
    );
  }, [goQuiet, refuseMic]);

  /** One still from the live preview, for a reply that asked for a photo. */
  const grabFrame = useCallback(async (): Promise<Blob | null> => {
    let video = videoRef.current;
    if (!video || !video.videoWidth) {
      await startCamera();
      await new Promise((resolve) => window.setTimeout(resolve, 700));
      video = videoRef.current;
    }
    if (!video || !video.videoWidth) return null;
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 900 / video.videoWidth);
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    const context = canvas.getContext('2d');
    if (!context) return null;
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob((blob) => resolve(blob), 'image/jpeg', 0.82));
  }, [startCamera]);

  /** One turn: say the answer, ask "anything else?", then do whatever the reply asked for. */
  /**
   * A turn that asked for a photo: take one still and send it up. The read-back that comes back is a
   * normal turn, so it is spoken through the same path as any answer.
   */
  const takePhoto = useCallback(
    async (purpose: 'catalog' | 'cash', language: Language) => {
      const frame = await grabFrame();
      if (!frame) {
        goQuiet(false);
        return;
      }
      await turnRef.current((sessionId) => sendCameraFrame({ sessionId, image: frame, purpose, language }));
    },
    [goQuiet, grabFrame],
  );

  const handleTurn = useCallback(
    async (producer: (sessionId: string) => Promise<Turn>) => {
      setPhase('thinking');
      earRef.current?.setMode('off');
      window.clearTimeout(followupTimer.current);
      const asked = languageRef.current;
      let body: Turn;
      try {
        body = await producer(await ensureSession());
      } catch {
        const text = COPY[languageRef.current].startFailed;
        setLastStatus('error');
        setPhase('speaking');
        await speechRef.current.speakAsync(text, languageRef.current);
        goQuiet(false);
        return;
      }

      setLastStatus(body.status);
      if (body.language !== asked) setLanguage(body.language);
      setPhase('speaking');

      // One utterance per line: a hot line is served from its stored audio at once, instead of
      // waiting for both sentences to be synthesized in a single round trip.
      await speechRef.current.speakAsync(body.reply, body.language);
      if (body.followup) await speechRef.current.speakAsync(body.followup, body.language);

      // A camera reply is a request, not an answer: take the still now and let the read-back be spoken.
      if (body.camera) {
        await takePhoto(body.camera as 'catalog' | 'cash', body.language);
        return;
      }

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
    [earBlocked, earSupported, ensureSession, goQuiet, listenForCommand, takePhoto],
  );
  turnRef.current = handleTurn;

  /**
   * The realtime socket finished speaking: take the same follow-up window a clip turn takes, so the
   * owner's "haan" lands whether the words went up as a file or as a stream.
   */
  const settleLiveTurn = useCallback(
    async (live: LiveVoice) => {
      const deadline = Date.now() + 25000;
      // The reply text arrives one hop before its first audio chunk, so "not speaking" at this
      // instant usually means "not started yet": wait for the voice before waiting for it to end,
      // otherwise the ear opens over the answer and the next turn cuts it off mid-sentence.
      const started = Date.now() + 4000;
      while (!live.speaking && Date.now() < started) {
        await new Promise((resolve) => window.setTimeout(resolve, 80));
      }
      while (live.speaking && Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 120));
      }
      if (phaseRef.current !== 'speaking') return;
      if (!earSupported || earBlocked) {
        goQuiet(false);
        return;
      }
      setPhase('followup');
      earRef.current?.setMode('listen');
      followupTimer.current = window.setTimeout(() => {
        if (phaseRef.current !== 'followup') return;
        playNudge();
        goQuiet(false);
      }, FOLLOWUP_WINDOW_MS);
    },
    [earBlocked, earSupported, goQuiet],
  );

  /**
   * Opens the one socket for this session. The in-flight attempt is shared by `connectLive` below,
   * because React's StrictMode mounts the effect twice: two starts used to create two sockets, and
   * two pipelines answered the same words out loud at once.
   */
  const openLive = useCallback(async (): Promise<boolean> => {
    if (liveRef.current?.connected) return true;
    let sessionId: string;
    try {
      sessionId = await ensureSession();
    } catch {
      return false;
    }
    const live = new LiveVoice();
    const opened = await live.connect(sessionId, {
      onTranscript: () => undefined,
      onReply: (_text, info) => {
        live.stopCapture();
        earRef.current?.setMode('off');
        setLastStatus('answer');
        // The socket speaks in whatever language the owner just used; the screen's copy follows it.
        if (info.language && info.language !== languageRef.current) setLanguage(info.language as Language);
        setPhase('speaking');
        if (info.camera) {
          // A request for a still, not an answer: no audio is coming back down the socket.
          void takePhoto(info.camera, (info.language as Language) ?? languageRef.current);
          return;
        }
        void settleLiveTurn(live);
      },
      onTrace: () => undefined,
      onDrop: () => {
        if (liveRef.current === live) liveRef.current = null;
      },
    });
    if (!opened) {
      live.close();
      return false;
    }
    liveRef.current = live;
    return true;
  }, [ensureSession, settleLiveTurn, takePhoto]);

  /** One socket, shared: a second caller during the first connect waits for the same attempt. */
  const connectLive = useCallback(async (): Promise<boolean> => {
    if (liveRef.current?.connected) return true;
    if (connectingRef.current) return connectingRef.current;
    const attempt = openLive();
    connectingRef.current = attempt;
    try {
      return await attempt;
    } finally {
      connectingRef.current = null;
    }
  }, [openLive]);

  const awake = useCallback(async () => {
    if (phaseRef.current !== 'sleeping') return;
    primeAudio();
    playWake();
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
        // She is still talking over the answer: cut it at once on both ends, so her first word is
        // not buried under the reply's tail.
        if (phaseRef.current === 'speaking' && text.trim().length > 1) liveRef.current?.interrupt();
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

  // Open the realtime socket once per visit. It stays open for the whole shift; a refusal simply
  // leaves the HTTP turn path in charge.
  useEffect(() => {
    void connectLive().catch(() => false);
    return () => {
      liveRef.current?.close();
      liveRef.current = null;
    };
  }, [connectLive]);

  useEffect(() => {
    // The shop's language, not the browser's, is what the owner speaks: open in it on first load.
    if (hadStoredLanguage) return;
    let cancelled = false;
    void fetchMeta()
      .then((meta) => {
        const shopLanguage = meta.shop.preferred_language;
        if (cancelled) return;
        if (shopLanguage === 'hi' || shopLanguage === 'mr' || shopLanguage === 'en') {
          languageRef.current = shopLanguage;
          setLanguage(shopLanguage);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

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
      void awake();
    }
  }, [awake, listenForCommand]);

  const effective: TurnStatus =
    phase === 'listening'
      ? 'listening'
      : phase === 'thinking'
        ? 'thinking'
        : phase === 'speaking'
          ? 'speaking'
          : lastStatus;
  const live = phase === 'listening' || phase === 'followup';
  // Always name the mode in words on the ball: sleeping, listening, thinking or speaking.
  const phaseLabel =
    phase === 'sleeping' ? copy.status.idle : phase === 'followup' ? copy.status.followup : copy.status[phase];

  return (
    <main className={`one-button${cameraOn ? ' is-camera' : ''}`} data-phase={phase}>
      <video ref={videoRef} className="camera" playsInline muted autoPlay aria-hidden="true" hidden={!cameraOn} />
      <canvas ref={canvasRef} className="camera-boxes" aria-hidden="true" hidden={!cameraOn} />

      <button
        type="button"
        className={`orb${live ? ' is-live' : ''}`}
        data-status={effective}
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
        <span className="orb-name">{copy.orbName}</span>
        <span className="orb-label" aria-live="polite">
          {phaseLabel}
        </span>
      </button>
    </main>
  );
}

/**
 * The gate. A phone with a live session goes straight to the counter. Otherwise one full-page
 * button opens the door: a phone this shop already signed in asks only for the PIN, an unknown
 * phone asks for the number, and only a number with no owner goes on to language, name and a new
 * PIN. Nothing below this line runs — no session, no socket, no camera — until the API says who
 * is holding the phone.
 */
export default function App() {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    setStatus(null);
    fetchAuthStatus()
      .then(setStatus)
      .catch(() => setFailed(true));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (failed) {
    return (
      <main className="gate">
        <p className="gate-mark">मेघना</p>
        <p className="gate-prompt" role="alert">
          सर्वर से बात नहीं हो रही। फिर कोशिश कीजिए।
        </p>
        <button type="button" className="gate-choice" onClick={load}>
          फिर कोशिश करें
        </button>
      </main>
    );
  }

  if (!status) {
    return (
      <main className="gate" aria-busy="true">
        <p className="gate-mark">मेघना</p>
        <p className="gate-prompt" aria-live="polite">
          …
        </p>
      </main>
    );
  }

  if (!status.signed_in) return <SignIn status={status} onSignedIn={setStatus} />;
  return <Counter />;
}
