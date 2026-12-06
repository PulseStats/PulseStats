/**
 * Signing in. Nothing here is a secret: the public pages work without a login, this is the door to the panel.
 * The password is sent once and exchanged for a session cookie (the API never sends it back).
 *
 * The form and nothing else. There used to be a note under it about how the first administrator is created and
 * where its password is printed, which is setup documentation (it is in the README) addressed to the one person
 * who has a shell on the machine, on the one page every visitor who clicks "sign in" sees (#224).
 *
 * `?next=/servers/css1/config` brings the user back where they were. Only a path on this site is followed (it
 * starts with one "/"), so a crafted link cannot send someone elsewhere after they typed their password.
 */
import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { DEFAULT_ICON } from "../site/SiteContext";
import { Card } from "../components/ui";

/** A same-origin relative path, or null: "//evil.example" and "/\\evil.example" are other hosts to a browser. */
function safeNext(value: string | null): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
  if (value.startsWith("/login")) return null;
  return value;
}

export default function LoginPage() {
  const { login, signedIn } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
      navigate(next ?? "/", { replace: true });
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <div className="login-box">
        <div className="login-brand">
          <img className="mark-image" src={DEFAULT_ICON} alt="" />
          <strong style={{ fontSize: "1.15rem" }}>PulseStats</strong>
        </div>
        <Card title="Sign in">
          {signedIn && <div className="notice">You are already signed in. Signing in again replaces the session.</div>}
          <form onSubmit={submit}>
            <div className="field">
              <label htmlFor="username">Username</label>
              <input
                id="username"
                className="input"
                autoComplete="username"
                autoFocus
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="password">Password</label>
              <input
                id="password"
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
            <button className="button" type="submit" disabled={busy || !username || !password}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </Card>
      </div>
    </div>
  );
}
