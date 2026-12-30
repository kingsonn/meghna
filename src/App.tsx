import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchAuthStatus,
  fetchMeta,
  resumeSession,
  sendCameraFrame,
  sendTurn,
  startSession,
  type AuthStatus,
  type CameraPurpose,
  type Turn,
} from './api';
import SignIn, { Door, DoorLoading, DoorTrouble } from './components/SignIn';
import { copy as COPY, htmlLang, speechLang, type Language, type TurnStatus } from './i18n';
import { CameraError, attach, openCamera, waitForFrame } from './lib/camera';
import { LiveVoice, unlockAudioGraphs } from './lib/live';
import { log } from './lib/log';
import { Microphone, type Clip } from './lib/capture';
import { Ear, isEarSupported } from './lib/ear';
import { playNudge, playListen, playHeard, playSleep, playWake, primeAudio } from './lib/beep';
import { useSpeech } from './lib/speech';

const LANG_KEY = 'meghna.lang';
/** Whether the owner already picked a language, read before the first render persists a default. */
const hadStoredLanguage =
  typeof window !== 'undefined' && window.localStorage.getItem(LANG_KEY) !== null;
/** Where the live session id is parked, so a reload continues the same conversation. */
const SESSION_KEY = 'meghna.session';
/**
 * How long a camera that is opening gets to deliver its first frame. A phone's rear lens takes
 * 1.5-3 s warm and longer on the very first use, when the permission prompt is holding the stream;
 * the old 2.5 s deadline gave up on the first photo and answered only when the owner asked again.
 */
const FIRST_FRAME_MS = 8000;
/** How long a listen waits for a socket that is already handshaking before it falls back to a clip. */
const WAKE_HANDSHAKE_MS = 600;
/**
 * The same wait for the first socket of a visit. A reloaded page opens one on its first tap, and
 * that attempt pays TLS plus the server starting a pipeline — 600 ms is a reconnect's budget, not a
 * cold connect's, and falling to the clip recorder there is the lag the owner feels after a reload.
 */
const FIRST_CONNECT_MS = 2600;
/** How long a started capture may go without delivering a microphone buffer before it is refused. */
const LISTEN_FRAME_MS = 700;
/**
 * How long a sleeping counter keeps the microphone open for a quick wake. A wake inside this window
 * reuses the warm stream; past it the device goes back to the Web Speech ear, which is what hears the
 * name, because a phone gives the microphone to one holder at a time.
 */
const SLEEP_WARM_MS = 60000;

/**
 * The counter sleeps only when the owner taps an awake counter: 'asleep' stops streaming the
 * microphone and leaves just the name on the ear, with no socket capture and no clip. It is a
 * listening state, nothing about the agent's memory or the session changes, and either the name or
 * one tap brings the ear back. 'awake' is the resting state that is still on the ear (the name, or a
 * tap, starts a turn from there).
 */
type Phase = 'awake' | 'asleep' | 'waking' | 'listening' | 'thinking' | 'speaking' | 'followup';

const SPEECH_LANG = speechLang;

function readLanguage(): Language {
  // The owner of a kirana shop starts in Hindi; the shop's own preferred_language (from /api/meta)
  // takes over once it arrives, and a language the owner picked is kept across reloads.
  const stored = typeof window === 'undefined' ? null : window.localStorage.getItem(LANG_KEY);
  return stored === 'hi' || stored === 'mr' || stored === 'en' ? stored : 'hi';
}

function Counter({ shopLanguage }: { shopLanguage?: Language }) {
  const [language, setLanguage] = useState<Language>(() => shopLanguage ?? readLanguage());
  const [phase, renderPhase] = useState<Phase>('awake');
  const [lastStatus, setLastStatus] = useState<TurnStatus>('idle');
  const [cameraOn, setCameraOn] = useState(false);
  const copy = COPY[language];
  const speech = useSpeech();
  const earSupported = useRef(isEarSupported()).current;
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const sessionRef = useRef<Promise<string> | null>(null);
  const microphoneRef = useRef<Microphone | null>(null);
  const earRef = useRef<Ear | null>(null);
  const speechRef = useRef(speech);
  const phaseRef = useRef<Phase>('awake');
  /** True between the tap that puts the counter to sleep and the tap or the name that wakes it. */
  const asleepRef = useRef(false);
  const turnRef = useRef<(producer: (sessionId: string) => Promise<Turn>) => Promise<void>>(async () => undefined);
  /** Hearing again after an answer; assigned once the socket helpers below exist (they call back here). */
  const resumeEarRef = useRef<(mode: 'followup' | 'listening') => Promise<void>>(async () => undefined);
  /** The turn whose words are the current ones: a reply that a newer turn replaced is not spoken. */
  const turnSeqRef = useRef(0);
  /** A live-socket reconnect is retried on a backoff, never in a tight loop. */
  const ensureLiveRef = useRef<() => Promise<boolean>>(async () => false);
  const liveRetryAt = useRef(0);
  /** True until this visit's first connect is started, so that one gets a colder socket's grace. */
  const firstConnectRef = useRef(true);
  /** The timer that hands the microphone back once a sleep has lasted past the warm window. */
  const sleepWarmRef = useRef(0);
  const liveBackoffMs = useRef(2000);
  /** When a refused socket last minted a fresh session, so a burst backs off instead of looping. */
  const lastRefusalAt = useRef(0);
  /** The realtime socket, when the server offers one; null means the HTTP + Web Speech path. */
  const liveRef = useRef<LiveVoice | null>(null);
  /** The socket attempt in flight, so a double mount shares it instead of opening a second one. */
  const connectingRef = useRef<Promise<boolean> | null>(null);
  const languageRef = useRef(language);
  languageRef.current = language;
  /** The shop's own primary language: a new session starts in it, not in the phone's memory. */
  const shopLanguageRef = useRef<Language | undefined>(shopLanguage);
  shopLanguageRef.current = shopLanguage;
  const setPhase = useCallback((next: Phase) => {
    phaseRef.current = next;
    renderPhase(next);
  }, []);
  const listeningVia = useRef<'socket' | 'clip' | null>(null);
  const listenId = useRef(0);
  const replay = useRef<{text: string; language: Language} | null>(null);
  speechRef.current = speech;

  useEffect(() => {
    window.localStorage.setItem(LANG_KEY, language);
    document.documentElement.lang = htmlLang[language];
  }, [language]);

  const ensureSession = useCallback((): Promise<string> => {
    if (!sessionRef.current) {
      const saved = window.localStorage.getItem(SESSION_KEY) ?? '';
      sessionRef.current = (saved ? resumeSession(saved) : Promise.resolve(null))
        .then((resumed) => resumed ?? startSession(shopLanguageRef.current ?? (hadStoredLanguage ? languageRef.current : undefined)))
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
      const video = videoRef.current;
      if (!video) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      streamRef.current?.getTracks().forEach(track => track.stop());
      streamRef.current = stream;
      await attach(video, stream);
      setCameraOn(true);
      const [track] = stream.getVideoTracks();
      track?.addEventListener('ended', () => {
        if (streamRef.current !== stream || !videoRef.current) return;
        setCameraOn(false);
        window.setTimeout(() => void startCamera(), 1500);
      });
    } catch (error) {
      const fault = error instanceof CameraError ? error.fault : 'unsupported';
      const text = COPY[languageRef.current];
      setCameraOn(false);
      console.warn('camera unavailable', fault, text.cameraUnsupported);
    }
  }, []);

  /**
   * Stop talking and leave the ear open on the name. This is not the sleep: a sleeping counter
   * stays asleep here, so a failed turn never wakes the owner's own choice up from behind.
   */
  const goQuiet = useCallback(() => {
    speechRef.current.stop();
    liveRef.current?.stopCapture();
    liveRef.current?.hush();
    earRef.current?.setMode('wake');
    setPhase(asleepRef.current ? 'asleep' : 'awake');
  }, []);

  /** Nothing to listen with: say why out loud, so the owner is never left guessing. */
  const refuseMic = useCallback(() => {
    const text = COPY[languageRef.current].micBlocked;
    setLastStatus('error');
    goQuiet();
    void speechRef.current.speakAsync(text, languageRef.current);
  }, [goQuiet]);

  const listenForCommand = useCallback(async (mode: 'listening' | 'followup' = 'listening') => {
    // A sleeping counter hears only the name: a late follow-up from a finished turn must not open
    // the microphone behind the owner's back.
    if (asleepRef.current) return;
    // "Waking", not "listening", until a microphone is really open: the ball used to say it was
    // hearing the owner while getUserMedia was still in flight, so the gap read as being ignored.
    const id = ++listenId.current;
    const valid = () => id === listenId.current && !asleepRef.current;
    setPhase('waking');
    listeningVia.current = null;
    microphoneRef.current?.release();
    // No Web Speech session is started yet. On a wake the socket is often still handshaking, and a
    // fresh recognizer created now would be killed again the moment the socket takes the mic — the
    // churn that made the next wake word flaky. The ear is only opened once the plan is known.
    earRef.current?.setMode('off');
    let opened = liveRef.current?.connected ?? false;
    if (!opened) {
      // The socket may be mid-handshake (a wake starts it): give it a short grace, because deciding
      // "no socket" at t=0 falls into the clip recorder and makes the owner speak a whole sentence
      // before anything reaches the server — the multi-second silence after a wake. The first socket
      // of a visit gets a longer grace: since a page with no gesture opens none, that attempt is a
      // cold connect.
      const grace = firstConnectRef.current ? FIRST_CONNECT_MS : WAKE_HANDSHAKE_MS;
      opened = await Promise.race([
        ensureLiveRef.current().catch(() => false),
        new Promise<boolean>((resolve) => window.setTimeout(() => resolve(false), grace)),
      ]);
    }
    if (!valid()) return;
    const live = liveRef.current;
    if (live?.connected && opened) {
      // The socket hears the microphone itself: the server's STT decides when the sentence ended,
      // so there is no clip and no Web Speech ear competing for the mic. A failed capture (a
      // reloaded page whose audio context cannot unlock yet) falls through to the clip path
      // instead of throwing the turn away — the owner must never be left on a dead 'listening'.
      try {
        if (await live.startCapture()) {
          // The graph is built, but a built graph is not a hearing one: on a reloaded phone the
          // context can be suspended and pull nothing. 'listening' is said on the first real
          // microphone buffer, and a graph that never delivers is handed back instead of parked on.
          if (await live.waitForFrame(LISTEN_FRAME_MS) && live.healthy) {
            if (!valid()) {
              if (asleepRef.current) live.stopCapture();
              return;
            }
            listeningVia.current = 'socket';
            setPhase(mode);
            playListen();
            return;
          }
          live.stopCapture();
        }
      } catch {
        // fall through to the clip path
      }
    }
    if (!valid()) return;
    // A phone may only provide one working audio input. Never start Web Speech alongside a clip.
    live?.releaseMic();
    const microphone = microphoneRef.current;
    if (!microphone) {
      refuseMic();
      return;
    }
    let clip: Clip | null = null;
    let recording = false;
    try {
      clip = await microphone.capture({ onReady: () => {
        if (!valid()) return microphone.release();
        recording = true;
        listeningVia.current = 'clip';
        setPhase('listening');
        playListen();
      } });
    } catch {
      microphone.release();
    }
    if (!valid()) return;
    microphone.release();
    if (!clip) {
      if (microphone.refused || microphone.needsGesture || !recording) {
        refuseMic();
        return;
      }
      // A six-second pause is normal while reading a package. Recheck the socket on every pause.
      setPhase('waking');
      window.setTimeout(() => { if (valid()) void resumeEarRef.current(mode); }, 250);
      return;
    }
    await turnRef.current((sessionId) =>
      sendTurn({ sessionId, audio: clip.blob, language: languageRef.current }),
    );
  }, [refuseMic]);

  /** One still from the preview; the first frame may take seconds on a phone camera. */
  const grabFrame = useCallback(async (): Promise<Blob | null> => {
    // A live stream has a frame already; a camera that was just opened (or is still answering the
    // permission prompt) needs up to FIRST_FRAME_MS, and a phone's rear lens is the slow case.
    let video = await waitForFrame(videoRef.current, 0);
    if (!video) video = await waitForFrame(videoRef.current, FIRST_FRAME_MS);
    if (!video) {
      await startCamera();
      video = await waitForFrame(videoRef.current, FIRST_FRAME_MS);
    }
    if (!video) return null;
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 900 / video.videoWidth);
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    const context = canvas.getContext('2d');
    if (!context) return null;
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob((blob) => resolve(blob), 'image/jpeg', 0.72));
  }, [startCamera]);

  /** One turn: say the answer, ask "anything else?", then do whatever the reply asked for. */
  /**
   * A turn that asked for a photo: take one still and send it up. The read-back that comes back is a
   * normal turn, so it is spoken through the same path as any answer.
   */
  const takePhoto = useCallback(
    async (purpose: CameraPurpose, language: Language) => {
      // The ear stays shut until the read-back: a socket turn competing with the photo would send
      // half a sentence up while the still is in flight.
      liveRef.current?.stopCapture();
      earRef.current?.setMode('off');
      setPhase('thinking');
      const frame = await Promise.race([
        grabFrame().catch(() => null),
        new Promise<null>(resolve => window.setTimeout(() => resolve(null), 20000)),
      ]);
      if (asleepRef.current) return;
      if (!frame) {
        // Say it once instead of going silent: to the owner a dead screen and a dead app look alike.
        setLastStatus('error');
        await speechRef.current.speakAsync(COPY[language].cameraOff, language, () => setPhase('speaking'));
        await resumeEarRef.current('listening');
        return;
      }
      await turnRef.current((sessionId) => sendCameraFrame({ sessionId, image: frame, purpose, language }));
    },
    [grabFrame],
  );

  // Retry playback only. Re-sending the camera or sale could apply a transaction twice.
  const speakPrompt = useCallback(async (text: string, language: Language) => {
    const mine = turnSeqRef.current;
    for (let attempt = 0; attempt < 2; attempt++) {
      if (mine !== turnSeqRef.current || asleepRef.current) return false;
      const nudge = window.setTimeout(() => {
        if (mine === turnSeqRef.current && !asleepRef.current) playNudge();
      }, 3500);
      const played = await speechRef.current.speakAsync(text, language, () => {
        window.clearTimeout(nudge);
        setPhase('speaking');
      });
      window.clearTimeout(nudge);
      if (played) return true;
    }
    if (mine === turnSeqRef.current && !asleepRef.current) {
      replay.current = { text, language };
      playNudge();
      setLastStatus('error');
      goQuiet();
    }
    return false;
  }, [goQuiet]);

  const handleTurn = useCallback(
    async (producer: (sessionId: string) => Promise<Turn>) => {
      // One path may listen: the socket must not also send these words up, or the same turn runs twice.
      liveRef.current?.stopCapture();
      setPhase('thinking');
      // Captured and about to go up: the same soft "taken" tone the socket path plays, so both ways
      // of talking to her answer the same. It is a tone on its own graph and has stopped long before
      // the answer starts, so it cannot touch her voice.
      if (!asleepRef.current) playHeard();
      earRef.current?.setMode('off');
      const asked = languageRef.current;
      const mine = ++turnSeqRef.current;
      let body: Turn;
      try {
        body = await producer(await ensureSession());
      } catch {
        if (mine !== turnSeqRef.current) return;
        const text = COPY[languageRef.current].startFailed;
        setLastStatus('error');
        await speechRef.current.speakAsync(text, languageRef.current, () => setPhase('speaking'));
        await resumeEarRef.current('listening');
        return;
      }

      setLastStatus(body.status);
      if (body.language !== asked) setLanguage(body.language);
      // A reply that a newer turn already replaced is not spoken: the read-back of a still the owner
      // had given up on used to land mid-sentence and be heard over the answer she was waiting for.
      if (mine !== turnSeqRef.current) return;

      // A camera reply is a request, not an answer, and it is never spoken: the still is taken at
      // once and the tool's own read-back — a turn of its own — is the only line the owner hears.
      // Speaking the ask here played it under that read-back, so the answer arrived inaudible.
      if (body.camera) {
        await takePhoto(body.camera, body.language);
        return;
      }

      // The orb says "समझ रही हूँ" until the words really sound. A phone that cannot open its voice
      // graph, or a synthesis that never lands, used to flash "बोल रही हूँ" over silence.
      const reveal = () => setPhase('speaking');

      // One utterance per line: a hot line is served from its stored audio at once, instead of
      // waiting for both sentences to be synthesized in a single round trip.
      if (body.reply && !(await speakPrompt(body.reply, body.language))) return;
      if (mine !== turnSeqRef.current || asleepRef.current) return;
      if (body.followup) await speechRef.current.speakAsync(body.followup, body.language, reveal);
      if (mine !== turnSeqRef.current || asleepRef.current) return;

      // The server answers "sleep" when the shop has closed for the day. The counter stays on the
      // ear even then: a shut shop is not a reason to make the owner tap the screen to be heard.
      if (body.next === 'command') {
        await listenForCommand();
        return;
      }
      // A few words back ("nahi" / "haan" / the next order) cost one model call and no upload.
      // No timer: the ear stays open until the owner speaks or taps, and never closes on its own.
      // The socket hears them when it is up; Web Speech is only the fallback, so a phone keeps the
      // same continuous conversation a laptop has.
      await resumeEarRef.current('followup');
    },
    [ensureSession, speakPrompt, listenForCommand, takePhoto],
  );
  turnRef.current = handleTurn;

  /**
   * The realtime socket finished speaking: take the same follow-up window a clip turn takes, so the
   * owner's "haan" lands whether the words went up as a file or as a stream.
   */
  const settleLiveTurn = useCallback(
    async (live: LiveVoice, text: string, language: Language) => {
      // Tapped to sleep while the answer was in flight: the counter is asleep, so it says nothing
      // and does not reopen the ear. The turn is already written on the server either way.
      if (asleepRef.current) {
        live.hush();
        return;
      }
      // A page reloaded without a touch has a suspended output graph: the chunks are scheduled but
      // the clock never starts, so waiting for them would hold the turn for 25 s while the owner
      // hears nothing and the ball stays on "speaking". Speak through the audio element and hand
      // the ear straight back; the first touch restores the socket's own voice.
      if (!live.audible) {
        live.hush();
        await speechRef.current.speakAsync(text, language);
        if (phaseRef.current !== 'speaking') return;
        await resumeEarRef.current('followup');
        return;
      }
      const deadline = Date.now() + 25000;
      // The reply text arrives one hop before its first audio chunk, so "not speaking" at this
      // instant usually means "not started yet": wait for the voice before waiting for it to end,
      // otherwise the ear opens over the answer and the next turn cuts it off mid-sentence.
      //
      // ...but if no chunk ever arrives (a TTS failure upstream, a half-dead socket), the words are
      // still the answer. After 1.2 s the line is spoken through /api/tts; the socket's own voice
      // wins whenever it starts, and the fallback is hushed rather than talking over it.
      let fallback: Promise<boolean> | null = null;
      const timer = window.setTimeout(() => {
        fallback = speechRef.current.speakAsync(text, language);
      }, 1200);
      const started = Date.now() + 4000;
      while (!live.speaking && Date.now() < started) {
        await new Promise((resolve) => window.setTimeout(resolve, 80));
      }
      window.clearTimeout(timer);
      if (fallback) {
        if (live.speaking) speechRef.current.stop();
        else await fallback;
      }
      while (live.speaking && Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 120));
      }
      if (phaseRef.current !== 'speaking') return;
      // Same as a clip turn: the ear stays open with no timer, so the next "haan" lands whenever
      // it is said and nothing falls asleep between turns. The socket keeps hearing the phone's
      // mic, so the next turn is a stream again and not a fresh upload.
      await resumeEarRef.current('followup');
    },
    [goQuiet],
  );

  /**
   * Opens the one socket for this session. The in-flight attempt is shared by `connectLive` below,
   * because React's StrictMode mounts the effect twice: two starts used to create two sockets, and
   * two pipelines answered the same words out loud at once.
   */
  const openLive = useCallback(async (): Promise<boolean> => {
    if (liveRef.current?.connected) return true;
    // From here on this visit has a connect in flight or done, so a later listen waits a reconnect's
    // grace rather than a cold connect's.
    firstConnectRef.current = false;
    let sessionId: string;
    try {
      sessionId = await ensureSession();
    } catch {
      return false;
    }
    const live = new LiveVoice(() => microphoneRef.current?.inputContext ?? null);
    const opened = await live.connect(sessionId, {
      onTranscript: () => {
        // The server has her words and is thinking: one soft tone says "taken", so an owner who
        // cannot watch the orb knows it landed without saying it again. Sound only — no state.
        if (!asleepRef.current) playHeard();
        log('socket transcript taken');
      },
      onReply: (text, info) => {
        // The counter was put to sleep while this answer was on its way: stay quiet and asleep.
        if (asleepRef.current) {
          live.hush();
          return;
        }
        live.stopCapture();
        earRef.current?.setMode('off');
        setLastStatus('answer');
        // The socket speaks in whatever language the owner just used; the screen's copy follows it.
        if (info.language && info.language !== languageRef.current) setLanguage(info.language as Language);
        if (info.camera) {
          // A request for a still, not an answer, and the server sends it without audio: the lens
          // opens now and the tool's own read-back — a turn of its own — is the only line spoken.
          // Waiting for an ask here used to hold the still back for six seconds and then play the
          // read-back over the tail of it, so the answer was inaudible.
          const purpose = info.camera;
          const spoken = (info.language as Language) ?? languageRef.current;
          void (async () => {
            if (asleepRef.current) return;
            await takePhoto(purpose, spoken);
          })();
          return;
        }
        if (info.clientSpeech) {
          ++turnSeqRef.current;
          setPhase('thinking');
          void speakPrompt(text, (info.language as Language) ?? languageRef.current).then(played => {
            if (played) void resumeEarRef.current('listening');
          });
          return;
        }
        setPhase('speaking');
        void settleLiveTurn(live, text, (info.language as Language) ?? languageRef.current);
      },
      onTrace: () => undefined,
      onDrop: (reason, refused) => {
        if (liveRef.current !== live) return;
        liveRef.current = null;
        live.close();
        // 4000 "replaced": another page of this session has the socket now — a reload's new page, or
        // a duplicate tab. Retrying would take it straight back and the two would trade it forever;
        // the next tap here opens one again, and takes the socket over from that page.
        if (/replaced/i.test(reason)) {
          ++listenId.current;
          setLastStatus('error');
          goQuiet();
          return;
        }
        if (!refused) {
          // A phone that changed network, or a tab that was backgrounded, gets its socket back on
          // a backoff instead of spending the rest of the visit on the slower HTTP path.
          window.setTimeout(() => void ensureLiveRef.current(), 1200);
          return;
        }
        // 1013 "voice off" is a deploy-time state, not this phone's: the HTTP turn path carries the
        // shift and a reload once the key is back picks the socket up. Retrying would only loop.
        if (/voice off/i.test(reason)) return;
        // 1013 "busy" is the runaway guard: more sockets than one shop has devices. A reload takes
        // the slot of the page it replaced rather than arriving as a new one, so this is rare; the
        // session is still good, so wait for a slot and retry it instead of minting a fresh one.
        if (/busy/i.test(reason)) {
          const wait = Math.max(1500, liveBackoffMs.current);
          liveBackoffMs.current = Math.min(wait * 2, 4000);
          window.setTimeout(() => {
            liveRetryAt.current = 0;
            void ensureLiveRef.current();
          }, wait);
          return;
        }
        // The server accepted the socket and then shut it: this phone's session or device is not
        // one it will listen on. Retrying the same session is what left the counter on a dead
        // listen. Mint a fresh session and try again; a burst of refusals backs off rather than
        // looping, but the live ear is never off for the rest of the visit — a phone that slept
        // through a deploy or a restart gets its socket back on the next wake.
        const now = Date.now();
        const wait = lastRefusalAt.current + 20000 - now;
        if (wait > 0) {
          // A burst of refusals: wait the cooldown out and try again, rather than leaving the
          // counter on the HTTP path for the rest of the shift.
          window.setTimeout(() => {
            liveRetryAt.current = 0;
            void ensureLiveRef.current();
          }, wait);
          return;
        }
        lastRefusalAt.current = now;
        sessionRef.current = null;
        window.localStorage.removeItem(SESSION_KEY);
        liveRetryAt.current = 0;
        liveBackoffMs.current = 2000;
        window.setTimeout(() => void ensureLiveRef.current(), 1500);
      },
    });
    if (!opened) {
      live.close();
      return false;
    }
    liveRef.current = live;
    return true;
  }, [ensureSession, settleLiveTurn, takePhoto, speakPrompt, goQuiet]);

  /** One socket, shared: a second caller during the first connect waits for the same attempt. */
  const connectLive = useCallback(async (): Promise<boolean> => {
    if (liveRef.current?.connected) return true;
    if (connectingRef.current) return connectingRef.current;
    // Retire an old reconnect timer before it can take the new socket's session back.
    liveRef.current?.close();
    liveRef.current = null;
    const attempt = openLive();
    connectingRef.current = attempt;
    try {
      return await attempt;
    } finally {
      connectingRef.current = null;
    }
  }, [openLive]);

  /** The socket when it can be had: the live one, or one backoff-gated attempt to open it. */
  const ensureLive = useCallback(async (): Promise<boolean> => {
    if (liveRef.current?.connected) return true;
    if (Date.now() < liveRetryAt.current) return false;
    const opened = await connectLive();
    if (opened) {
      liveRetryAt.current = 0;
      liveBackoffMs.current = 2000;
    } else {
      liveRetryAt.current = Date.now() + liveBackoffMs.current;
      // The gate is capped at a few seconds: a user's tap must never queue behind it for long, and
      // a refused slot frees itself far sooner than a long backoff would.
      liveBackoffMs.current = Math.min(liveBackoffMs.current * 2, 4000);
    }
    return opened;
  }, [connectLive]);
  ensureLiveRef.current = ensureLive;

  resumeEarRef.current = listenForCommand;

  useEffect(() => {
    const check = () => {
      if (document.visibilityState !== 'visible' || asleepRef.current) return;
      const mode = phaseRef.current;
      if ((mode !== 'listening' && mode !== 'followup') || listeningVia.current !== 'socket') return;
      const live = liveRef.current;
      if (live?.healthy) return;
      log('recovering interrupted voice input');
      if (live && (!live.connected || live.stale)) {
        live.close();
        liveRef.current = null;
      } else live?.releaseMic();
      void listenForCommand(mode);
    };
    const timer = window.setInterval(check, 750);
    document.addEventListener('visibilitychange', check);
    window.addEventListener('pageshow', check);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', check);
      window.removeEventListener('pageshow', check);
    };
  }, [listenForCommand]);

  /**
   * The owner's one way to stop the counter listening: a tap on an awake counter. The socket stays
   * open and the session is untouched — the microphone stops streaming, a reply in flight is cut,
   * and only the name on the ear is left.
   */
  const goToSleep = useCallback(() => {
    asleepRef.current = true;
    ++listenId.current;
    ++turnSeqRef.current;
    speechRef.current.stop();
    liveRef.current?.interrupt();
    liveRef.current?.stopCapture();
    // Sleep the graph, not the device: a wake inside the warm window resumes a stream that is already
    // open, instead of paying a cold getUserMedia (the lag between the name and a live mic). The mic
    // does go back after SLEEP_WARM_MS, because a phone gives it to one holder at a time and the Web
    // Speech ear is what hears the name; `onStarve` hands it back at once if the ear is starved.
    liveRef.current?.sleep();
    microphoneRef.current?.release();
    window.clearTimeout(sleepWarmRef.current);
    sleepWarmRef.current = window.setTimeout(() => {
      if (asleepRef.current) liveRef.current?.releaseMic();
    }, SLEEP_WARM_MS);
    earRef.current?.setMode('wake');
    setLastStatus('idle');
    setPhase('asleep');
    try {
      playSleep();
    } catch {
      // the chime is a courtesy, not a step
    }
  }, []);

  /**
   * The name or a tap brings a sleeping counter back. The audio graphs are unlocked here as well,
   * so the first tap after a reload starts a real listen instead of a silent one.
   */
  const wakeFromSleep = useCallback(() => {
    asleepRef.current = false;
    window.clearTimeout(sleepWarmRef.current);
    sleepWarmRef.current = 0;
    // The ear is not reset here: a reset builds and starts a recognizer, and the next line takes the
    // microphone for the socket listen and kills it again — the churn that made every wake pay a
    // recognizer start and made the following wake word flaky. `unblock` clears a refusal the ear
    // took on a reload, so it can be re-armed the moment a listen actually needs it.
    earRef.current?.unblock();
    try {
      primeAudio();
      playWake();
    } catch {
      // the chime is a courtesy, not a step
    }
    liveRef.current?.unlock();
    microphoneRef.current?.unlock();
    // The ear was alone while the counter slept: bring the socket back with the wake, so the listen
    // below has both paths and a connection that dropped during sleep is not missing afterwards.
    liveRetryAt.current = 0;
    liveBackoffMs.current = 2000;
    void ensureLiveRef.current();
    setLastStatus('listening');
    void listenForCommand();
  }, [listenForCommand]);

  // The name "Meghna" from anywhere, a sleeping counter included: it wakes and opens the ear.
  const awake = useCallback(async () => {
    if (asleepRef.current) {
      wakeFromSleep();
      return;
    }
    const now = phaseRef.current;
    if (now === 'listening' || now === 'thinking') return;
    // A sound that fails must never cost the turn: the ear opens either way.
    try {
      primeAudio();
      playWake();
    } catch {
      // the chime is a courtesy, not a step
    }
    setLastStatus('listening');
    await listenForCommand();
  }, [listenForCommand, wakeFromSleep]);

  // One ear for the whole session: it hears the name, and it hears the answer to "anything else?".
  useEffect(() => {
    if (!earSupported) return;
    const ear = new Ear({
      lang: () => SPEECH_LANG[languageRef.current],
      onWake: () => {
        void awake();
      },
      onUtterance: (text) => {
        void turnRef.current((sessionId) => sendTurn({ sessionId, text, language: languageRef.current }));
      },
      onHearing: (text) => {
        // She is still talking over the answer: cut it at once on both ends, so her first word is
        // not buried under the reply's tail. The recogniser also "hears" Meghna through the phone's
        // own speaker, so the words only count when the microphone actually carried a voice: that
        // stray result used to cut the reply and flip the phase while the turn was still playing.
        const voice = liveRef.current ? liveRef.current.heardSpeech() : true;
        if (phaseRef.current === 'speaking' && text.trim().length > 1 && voice) {
          liveRef.current?.interrupt();
        }
      },
      onBlocked: () => {
        if (phaseRef.current === 'awake') setLastStatus('error');
      },
      onStarve: () => {
        // The socket's capture stream is holding the only microphone the phone has. Hand it back so
        // the ear can hear the name; the socket reopens the stream on the next listen.
        liveRef.current?.releaseMic();
      },
    });
    earRef.current = ear;
    ear.setMode('wake');
    return () => {
      ear.dispose();
      earRef.current = null;
    };
  }, [awake, earSupported]);

  // Open the realtime socket once per visit — but only for a page that has already been touched.
  // A reloaded page has no user activation, so its microphone and audio graph cannot run until the
  // owner touches it: a socket opened there would hold a shop slot and stay silent, which is what a
  // reload storm did. The first tap opens it instead; the door hands over a page that has had one.
  useEffect(() => {
    const activated = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } })
      .userActivation?.hasBeenActive;
    if (activated) void connectLive().catch(() => false);
    return () => {
      liveRef.current?.close();
      liveRef.current = null;
    };
  }, [connectLive]);

  useEffect(() => {
    // A phone that comes back to the app has probably just freed its microphone (a call ended, the
    // screen woke). That is a second chance, so the ear reopens instead of staying off for the rest
    // of the shift on the strength of one old error.
    const wake = () => {
      if (document.visibilityState !== 'visible') return;
      // A live listen owns the microphone: resetting the ear here would build a recognizer that
      // fights the capture graph for the device. Only an idle counter is re-armed.
      const phase = phaseRef.current;
      if (phase !== 'awake' && phase !== 'asleep') return;
      earRef.current?.reset();
    };
    // A reload must not leave its socket behind: a shop admits three, and a leftover connection is
    // what met a reloaded page with 1013. A close frame frees the slot before the next page asks.
    const leave = () => liveRef.current?.close();
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('pagehide', leave);
    return () => {
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('pagehide', leave);
    };
  }, []);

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
    // This mount is inside the door's press, so it is the one moment a phone lets an audio graph run:
    // both graphs are built and resumed here, and the first listen finds them already going instead
    // of parked on a suspended context with no touch left to rescue it.
    unlockAudioGraphs(microphone);
    // Warm the camera. Only the active voice path should acquire a microphone.
    void startCamera();
    void ensureSession().catch(() => undefined);
    return () => {
      ++listenId.current;
      ++turnSeqRef.current;
      microphone.close();
      microphoneRef.current = null;
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, [ensureSession, startCamera]);

  const onTap = useCallback(() => {
    // A tap is the one gesture a refused microphone can be reopened from, so it clears the ear's
    // refusal. It does not start a recognizer: the listen below takes the microphone for the socket,
    // and a recognizer built here would be killed by that handover on every single tap.
    earRef.current?.unblock();
    // The same gesture is what a reloaded page lacks: resume every audio graph now, while it is
    // still inside the event, so the listen below runs instead of parking on a suspended context.
    primeAudio();
    liveRef.current?.unlock();
    microphoneRef.current?.unlock();
    // The gesture is here now, so a backoff is never waited out at a tap: a refused slot or a dropped
    // socket is retried on this tap rather than after the timer that follows the last failure.
    liveRetryAt.current = 0;
    liveBackoffMs.current = 2000;
    const now = phaseRef.current;
    if (now === 'asleep') {
      // Asleep: the tap wakes the counter and it starts hearing the next sentence.
      wakeFromSleep();
      return;
    }
    if (now === 'waking') return;
    if (now === 'awake' && replay.current) {
      const {text, language} = replay.current;
      replay.current = null;
      earRef.current?.setMode('off');
      setPhase('thinking');
      void speakPrompt(text, language).then(played => { if (played) void listenForCommand(); });
      return;
    }
    if (now === 'listening' || now === 'followup') {
      if (microphoneRef.current?.finishNow()) {
        // A clip is recording: the tap means "that was my sentence", not "go to sleep".
        return;
      }
      const earNow = earRef.current?.current ?? 'off';
      if (!liveRef.current?.healthy && earNow !== 'listen') {
        // Nothing is actually hearing this listen (a reload or a call ended the mic, the socket
        // dropped, or this phone has no Web Speech ear): the tap is the retry, not the sleep, or
        // the counter would sit on a dead listen and every later tap would put it further to sleep.
        void listenForCommand();
        return;
      }
    }
    if (now === 'awake') {
      // Nothing is being heard yet (a fresh page, or a microphone that refused): the tap starts a
      // listen. Once it is listening, the next tap is the one that puts it to sleep.
      primeAudio();
      void awake();
      return;
    }
    // An awake counter — listening, or just after an answer: one tap puts it to sleep. While it is
    // speaking the same tap stops the sentence and the reply with it.
    goToSleep();
  }, [awake, goToSleep, listenForCommand, wakeFromSleep, speakPrompt]);

  const effective: TurnStatus =
    phase === 'listening'
      ? 'listening'
      : phase === 'thinking'
        ? 'thinking'
        : phase === 'speaking'
          ? 'speaking'
          : lastStatus;
  const live = phase === 'listening' || phase === 'followup';
  // Always name the mode in words on the ball: ready, listening, thinking, speaking or asleep.
  // "Waking" reuses the ready word: the microphone is not open yet, so it must not say listening.
  const phaseLabel =
    phase === 'awake' && lastStatus === 'error'
      ? copy.retryVoice
      : phase === 'waking' ? copy.connectingVoice
      : phase === 'awake' ? copy.status.idle
      : phase === 'followup'
        ? copy.status.listening
        : copy.status[phase];

  return (
    <main className={`one-button${cameraOn ? ' is-camera' : ''}`} data-phase={phase}>
      <video ref={videoRef} className="camera" playsInline muted autoPlay aria-hidden="true" hidden={!cameraOn} />

      {/* One control and it is the whole screen: a thumb finds it without looking. The ball is
          still the light the eye follows, with its words on it, and is decoration to a reader. */}
      <button
        type="button"
        className="screen-tap"
        data-status={effective}
        aria-label={phase === 'awake' && lastStatus === 'error' ? phaseLabel : phase === 'asleep' ? copy.orbAsleep : live ? copy.micRecording : copy.orbHint}
        aria-pressed={live}
        disabled={phase === 'thinking'}
        onClick={onTap}
      >
        <span className={`orb${live ? ' is-live' : ''}`} aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
            <path
              d="M4 8.5A2.5 2.5 0 0 1 6.5 6h1.9l1.3-2h4.6l1.3 2h1.9A2.5 2.5 0 0 1 20 8.5v9A2.5 2.5 0 0 1 17.5 20h-11A2.5 2.5 0 0 1 4 17.5v-9Z"
              strokeLinejoin="round"
            />
            <circle cx="12" cy="12.5" r="3.4" />
            <path d="M7 12.5a5 5 0 0 0 10 0" strokeLinecap="round" />
          </svg>
          <span className="orb-name">{copy.orbName}</span>
          <span className="orb-label">{phaseLabel}</span>
        </span>
      </button>
      {/* The word on the ball, said by the screen reader whenever the counter changes. */}
      <span className="sr-only" aria-live="polite">
        {phaseLabel}
      </span>
    </main>
  );
}

/**
 * The gate. A phone with no session opens the sign-in door: a phone this shop already signed in
 * asks only for the PIN, an unknown phone asks for the number, and only a number with no owner goes
 * on to language, name and a new PIN. A signed-in phone gets the counter's door first — a reload is
 * signed in but untouched, and no browser gives a page a microphone or a socket before a gesture.
 * Nothing below this line runs — no session, no socket, no camera — until the API says who is
 * holding the phone and the first door has been touched.
 */
export default function App() {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [entered, setEntered] = useState(false);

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
    return <DoorTrouble onRetry={load} />;
  }

  if (!status) {
    return <DoorLoading />;
  }

  if (!status.signed_in) {
    return (
      <SignIn
        status={status}
        onSignedIn={(next) => {
          // Signing in already happened inside a gesture, so the counter can open straight away.
          setStatus(next);
          setEntered(true);
        }}
      />
    );
  }

  if (!entered) {
    return (
      <Door
        language={status.language ?? readLanguage()}
        onOpen={() => {
          primeAudio();
          unlockAudioGraphs();
          setEntered(true);
        }}
      />
    );
  }

  return <Counter shopLanguage={status.language ?? undefined} />;
}
