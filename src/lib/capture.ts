/**
 * Hands-free recording: one microphone stream kept open, and a capture that stops itself when the
 * speaker has finished. The shopkeeper never touches the screen, so the app has to decide when a
 * sentence ended — a rolling RMS check does that in about a second of silence.
 */
import { log } from './log';

export type Clip = { blob: Blob; ms: number };

type Options = {
  /** Give up if nothing was said at all. */
  onReady?: () => void;
  startMs?: number;
  /** How long a silence ends the sentence. */
  silenceMs?: number;
  /** Hard ceiling so a noisy shop cannot record forever. */
  maxMs?: number;
};

// 700 ms of silence ends a sentence: the websocket path ends on 400 ms, and the fallback should not
// feel twice as slow. 50 ms ticks so a pause is seen (and answered) within one tick of ending.
const DEFAULTS: Required<Omit<Options, 'onReady'>> = { startMs: 6000, silenceMs: 700, maxMs: 15000 };

/** A permission prompt may never settle. Stop any late stream after the caller has moved on. */
export function requestInput(): Promise<MediaStream> {
  return new Promise((resolve, reject) => {
    let expired = false;
    const timer = window.setTimeout(() => {
      expired = true;
      reject(new Error('Microphone did not open'));
    }, 12000);
    navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    }).then(stream => {
      window.clearTimeout(timer);
      if (expired) stream.getTracks().forEach(track => track.stop());
      else resolve(stream);
    }, error => {
      window.clearTimeout(timer);
      reject(error);
    });
  });
}

export class Microphone {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private active: { recorder: MediaRecorder; stop: () => void } | null = null;
  private denied = false;
  /** The browser kept the audio graph suspended: this page needs one touch before it can listen. */
  private needsActivation = false;

  /** The counter owns this gesture-unlocked input graph across network reconnects. */
  get inputContext() {
    return this.context;
  }

  get refused(): boolean {
    return this.denied;
  }

  /** The last capture could not run because the page has not been touched since it loaded. */
  get needsGesture(): boolean {
    return this.needsActivation;
  }

  /** Called from a real touch: the gesture the browser wants before an audio graph may run. */
  unlock(): void {
    // Built here, inside the touch, and not later in capture(): a phone grants a graph the right to
    // run only when it is created or resumed while the finger is down. Creating it after the touch
    // leaves it suspended, the analyser never sees a sample, and the door says "not understood" into
    // a microphone that never opened — which is the loop an iPhone reload sat in.
    if (!this.context || this.context.state === 'closed') {
      const Ctor = typeof window !== 'undefined' ? window.AudioContext : undefined;
      this.context = Ctor ? new Ctor() : null;
      log('mic graph built', { graph: this.context?.state ?? 'none' });
    }
    const context = this.context;
    if (!context) return;
    if (context.state !== 'running') {
      void context.resume().then(
        () => log('mic graph resumed by the touch', { graph: context.state }),
        (error) => log('mic graph refused to resume', { graph: context.state, error }),
      );
      return;
    }
    log('mic graph already running at the touch', { graph: context.state });
  }

  /** A stream whose track has ended is not a stream: a phone keeps it "active" after a call. */
  get dead(): boolean {
    if (!this.stream) return true;
    const tracks = this.stream.getAudioTracks();
    return tracks.length === 0 || tracks.every((track) => track.readyState === 'ended');
  }

  /** Opens the microphone once and keeps it, so a wake word is answered without a device delay. */
  async open(): Promise<MediaStream | null> {
    if (this.stream && !this.dead) return this.stream;
    this.drop();
    if (!navigator.mediaDevices?.getUserMedia) {
      this.denied = true;
      return null;
    }
    try {
      this.stream = await requestInput();
      this.denied = false;
      return this.stream;
    } catch {
      this.denied = true;
      return null;
    }
  }

  /**
   * Hands the device back while the counter sleeps. The clip path reopens on demand, and a phone
   * cannot give its microphone to the wake-word recognizer while this stream holds it.
   */
  release(): void {
    this.drop();
  }

  /** Throws away a stream that stopped working, so the next capture asks the device again. */
  private drop() {
    this.finishNow();
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
  }

  /** Records until the speaker pauses. Resolves null when nothing audible was said. */
  async capture(options: Options = {}): Promise<Clip | null> {
    const { startMs, silenceMs, maxMs } = { ...DEFAULTS, ...options };
    const stream = await this.open();
    if (!stream) {
      log('mic capture: no stream', { refused: this.denied });
      return null;
    }

    const Ctor = typeof window !== 'undefined' ? window.AudioContext : undefined;
    if (!this.context || this.context.state === 'closed') this.context = Ctor ? new Ctor() : null;
    const context = this.context;
    if (!context) return null;
    if (context.state !== 'running') await Promise.race([
      context.resume().catch(() => undefined), new Promise(resolve => window.setTimeout(resolve, 1000)),
    ]);
    // Same rule as the socket: a reloaded page has no activation, the graph stays suspended and the
    // analyser never sees a sample. Hand back "nothing recorded" and the reason, never a hang.
    if (context.state !== 'running') {
      this.needsActivation = true;
      log('mic capture: graph suspended, needs a touch', { graph: context.state });
      return null;
    }
    this.needsActivation = false;

    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    let source: MediaStreamAudioSourceNode;
    try {
      source = context.createMediaStreamSource(stream);
    } catch {
      // A track that ended under us cannot be recorded: the stream is dropped so the next try is new.
      this.drop();
      return null;
    }
    source.connect(analyser);
    const samples = new Float32Array(analyser.fftSize);

    const chunks: Blob[] = [];
    let recorder: MediaRecorder;
    try {
      recorder = new MediaRecorder(stream, { audioBitsPerSecond: 24000 });
    } catch {
      try {
        recorder = new MediaRecorder(stream);
      } catch {
        source.disconnect();
        this.drop();
        return null;
      }
    }
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunks.push(event.data);
    };

    return new Promise<Clip | null>((resolve) => {
      const startedAt = performance.now();
      let floor = 0.008;
      let spoken = false;
      let quietSince = 0;
      let done = false;
      let ticker = 0;
      let firstSample = true;

      const finish = (giveUp: boolean) => {
        if (done) return;
        done = true;
        window.clearInterval(ticker);
        this.active = null;
        source.disconnect();
        const settle = () => {
          const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
          const clip =
            giveUp || !spoken || blob.size < 1200
              ? null
              : { blob, ms: Math.round(performance.now() - startedAt) };
          log(clip ? 'mic capture: kept' : 'mic capture: nothing audible', {
            ms: clip?.ms ?? Math.round(performance.now() - startedAt),
            bytes: blob.size,
            spoken,
            giveUp,
          });
          resolve(clip);
        };
        const deadline = window.setTimeout(() => {
          recorder.onstop = null;
          resolve(null);
        }, 1500);
        recorder.onstop = () => {
          window.clearTimeout(deadline);
          settle();
        };
        // A recorder that refuses to stop would leave the door waiting on a sentence forever.
        try {
          if (recorder.state === 'inactive') settle();
          else recorder.stop();
        } catch {
          settle();
        }
      };

      this.active = {
        recorder,
        stop: () => finish(false),
      };

      recorder.start(250);
      options.onReady?.();
      ticker = window.setInterval(() => {
        if (this.dead || context.state !== 'running' || stream.getAudioTracks().some(t => t.muted)) {
          this.needsActivation = true;
          return finish(true);
        }
        analyser.getFloatTimeDomainData(samples);
        let sum = 0;
        for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
        const rms = Math.sqrt(sum / samples.length);
        const now = performance.now();

        if (firstSample) {
          floor = Math.max(rms, 0.004);
          firstSample = false;
          return;
        }
        // Background noise moves slowly; speech is well above it. Keep the floor from spiking.
        floor = rms < floor ? floor * 0.85 + rms * 0.15 : floor;
        const loud = rms > Math.max(0.014, floor * 3);

        if (loud) {
          spoken = true;
          quietSince = 0;
        } else if (spoken) {
          if (!quietSince) quietSince = now;
          else if (now - quietSince > silenceMs) finish(false);
        }

        if (!spoken && now - startedAt > startMs) finish(true);
        if (now - startedAt > maxMs) finish(!spoken);
      }, 50);
    });
  }

  /** Ends the current capture early — used when the button is tapped to finish. */
  finishNow(): boolean {
    if (!this.active) return false;
    this.active.stop();
    return true;
  }

  close() {
    this.drop();
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.denied = false;
  }
}
