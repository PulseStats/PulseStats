/**
 * The one place that talks to the web API.
 *
 * * Requests always send the session cookie (`credentials: "include"`), which is what the API sets on login.
 * * An error response is turned into an `ApiError` carrying the status and the API's own `detail` message, so a
 *   page can tell "you are not signed in" (401) from "your role may not do this" (403) and show the real reason.
 * * A 401 from anything but `/api/auth/*` also fires `UNAUTHORIZED_EVENT` on `window`: the session may have
 *   expired, and `AuthContext` re-reads `/api/auth/me` to find out (and offers to sign in again).
 * * Every request carries `X-Requested-With: PulseStats`. The API requires it on writes: a cross-site form or
 *   `<img>` cannot set a custom header, so it is the panel's CSRF protection on top of the SameSite cookie.
 * * `VITE_API_BASE` is only needed when the panel is served from another origin than the API; in development the
 *   Vite proxy makes `/api` local (see vite.config.ts).
 */

const BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

/** Fired on `window` when the API answers 401 to a request that was not about signing in. */
export const UNAUTHORIZED_EVENT = "pulsestats:unauthorized";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }

  /** Not signed in (or the session expired). */
  get isUnauthorized() {
    return this.status === 401;
  }

  /** Signed in, but the role is missing a permission. */
  get isForbidden() {
    return this.status === 403;
  }

  get isNotFound() {
    return this.status === 404;
  }
}

/** A list is the parameter repeated: `?info_filter=a&info_filter=b`. */
export type Query = Record<string, string | number | boolean | string[] | null | undefined>;

function url(path: string, query?: Query): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (Array.isArray(value)) value.forEach((one) => search.append(key, one));
    else if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const queryString = search.toString();
  return `${BASE}${path}${queryString ? `?${queryString}` : ""}`;
}

interface RequestOptions {
  query?: Query;
  body?: unknown;
  /** Aborting it rejects with the fetch's own `AbortError` (not an `ApiError`): the caller asked for it. */
  signal?: AbortSignal;
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "PulseStats" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(url(path, options.query), {
      method,
      credentials: "include",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (cause) {
    if (options.signal?.aborted) throw cause;
    throw new ApiError(0, "The API is not reachable. Is the daemon running?", cause);
  }

  if (response.status === 401 && !path.startsWith("/api/auth/")) {
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT, { detail: { method, path } }));
  }

  if (response.status === 204) return undefined as T;
  const text = await response.text();
  let payload: unknown = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = text;
  }

  if (!response.ok) {
    const detail = (payload as { detail?: unknown })?.detail;
    throw new ApiError(response.status, messageOf(detail) ?? `${method} ${path} failed (${response.status})`, detail);
  }
  return payload as T;
}

/** FastAPI sends a string for our own errors and a list of field errors for a body that does not validate. */
function messageOf(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        const entry = item as { loc?: unknown[]; msg?: string };
        const field = Array.isArray(entry.loc) ? entry.loc.slice(1).join(".") : "";
        return field ? `${field}: ${entry.msg}` : entry.msg;
      })
      .filter(Boolean);
    if (parts.length) return parts.join("; ");
  }
  return undefined;
}

export const api = {
  get: <T>(path: string, query?: Query, signal?: AbortSignal) => request<T>("GET", path, { query, signal }),
  post: <T>(path: string, body?: unknown, query?: Query) => request<T>("POST", path, { body, query }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body }),
  put: <T>(path: string, body?: unknown, query?: Query) => request<T>("PUT", path, { body, query }),
  // a query on a DELETE because some rows are identified by more than their path: an award definition's
  // `scope_target` is part of its UNIQUE key and "" is a real value, not a missing one
  delete: <T>(path: string, query?: Query) => request<T>("DELETE", path, { query }),
};

/** `/api/servers/css1/...` — the API accepts a short_name or an id as the reference. */
export const serverPath = (reference: string, suffix = "") => `/api/servers/${encodeURIComponent(reference)}${suffix}`;
