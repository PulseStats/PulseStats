/**
 * One entity of any type: every stat and info it has, its rank, and — with `entities.manage` — an editor.
 *
 * Editing sends the new values to `PATCH /api/servers/{ref}/entities/{type}/{name}`, which goes through the
 * daemon's own `edit_values`: limits are applied, the game server sees the new value immediately, and the write
 * lands with the next flush. A direct database edit would be overwritten by that same flush.
 */
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiError, api, serverPath } from "../api/client";
import type { EntityDetail } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Badge, Can, Card, Empty, ErrorBox, OnlineDot, Spinner, Table, formatDate, formatValue } from "../components/ui";

export default function EntityPage() {
  const { serverRef = "", code = "", targetName = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const path = serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`);
  const { data, error, loading, reload } = useApi<EntityDetail>(path);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  async function save() {
    setBusy(true);
    setMessage(null);
    const stats: Record<string, unknown> = {};
    for (const [key, raw] of Object.entries(edits)) {
      const definition = data!.stats.find((stat) => stat.stat_key === key);
      if (!definition || raw === "") continue;
      stats[key] =
        definition.type === "int" || definition.type === "float"
          ? Number(raw)
          : definition.type === "bool"
            ? raw === "true"
            : raw;
    }
    try {
      await api.patch(path, { stats, infos: {} });
      setEdits({});
      setMessage("Saved. The daemon writes it to the database with its next flush.");
      reload();
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!window.confirm(`Delete ${data!.name} and every value, session and award that belongs to it?`)) return;
    try {
      await api.delete(path);
      navigate(`/servers/${serverRef}/types/${code}`);
    } catch (caught) {
      setMessage(caught instanceof ApiError ? caught.message : String(caught));
    }
  }

  const editable = can("entities.manage");
  return (
    <>
      <header className="page-head">
        <div>
          <h1>{data.name}</h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/types/${code}`}>{data.type_display_name}</Link> ·{" "}
            <code>{data.target_name}</code>
            {data.cached ? " · in memory (live values)" : " · read from the database"}
            {data.type === "player" && (
              <>
                {" · "}
                <OnlineDot online={data.online} />
              </>
            )}
          </p>
        </div>
        <div className="row">
          {data.rank?.position && (
            <Badge tone="info">
              #{data.rank.position} by {data.rank.display_name}
            </Badge>
          )}
          <Can permission="entities.manage">
            <button className="button danger small" onClick={remove}>
              Delete
            </button>
          </Can>
        </div>
      </header>

      {message && <div className="notice">{message}</div>}

      <Card
        title="Stats"
        action={
          editable && Object.keys(edits).length > 0 ? (
            <button className="button small" onClick={save} disabled={busy}>
              {busy ? "Saving…" : `Save ${Object.keys(edits).length} change(s)`}
            </button>
          ) : null
        }
      >
        <Table
          head={["Stat", "Value", "Changed", ...(editable ? ["New value"] : [])]}
          empty={data.stats.length === 0}
        >
          {data.stats.map((stat) => (
            <tr key={stat.stat_key}>
              <td>
                {stat.display_name} <span className="muted">({stat.stat_key})</span>
                {stat.is_derived && <Badge tone="warn">derived</Badge>}
                {stat.is_main && <Badge tone="info">main</Badge>}
              </td>
              <td className="numeric">{formatValue(stat.value)}</td>
              <td className="muted">{stat.updated_at ? formatDate(stat.updated_at) : "—"}</td>
              {editable && (
                <td>
                  {stat.is_derived ? (
                    <span className="muted">computed</span>
                  ) : stat.type === "bool" ? (
                    <select
                      className="input"
                      value={edits[stat.stat_key] ?? ""}
                      onChange={(event) => setEdits({ ...edits, [stat.stat_key]: event.target.value })}
                    >
                      <option value="">—</option>
                      <option value="true">yes</option>
                      <option value="false">no</option>
                    </select>
                  ) : (
                    <input
                      className="input"
                      style={{ maxWidth: 140 }}
                      inputMode={stat.type === "string" ? "text" : "decimal"}
                      placeholder="—"
                      value={edits[stat.stat_key] ?? ""}
                      onChange={(event) => setEdits({ ...edits, [stat.stat_key]: event.target.value })}
                    />
                  )}
                </td>
              )}
            </tr>
          ))}
        </Table>
      </Card>

      <Card title="Infos">
        <Table head={["Info", "Type", "Value"]} empty={data.infos.length === 0}>
          {data.infos.map((info) => (
            <tr key={info.info_key}>
              <td>
                {info.display_name} <span className="muted">({info.info_key})</span>
              </td>
              <td className="muted">{info.type}</td>
              <td>{formatValue(info.value)}</td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
