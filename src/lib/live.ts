/**
 * The realtime ear and mouth: one websocket to `/api/voice/ws`.
 *
 * Microphone audio goes up as 16 kHz mono PCM16 and the answer comes back the same way, so the
 * reply starts playing on the first chunk instead of waiting for a synthesized file. Text frames
 * carry what the server settled on: the transcript, the reply words, and how long the first sound
 * took.
 *
 * When the server refuses the socket (code 1013: no key, pipeline off) or the browser cannot open
 * one, `connect` resolves false and the caller keeps the Web Speech + HTTP turn path. Nothing here
 * throws at the caller: a dropped socket is a normal event in a shop with bad wifi.
 */

import type { TraceInfo } from '../api';
import { deviceId } from './device';

export type LiveMessage =
  | { type: 'transcript'; text: string }
  | { type: 'reply'; text: string; language?: string; camera?: CameraPurpose | null }
  | { type: 'latency'; first_audio_ms: number }
  | { type: 'trace'; trace: TraceInfo }
  | { type: 'closed' };

/** Which still the server wants: the shelf, or the notes at the till. */
export type CameraPurpose = 'catalog' | 'cash';

/** What came with the words: the language just spoken, and any photo the turn asks the phone for. */
export type ReplyInfo = { language?: string; camera?: CameraPurpose | null };

export type LiveHandlers = {
  onTranscript?: (text: string) => void;
  onReply?: (text: string, info: ReplyInfo) => void;
  onLatency?: (ms: number) => void;
  /** The model, tool and latency of the turn the socket just ran, for the thinking panel. */
  onTrace?: (trace: TraceInfo) => void;
  /** The socket went away after it was open; the caller falls back to the HTTP turn. */
  onDrop?: (reason: string) => void;
};

const SAMPLE_RATE = 16000;
/** How much audio to hand the socket at a time: 4096 samples is ~256 ms at 16 kHz. */
const FRAME_SAMPLES = 4096;

function socketUrl(sessionId: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${window.location.host}/api/voice/ws?session_id=${encodeURIComponent(sessionId)}&device=${encodeURIComponent(deviceId())}`;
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

export class LiveVoice {
  private socket: WebSocket | null = null;
  private handlers: LiveHandlers = {};
  private mic: MediaStream | null = null;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private processor: ScriptProcessorNode | null = null;
  private worklet: AudioWorkletNode | null = null;
  private mute: GainNode | null = null;
  private pending: Float32Array[] = [];
  private pendingLength = 0;
  private streaming = false;

  private playContext: AudioContext | null = null;
  private playHead = 0;
  private playing = 0;
  private voices = new Set<AudioBufferSourceNode>();

  get connected(): boolean {
    return this.socket?.readyState === WebSocket.OPEN;
  }

  get capturing(): boolean {
    return this.streaming;
  }

  get speaking(): boolean {
    return this.playing > 0;
  }

  /** Opens the socket. False means keep the fallback path — never an error for the caller. */
  async connect(sessionId: string, handlers: LiveHandlers): Promise<boolean> {
    if (this.connected) {
      this.handlers = handlers;
      return true;
    }
    if (typeof WebSocket === 'undefined') return false;
    this.handlers = handlers;
    return new Promise<boolean>((resolve) => {
      let settled = false;
      const settle = (ok: boolean) => {
        if (settled) return;
        settled = true;
        resolve(ok);
      };
      let socket: WebSocket;
      try {
        socket = new WebSocket(socketUrl(sessionId));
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
        this.socket = socket;
        settle(true);
      };
      socket.onclose = (event) => {
        window.clearTimeout(timer);
        const wasOpen = this.socket === socket;
        this.socket = null;
        this.stopCapture();
        if (!settled) {
          settle(false);
          return;
        }
        // A refused socket (1013: no key, pipeline off) means the caller falls back; an orderly
        // close after the owner put Meghna to sleep is not news.
        if (wasOpen && event.code !== 1000) {
          this.handlers.onDrop?.(event.reason || `socket closed ${event.code}`);
        }
      };
      socket.onerror = () => {
        window.clearTimeout(timer);
        if (!settled) settle(false);
      };
      socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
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
        if (message.type === 'transcript') this.handlers.onTranscript?.(message.text);
        else if (message.type === 'reply')
          this.handlers.onReply?.(message.text, { language: message.language, camera: message.camera });
        else if (message.type === 'latency') this.handlers.onLatency?.(message.first_audio_ms);
        else if (message.type === 'trace') this.handlers.onTrace?.(message.trace);
        else if (message.type === 'closed') this.handlers.onDrop?.('server closed');
      };
    });
  }

  /** A typed sentence takes the same path a spoken one does. */
  sendText(text: string): boolean {
    if (!this.connected || !this.socket) return false;
    this.socket.send(JSON.stringify({ type: 'text', text }));
    return true;
  }

  /** Starts streaming the microphone. False when the browser refuses the mic. */
  async startCapture(): Promise<boolean> {
    if (this.streaming) return true;
    if (!this.connected) return false;
    if (!navigator.mediaDevices?.getUserMedia) return false;
    try {
      this.mic =
        this.mic ??
        (await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        }));
    } catch {
      return false;
    }
    if (!this.context || this.context.state === 'closed') this.context = audioContext();
    const context = this.context;
    if (!context) return false;
    if (context.state === 'suspended') await context.resume();

    this.source = context.createMediaStreamSource(this.mic);
    this.pending = [];
    this.pendingLength = 0;
    // The worklet runs on the audio thread: a React render or a camera frame can no longer delay
    // the microphone. ScriptProcessor stays only as the fallback for a browser without worklets.
    this.worklet = await this.openWorklet(context);
    if (this.worklet) {
      this.worklet.port.onmessage = (event: MessageEvent<Float32Array>) => {
        if (!this.streaming) return;
        this.pending.push(event.data);
        this.pendingLength += event.data.length;
        if (this.pendingLength >= FRAME_SAMPLES) this.flush(context.sampleRate);
      };
      this.source.connect(this.worklet);
      // A worklet node is only pulled while it is connected to a destination; a muted gain keeps it
      // silent and keeps the graph alive.
      const mute = context.createGain();
      mute.gain.value = 0;
      this.worklet.connect(mute);
      mute.connect(context.destination);
      this.mute = mute;
    } else {
      this.processor = context.createScriptProcessor(FRAME_SAMPLES, 1, 1);
      this.processor.onaudioprocess = (event) => {
        if (!this.streaming) return;
        const chunk = new Float32Array(FRAME_SAMPLES);
        chunk.set(event.inputBuffer.getChannelData(0).subarray(0, FRAME_SAMPLES));
        this.pending.push(chunk);
        this.pendingLength += chunk.length;
        if (this.pendingLength >= FRAME_SAMPLES) this.flush(context.sampleRate);
      };
      this.source.connect(this.processor);
      // A ScriptProcessor only runs while connected to a destination; a muted gain keeps it silent.
      const mute = context.createGain();
      mute.gain.value = 0;
      this.processor.connect(mute);
      mute.connect(context.destination);
      this.mute = mute;
    }
    this.streaming = true;
    return true;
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

  private flush(rate: number): void {
    if (!this.connected || !this.socket || this.pendingLength === 0) return;
    const merged = new Float32Array(this.pendingLength);
    let offset = 0;
    for (const chunk of this.pending) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    this.pending = [];
    this.pendingLength = 0;
    this.socket.send(toPcm16(to16k(merged, rate)));
  }

  stopCapture(): void {
    this.streaming = false;
    if (this.pendingLength > 0 && this.context) this.flush(this.context.sampleRate);
    this.pending = [];
    this.pendingLength = 0;
    if (this.processor) {
      this.processor.onaudioprocess = null;
      this.processor.disconnect();
      this.processor = null;
    }
    if (this.worklet) {
      this.worklet.port.onmessage = null;
      this.worklet.disconnect();
      this.worklet = null;
    }
    this.mute?.disconnect();
    this.mute = null;
    this.source?.disconnect();
    this.source = null;
  }

  /** Plays one PCM16 chunk, queued after whatever is already sounding. */
  private enqueue(buffer: ArrayBuffer): void {
    if (!this.playContext || this.playContext.state === 'closed') {
      this.playContext = audioContext();
      this.playHead = 0;
    }
    const context = this.playContext;
    if (!context) return;
    const samples = buffer.byteLength / 2;
    if (samples === 0) return;
    const view = new DataView(buffer);
    const audio = context.createBuffer(1, samples, SAMPLE_RATE);
    const channel = audio.getChannelData(0);
    for (let i = 0; i < samples; i += 1) channel[i] = view.getInt16(i * 2, true) / 0x8000;
    const node = context.createBufferSource();
    node.buffer = audio;
    node.connect(context.destination);
    const startAt = Math.max(context.currentTime, this.playHead);
    node.start(startAt);
    this.playHead = startAt + audio.duration;
    this.playing += 1;
    this.voices.add(node);
    node.onended = () => {
      this.playing -= 1;
      this.voices.delete(node);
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
    this.hush();
    if (this.connected && this.socket) {
      try {
        this.socket.send(JSON.stringify({ type: 'interrupt' }));
      } catch {
        // a socket closing under us is handled by onclose
      }
    }
  }

  close(): void {
    this.stopCapture();
    this.hush();
    void this.playContext?.close().catch(() => undefined);
    this.playContext = null;
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.mic?.getTracks().forEach((track) => track.stop());
    this.mic = null;
    const socket = this.socket;
    this.socket = null;
    this.handlers = {};
    try {
      socket?.close(1000);
    } catch {
      // already closed
    }
  }
}
