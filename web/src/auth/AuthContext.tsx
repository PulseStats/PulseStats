/**
 * Who is signed in, and what they may do.
 *
 * `GET /api/auth/me` is the single source of truth, for visitors too: when nobody is signed in it answers with the
 * anonymous role (`WebAPI.AnonymousRole`), so the public pages get their permissions the same way the panel does.
 * `can("servers.manage")` is what every component asks — never "is this user an administrator".
 *
 * It is read again when the window gets the focus and whenever a request comes back 401 (`UNAUTHORIZED_EVENT`):
 * a session that ended elsewhere (expired, signed out in another tab, account disabled) is noticed, and the panel
 * says so instead of quietly showing the visitor's view. `generation` changes whenever the identity or its
 * permissions change; `useApi` puts it in its key, so every page reloads what it shows for the new identity.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { api, ApiError, UNAUTHORIZED_EVENT } from "../api/client";
import type { Me } from "../api/types";

interface AuthValue {
  me: Me | null;
  /** True until the first `/api/auth/me` answered (or failed). */
  loading: boolean;
  error: string | null;
  signedIn: boolean;
  /** The session ended while the panel was open (it was signed in, `/me` now answers anonymous). */
  sessionExpired: boolean;
  /** Bumped when the identity or its permissions change: data loaded before is not valid any more. */
  generation: number;
  can: (permission: string) => boolean;
  canAny: (...permissions: string[]) => boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  dismissSessionExpired: () => void;
}

const AuthContext = createContext<AuthValue | null>(null);

/** What makes two `/me` answers "the same person with the same rights". */
function identity(me: Me | null): string {
  if (!me) return "";
  return [me.authenticated, me.id, me.role, [...me.permissions].sort().join(",")].join("|");
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [generation, setGeneration] = useState(0);
  const current = useRef<Me | null>(null);
  const pending = useRef<Promise<void> | null>(null);
  // counts the sign-ins and sign-outs: a /me asked before one of them answers for whoever it was then
  const changes = useRef(0);

  const apply = useCallback((next: Me, expected = false) => {
    const previous = current.current;
    current.current = next;
    setMe(next);
    setError(null);
    if (previous && identity(previous) !== identity(next)) setGeneration((value) => value + 1);
    if (next.authenticated) setSessionExpired(false);
    else if (previous?.authenticated && !expected) setSessionExpired(true);
  }, []);

  const refresh = useCallback((): Promise<void> => {
    // several 401s at once (a page with three requests) need one /me, not three
    if (pending.current) return pending.current;
    const asked = changes.current;
    const run = (async () => {
      try {
        const answer = await api.get<Me>("/api/auth/me");
        if (asked === changes.current) apply(answer);
      } catch (caught) {
        // keep what we had: a daemon restarting for a few seconds is no reason to show the visitor's view
        if (asked === changes.current) setError(caught instanceof ApiError ? caught.message : String(caught));
      } finally {
        setLoading(false);
        if (asked === changes.current) pending.current = null;
      }
    })();
    pending.current = run;
    return run;
  }, [apply]);

  useEffect(() => {
    void refresh();
    const onUnauthorized = () => void refresh();
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener("focus", onUnauthorized);
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener("focus", onUnauthorized);
    };
  }, [refresh]);

  const login = useCallback(
    async (username: string, password: string) => {
      const response = await api.post<{ user: Me }>("/api/auth/login", { username, password });
      changes.current += 1;
      pending.current = null;
      apply(response.user);
    },
    [apply],
  );

  const logout = useCallback(async () => {
    try {
      await api.post("/api/auth/logout");
    } finally {
      changes.current += 1;
      pending.current = null;
      // back to the anonymous role, whatever that grants; signing out on purpose is not an "expired" session
      try {
        apply(await api.get<Me>("/api/auth/me"), true);
      } catch (caught) {
        setError(caught instanceof ApiError ? caught.message : String(caught));
      }
      setGeneration((value) => value + 1);
    }
  }, [apply]);

  const dismissSessionExpired = useCallback(() => setSessionExpired(false), []);

  const value = useMemo<AuthValue>(() => {
    const granted = new Set(me?.permissions ?? []);
    const can = (permission: string) => granted.has(permission);
    return {
      me,
      loading,
      error,
      signedIn: Boolean(me?.authenticated),
      sessionExpired,
      generation,
      can,
      canAny: (...permissions: string[]) => permissions.some(can),
      login,
      logout,
      refresh,
      dismissSessionExpired,
    };
  }, [me, loading, error, sessionExpired, generation, login, logout, refresh, dismissSessionExpired]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (value === null) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
