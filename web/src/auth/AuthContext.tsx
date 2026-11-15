/**
 * Who is signed in, and what they may do.
 *
 * `GET /api/auth/me` is the single source of truth, for visitors too: when nobody is signed in it answers with the
 * anonymous role (`WebAPI.AnonymousRole`), so the public pages get their permissions the same way the panel does.
 * `can("servers.manage")` is what every component asks — never "is this user an administrator".
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, ApiError } from "../api/client";
import type { Me } from "../api/types";

interface AuthValue {
  me: Me | null;
  loading: boolean;
  error: string | null;
  signedIn: boolean;
  can: (permission: string) => boolean;
  canAny: (...permissions: string[]) => boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setMe(await api.get<Me>("/api/auth/me"));
      setError(null);
    } catch (caught) {
      setMe(null);
      setError(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const login = useCallback(
    async (username: string, password: string) => {
      const response = await api.post<{ user: Me }>("/api/auth/login", { username, password });
      setMe(response.user);
      setError(null);
    },
    [],
  );

  const logout = useCallback(async () => {
    try {
      await api.post("/api/auth/logout");
    } finally {
      await refresh();          // back to the anonymous role, whatever that grants
    }
  }, [refresh]);

  const value = useMemo<AuthValue>(() => {
    const granted = new Set(me?.permissions ?? []);
    const can = (permission: string) => granted.has(permission);
    return {
      me,
      loading,
      error,
      signedIn: Boolean(me?.authenticated),
      can,
      canAny: (...permissions: string[]) => permissions.some(can),
      login,
      logout,
      refresh,
    };
  }, [me, loading, error, login, logout, refresh]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (value === null) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
