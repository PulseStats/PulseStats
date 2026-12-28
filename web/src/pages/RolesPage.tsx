/**
 * Roles and their permissions.
 *
 * The checkbox grid is built from the API's own catalog (`GET /api/roles/permissions`), so a permission added to
 * the daemon shows up here without touching the panel. A group header toggles the group wildcard (`servers.*`),
 * which is how a role says "everything about servers, including what we add later". A permission is on when the
 * API would grant it: by its name or by the wildcard of its own prefix, which is not always its group's.
 *
 * The Administrator role is shown read-only: the API refuses to take `*` away from it, because that is the one
 * change that could lock everyone out of the panel.
 */
import { useState, type FormEvent } from "react";

import { api } from "../api/client";
import type { PermissionCatalog, Role } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { IconPlus } from "../components/icons";
import { Badge, Can, Card, ErrorBox, Modal, Spinner, errorText, useConfirm, useToast } from "../components/ui";

const EMPTY_DRAFT = { name: "", description: "", permissions: ["panel.view"] };

/** Whether a role's list gives a permission through a wildcard: its own prefix's, as the API reads it. */
function byWildcard(granted: string[], permission: string): boolean {
  return granted.includes("*") || granted.includes(`${permission.split(".", 1)[0]}.*`);
}

export default function RolesPage() {
  const { refresh } = useAuth();
  const roles = useApi<{ items: Role[] }>("/api/roles");
  const catalog = useApi<PermissionCatalog>("/api/roles/permissions");
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [draft, setDraft] = useState<{ name: string; description: string; permissions: string[] }>(EMPTY_DRAFT);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const current = typeof selected === "number" ? (roles.data?.items ?? []).find((role) => role.id === selected) : null;

  // the draft is filled when an edit starts (an event), not synchronised from render: a reload of the list while
  // editing must not wipe what was ticked
  function startEdit(role: Role) {
    setError(null);
    setSelected(role.id);
    setDraft({ name: role.name, description: role.description ?? "", permissions: [...role.permissions] });
  }

  function startNew() {
    setError(null);
    setSelected("new");
    setDraft(EMPTY_DRAFT);
  }

  function toggle(permission: string) {
    setDraft((previous) => ({
      ...previous,
      permissions: previous.permissions.includes(permission)
        ? previous.permissions.filter((item) => item !== permission)
        : [...previous.permissions, permission],
    }));
  }

  // "Everything" in a group: its wildcard, and by name what the group shows under another prefix (roles.* and
  // audit.view among the users), which that wildcard does not give
  function toggleGroup(everything: string[], on: boolean) {
    setDraft((previous) => ({
      ...previous,
      permissions: [
        ...previous.permissions.filter((item) => !everything.includes(item)),
        ...(on ? everything : []),
      ],
    }));
  }

  async function save(event?: FormEvent) {
    event?.preventDefault();
    setError(null);
    setBusy(true);
    try {
      if (selected === "new") {
        await api.post("/api/roles", draft);
        toast.success(`Role "${draft.name}" created`, `${draft.permissions.length} permission(s).`);
      } else if (current) {
        await api.patch(`/api/roles/${current.id}`, {
          name: current.is_system ? undefined : draft.name,
          description: draft.description,
          permissions: draft.permissions,
        });
        toast.success(`Role "${draft.name}" saved`, "Its users have the new permissions now.");
      }
      setSelected(null);
      roles.reload();
      await refresh();        // our own permissions may have just changed
    } catch (caught) {
      setError(errorText(caught));       // stays in the dialog, beside what can be fixed
    } finally {
      setBusy(false);
    }
  }

  async function remove(role: Role) {
    const confirmed = await confirm({
      title: `Delete the role "${role.name}"?`,
      body: "The role and its permission list are deleted. The API refuses while users still have it.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/roles/${role.id}`);
      toast.success(`Role "${role.name}" deleted`);
      roles.reload();
    } catch (caught) {
      toast.failure(`Could not delete "${role.name}"`, caught);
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
          <button type="button" className="button" onClick={startNew}>
            <IconPlus /> New role
          </button>
        </Can>
      </header>

      {confirmDialog}

      <div className="grid wide">
        {(roles.data?.items ?? []).map((role) => (
          <Card
            key={role.id}
            title={
              <span className="row">
                {role.name} {role.is_system && <Badge tone="info">built-in</Badge>}
              </span>
            }
            action={
              <Can permission="roles.manage">
                <div className="row">
                  <button type="button" className="button ghost small" onClick={() => startEdit(role)}>
                    Edit
                  </button>
                  {!role.is_system && (
                    <button type="button" className="button danger small" onClick={() => remove(role)}>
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

      <Modal
        open={selected !== null}
        title={selected === "new" ? "New role" : `Edit ${current?.name ?? "the role"}`}
        onClose={() => setSelected(null)}
        wide
      >
        <form onSubmit={save} className="form-dialog">
          {editingAdministrator && (
            <div className="notice warn">
              The administrator role always keeps <code>*</code>. Create another role instead of narrowing this one.
            </div>
          )}
          <section className="form-section">
            <header>
              <h3>The role</h3>
              <p className="muted">What it is called, and what it is for - users see it beside their name.</p>
            </header>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="role-name">Name</label>
                <input
                  id="role-name"
                  className="input"
                  required
                  value={draft.name}
                  disabled={Boolean(current?.is_system)}
                  onChange={(event) => setDraft({ ...draft, name: event.target.value })}
                />
                {current?.is_system && <span className="hint">A built-in role keeps its name.</span>}
              </div>
              <div className="field">
                <label htmlFor="role-description">Description</label>
                <input
                  id="role-description"
                  className="input"
                  placeholder="Moderators: can see the logs and hide players"
                  value={draft.description}
                  onChange={(event) => setDraft({ ...draft, description: event.target.value })}
                />
              </div>
            </div>
          </section>

          <section className="form-section">
            <header>
              <h3>What it may do</h3>
              <p className="muted">
                "Everything" in a group also gives what is added to that group later (<code>servers.*</code>).
              </p>
            </header>
            {catalog.loading && !catalog.data ? (
              <Spinner />
            ) : (
              <div className="perm-groups">
                {Object.entries(groups).map(([group, definition]) => {
                  const wildcard = `${group}.*`;
                  const entries = Object.entries(definition.permissions);
                  const everything = [
                    wildcard,
                    ...entries.map(([permission]) => permission).filter((permission) => !byWildcard([wildcard], permission)),
                  ];
                  const has = (permission: string) =>
                    byWildcard(draft.permissions, permission) || draft.permissions.includes(permission);
                  const wholeGroup = everything.every(has);
                  const on = entries.filter(([permission]) => has(permission)).length;
                  return (
                    <fieldset key={group} className={`perm-group${on > 0 ? " some" : ""}${wholeGroup ? " all" : ""}`}>
                      <legend className="perm-group-head">
                        <span className="perm-group-name">{definition.label}</span>
                        <span className="muted perm-group-count">
                          {on}/{entries.length}
                        </span>
                        <label className="toggle-label">
                          <input
                            type="checkbox"
                            className="toggle"
                            checked={wholeGroup}
                            disabled={editingAdministrator}
                            onChange={() => toggleGroup(everything, !wholeGroup)}
                          />
                          Everything
                        </label>
                      </legend>
                      {entries.map(([permission, description]) => (
                        <label className="perm-row" key={permission}>
                          <input
                            type="checkbox"
                            className="toggle"
                            checked={has(permission)}
                            disabled={wholeGroup || byWildcard(draft.permissions, permission) || editingAdministrator}
                            onChange={() => toggle(permission)}
                          />
                          <span>
                            <span className="perm-row-text">{description}</span>
                            <code className="muted">{permission}</code>
                          </span>
                        </label>
                      ))}
                    </fieldset>
                  );
                })}
              </div>
            )}
          </section>

          {error && (
            <div className="state error" role="alert">
              <span>{error}</span>
            </div>
          )}
          <div className="modal-foot form-dialog-foot">
            <span className="muted form-dialog-summary">
              {draft.permissions.includes("*") ? "Every permission" : `${draft.permissions.length} permission(s) chosen`}
            </span>
            <button type="button" className="button ghost" onClick={() => setSelected(null)}>
              Cancel
            </button>
            <button type="submit" className="button" disabled={!draft.name || editingAdministrator || busy}>
              {busy ? "Saving…" : selected === "new" ? "Create the role" : "Save"}
            </button>
          </div>
        </form>
      </Modal>
    </>
  );
}
