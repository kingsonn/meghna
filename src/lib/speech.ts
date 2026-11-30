import { useCallback, useEffect, useRef, useState } from 'react';
import type { Language } from '../i18n';

const STORAGE_KEY = 'meghna.speak';

/** Audio is fetched from the backend, so a browser without speechSynthesis can still hear her. */
export function isSpeechSupported(): boolean {
  return typeof window !== 'undefined' && typeof fetch === 'function';
}

let player: HTMLAudioElement | null = null;
let playerUrl: string | null = null;
let current: Promise<void> | null = null;
let generation = 0;

function hush() {
  generation += 1;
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
}

/**
 * Sarvam's voice, the same one the socket speaks with. The browser's own `speechSynthesis` is
 * deliberately not used: it added a second, system-voiced reply over the top of Sarvam's.
 */
async function play(text: string, language: Language): Promise<void> {
  hush();
  const mine = generation;
  const response = await fetch('/api/tts', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ text, language }),
  });
  if (!response.ok || mine !== generation) return;
  const blob = await response.blob();
  if (mine !== generation) return;
  const url = URL.createObjectURL(blob);
  const audio = new Audio(url);
  player = audio;
  playerUrl = url;
  await new Promise<void>((resolve) => {
    let settled = false;
    const done = () => {
      if (settled) return;
      settled = true;
      audio.onended = null;
      audio.onerror = null;
      if (mine === generation && playerUrl === url) {
        URL.revokeObjectURL(url);
        playerUrl = null;
        if (player === audio) player = null;
      }
      resolve();
    };
    audio.onended = done;
    audio.onerror = done;
    void audio.play().catch(done);
  });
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

  const speak = useCallback((text: string, language: Language) => {
    if (!enabledRef.current || !text.trim()) return;
    current = play(text, language).catch(() => undefined);
  }, []);

  const speakAsync = useCallback(
    async (text: string, language: Language) => {
      if (!enabledRef.current || !text.trim()) return;
      current = play(text, language).catch(() => undefined);
      await current;
    },
    [],
  );

  const stop = useCallback(() => {
    hush();
  }, []);

  return { speak, speakAsync, stop, enabled, setEnabled, supported };
}
