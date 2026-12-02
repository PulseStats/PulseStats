/**
 * Data loading for the pages: one hook for "GET this and tell me loading / error / data", plus two small helpers
 * the pages need often (auto-refresh for live views, and a debounced value for search boxes).
 *
 * Deliberately not a data-fetching library: the panel's pages each load one or two endpoints, and a stale-while-
 * revalidate cache would hide exactly what the panel is for — what the daemon holds right now.
 */
import { useCallback, useEffect, useState } from "react";

import { api, ApiError, type Query } from "../api/client";
import { useAuth } from "../auth/AuthContext";

export interface AsyncState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** Load again (after an edit, or on the refresh button). */
  reload: () => void;
}

interface Loaded<T> {
  key: string | null;
  data: T | null;
  error: ApiError | null;
}

/**
 * GET `path` whenever it (or `query`) changes. A `null` path keeps it from firing, which is how a page waits
 * for a permission check or for a parameter it does not have yet.
 *
 * What was loaded is stored with the key it was loaded for (path + query + the auth `generation`), so a page
 * never shows the previous player's profile while the next one loads, nor what the previous user was allowed to
 * see. A request the key moved past is aborted.
 */
export function useApi<T>(path: string | null, query?: Query, options: { refreshMs?: number } = {}): AsyncState<T> {
  const { generation } = useAuth();
  const serialized = JSON.stringify(query ?? {});
  const key = path === null ? null : `${generation} ${path} ${serialized}`;
  const [loaded, setLoaded] = useState<Loaded<T>>({ key: null, data: null, error: null });
  const [inFlight, setInFlight] = useState(false);
  const [tick, setTick] = useState(0);
  // live views (who is online, the open period) poll; everything else does not
  const refreshMs = options.refreshMs ?? 0;

  useEffect(() => {
    if (path === null || key === null) return;
    const controller = new AbortController();
    // The next poll is planned when this request is over, never on a fixed clock: an interval aborted a request
    // slower than it and started the same one again, so a loaded API got more copies of its slowest queries and
    // the page never saw an answer. A hidden tab does not poll at all; it loads once when it is shown again.
    let timer: ReturnType<typeof setTimeout> | undefined;
    let due = false;
    const poll = () => {
      if (document.hidden) due = true;
      else setTick((value) => value + 1);
    };
    const shown = () => {
      if (due && !document.hidden) {
        due = false;
        setTick((value) => value + 1);
      }
    };
    if (refreshMs) document.addEventListener("visibilitychange", shown);
    setInFlight(true);
    api
      .get<T>(path, JSON.parse(serialized) as Query, controller.signal)
      .then((payload) => {
        if (!controller.signal.aborted) setLoaded({ key, data: payload, error: null });
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        const error = caught instanceof ApiError ? caught : new ApiError(0, String(caught), caught);
        // a failed poll keeps the data it had: the error says it is stale
        setLoaded((previous) => ({ key, data: previous.key === key ? previous.data : null, error }));
      })
      .finally(() => {
        if (controller.signal.aborted) return;
        setInFlight(false);
        if (refreshMs) timer = setTimeout(poll, refreshMs);
      });
    return () => {
      controller.abort();
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", shown);
    };
  }, [path, serialized, key, tick, refreshMs]);

  const reload = useCallback(() => setTick((value) => value + 1), []);

  const current = key !== null && loaded.key === key;
  return {
    data: current ? loaded.data : null,
    error: current ? loaded.error : null,
    loading: key !== null && (!current || inFlight),
    reload,
  };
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
