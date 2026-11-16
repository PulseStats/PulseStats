/**
 * Panel users: who can sign in, and with which role.
 *
 * The API refuses what would lock everyone out (deleting or demoting the last active administrator, disabling
 * your own account), so this page can offer the actions plainly and show the reason when one is refused.
 */
import { useState, type FormEvent } from "react";

import { api } from "../api/client";
import type { Role, User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Modal, Spinner, Table, errorText, formatAgo, formatDate, useConfirm } from "../components/ui";

const MIN_PASSWORD = 8;

export default function UsersPage() {
  const { me, refresh } = useAuth();
  const users = useApi<{ items: User[] }>("/api/users");
  const roles = useApi<{ items: Role[] }>("/api/roles");
  const [message, setMessage] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", password: "", role: "", display_name: "", email: "" });
  const [roleDrafts, setRoleDrafts] = useState<Record<number, string>>({});
  const [passwordFor, setPasswordFor] = useState<User | null>(null);
  const [confirmDialog, confirm] = useConfirm();

  const roleList = roles.data?.items ?? [];
  const roleNames = roleList.map((role) => role.name);
  const isAdministrator = (name: string) =>
    name === "Administrator" || Boolean(roleList.find((role) => role.name === name)?.permissions.includes("*"));

  async function create(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    try {
      await api.post("/api/users", {
        username: form.username,
        password: form.password,
        role: form.role,
        display_name: form.display_name || form.username,
        email: form.email || null,
      });
      setForm({ username: "", password: "", role: form.role, display_name: "", email: "" });
      setMessage("User created.");
      users.reload();
    } catch (caught) {
      setMessage(errorText(caught));
    }
  }

  /** Throws the API's error: the caller decides what success means and says it only then. */
  async function patch(user: User, body: Record<string, unknown>): Promise<void> {
    await api.patch(`/api/users/${user.id}`, body);
    users.reload();
  }

  /** Run a write, report its error on the page, and tell the caller whether it worked. */
  async function attempt(action: () => Promise<void>, success: string): Promise<boolean> {
    setMessage(null);
    try {
      await action();
      setMessage(success);
      return true;
    } catch (caught) {
      setMessage(errorText(caught));
      return false;
    }
  }

  async function saveRole(user: User) {
    const role = roleDrafts[user.id];
    if (!role || role === user.role) return;
    const self = user.id === me?.id;
    if (self || isAdministrator(user.role) || isAdministrator(role)) {
      const reasons = [
        self && "This is your own account: your permissions change as soon as you save, and you may lose access to this page.",
        isAdministrator(user.role) && `${user.username} loses the Administrator role (every permission).`,
        isAdministrator(role) && `${user.username} gets the Administrator role: every permission, including managing users and roles.`,
      ].filter(Boolean) as string[];
      const confirmed = await confirm({
        title: `Change the role of ${user.username}?`,
        body: (
          <>
            <p>
              <strong>{user.role}</strong> → <strong>{role}</strong>
            </p>
            <ul>
              {reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </>
        ),
        confirmLabel: "Change the role",
        danger: true,
      });
      if (!confirmed) return;
    }
    const ok = await attempt(() => patch(user, { role }), `${user.username} is now ${role}.`);
    if (ok) {
      setRoleDrafts(({ [user.id]: _saved, ...others }) => others);
      if (self) await refresh();          // our own permissions just changed
    }
  }

  async function toggleActive(user: User) {
    if (user.is_active) {
      const confirmed = await confirm({
        title: `Disable ${user.username}?`,
        body: "They can no longer sign in, and their open sessions end now.",
        confirmLabel: "Disable",
        danger: true,
      });
      if (!confirmed) return;
    }
    await attempt(
      () => patch(user, { is_active: !user.is_active }),
      user.is_active ? `${user.username} is disabled.` : `${user.username} is enabled.`,
    );
  }

  async function remove(user: User) {
    const confirmed = await confirm({
      title: `Delete ${user.username}?`,
      body: "The panel user is deleted and their sessions end immediately. The audit log keeps their history.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    await attempt(async () => {
      await api.delete(`/api/users/${user.id}`);
      users.reload();
    }, `${user.username} was deleted.`);
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Panel users</h1>
          <p className="muted">{(users.data?.items ?? []).length} account(s). Permissions come from the role.</p>
        </div>
      </header>

      {message && (
        <div className="notice" role="status">
          {message}
        </div>
      )}
      {confirmDialog}
      <PasswordDialog
        user={passwordFor}
        onClose={() => setPasswordFor(null)}
        onSave={async (user, password) => {
          await patch(user, { password });
          setPasswordFor(null);
          setMessage(`Password of ${user.username} changed. Their sessions ended.`);
        }}
      />

      <Card title="Users">
        {users.error ? (
          <ErrorBox error={users.error} onRetry={users.reload} />
        ) : users.loading && !users.data ? (
          <Spinner />
        ) : (
          <Table head={["User", "Role", "Last login", "Created", "State", ""]} empty={(users.data?.items ?? []).length === 0}>
            {(users.data?.items ?? []).map((user) => (
              <tr key={user.id}>
                <td>
                  <strong>{user.display_name}</strong>
                  <div className="muted">
                    {user.username}
                    {user.email ? ` · ${user.email}` : ""}
                    {user.id === me?.id ? " · you" : ""}
                  </div>
                </td>
                <td>
                  <Can permission="users.manage" fallback={<span>{user.role}</span>}>
                    <div className="row nowrap">
                      <select
                        className="input input-narrow"
                        aria-label={`Role of ${user.username}`}
                        value={roleDrafts[user.id] ?? user.role}
                        onChange={(event) => setRoleDrafts({ ...roleDrafts, [user.id]: event.target.value })}
                      >
                        {roleNames.map((name) => (
                          <option key={name} value={name}>
                            {name}
                          </option>
                        ))}
                      </select>
                      {roleDrafts[user.id] !== undefined && roleDrafts[user.id] !== user.role && (
                        <button type="button" className="button small" onClick={() => saveRole(user)}>
                          Save
                        </button>
                      )}
                    </div>
                  </Can>
                </td>
                <td className="muted">{formatAgo(user.last_login_at)}</td>
                <td className="muted">{formatDate(user.created_at, false)}</td>
                <td>{user.is_active ? <Badge tone="online">active</Badge> : <Badge tone="warn">disabled</Badge>}</td>
                <td>
                  <Can permission="users.manage">
                    <div className="row">
                      <button type="button" className="button ghost small" onClick={() => setPasswordFor(user)}>
                        Password
                      </button>
                      <button type="button" className="button ghost small" onClick={() => toggleActive(user)}>
                        {user.is_active ? "Disable" : "Enable"}
                      </button>
                      <button type="button" className="button danger small" onClick={() => remove(user)}>
                        Delete
                      </button>
                    </div>
                  </Can>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Card>

      <Can permission="users.manage">
        <Card title="New user">
          <form onSubmit={create}>
            <div className="grid">
              <div className="field">
                <label htmlFor="new-username">Username</label>
                <input
                  id="new-username"
                  className="input"
                  required
                  value={form.username}
                  onChange={(event) => setForm({ ...form, username: event.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="new-password">Password (at least {MIN_PASSWORD} characters)</label>
                <input
                  id="new-password"
                  className="input"
                  type="password"
                  minLength={MIN_PASSWORD}
                  required
                  value={form.password}
                  onChange={(event) => setForm({ ...form, password: event.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="new-role">Role</label>
                <select
                  id="new-role"
                  className="input"
                  value={form.role}
                  onChange={(event) => setForm({ ...form, role: event.target.value })}
                >
                  <option value="">Pick a role…</option>
                  {roleNames.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="new-display">Display name (optional)</label>
                <input
                  id="new-display"
                  className="input"
                  value={form.display_name}
                  onChange={(event) => setForm({ ...form, display_name: event.target.value })}
                />
              </div>
              <div className="field">
                <label htmlFor="new-email">Email (optional)</label>
                <input
                  id="new-email"
                  className="input"
                  type="email"
                  value={form.email}
                  onChange={(event) => setForm({ ...form, email: event.target.value })}
                />
              </div>
            </div>
            <button className="button" type="submit" disabled={!form.username || form.password.length < MIN_PASSWORD || !form.role}>
              Create user
            </button>
          </form>
        </Card>
      </Can>
    </>
  );
}

/** Set a new password: typed twice, hidden, at least MIN_PASSWORD characters; the API's refusal stays in the dialog. */
function PasswordDialog({
  user,
  onClose,
  onSave,
}: {
  user: User | null;
  onClose: () => void;
  onSave: (user: User, password: string) => Promise<void>;
}) {
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const tooShort = password.length > 0 && password.length < MIN_PASSWORD;
  const mismatch = again.length > 0 && again !== password;
  const valid = password.length >= MIN_PASSWORD && again === password;

  function close() {
    setPassword("");
    setAgain("");
    setError(null);
    onClose();
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!user || !valid) return;
    setBusy(true);
    setError(null);
    try {
      await onSave(user, password);
      setPassword("");
      setAgain("");
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={user !== null} title={`New password for ${user?.username ?? ""}`} onClose={close}>
      <form onSubmit={submit}>
        <p className="muted">Their open sessions end when the password changes.</p>
        <div className="field">
          <label htmlFor="reset-password">New password (at least {MIN_PASSWORD} characters)</label>
          <input
            id="reset-password"
            className="input"
            type="password"
            autoComplete="new-password"
            minLength={MIN_PASSWORD}
            required
            aria-invalid={tooShort}
            aria-describedby={tooShort ? "reset-password-error" : undefined}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {tooShort && (
            <span id="reset-password-error" className="field-error">
              At least {MIN_PASSWORD} characters.
            </span>
          )}
        </div>
        <div className="field">
          <label htmlFor="reset-password-again">Type it again</label>
          <input
            id="reset-password-again"
            className="input"
            type="password"
            autoComplete="new-password"
            required
            aria-invalid={mismatch}
            aria-describedby={mismatch ? "reset-password-again-error" : undefined}
            value={again}
            onChange={(event) => setAgain(event.target.value)}
          />
          {mismatch && (
            <span id="reset-password-again-error" className="field-error">
              The two passwords differ.
            </span>
          )}
        </div>
        {error && (
          <div className="state error" role="alert">
            <span>{error}</span>
          </div>
        )}
        <div className="modal-foot">
          <button type="button" className="button ghost" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="button" disabled={!valid || busy}>
            {busy ? "Saving…" : "Change the password"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
