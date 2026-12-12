import { useCallback, useEffect, useRef, useState } from 'react';
import { voiceAudioContext } from './live';
import type { Language } from '../i18n';

const STORAGE_KEY = 'meghna.speak';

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

function hush() {
  nowPlaying = null;
  generation += 1;
  if (speakSource) {
    const source = speakSource;
    speakSource = null;
    source.onended = null;
    try {
      source.stop();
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
    try {
      const response = await fetch('/api/tts', {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ text, language }),
      });
      if (!response.ok) return null;
      return await response.blob();
    } catch {
      return null;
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
  await audioFor(text, language);
}

/**
 * One line on the voice graph the socket's own reply already uses. `null` means this graph cannot
 * carry it right now (no context, it refused to run, or the blob will not decode), which is the
 * caller's cue to fall back — never a silent `false`, which would end the sentence before it began.
 */
async function playOnVoice(blob: Blob, mine: number, onStart?: () => void): Promise<boolean | null> {
  const context = voiceAudioContext();
  if (!context) return null;

  let buffer: AudioBuffer;
  try {
    buffer = await context.decodeAudioData(await blob.arrayBuffer());
  } catch {
    return null;
  }
  if (mine !== generation) return false;

  // A reloaded page with no touch leaves the graph suspended; resume on every line, as the socket
  // does with every chunk. Starting a source on a graph that is still suspended is silent forever.
  await context.resume().catch(() => undefined);
  if (context.state !== 'running') return null;

  return await new Promise<boolean>((resolve) => {
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.onended = () => {
      if (speakSource === source) speakSource = null;
      resolve(true);
    };
    speakSource = source;
    settle = () => {
      if (speakSource === source) speakSource = null;
      source.onended = null;
      try {
        source.stop();
      } catch {
        // already stopped
      }
      resolve(false);
    };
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
  const blob = await audioFor(text, language);
  if (!blob || mine !== generation) return false;

  const played = await playOnVoice(blob, mine, onStart);
  if (played !== null) return played;

  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  player = audio;
  playerUrl = url;

  let started = true;
  await new Promise<void>((resolve) => {
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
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
    audio.onended = done;
    audio.onerror = done;
    void audio
      .play()
      .then(() => onStart?.())
      .catch(() => {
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
    if (!enabledRef.current || !text.trim()) return;
    current = play(text, language, onStart).catch(() => false);
  }, []);

  /**
   * Speaks and waits for the sentence to end. Resolves whether it was actually heard. `onStart`
   * fires when the words begin to sound, not when they were asked for.
   */
  const speakAsync = useCallback(
    async (text: string, language: Language, onStart?: () => void): Promise<boolean> => {
      if (!enabledRef.current || !text.trim()) return false;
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
