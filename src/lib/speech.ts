import { useCallback, useEffect, useRef, useState } from 'react';
import { voiceAudioContext } from './live';
import { speechChunks } from './speechChunks';
import { log } from './log';
import type { Language } from '../i18n';

const STORAGE_KEY = 'meghna.speak';
/** Live synthesis can take over six seconds for a multi-product read-back. */
const TTS_TIMEOUT_MS = 12000;

/**
 * The last few sentences kept as audio blobs.
 *
 * Sarvam synthesises on the server, so every new line costs a round trip and the first second of a
 * sentence is dead air. A line that is already here starts instantly, and a line asked for twice (the
 * door's welcome, a question that is asked again) is never downloaded twice.
 */
const CACHE_LIMIT = 32;
const cache = new Map<string, Promise<Blob | null>>();

/** Audio is fetched from the backend, so a browser without speechSynthesis can still hear her. */
export function isSpeechSupported(): boolean {
  return typeof window !== 'undefined' && typeof fetch === 'function';
}

let player: HTMLAudioElement | null = null;
let playerUrl: string | null = null;
/** The buffer source of the line being spoken on the shared context, so a hush stops it. */
let speakSource: AudioBufferSourceNode | null = null;
let current: Promise<boolean> | null = null;
let generation = 0;
/** Settles the sentence being played, so cancelling never leaves a caller waiting on a dead player. */
let settle: (() => void) | null = null;
/** The sentence being spoken right now: asked for again it is the same sentence, not a new one. */
let nowPlaying: { slot: string; promise: Promise<boolean> } | null = null;

/** One `[voice]` line per stage of the spoken path, so a silent reply shows where it stopped. */
function trace(stage: string, detail?: Record<string, unknown>) {
  log(stage, detail);
}

function seconds(value: number): number {
  return Math.round(value * 100) / 100;
}

function hush() {
  nowPlaying = null;
  generation += 1;
  if (speakSource) {
    const source = speakSource;
    speakSource = null;
    source.onended = null;
    trace('line stopped before it ended');
    try {
      source.stop();
      source.disconnect();
    } catch {
      // already stopped
    }
  }
  if (player) {
    player.onended = null;
    player.onerror = null;
    player.pause();
    player = null;
  }
  if (playerUrl) {
    URL.revokeObjectURL(playerUrl);
    playerUrl = null;
  }
  if (settle) {
    const done = settle;
    settle = null;
    done();
  }
}

function key(text: string, language: Language): string {
  return `${language}\u0000${text}`;
}

/** The sentence's audio, from the cache when it is there and the network when it is not. */
async function audioFor(text: string, language: Language): Promise<Blob | null> {
  const slot = key(text, language);
  const known = cache.get(slot);
  if (known) return known;

  const pending = (async (): Promise<Blob | null> => {
    const sentAt = Date.now();
    // Keep a stalled request from holding the microphone closed indefinitely.
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), TTS_TIMEOUT_MS);
    try {
      const response = await fetch('/api/tts', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ text, language }),
        signal: abort.signal,
      });
      if (!response.ok) {
        trace('tts refused', { status: response.status, ms: Date.now() - sentAt });
        return null;
      }
      const blob = await response.blob();
      trace('tts audio', { bytes: blob.size, type: blob.type, ms: Date.now() - sentAt });
      return blob;
    } catch (error) {
      trace('tts failed', {
        error: abort.signal.aborted ? 'timed out' : String(error),
        ms: Date.now() - sentAt,
      });
      return null;
    } finally {
      clearTimeout(timer);
    }
  })();
  cache.set(slot, pending);

  if (cache.size > CACHE_LIMIT) {
    for (const oldest of cache.keys()) {
      if (oldest !== slot) {
        cache.delete(oldest);
        break;
      }
    }
  }

  const blob = await pending;
  // A failure is not remembered: the same line is worth another try when it is asked for again.
  if (!blob) cache.delete(slot);
  return blob;
}

/** Downloads a line before it is needed, so the next question does not open with silence. */
export async function prefetch(text: string, language: Language): Promise<void> {
  if (!text.trim()) return;
  const [first] = speechChunks(text);
  if (first) await audioFor(first, language);
}

/**
 * One line on the voice graph the socket's own reply already uses. `null` means this graph cannot
 * carry it right now (no context, it refused to run, or the blob will not decode), which is the
 * caller's cue to fall back — never a silent `false`, which would end the sentence before it began.
 */
async function playOnVoice(blob: Blob, mine: number, onStart?: () => void): Promise<boolean | null> {
  const context = voiceAudioContext();
  if (!context) {
    trace('no voice graph in this browser, using the media element');
    return null;
  }

  let buffer: AudioBuffer;
  try {
    buffer = await context.decodeAudioData(await blob.arrayBuffer());
  } catch (error) {
    trace('decode failed, using the media element', { bytes: blob.size, error: String(error) });
    return null;
  }
  if (mine !== generation) return false;

  // A reloaded page with no touch leaves the graph suspended; resume on every line, as the socket
  // does with every chunk. Starting a source on a graph that is still suspended is silent forever.
  const before = context.state;
  await Promise.race([context.resume().catch(() => undefined),
    new Promise(resolve => window.setTimeout(resolve, 1000))]);
  if (mine !== generation) return false;
  if (context.state !== 'running') {
    trace('voice graph will not run, using the media element', { before, after: context.state });
    return null;
  }

  return await new Promise<boolean>((resolve) => {
    const source = context.createBufferSource();
    source.buffer = buffer;
    // A source that is never connected to the destination plays into nothing, and still fires
    // `onended`: the counter revealed "बोल रही हूँ" over silence and the line finished unheard.
    // Wired first, started second.
    source.connect(context.destination);
    const startedAt = context.currentTime;
    // A backgrounded phone can suspend the clock without ever firing onended.
    const timer = window.setTimeout(() => {
      if (speakSource === source) settle?.();
    }, buffer.duration * 1000 + 3000);
    source.onended = () => {
      window.clearTimeout(timer);
      settle = null;
      if (speakSource === source) speakSource = null;
      trace('line ended', {
        seconds: seconds(buffer.duration),
        played: seconds(context.currentTime - startedAt),
        graph: context.state,
      });
      source.disconnect();
      resolve(true);
    };
    speakSource = source;
    settle = () => {
      window.clearTimeout(timer);
      if (speakSource === source) speakSource = null;
      source.onended = null;
      try {
        source.stop();
        source.disconnect();
      } catch {
        // already stopped
      }
      resolve(false);
    };
    trace('line playing', { seconds: seconds(buffer.duration), graph: context.state });
    // The words leave the speaker from this instant: that is when the counter may say it is
    // speaking, never the instant the request went up.
    onStart?.();
    source.start();
  });
}

/**
 * Sarvam's voice, the same one the socket speaks with. The browser's own `speechSynthesis` is
 * deliberately not used: it added a second, system-voiced reply over the top of Sarvam's.
 *
 * The line is played through the shared AudioContext, the same graph the socket voice uses — a phone
 * can leave a media element silent while that graph works, which is how a camera reply once fell
 * mute. A decode the context cannot carry falls back to the old element.
 *
 * Resolves `true` when the sentence actually started playing. A browser that has not been touched
 * yet refuses to play, and that `false` is how the door knows it still owes the owner its welcome.
 */
async function speakNow(text: string, language: Language, onStart?: () => void): Promise<boolean> {
  hush();
  const mine = generation;
  for (const chunk of speechChunks(text)) {
    if (mine !== generation || !(await speakChunk(chunk, language, mine, onStart))) return false;
    onStart = undefined;
  }
  return mine === generation;
}

async function speakChunk(text: string, language: Language, mine: number, onStart?: () => void) {
  const askedAt = Date.now();
  trace('line asked', { chars: text.length, language });
  const blob = await audioFor(text, language);
  if (!blob || mine !== generation) {
    trace('line dropped before it played', { gotAudio: Boolean(blob), superseded: mine !== generation });
    return false;
  }
  trace('audio ready', { bytes: blob.size, ms: Date.now() - askedAt });

  const played = await playOnVoice(blob, mine, onStart);
  if (played !== null) {
    trace('line finished', { heard: played });
    return played;
  }

  trace('falling back to a media element', { bytes: blob.size });
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  player = audio;
  playerUrl = url;

  let started = true;
  await new Promise<void>((resolve) => {
    let settled = false;
    const timer = window.setTimeout(() => {
      started = false;
      audio.pause();
      done();
    }, 60000);
    const done = () => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      if (settle === done) settle = null;
      audio.onended = null;
      audio.onerror = null;
      if (playerUrl === url) {
        URL.revokeObjectURL(url);
        playerUrl = null;
      }
      if (player === audio) player = null;
      resolve();
    };
    settle = done;
    audio.onended = () => {
      trace('media line ended');
      done();
    };
    audio.onerror = () => {
      started = false;
      trace('media line failed to load', { bytes: blob.size });
      done();
    };
    void audio
      .play()
      .then(() => {
        trace('media line playing');
        onStart?.();
      })
      .catch((error) => {
        trace('media element refused to play', { error: String(error) });
        started = false;
        done();
      });
  });
  return started;
}

/**
 * The same sentence asked for twice while it is still being spoken is one sentence: the welcome on
 * the touch and the press that follows it share their audio instead of starting it over.
 */
function play(text: string, language: Language, onStart?: () => void): Promise<boolean> {
  const slot = key(text, language);
  if (nowPlaying?.slot === slot) return nowPlaying.promise;
  const promise = speakNow(text, language, onStart);
  nowPlaying = { slot, promise };
  void promise.finally(() => {
    if (nowPlaying?.promise === promise) nowPlaying = null;
  });
  return promise;
}

/** Speaks replies in the session language. Never blocks the UI; cancels the previous sentence. */
export function useSpeech() {
  const [enabled, setEnabled] = useState<boolean>(() => {
    if (typeof window === 'undefined') return true;
    return window.localStorage.getItem(STORAGE_KEY) !== 'off';
  });
  const supported = isSpeechSupported();
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;

  useEffect(() => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY, enabled ? 'on' : 'off');
    }
    if (!enabled) hush();
  }, [enabled]);

  const speak = useCallback((text: string, language: Language, onStart?: () => void) => {
    if (!enabledRef.current) {
      trace('line skipped: the on/off switch is off');
      return;
    }
    if (!text.trim()) return;
    current = play(text, language, onStart).catch(() => false);
  }, []);

  /**
   * Speaks and waits for the sentence to end. Resolves whether it was actually heard. `onStart`
   * fires when the words begin to sound, not when they were asked for.
   */
  const speakAsync = useCallback(
    async (text: string, language: Language, onStart?: () => void): Promise<boolean> => {
      if (!enabledRef.current) {
        trace('line skipped: the on/off switch is off');
        return false;
      }
      if (!text.trim()) return false;
      current = play(text, language, onStart).catch(() => false);
      return current;
    },
    [],
  );

  const warm = useCallback(async (text: string, language: Language) => {
    if (!enabledRef.current) return;
    await prefetch(text, language);
  }, []);

  const stop = useCallback(() => {
    hush();
  }, []);

  return { speak, speakAsync, prefetch: warm, stop, enabled, setEnabled, supported };
}
