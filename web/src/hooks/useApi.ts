/**
 * Data loading for the pages: one hook for "GET this and tell me loading / error / data", plus two small helpers
 * the pages need often (auto-refresh for live views, and a debounced value for search boxes).
 *
 * Deliberately not a data-fetching library: the panel's pages each load one or two endpoints, and a stale-while-
 * revalidate cache would hide exactly what the panel is for — what the daemon holds right now.
 */
import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError, type Query } from "../api/client";

export interface AsyncState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** Load again (after an edit, or on the refresh button). */
  reload: () => void;
}

/**
 * GET `path` whenever it (or `query`) changes. `enabled: false` keeps it from firing, which is how a page waits
 * for a permission check or for a parameter it does not have yet.
 */
export function useApi<T>(path: string | null, query?: Query, options: { refreshMs?: number } = {}): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState<boolean>(path !== null);
  const [tick, setTick] = useState(0);
  const serialized = JSON.stringify(query ?? {});
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    if (path === null) {
      setLoading(false);
      return;
    }
    let current = true;
    setLoading(true);
    api
      .get<T>(path, JSON.parse(serialized))
      .then((payload) => {
        if (current && alive.current) {
          setData(payload);
          setError(null);
        }
      })
      .catch((caught: ApiError) => {
        if (current && alive.current) setError(caught);
      })
      .finally(() => {
        if (current && alive.current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [path, serialized, tick]);

  const reload = useCallback(() => setTick((value) => value + 1), []);

  // live views (who is online, the open period) poll; everything else does not
  const refreshMs = options.refreshMs ?? 0;
  useEffect(() => {
    if (!refreshMs || path === null) return;
    const timer = setInterval(() => setTick((value) => value + 1), refreshMs);
    return () => clearInterval(timer);
  }, [refreshMs, path]);

  return { data, error, loading, reload };
}

/** A value that only changes after `delay` ms of quiet: for search boxes, so typing is not one request per key. */
export function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** Remembered in the browser: the chosen server, the theme, a collapsed sidebar. */
export function useStored<T>(key: string, initial: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const stored = localStorage.getItem(key);
      return stored === null ? initial : (JSON.parse(stored) as T);
    } catch {
      return initial;
    }
  });
  const store = useCallback(
    (next: T) => {
      setValue(next);
      try {
        localStorage.setItem(key, JSON.stringify(next));
      } catch {
        /* a private window refuses to store: the panel still works, it just forgets */
      }
    },
    [key],
  );
  return [value, store];
}
