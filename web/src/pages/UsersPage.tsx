/**
 * Panel users: who can sign in, and with which role.
 *
 * The API refuses what would lock everyone out (deleting or demoting the last active administrator, disabling
 * your own account), so this page can offer the actions plainly and show the reason when one is refused.
 */
import { useState, type FormEvent } from "react";

import { ApiError, api } from "../api/client";
import type { Role, User } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner, Table, formatAgo, formatDate } from "../components/ui";

export default function UsersPage() {
  const { me } = useAuth();
  const users = useApi<{ items: User[] }>("/api/users");
  const roles = useApi<{ items: Role[] }>("/api/roles");
  const [message, setMessage] = useState<string | null>(null);
  const [form, setForm] = useState({ username: "", password: "", role: "", display_name: "", email: "" });

  const roleNames = (roles.data?.items ?? []).map((role) => role.name);

  async function create(event: FormEvent) {
    event.preventDefault();
    setMessage(null);
    try {
      await api.post("/api/users", {
        username: form.username,
        password: form.password,
        role: form.role || roleNames[roleNames.length - 1],
        display_name: form.display_name || form.username,
        email: form.email || null,
      });
      setForm({ username: "", password: "", role: form.role, display_name: "", email: "" });
      setMessage("User created.");
      users.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function patch(user: User, body: Record<string, unknown>, confirmation?: string) {
    if (confirmation && !window.confirm(confirmation)) return;
    setMessage(null);
    try {
      await api.patch(`/api/users/${user.id}`, body);
      users.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function remove(user: User) {
    if (!window.confirm(`Delete the panel user "${user.username}"? Their sessions end immediately.`)) return;
    setMessage(null);
    try {
      await api.delete(`/api/users/${user.id}`);
      users.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function resetPassword(user: User) {
    const password = window.prompt(`New password for "${user.username}" (at least 8 characters). Their sessions end.`);
    if (!password) return;
    await patch(user, { password });
    setMessage(`Password of ${user.username} changed.`);
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Panel users</h1>
          <p className="muted">{(users.data?.items ?? []).length} account(s). Permissions come from the role.</p>
        </div>
      </header>

      {message && <div className="notice">{message}</div>}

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
                  <Can
                    permission="users.manage"
                    fallback={<span>{user.role}</span>}
                  >
                    <select
                      className="input"
                      style={{ maxWidth: 170 }}
                      value={user.role}
                      onChange={(event) => patch(user, { role: event.target.value })}
                    >
                      {roleNames.map((name) => (
                        <option key={name} value={name}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </Can>
                </td>
                <td className="muted">{formatAgo(user.last_login_at)}</td>
                <td className="muted">{formatDate(user.created_at, false)}</td>
                <td>{user.is_active ? <Badge tone="online">active</Badge> : <Badge tone="warn">disabled</Badge>}</td>
                <td>
                  <Can permission="users.manage">
                    <div className="row">
                      <button className="button ghost small" onClick={() => resetPassword(user)}>
                        Password
                      </button>
                      <button
                        className="button ghost small"
                        onClick={() =>
                          patch(
                            user,
                            { is_active: !user.is_active },
                            user.is_active ? `Disable "${user.username}"? Their sessions end.` : undefined,
                          )
                        }
                      >
                        {user.is_active ? "Disable" : "Enable"}
                      </button>
                      <button className="button danger small" onClick={() => remove(user)}>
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
                <label htmlFor="new-password">Password (at least 8 characters)</label>
                <input
                  id="new-password"
                  className="input"
                  type="password"
                  minLength={8}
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
            <button className="button" type="submit" disabled={!form.username || form.password.length < 8 || !form.role}>
              Create user
            </button>
          </form>
        </Card>
      </Can>
    </>
  );
}
