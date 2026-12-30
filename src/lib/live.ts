/**
 * The realtime ear and mouth: one websocket to `/api/voice/ws`.
 *
 * Microphone audio goes up as 16 kHz mono PCM16 and the answer comes back the same way, so the
 * reply starts playing on the first chunk instead of waiting for a synthesized file. Text frames
 * carry what the server settled on: the transcript, the reply words, and how long the first sound
 * took.
 *
 * Three things make this survive a shop's Wi-Fi rather than a fast office link:
 *
 *   - 60 ms uplink frames, so the last half-word the owner said is not sitting in a 256 ms buffer
 *     when the server's voice-activity detector ends the turn;
 *   - an envelope on every control frame (`seq`, `turn`), so a frame that arrives after a reconnect
 *     is dropped instead of played, and audio from an answer the owner already interrupted is
 *     flushed when the next turn starts;
 *   - a reconnect with backoff that resumes the same session id, because the turn state lives on
 *     the server. A drop becomes a two-second hiccup, not a dead app.
 *
 * When the server refuses the socket (code 1013: no key, pipeline off, too many tabs) or the
 * browser cannot open one, the caller can use the single-recorder HTTP turn
 * path. Nothing here throws at the caller: a dropped socket is a normal event in a shop with bad
 * wifi.
 */

import { requestInput } from './capture';
import type { TraceInfo } from '../api';
import { deviceId } from './device';
import { log } from './log';

/** What the server stamps on every control frame. */
export type Envelope = { v?: number; seq?: number; ts?: number; turn?: number };

export type LiveMessage =
  | ({ type: 'transcript'; text: string } & Envelope)
  | ({ type: 'reply'; text: string; clientSpeech?: boolean; language?: string; camera?: CameraPurpose | null } & Envelope)
  | ({ type: 'latency'; first_audio_ms: number } & Envelope)
  | ({ type: 'trace'; trace: TraceInfo } & Envelope)
  | ({ type: 'turn'; turn: number } & Envelope)
  | ({ type: 'ping' } & Envelope)
  | ({ type: 'closed' } & Envelope);

/** Which still the server wants: the shelf, the notes at the till, or a supplier's card. */
export type CameraPurpose = 'catalog' | 'cash' | 'supplier_card';

/** What came with the words: the language just spoken, and any photo the turn asks the phone for. */
export type ReplyInfo = { clientSpeech?: boolean; language?: string; camera?: CameraPurpose | null };

export type LiveHandlers = {
  onTranscript?: (text: string) => void;
  onReply?: (text: string, info: ReplyInfo) => void;
  onLatency?: (ms: number) => void;
  /** The model, tool and latency of the turn the socket just ran, for the thinking panel. */
  onTrace?: (trace: TraceInfo) => void;
  /** The socket went away after it was open and reconnecting did not bring it back. */
  onDrop?: (reason: string, refused?: boolean) => void;
  /** The socket came back on the same session after a drop. */
  onReconnect?: () => void;
};

const SAMPLE_RATE = 16000;
/** 60 ms of audio per uplink frame: small enough to end a turn promptly, large enough to be cheap. */
const FRAME_MS = 60;
/** How much lead the player keeps ahead of the clock, so a late chunk is skipped instead of a hole. */
const PLAY_LEAD_SECONDS = 0.12;
/** Uplink frames kept while the socket is down; more than a second of stale speech is not useful. */
const MAX_PENDING_SECONDS = 1.5;
/** 0.5 s, 1 s, 2 s, 4 s, 8 s, then give up: six tries over ~15 s of a shop's bad patch. */
const RECONNECT_DELAYS = [500, 1000, 2000, 4000, 8000];
/** ScriptProcessor only accepts these block sizes; 1024 is ~21 ms at 48 kHz. */
const PROCESSOR_BLOCK = 1024;

function socketUrl(sessionId: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${window.location.host}/api/voice/ws?session_id=${encodeURIComponent(sessionId)}&device=${encodeURIComponent(deviceId())}&setup_speech=client`;
}

/** Average neighbouring samples down to 16 kHz; the mic usually opens at 44.1 or 48 kHz. */
function to16k(input: Float32Array, fromRate: number): Float32Array {
  if (fromRate === SAMPLE_RATE) return input;
  const ratio = fromRate / SAMPLE_RATE;
  const length = Math.floor(input.length / ratio);
  const out = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j += 1) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

function toPcm16(samples: Float32Array): ArrayBuffer {
  const buffer = new ArrayBuffer(samples.length * 2);
  const view = new DataView(buffer);
  for (let i = 0; i < samples.length; i += 1) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff, true);
  }
  return buffer;
}

function audioContext(): AudioContext | null {
  const Ctor =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  return Ctor ? new Ctor() : null;
}

/** The one context the assistant's voice plays on, shared by the socket and the fallback reply. */
let voiceContext: AudioContext | null = null;

/**
 * The graph every spoken word goes through: the socket's own chunks and a `/api/tts` line that has
 * no socket reply behind it. One output graph means a phone has one thing to keep running — a
 * second context, or a media element, can stay silent while this one is heard.
 */
export function voiceAudioContext(): AudioContext | null {
  if (!voiceContext || voiceContext.state === 'closed') voiceContext = audioContext();
  if (voiceContext && voiceContext.state !== 'running') {
    void voiceContext.resume().catch(() => undefined);
  }
  return voiceContext;
}

/**
 * One touch, every graph. A phone gives an audio graph the right to run only inside a real gesture,
 * so a page that reloaded has to hand it one: the door calls this first, synchronously, before it
 * awaits anything. The voice graph and the microphone graph are separate, and unlocking one of them
 * is what left the door able to speak (or listen) but never both.
 */
export function unlockAudioGraphs(mic?: { unlock(): void } | null): void {
  const voice = voiceAudioContext();
  if (voice) {
    if (voice.state !== 'running') {
      void voice.resume().then(
        () => log('voice graph resumed by a touch', { graph: voice.state }),
        (error) => log('voice graph refused to resume', { graph: voice.state, error }),
      );
    } else {
      log('voice graph already running', { graph: voice.state });
    }
  }
  mic?.unlock();
}

export class LiveVoice {
  constructor(private readonly inputGraph?: () => AudioContext | null) {}

  private socket: WebSocket | null = null;
  private handlers: LiveHandlers = {};
  private mic: MediaStream | null = null;
  // The phone's own microphone, in the units the recogniser cannot give us: the last moment the
  // room actually carried speech, and the noise floor to measure it against.
  private loudAt = 0;
  private micFloor = 0.01;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private processor: ScriptProcessorNode | null = null;
  private worklet: AudioWorkletNode | null = null;
  private mute: GainNode | null = null;
  private pending: Float32Array[] = [];
  private pendingLength = 0;
  private streaming = false;
  private lastFrame = 0;
  private lastServer = 0;

  // Silence still generates buffers. A stopped track or a stalled socket does not.
  get healthy(): boolean {
    return this.streaming && this.connected && this.context?.state === 'running'
      && !!this.mic?.getAudioTracks().some(t => t.readyState === 'live' && !t.muted && t.enabled)
      && performance.now() - this.lastFrame < 2000 && !this.stale;
  }

  get stale(): boolean {
    return performance.now() - this.lastServer > 35000 || (this.socket?.bufferedAmount ?? 0) > 96000;
  }
  /** Resolves the moment the graph delivers its first microphone buffer after a start. */
  private frameWaiter: (() => void) | null = null;
  /** The capture that is being built right now, so two callers share one graph. */
  private starting: Promise<boolean> | null = null;

  private playContext: AudioContext | null = null;
  private playHead = 0;
  private playing = 0;
  private voices = new Set<AudioBufferSourceNode>();

  /** The session to resume after a drop. Turn state lives on the server under this id. */
  private sessionId: string | null = null;
  private reconnectTimer: number | null = null;
  private reconnectAttempt = 0;
  private closedByUser = false;
  /** Highest control-frame `seq` seen on this connection; anything older is a leftover. */
  private lastSeq = 0;
  /** Which answer the incoming audio belongs to. */
  private currentTurn = 0;
  // PCM has no turn ID. A sequenced turn message opens the next playback window.
  private playback: 'waiting' | 'stream' | 'muted' = 'muted';

  get streamStarted(): boolean {
    return this.playback === 'stream';
  }

  muteTurn(): void {
    this.playback = 'muted';
    this.hush();
  }

  get connected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN;
  }

  get capturing(): boolean {
    return this.streaming;
  }

  get speaking(): boolean {
    return this.playing > 0;
  }

  /** True when the reply's audio graph may run; a reloaded page without a tap has it suspended. */
  get audible(): boolean {
    return !this.playContext || this.playContext.state === 'running';
  }

  /** Called from a real touch: the gesture that lets both audio graphs (mic and voice) run. */
  unlock(): void {
    unlockAudioGraphs();
    if (this.context && this.context.state !== 'running') {
      void this.context.resume().catch(() => undefined);
    }
  }

  /** Opens the socket. False means keep the fallback path — never an error for the caller. */
  async connect(sessionId: string, handlers: LiveHandlers): Promise<boolean> {
    this.sessionId = sessionId;
    this.handlers = handlers;
    this.closedByUser = false;
    if (this.connected) return true;
    if (typeof WebSocket === 'undefined') return false;
    return this.open();
  }

  private open(): Promise<boolean> {
    return new Promise<boolean>((resolve) => {
      let settled = false;
      const settle = (ok: boolean) => {
        if (settled) return;
        settled = true;
        resolve(ok);
      };
      let socket: WebSocket;
      try {
        socket = new WebSocket(socketUrl(this.sessionId ?? ''));
      } catch {
        settle(false);
        return;
      }
      socket.binaryType = 'arraybuffer';
      const timer = window.setTimeout(() => {
        if (!settled) {
          try {
            socket.close();
          } catch {
            // already closing
          }
          settle(false);
        }
      }, 4000);

      socket.onopen = () => {
        window.clearTimeout(timer);
        if (this.closedByUser || settled) {
          socket.close();
          settle(false);
          return;
        }
        this.lastServer = performance.now();
        this.socket = socket;
        this.lastSeq = 0;
        this.currentTurn = 0;
        this.playback = 'muted';
        this.reconnectAttempt = 0;
        log('socket open', { session: this.sessionId ?? 'none' });
        // The session may have been mid-turn on the server; the client starts each connection
        // accepting the first turn it is told about.
        settle(true);
      };
      socket.onclose = (event) => {
        window.clearTimeout(timer);
        const wasOpen = this.socket === socket;
        if (wasOpen) this.socket = null;
        log('socket closed', { code: event.code, reason: event.reason || 'none', wasOpen });
        if (!settled) {
          settle(false);
          return;
        }
        if (!wasOpen) return;
        // 1000 is the owner putting Meghna to sleep (or the server closing politely); 1008, 1013 and
        // 4000 are refusals — no session, an unbound phone, no key, the runaway guard, or a newer
        // page of this session taking the socket over. A refusal must fall back and never be retried
        // on the same session: the server accepted the socket before refusing it, so `onopen` has
        // already fired and the counter would sit on a dead listen forever while every retry was
        // refused again.
        if (
          event.code === 1000 ||
          event.code === 1008 ||
          event.code === 1013 ||
          event.code === 4000 ||
          this.closedByUser
        ) {
          this.stopCapture();
          if (!this.closedByUser) {
            const refused = event.code === 1008 || event.code === 1013 || event.code === 4000;
            this.handlers.onDrop?.(event.reason || `socket closed ${event.code}`, refused);
          }
          return;
        }
        this.scheduleReconnect(event.reason || `socket closed ${event.code}`);
      };
      socket.onerror = () => {
        window.clearTimeout(timer);
        if (!settled) settle(false);
      };
      socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
        if (socket !== this.socket) return;
        this.lastServer = performance.now();
        if (typeof event.data !== 'string') {
          this.enqueue(event.data as ArrayBuffer);
          return;
        }
        let message: LiveMessage;
        try {
          message = JSON.parse(event.data) as LiveMessage;
        } catch {
          return;
        }
        // Out of order after a reconnect: the newer frame already moved the conversation on.
        if (typeof message.seq === 'number') {
          if (message.seq <= this.lastSeq) return;
          this.lastSeq = message.seq;
        }
        this.handle(message);
      };
    });
  }

  private handle(message: LiveMessage): void {
    if (message.type === 'ping') {
      try {
        this.socket?.send(JSON.stringify({ type: 'pong' }));
      } catch {
        // the close handler owns a dead socket
      }
      return;
    }
    if (message.type === 'turn') {
      const turn = typeof message.turn === 'number' ? message.turn : 0;
      if (turn > this.currentTurn) {
        // A new answer: anything still sounding belongs to the one the owner has moved on from.
        if (this.currentTurn > 0) this.hush();
        this.currentTurn = turn;
        this.playback = 'waiting';
      }
      return;
    }
    if (message.type === 'transcript') {
      log('socket transcript', { chars: message.text.length });
      this.handlers.onTranscript?.(message.text);
    } else if (message.type === 'reply') {
      if (message.clientSpeech || message.camera) this.muteTurn();
      log('socket reply', {
        chars: message.text.length,
        language: message.language ?? 'none',
        camera: message.camera ?? 'none',
      });
      this.handlers.onReply?.(message.text, { language: message.language, camera: message.camera, clientSpeech: message.clientSpeech });
    } else if (message.type === 'latency') this.handlers.onLatency?.(message.first_audio_ms);
    else if (message.type === 'trace') this.handlers.onTrace?.(message.trace);
    else if (message.type === 'closed') {
      log('socket closed by the server');
      this.handlers.onDrop?.('server closed');
    }
  }

  /** Waits a little longer each time, then hands the caller back the HTTP fallback. */
  private scheduleReconnect(reason: string): void {
    if (this.closedByUser || this.reconnectTimer !== null || !this.sessionId) return;
    if (this.reconnectAttempt >= RECONNECT_DELAYS.length) {
      this.stopCapture();
      this.handlers.onDrop?.(reason);
      return;
    }
    const delay = RECONNECT_DELAYS[this.reconnectAttempt];
    this.reconnectAttempt += 1;
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      void this.reopen();
    }, delay);
  }

  private async reopen(): Promise<void> {
    if (this.closedByUser || this.connected || !this.sessionId) return;
    const ok = await this.open();
    if (ok) {
      this.handlers.onReconnect?.();
      return;
    }
    this.scheduleReconnect('reconnect failed');
  }

  /** A typed sentence takes the same path a spoken one does. */
  sendText(text: string): boolean {
    if (!this.connected || !this.socket) return false;
    this.socket.send(JSON.stringify({ type: 'text', text }));
    return true;
  }

  /**
   * True once a microphone buffer has actually reached the graph since this call. The counter says
   * "listening" on this, not on a graph that was merely built: a suspended context builds one that
   * can never hear a word.
   */
  waitForFrame(deadlineMs: number): Promise<boolean> {
    if (!this.streaming) return Promise.resolve(false);
    return new Promise<boolean>((resolve) => {
      const timer = window.setTimeout(() => {
        this.frameWaiter = null;
        resolve(false);
      }, deadlineMs);
      this.frameWaiter = () => {
        window.clearTimeout(timer);
        resolve(true);
      };
    });
  }

  /** Starts streaming the microphone. False when the browser refuses the mic. */
  async startCapture(): Promise<boolean> {
    if (this.healthy) return true;
    if (this.streaming) this.releaseMic();
    // A turn settling and a tap can both ask in the same breath; one graph, one getUserMedia.
    if (!this.starting) {
      this.starting = this.beginCapture().finally(() => {
        this.starting = null;
      });
    }
    return this.starting;
  }

  private async beginCapture(): Promise<boolean> {
    if (!this.connected) return false;
    if (!navigator.mediaDevices?.getUserMedia) return false;
    if (this.mic && this.mic.getAudioTracks().every((track) => track.readyState === 'ended')) {
      // The phone took the stream away while the counter was idle (a call, another app, a sleeping
      // screen). A graph built on ended tracks is silent yet reports the listen as live, which is the
      // "awake but not listening" state: ask the device for the microphone again.
      this.releaseMic();
    }
    try {
      this.mic ??= await requestInput();
      if (this.closedByUser || !this.connected) {
        this.releaseMic();
        return false;
      }
    } catch {
      return false;
    }
    if (!this.context || this.context.state === 'closed') {
      this.context = this.inputGraph?.() ?? audioContext();
      // The old graph went with the old context.
      this.source = null;
      this.worklet = null;
      this.processor = null;
      this.mute = null;
    }
    const context = this.context;
    if (!context) return false;
    // A page reloaded without a tap has no activation yet: the context comes up suspended, the
    // resume rejects, and a suspended graph pulls no samples — so saying "capturing" here would park
    // the counter on 'listening' with a microphone that can never hear a word. Report the failure
    // instead so the caller can fall back or explicitly ask for a tap.
    if (context.state !== 'running') await Promise.race([
      context.resume().catch(() => undefined), new Promise(resolve => window.setTimeout(resolve, 1000)),
    ]);
    if (context.state !== 'running') {
      log('socket capture: graph suspended, needs a touch', { graph: context.state });
      return false;
    }

    // Built once and kept across sleeps: a wake opens the tap on a graph that is already wired
    // instead of a getUserMedia, a source, a worklet node and a module fetch per tap. Reconnecting
    // the same pair is a no-op, so this is safe on every start.
    if (!this.source) {
      try {
        this.source = context.createMediaStreamSource(this.mic);
      } catch {
        this.releaseMic();
        return false;
      }
    }
    this.pending = [];
    this.pendingLength = 0;
    if (!this.worklet) this.worklet = await this.openWorklet(context);
    if (this.worklet) {
      // The worklet runs on the audio thread: a React render or a camera frame can no longer delay
      // the microphone. ScriptProcessor stays only as the fallback for a browser without worklets.
      if (!this.worklet.port.onmessage) {
        this.worklet.port.onmessage = (event: MessageEvent<Float32Array>) => {
          this.noteLevel(event.data);
          if (!this.streaming) return;
          this.push(event.data, context.sampleRate);
        };
      }
      this.source.connect(this.worklet);
      if (!this.mute) {
        // A worklet node is only pulled while it is connected to a destination; a muted gain keeps
        // it silent and keeps the graph alive between listens.
        this.mute = context.createGain();
        this.mute.gain.value = 0;
        this.worklet.connect(this.mute);
        this.mute.connect(context.destination);
      }
      this.gate(true);
    } else {
      if (!this.processor) {
        this.processor = context.createScriptProcessor(PROCESSOR_BLOCK, 1, 1);
        this.processor.onaudioprocess = (event) => {
          const block = event.inputBuffer.getChannelData(0);
          this.noteLevel(block);
          if (!this.streaming) return;
          const chunk = new Float32Array(PROCESSOR_BLOCK);
          chunk.set(block.subarray(0, PROCESSOR_BLOCK));
          this.push(chunk, context.sampleRate);
        };
      }
      this.source.connect(this.processor);
      // A ScriptProcessor only runs while connected to a destination; a muted gain keeps it silent.
      if (!this.mute) {
        this.mute = context.createGain();
        this.mute.gain.value = 0;
        this.processor.connect(this.mute);
        this.mute.connect(context.destination);
      }
    }
    if (this.closedByUser || !this.connected) {
      this.releaseMic();
      return false;
    }
    this.streaming = true;
    log('socket capture: streaming', {
      graph: context.state,
      worklet: Boolean(this.worklet),
      tracks: this.mic.getAudioTracks().map((track) => track.readyState).join(','),
    });
    return true;
  }

  /**
   * Follows the room in the phone's own microphone: speech sits well above the background, and the
   * floor only moves down, so a passing noise cannot pass for a voice.
   */
  private noteLevel(samples: Float32Array): void {
    let sum = 0;
    for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
    const rms = Math.sqrt(sum / Math.max(1, samples.length));
    if (rms < this.micFloor) this.micFloor = this.micFloor * 0.85 + rms * 0.15;
    if (rms > Math.max(0.014, this.micFloor * 3)) this.loudAt = performance.now();
  }

  /**
   * True when the phone's microphone carried speech in the last `windowMs`. The Web Speech ear
   * "hears" whatever it likes — often Meghna's own voice through the speaker — so one interim result
   * may only cut her off when the room was actually loud.
   */
  heardSpeech(windowMs = 800): boolean {
    // Nothing measured yet (the socket's graph never ran here): never take the interrupt away.
    if (this.loudAt === 0) return true;
    return performance.now() - this.loudAt <= windowMs;
  }

  /** Opens or closes the worklet's tap without tearing the graph down. */
  private gate(open: boolean): void {
    try {
      this.worklet?.port.postMessage({ type: 'gate', open });
    } catch {
      // the node went with its context
    }
  }

  private async openWorklet(context: AudioContext): Promise<AudioWorkletNode | null> {
    if (!context.audioWorklet || typeof AudioWorkletNode === 'undefined') return null;
    try {
      await context.audioWorklet.addModule('/voice-capture-worklet.js');
      return new AudioWorkletNode(context, 'voice-capture');
    } catch (error) {
      console.warn('capture worklet unavailable, using ScriptProcessor', error);
      return null;
    }
  }

  /** Buffers mic audio and hands the socket one 60 ms frame at a time. */
  private push(chunk: Float32Array, rate: number): void {
    this.lastFrame = performance.now();
    if (this.frameWaiter) {
      const waiter = this.frameWaiter;
      this.frameWaiter = null;
      waiter();
    }
    this.pending.push(chunk);
    this.pendingLength += chunk.length;
    const frame = Math.round((rate * FRAME_MS) / 1000);
    if (this.pendingLength >= frame) this.flush(rate);
  }

  private flush(rate: number): void {
    if (this.pendingLength === 0) return;
    // While the socket is down, keep at most a second of speech: enough to finish the word the
    // owner was saying, not enough to replay a stale sentence onto a resumed session.
    const cap = Math.round(rate * MAX_PENDING_SECONDS);
    while (this.pendingLength > cap && this.pending.length > 1) {
      this.pendingLength -= this.pending.shift()!.length;
    }
    if (!this.connected || !this.socket) return;
    const merged = new Float32Array(this.pendingLength);
    let offset = 0;
    for (const chunk of this.pending) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    this.pending = [];
    this.pendingLength = 0;
    try {
      this.socket.send(toPcm16(to16k(merged, rate)));
    } catch {
      // The close handler reconnects; the frame is lost, which is one skipped syllable, not a turn.
    }
  }

  stopCapture(): void {
    this.streaming = false;
    if (this.pendingLength > 0 && this.context) this.flush(this.context.sampleRate);
    this.pending = [];
    this.pendingLength = 0;
    this.frameWaiter = null;
    // Close the tap and keep the wiring: the source, the worklet (or the fallback processor) and
    // the muted gain stay connected, so the next listen is one gate message instead of a
    // getUserMedia, a module fetch and a fresh node graph.
    this.gate(false);
  }

  /**
   * Sleeps the counter without closing a thing: the socket stays, the stream stays, the graph stays
   * wired and merely stops posting, and the audio engine keeps running. A wake is then a gate
   * opening, so the very next microphone buffer reaches the server. `releaseMic` is what gives the
   * device back when the Web Speech ear needs it.
   */
  sleep(): void {
    this.stopCapture();
  }

  /**
   * Gives the phone's microphone back. A sleeping counter leaves the name to the Web Speech ear, and
   * a phone has one audio session: a capture graph still holding the mic is why the name was never
   * heard. The socket stays open; the next `startCapture` takes the microphone again.
   */
  releaseMic(): void {
    this.stopCapture();
    this.source?.disconnect();
    this.source = null;
    this.mic?.getTracks().forEach((track) => track.stop());
    this.mic = null;
  }

  /** Plays one PCM16 chunk, queued after whatever is already sounding. */
  private enqueue(buffer: ArrayBuffer): void {
    if (this.playback === 'muted' || !buffer.byteLength) return;
    const context = voiceAudioContext();
    if (!context) return;
    // A new graph starts its clock at zero; the schedule below is only valid inside one context.
    if (this.playContext !== context) {
      this.playContext = context;
      this.playHead = 0;
    }
    // Same rule as beep.ts: after a reload a wake word can start a turn with no gesture in this
    // page, so the first reply lands in a suspended context — scheduled but silent, and its
    // sources never end. Resume on every chunk; a running context resumes instantly.
    if (context.state !== 'running') {
      log('socket chunk on a suspended graph, resuming it');
      void context.resume().catch(() => undefined);
    }
    const samples = buffer.byteLength / 2;
    if (samples === 0) return;
    if (this.playing === 0) {
      log('socket reply audio', { bytes: buffer.byteLength, graph: context.state });
    }
    const view = new DataView(buffer);
    const audio = context.createBuffer(1, samples, SAMPLE_RATE);
    const channel = audio.getChannelData(0);
    for (let i = 0; i < samples; i += 1) channel[i] = view.getInt16(i * 2, true) / 0x8000;
    const node = context.createBufferSource();
    node.buffer = audio;
    node.connect(context.destination);
    // Start behind the clock, never on it: a chunk that arrives late is then dropped by the
    // scheduler instead of leaving a click in the middle of a word.
    const startAt =
      this.playHead > context.currentTime
        ? this.playHead
        : context.currentTime + PLAY_LEAD_SECONDS;
    node.start(startAt);
    this.playback = 'stream';
    this.playHead = startAt + audio.duration;
    this.playing += 1;
    this.voices.add(node);
    node.onended = () => {
      if (this.voices.delete(node)) this.playing -= 1;
    };
  }

  /** Cuts the reply short — the owner talked over it. */
  hush(): void {
    // Stop and drop every queued voice, but keep the context: closing it costs tens of ms and iOS
    // may refuse to resume a new one inside the same gesture, which is exactly the barge-in moment.
    for (const node of this.voices) {
      try {
        node.onended = null;
        node.stop();
        node.disconnect();
      } catch {
        // already finished
      }
    }
    this.voices.clear();
    this.playHead = 0;
    this.playing = 0;
  }

  /** The owner started talking: silence the reply here and let the server drop what it queued. */
  interrupt(): void {
    this.muteTurn();
    if (this.connected && this.socket) {
      try {
        this.socket.send(JSON.stringify({ type: 'interrupt' }));
      } catch {
        // a socket closing under us is handled by onclose
      }
    }
  }

  close(): void {
    this.closedByUser = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.reconnectAttempt = 0;
    this.stopCapture();
    if (this.worklet) {
      this.worklet.port.onmessage = null;
      this.worklet.disconnect();
      this.worklet = null;
    }
    if (this.processor) {
      this.processor.onaudioprocess = null;
      this.processor.disconnect();
      this.processor = null;
    }
    this.mute?.disconnect();
    this.mute = null;
    this.source?.disconnect();
    this.source = null;
    this.hush();
    // Playback is shared with HTTP speech and survives a socket replacement.
    this.playContext = null;
    if (this.context !== this.inputGraph?.()) void this.context?.close().catch(() => undefined);
    this.context = null;
    this.mic?.getTracks().forEach((track) => track.stop());
    this.mic = null;
    const socket = this.socket;
    this.socket = null;
    this.handlers = {};
    this.sessionId = null;
    try {
      socket?.close(1000);
    } catch {
      // already closed
    }
  }
}
