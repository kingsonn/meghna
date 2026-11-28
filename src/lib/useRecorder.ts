import { useCallback, useEffect, useRef, useState } from 'react';

type RecorderState = 'unsupported' | 'idle' | 'recording' | 'ready';

/** Hold-to-talk recorder. Returns a Blob once the worker releases the button. */
export function useRecorder() {
  const supported =
    typeof window !== 'undefined' &&
    typeof MediaRecorder !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia);
  const [state, setState] = useState<RecorderState>(supported ? 'idle' : 'unsupported');
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const stream = useRef<MediaStream | null>(null);
  const onComplete = useRef<((blob: Blob) => void) | null>(null);

  const cleanup = useCallback(() => {
    stream.current?.getTracks().forEach((track) => track.stop());
    stream.current = null;
    recorder.current = null;
  }, []);

  const start = useCallback(
    async (onDone: (blob: Blob) => void) => {
      if (!supported) return false;
      onComplete.current = onDone;
      setError(null);
      try {
        const media = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.current = media;
        chunks.current = [];
        const next = new MediaRecorder(media);
        next.ondataavailable = (event) => {
          if (event.data.size > 0) chunks.current.push(event.data);
        };
        next.onstop = () => {
          const blob = new Blob(chunks.current, { type: next.mimeType || 'audio/webm' });
          cleanup();
          setState('ready');
          if (blob.size > 0) onComplete.current?.(blob);
        };
        recorder.current = next;
        next.start();
        setState('recording');
        return true;
      } catch {
        setError('microphone_denied');
        setState('idle');
        cleanup();
        return false;
      }
    },
    [cleanup, supported],
  );

  const stop = useCallback(() => {
    if (recorder.current?.state === 'recording') {
      recorder.current.stop();
    }
  }, []);

  useEffect(() => cleanup, [cleanup]);

  return { supported, state, error, start, stop, setState };
}
