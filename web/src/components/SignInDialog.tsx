/**
 * Signing in, as a dialog over the page the visitor is on: the sidebar, the header and the page stay where they
 * were, and signing in only changes what they show (#224 for why it is the form and nothing else). Nothing here
 * is a secret: the public pages work without a login, this is the door to the panel. The password is sent once
 * and exchanged for a session cookie (the API never sends it back).
 *
 * Every "Sign in" opens it: the sidebar's, the header's, a page's "sign in to see this". `/login?next=<path>` -
 * a bookmark, a link from before it was a dialog - is a route that goes to `next` and opens it there
 * (SignInRoute), so the visitor lands on the page they wanted with the form over it.
 */
import { useEffect, useState, type FormEvent } from "react";
import { Navigate, useSearchParams } from "react-router-dom";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { DEFAULT_ICON } from "../site/SiteContext";
import { Modal, useToast } from "./ui";

/** A same-origin relative path, or null: "//evil.example" and "/\\evil.example" are other hosts to a browser. */
export function safeNext(value: string | null): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
  if (value.startsWith("/login")) return null;
  return value;
}

/** The location state that asks the layout to open the dialog on arrival. */
export const SIGN_IN_STATE = { signIn: true } as const;

/** `/login?next=...`: to the page it names (or the dashboard), with the dialog open on it. */
export function SignInRoute() {
  const [params] = useSearchParams();
  return <Navigate to={safeNext(params.get("next")) ?? "/"} replace state={SIGN_IN_STATE} />;
}

export default function SignInDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { login, signedIn } = useAuth();
  const toast = useToast();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // a fresh form each time it opens: the password of the last attempt is not kept around
  useEffect(() => {
    if (!open) return;
    setPassword("");
    setError(null);
  }, [open]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
      onClose();
      toast.success("Signed in");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={
        <span className="signin-title">
          <img className="mark-image" src={DEFAULT_ICON} alt="" />
          Sign in
        </span>
      }
    >
      <form className="signin-form" onSubmit={submit}>
        {signedIn && <div className="notice">You are already signed in. Signing in again replaces the session.</div>}
        <div className="field">
          <label htmlFor="signin-username">Username</label>
          <input
            id="signin-username"
            className="input"
            autoComplete="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="signin-password">Password</label>
          <input
            id="signin-password"
            className="input"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </div>
        {error && (
          <div className="state error" role="alert">
            <span>{error}</span>
          </div>
        )}
        <div className="row end">
          <button type="button" className="button ghost" onClick={onClose}>
            Cancel
          </button>
          <button className="button" type="submit" disabled={busy || !username || !password}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
