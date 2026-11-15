/**
 * Roles and their permissions.
 *
 * The checkbox grid is built from the API's own catalog (`GET /api/roles/permissions`), so a permission added to
 * the daemon shows up here without touching the panel. A group header toggles the group wildcard (`servers.*`),
 * which is how a role says "everything about servers, including what we add later".
 *
 * The Administrator role is shown read-only: the API refuses to take `*` away from it, because that is the one
 * change that could lock everyone out of the panel.
 */
import { useEffect, useState } from "react";

import { ApiError, api } from "../api/client";
import type { PermissionCatalog, Role } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, ErrorBox, Spinner } from "../components/ui";

export default function RolesPage() {
  const { refresh } = useAuth();
  const roles = useApi<{ items: Role[] }>("/api/roles");
  const catalog = useApi<PermissionCatalog>("/api/roles/permissions");
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [draft, setDraft] = useState<{ name: string; description: string; permissions: string[] }>({
    name: "",
    description: "",
    permissions: ["panel.view"],
  });
  const [message, setMessage] = useState<string | null>(null);

  const current = typeof selected === "number" ? (roles.data?.items ?? []).find((role) => role.id === selected) : null;

  useEffect(() => {
    if (current) setDraft({ name: current.name, description: current.description ?? "", permissions: [...current.permissions] });
    if (selected === "new") setDraft({ name: "", description: "", permissions: ["panel.view"] });
  }, [selected, current?.id]);

  function toggle(permission: string) {
    setDraft((previous) => ({
      ...previous,
      permissions: previous.permissions.includes(permission)
        ? previous.permissions.filter((item) => item !== permission)
        : [...previous.permissions, permission],
    }));
  }

  async function save() {
    setMessage(null);
    try {
      if (selected === "new") {
        await api.post("/api/roles", draft);
        setMessage(`Role "${draft.name}" created.`);
      } else if (current) {
        await api.patch(`/api/roles/${current.id}`, {
          name: current.is_system ? undefined : draft.name,
          description: draft.description,
          permissions: draft.permissions,
        });
        setMessage(`Role "${draft.name}" saved.`);
      }
      setSelected(null);
      roles.reload();
      await refresh();        // our own permissions may have just changed
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  async function remove(role: Role) {
    if (!window.confirm(`Delete the role "${role.name}"?`)) return;
    setMessage(null);
    try {
      await api.delete(`/api/roles/${role.id}`);
      roles.reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  if (roles.error) return <ErrorBox error={roles.error} onRetry={roles.reload} />;
  if (roles.loading && !roles.data) return <Spinner />;

  const groups = catalog.data?.groups ?? {};
  const editingAdministrator = Boolean(current?.permissions.includes("*"));

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Roles</h1>
          <p className="muted">
            A role is a list of permissions. The role named by <code>WebAPI.AnonymousRole</code> is also what
            visitors who are not signed in may do.
          </p>
        </div>
        <Can permission="roles.manage">
          <button className="button" onClick={() => setSelected("new")}>
            New role
          </button>
        </Can>
      </header>

      {message && <div className="notice">{message}</div>}

      <div className="grid wide">
        {(roles.data?.items ?? []).map((role) => (
          <Card
            key={role.id}
            title={
              <span>
                {role.name} {role.is_system && <Badge tone="info">built-in</Badge>}
              </span>
            }
            action={
              <Can permission="roles.manage">
                <div className="row">
                  <button className="button ghost small" onClick={() => setSelected(role.id)}>
                    Edit
                  </button>
                  {!role.is_system && (
                    <button className="button danger small" onClick={() => remove(role)}>
                      Delete
                    </button>
                  )}
                </div>
              </Can>
            }
          >
            <p className="muted">{role.description || "No description."}</p>
            <p className="muted">
              {role.users_count ?? 0} user(s) · {role.permissions.includes("*") ? "every permission" : `${role.effective_permissions.length} permission(s)`}
            </p>
            <div className="row">
              {role.permissions.slice(0, 12).map((permission) => (
                <Badge key={permission}>{permission}</Badge>
              ))}
              {role.permissions.length > 12 && <Badge>+{role.permissions.length - 12}</Badge>}
            </div>
          </Card>
        ))}
      </div>

      {selected !== null && (
        <Card
          title={selected === "new" ? "New role" : `Edit ${current?.name}`}
          action={
            <div className="row">
              <button className="button ghost small" onClick={() => setSelected(null)}>
                Cancel
              </button>
              <button className="button small" onClick={save} disabled={!draft.name || editingAdministrator}>
                Save
              </button>
            </div>
          }
        >
          {editingAdministrator && (
            <div className="notice warn">
              The administrator role always keeps <code>*</code>. Create another role instead of narrowing this one.
            </div>
          )}
          <div className="grid">
            <div className="field">
              <label htmlFor="role-name">Name</label>
              <input
                id="role-name"
                className="input"
                value={draft.name}
                disabled={Boolean(current?.is_system)}
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="role-description">Description</label>
              <input
                id="role-description"
                className="input"
                value={draft.description}
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              />
            </div>
          </div>

          {catalog.loading && !catalog.data ? (
            <Spinner />
          ) : (
            Object.entries(groups).map(([group, definition]) => {
              const wildcard = `${group}.*`;
              const wholeGroup = draft.permissions.includes(wildcard);
              return (
                <div key={group}>
                  <h3>
                    {definition.label}{" "}
                    <label className="checkbox" style={{ display: "inline-flex", fontWeight: 400 }}>
                      <input
                        type="checkbox"
                        checked={wholeGroup}
                        disabled={editingAdministrator}
                        onChange={() => toggle(wildcard)}
                      />
                      <span className="muted">
                        everything in this group (<code>{wildcard}</code>)
                      </span>
                    </label>
                  </h3>
                  <div className="grid">
                    {Object.entries(definition.permissions).map(([permission, description]) => (
                      <label className="checkbox" key={permission}>
                        <input
                          type="checkbox"
                          checked={wholeGroup || draft.permissions.includes(permission)}
                          disabled={wholeGroup || editingAdministrator}
                          onChange={() => toggle(permission)}
                        />
                        <span>
                          <code>{permission}</code>
                          <div className="muted">{description}</div>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              );
            })
          )}
        </Card>
      )}
    </>
  );
}
