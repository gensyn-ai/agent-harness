import { useCallback, useEffect, useState } from "react";

export interface AsyncState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  // A fetch for this key is in flight — true while cached `data` revalidates too.
  refreshing: boolean;
  reload: () => void;
}

// Process-wide stale-while-revalidate cache, keyed by an opaque string. It lets a
// page that remounts after a tab switch paint its last-known data immediately
// (no loading flash, no false "nothing here" state) while it revalidates in the
// background. INFLIGHT dedupes concurrent fetches for the same key, so e.g. the
// header's jobs poll and the Live page share a single request.
const CACHE = new Map<string, unknown>();
const INFLIGHT = new Map<string, Promise<unknown>>();

/**
 * Run an async fetch on mount (and whenever `deps` change), with optional polling.
 * `reload()` forces a refetch.
 *
 * Pass a stable `key` to opt into the shared cache: `data` is seeded from the last
 * result for that key (rendered instantly), then revalidated in the background.
 * Keys MUST encode any request parameters (e.g. `run:${id}`) so different params
 * don't collide. Omit `key` for one-off/uncached fetches — behaviour is unchanged.
 */
export function useAsync<T>(
  fn: () => Promise<T>,
  deps: unknown[] = [],
  pollMs?: number,
  key?: string,
): AsyncState<T> {
  const hasCache = (): boolean => key !== undefined && CACHE.has(key);
  const [data, setData] = useState<T | null>(() => (hasCache() ? (CACHE.get(key!) as T) : null));
  // The key `data` was fetched for. When the key changes (e.g. Testnet → Mainnet), the
  // previous key's result must never be shown under the new one while it loads.
  const [dataKey, setDataKey] = useState(key);
  const [error, setError] = useState<string | null>(null);
  // A cache hit shows data right away; only a cold miss starts in a loading state.
  const [loading, setLoading] = useState(() => !hasCache());
  const [refreshing, setRefreshing] = useState(true);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const memoFn = useCallback(fn, deps);

  useEffect(() => {
    let active = true;
    // Spinner only on a cold miss; a cache hit revalidates silently behind the data.
    if (!hasCache()) setLoading(true);
    setRefreshing(true);

    const fetchOnce = (): Promise<T> => {
      if (key === undefined) return memoFn();
      const existing = INFLIGHT.get(key) as Promise<T> | undefined;
      if (existing) return existing;
      const p = memoFn();
      INFLIGHT.set(key, p);
      void p.finally(() => {
        if (INFLIGHT.get(key) === p) INFLIGHT.delete(key);
      });
      return p;
    };

    fetchOnce().then(
      (d) => {
        if (key !== undefined) CACHE.set(key, d);
        if (active) {
          setData(d);
          setDataKey(key);
          setError(null);
          setLoading(false);
          setRefreshing(false);
        }
      },
      (e: unknown) => {
        if (active) {
          if (key !== undefined) {
            setData(hasCache() ? (CACHE.get(key) as T) : null);
            setDataKey(key);
          }
          setError(e instanceof Error ? e.message : String(e));
          setLoading(false);
          setRefreshing(false);
        }
      },
    );
    return () => {
      active = false;
    };
  }, [memoFn, tick, key]);

  useEffect(() => {
    if (!pollMs) return;
    // Don't poll while the tab is hidden — nobody's looking, so the requests (some
    // of which reach the sidecar/chain) are pure waste. Pause on hide, resume on
    // show, and refresh immediately on return so data isn't stale when the user is back.
    const tickNow = () => setTick((t) => t + 1);
    let id: ReturnType<typeof setInterval> | undefined;
    const start = () => {
      if (id === undefined) id = setInterval(tickNow, pollMs);
    };
    const stop = () => {
      if (id !== undefined) {
        clearInterval(id);
        id = undefined;
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        tickNow();
        start();
      } else {
        stop();
      }
    };
    if (document.visibilityState === "visible") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [pollMs]);

  if (dataKey !== key) {
    const cached = hasCache() ? (CACHE.get(key!) as T) : null;
    return { data: cached, error: null, loading: cached === null, refreshing: true, reload };
  }
  return { data, error, loading, refreshing, reload };
}
