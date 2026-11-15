/**
 * Signing in. Nothing here is a secret: the public pages work without a login, this is the door to the panel.
 * The password is sent once and exchanged for a session cookie (the API never sends it back).
 */
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Card } from "../components/ui";

export default function LoginPage() {
  const { login, signedIn } = useAuth();
  const navigate = useNavigate();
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
      navigate("/");
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <Card title="Sign in to PulseStats">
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
        <p className="muted" style={{ marginBottom: 0 }}>
          The first administrator is created when the daemon starts for the first time; its password is in the
          daemon's log (or comes from <code>PULSESTATS_WEB_ADMIN_PASSWORD</code>).
        </p>
      </Card>
    </div>
  );
}
