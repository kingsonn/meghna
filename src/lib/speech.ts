import { useCallback, useEffect, useState } from 'react';
import { speechLang } from '../i18n';
import type { Language } from '../i18n';

const STORAGE_KEY = 'meghna.speak';

export function isSpeechSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

/** Speaks replies in the session language. Never blocks the UI; cancels the previous utterance. */
export function useSpeech() {
  const [enabled, setEnabled] = useState<boolean>(() => {
    if (typeof window === 'undefined') return true;
    return window.localStorage.getItem(STORAGE_KEY) !== 'off';
  });
  const supported = isSpeechSupported();

  useEffect(() => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY, enabled ? 'on' : 'off');
    }
    if (!enabled && supported) window.speechSynthesis.cancel();
  }, [enabled, supported]);

  const speak = useCallback(
    (text: string, language: Language) => {
      if (!enabled || !supported || !text.trim()) return;
      const synth = window.speechSynthesis;
      synth.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = speechLang[language];
      utterance.rate = 0.95;
      const voice = synth.getVoices().find((candidate) => candidate.lang === speechLang[language]);
      if (voice) utterance.voice = voice;
      synth.speak(utterance);
    },
    [enabled, supported],
  );

  const stop = useCallback(() => {
    if (supported) window.speechSynthesis.cancel();
  }, [supported]);

  return { speak, stop, enabled, setEnabled, supported };
}
