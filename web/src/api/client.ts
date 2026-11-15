/**
 * The one place that talks to the web API.
 *
 * * Requests always send the session cookie (`credentials: "include"`), which is what the API sets on login.
 * * An error response is turned into an `ApiError` carrying the status and the API's own `detail` message, so a
 *   page can tell "you are not signed in" (401) from "your role may not do this" (403) and show the real reason.
 * * `VITE_API_BASE` is only needed when the panel is served from another origin than the API; in development the
 *   Vite proxy makes `/api` local (see vite.config.ts).
 */

const BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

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

export type Query = Record<string, string | number | boolean | null | undefined>;

function url(path: string, query?: Query): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const queryString = search.toString();
  return `${BASE}${path}${queryString ? `?${queryString}` : ""}`;
}

async function request<T>(method: string, path: string, options: { query?: Query; body?: unknown } = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url(path, options.query), {
      method,
      credentials: "include",
      headers: options.body === undefined ? {} : { "Content-Type": "application/json" },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch (cause) {
    throw new ApiError(0, "The API is not reachable. Is the daemon running?", cause);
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
  get: <T>(path: string, query?: Query) => request<T>("GET", path, { query }),
  post: <T>(path: string, body?: unknown, query?: Query) => request<T>("POST", path, { body, query }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body }),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, { body }),
  delete: <T>(path: string) => request<T>("DELETE", path),
};

/** `/api/servers/css1/...` — the API accepts a short_name or an id as the reference. */
export const serverPath = (reference: string, suffix = "") => `/api/servers/${encodeURIComponent(reference)}${suffix}`;
