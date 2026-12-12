/**
 * The always-on ear: browser speech recognition kept open in the background, waiting for the name
 * "Meghna". It is the wake word and the short answer to "anything else?" in one piece, because both
 * are a few words and both should cost no upload and no round trip.
 *
 * Speech recognition is not available everywhere; the caller keeps the on-screen button as the
 * fallback, so nothing here throws into the UI.
 */

type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((event: SpeechResultEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  onstart: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

type SpeechResultEvent = {
  resultIndex: number;
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>;
};

type RecognitionCtor = new () => Recognition;

export type EarMode = 'off' | 'wake' | 'listen' | 'dictate';

export type EarOptions = {
  lang: () => string;
  /** The name was heard; the caller decides what to do next. */
  onWake: () => void;
  /** A finished sentence arrived while in 'listen' mode. */
  onUtterance: (text: string) => void;
  /** Words as they are being recognised, for the on-screen transcript. */
  onHearing?: (text: string) => void;
  /** The browser refused the microphone or speech service, so only the button is left. */
  onBlocked: () => void;
  /**
   * Another holder of the phone's microphone is starving the ear ('audio-capture'). The caller can
   * hand the device back (the socket's capture stream is the usual culprit) before the retry.
   */
  onStarve?: () => void;
};

// What speech recognition actually returns for the name, in either script.
const WAKE_WORDS = /(me+gh?na|megna|magana|meghana|मेघना|मेघ्ना|मेघना जी|मेघा\b)/;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === 'undefined') return null;
  const scope = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

export function isEarSupported(): boolean {
  return recognitionCtor() !== null;
}

function tidy(text: string): string {
  return text.toLowerCase().replace(/[.,!?।]/g, ' ').replace(/\s+/g, ' ').trim();
}

export class Ear {
  private recognition: Recognition | null = null;
  private mode: EarMode = 'off';
  private paused = false;
  private restartTimer = 0;
  private disposed = false;
  private blocked = false;
  /** How many times in a row the browser ended a session on its own, for the restart backoff. */
  private restarts = 0;
  /** Words that arrived after the name in the same breath, e.g. "meghna do kilo cheeni". */
  private trailing = '';
  private buffer = '';

  constructor(private readonly options: EarOptions) {
    // A phone that has been in a pocket comes back to a dead recognition session; reopen it.
    document.addEventListener('visibilitychange', this.onVisibility);
  }

  private onVisibility = () => {
    if (document.hidden) return;
    // Coming back to the tab: the mic may be free again and a refusal may have been reset, so the
    // ear tries again instead of staying off until the page is reloaded.
    this.blocked = false;
    this.ensure();
  };

  get supported(): boolean {
    return recognitionCtor() !== null && !this.blocked;
  }

  get current(): EarMode {
    return this.mode;
  }

  setMode(mode: EarMode) {
    this.mode = mode;
    this.trailing = '';
    this.buffer = '';
    if (mode === 'off') {
      this.halt();
      return;
    }
    this.paused = false;
    this.ensure();
  }

  /** Silence the ear while the assistant is talking, so it does not hear itself. */
  pause() {
    this.paused = true;
    this.halt();
  }

  dispose() {
    this.disposed = true;
    this.mode = 'off';
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.halt();
  }

  private ensure() {
    if (this.disposed || this.paused || this.mode === 'off') return;
    if (!this.supported) return;
    if (this.recognition) return;
    const Ctor = recognitionCtor();
    if (!Ctor) return;
    const recognition = new Ctor();
    recognition.lang = this.options.lang();
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => this.hear(event);
    recognition.onerror = (event) => this.failed(event.error);
    recognition.onend = () => this.ended();
    this.recognition = recognition;
    try {
      recognition.start();
      this.restarts = 0;
    } catch {
      // start() throws if the previous instance has not finished stopping; the retry handles it.
      this.recognition = null;
      this.scheduleRestart(400);
    }
  }

  private hear(event: SpeechResultEvent) {
    const lang = this.options.lang();
    if (this.recognition && this.recognition.lang !== lang) this.recognition.lang = lang;
    // Words came through, so the session is healthy again: next restart starts from the short delay.
    this.restarts = 0;
    let finalText = '';
    let partial = '';
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      const result = event.results[i];
      const text = result?.[0]?.transcript ?? '';
      if (result?.isFinal) finalText += ` ${text}`;
      else partial += ` ${text}`;
    }

    if (this.mode === 'wake' || this.mode === 'dictate') {
      const heard = `${finalText} ${partial}`.replace(/\s+/g, ' ').trim();
      if (heard && this.options.onHearing) this.options.onHearing(heard);
    }

    if (this.mode === 'wake') {
      const heard = tidy(`${finalText} ${partial}`);
      const match = WAKE_WORDS.exec(heard);
      if (!match) return;
      const after = heard.slice(match.index + match[0].length).trim();
      this.trailing = after;
      this.paused = true;
      this.halt();
      this.options.onWake();
      return;
    }

    if (this.mode === 'listen') {
      this.buffer = `${this.buffer} ${finalText}`.trim();
      if (!tidy(this.buffer)) return;
      const said = this.buffer.trim();
      this.buffer = '';
      this.mode = 'off';
      this.paused = true;
      this.halt();
      this.options.onUtterance(said);
    }
  }

  /** Anything heard right after the name, if the caller would rather not re-record it. */
  takeTrailing(): string {
    const said = this.trailing;
    this.trailing = '';
    return said;
  }

  private failed(error: string) {
    if (error === 'not-allowed' || error === 'service-not-allowed') {
      // Often only this page's state: a reload with no tap has no user activation, and the phone
      // hands the microphone back once it is touched. Keep the mode instead of switching the ear
      // off, and try again on a slow beat — otherwise a sleeping counter is deaf to its name until
      // someone taps it.
      this.blocked = true;
      this.recognition = null;
      this.options.onBlocked();
      this.scheduleRestart(12000);
      return;
    }
    // 'no-speech', 'aborted', 'network' and 'audio-capture' are all worth another try. A phone that
    // lost the mic to another app (or to a screen that just woke) gets it back a moment later, so an
    // 'audio-capture' is a reopening on a backoff, never a deaf ear for the rest of the shift.
    if (error === 'audio-capture') this.options.onStarve?.();
    this.recognition = null;
    this.restarts += 1;
    this.scheduleRestart(Math.min(400 * 1.6 ** this.restarts, 6000));
  }

  /**
   * A tap or a return to the tab is a fresh chance at the microphone: the browser may hand it back
   * after a gesture or a resume, even when the last attempt was refused.
   */
  /**
   * Clears a refusal without starting anything. A tap or a wake calls this when the socket is about
   * to own the microphone: the ear must be ready, but a recognizer started now would be aborted two
   * lines later, which is exactly the churn that made a back-to-back wake slow and flaky.
   */
  unblock() {
    this.blocked = false;
    this.restarts = 0;
  }

  reset() {
    this.unblock();
    this.ensure();
  }

  private ended() {
    this.recognition = null;
    if (this.disposed || this.paused || this.mode === 'off') return;
    if (document.hidden) return; // The phone screen is off; the visibility listener reopens it.
    // Chrome ends a session after a stretch of silence; keep the ear open, but slow down when the
    // browser keeps ending sessions on its own. An instant restart loop is what makes mobile
    // Chrome grow memory and eventually reload the whole page.
    this.restarts += 1;
    this.scheduleRestart(Math.min(250 * 1.6 ** this.restarts, 8000));
  }

  private scheduleRestart(delay: number) {
    window.clearTimeout(this.restartTimer);
    this.restartTimer = window.setTimeout(() => {
      // A retry is a fresh chance at the microphone: a refusal the last attempt hit may be gone by
      // now (a gesture happened, the phone stopped being busy).
      this.blocked = false;
      this.ensure();
    }, delay);
  }

  private halt() {
    window.clearTimeout(this.restartTimer);
    const recognition = this.recognition;
    this.recognition = null;
    if (!recognition) return;
    recognition.onend = null;
    recognition.onresult = null;
    recognition.onerror = null;
    try {
      recognition.abort();
    } catch {
      // Already stopped.
    }
  }
}
