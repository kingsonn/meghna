import { useCallback, useEffect, useRef, useState } from 'react';

export type ResourceState = 'loading' | 'ready' | 'error';

/**
 * One loader for every panel: a loading flag, the last good data, an error and a reload.
 * Keeps the previous data on screen while a refresh is in flight, so panels never flash empty.
 */
export function useResource<T>(loader: () => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<ResourceState>('loading');
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const token = useRef(0);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;

  const reload = useCallback(() => setTick((value) => value + 1), []);

  useEffect(() => {
    const current = ++token.current;
    setState('loading');
    setError(null);
    loaderRef.current()
      .then((value) => {
        if (current !== token.current) return;
        setData(value);
        setState('ready');
      })
      .catch((exc: unknown) => {
        if (current !== token.current) return;
        setError(exc instanceof Error ? exc.message : 'Request failed');
        setState('error');
      });
  }, [...deps, tick]);

  return { state, data, error, reload };
}
