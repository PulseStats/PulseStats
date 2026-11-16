/**
 * One entity of any type: every stat and info it has, its picture, its rank, and — with `entities.manage` — an
 * editor.
 *
 * Editing sends the new values to `PATCH /api/servers/{ref}/entities/{type}/{name}`, which goes through the
 * daemon's own `edit_values`: limits are applied, the game server sees the new value immediately, and the write
 * lands with the next flush. A direct database edit would be overwritten by that same flush.
 *
 * Its name and image are the exception: they live in the entity's `data` column, which no flush ever writes, so
 * they are saved straight away.
 */
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityDetail, EntityHistory } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Chart, type ChartPoint } from "../components/Chart";
import { EntityMediaDialog } from "../components/SchemaForms";
import { IconEdit, IconImage, IconTrash } from "../components/icons";
import {
  Badge,
  Can,
  Card,
  Empty,
  ErrorBox,
  OnlineDot,
  Spinner,
  Stat,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatDate,
  formatValue,
  useConfirm,
  useToast,
} from "../components/ui";

/** The value to send for a stat, or why the text cannot be one (a blank, "1e999", "2.5" for an int stat...). */
function parseStat(type: string, raw: string): { value: unknown } | { error: string } {
  if (type === "bool")
    return raw === "true" || raw === "false" ? { value: raw === "true" } : { error: "Pick yes or no." };
  if (type !== "int" && type !== "float") return { value: raw };
  const text = raw.trim();
  if (text === "") return { error: "A number is required." };
  const number = Number(text);
  if (!Number.isFinite(number)) return { error: "Not a finite number." };
  if (type === "int" && !Number.isSafeInteger(number)) return { error: "A whole number is required." };
  return { value: number };
}

export default function EntityPage() {
  const { serverRef = "", code = "", targetName = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const path = serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`);
  const { data, error, loading, reload } = useApi<EntityDetail>(path);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [editingMedia, setEditingMedia] = useState(false);
  // the same history endpoint a player profile draws: an entity's main stats over the last periods
  const [kind, setKind] = useState<string>("");
  const [cumulative, setCumulative] = useState(true);
  const history = useApi<EntityHistory>(
    serverPath(serverRef, `/charts/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}`),
    { kind: kind || undefined, limit: 30 },
  );
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const parsed = Object.fromEntries(
    Object.entries(edits).map(([key, raw]) => {
      const definition = data.stats.find((stat) => stat.stat_key === key);
      return [key, parseStat(definition?.type ?? "string", raw)];
    }),
  );
  const invalid = Object.values(parsed).some((result) => "error" in result);

  function edit(key: string, raw: string) {
    // an emptied field is "no change"
    setEdits(({ [key]: _previous, ...others }) => (raw === "" ? others : { ...others, [key]: raw }));
  }

  async function save() {
    if (invalid) return;
    setBusy(true);
    const stats: Record<string, unknown> = {};
    for (const [key, result] of Object.entries(parsed)) {
      if ("value" in result) stats[key] = result.value;
    }
    try {
      await api.patch(path, { stats, infos: {} });
      setEdits({});
      toast.success("Saved", "The game server sees it now; the database gets it with the next flush.");
      reload();
    } catch (caught) {
      toast.failure("Could not save the values", caught);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    const confirmed = await confirm({
      title: `Delete ${data!.name}?`,
      body: "The entity is deleted with every value, session and award that belongs to it. This cannot be undone.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(path);
      toast.success(`${data!.name} deleted`);
      navigate(`/servers/${serverRef}/types/${code}`);
    } catch (caught) {
      toast.failure("Could not delete it", caught);
    }
  }

  const editable = can("entities.manage");
  const pending = Object.keys(edits).length;
  const mainStats = data.stats.filter((stat) => stat.is_main || stat.is_leaderboard).slice(0, 5);
  const series = history.data?.series ?? [];
  // the tile's arrow is what the chart below it draws: the same movement, as a number
  const movement = new Map(
    series.map((entry) => [entry.stat_key, entry.points.reduce((total, point) => total + point.gained, 0)]),
  );

  return (
    <>
      <header className="page-head">
        <div className="row">
          <Thumb src={data.image} name={data.name} size="lg" rounded={data.type === "player"} />
          <div style={{ minWidth: 0 }}>
            <h1 className="truncate">{data.name}</h1>
            <p>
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
        </div>
        <div className="row">
          {data.rank?.position && (
            <Badge tone="info">
              #{data.rank.position} by {data.rank.display_name}
            </Badge>
          )}
          <Can permission="entities.manage">
            <button type="button" className="button ghost small" onClick={() => setEditingMedia(true)}>
              <IconImage /> Name and image
            </button>
            <button type="button" className="button danger ghost small" onClick={remove}>
              <IconTrash /> Delete
            </button>
          </Can>
        </div>
      </header>

      {confirmDialog}

      {mainStats.length > 0 && (
        <div className="stats-row">
          {mainStats.map((stat) => (
            <Stat
              key={stat.stat_key}
              label={stat.display_name}
              value={formatValue(stat.value)}
              trend={stat.is_derived ? null : movement.get(stat.stat_key) ?? null}
              hint={stat.updated_at ? formatAgo(stat.updated_at) : undefined}
            />
          ))}
        </div>
      )}

      <Card
        title="How it has been going"
        action={
          <div className="row">
            {(history.data?.kinds ?? []).length > 1 && (
              <select
                className="input input-narrow"
                aria-label="Chart over"
                value={kind || history.data?.kind || ""}
                onChange={(event) => setKind(event.target.value)}
              >
                {(history.data?.kinds ?? []).map((entry) => (
                  <option key={entry.kind} value={entry.kind} disabled={entry.rows === 0}>
                    per {entry.display_name.toLowerCase()}
                    {entry.rows === 0 ? " (nothing recorded)" : ""}
                  </option>
                ))}
              </select>
            )}
            <Tabs
              value={cumulative ? "total" : "gained"}
              onChange={(next) => setCumulative(next === "total")}
              options={[
                { value: "total", label: "Total" },
                { value: "gained", label: "Gained" },
              ]}
              label="What the chart plots"
              asSwitch
            />
          </div>
        }
      >
        {history.error ? (
          <ErrorBox error={history.error} onRetry={history.reload} />
        ) : history.loading && !history.data ? (
          <Spinner />
        ) : series.length === 0 ? (
          <Empty>No period has recorded a change to its stats yet.</Empty>
        ) : (
          <div className="chart-grid-layout">
            {series.map((entry) => (
              <Card key={entry.stat_key} title={entry.display_name}>
                <Chart
                  points={entry.points.map(
                    (point): ChartPoint => ({
                      key: point.period_id,
                      label: point.label,
                      value: cumulative && point.total !== null ? point.total : point.gained,
                      hint: point.started_at ? formatDate(point.started_at) : undefined,
                    }),
                  )}
                  valueLabel={entry.display_name}
                  axisLabel={history.data?.kind ?? "Period"}
                  caption={`${entry.display_name}, ${cumulative ? "total" : "gained"} per ${history.data?.kind}`}
                  empty={`Nothing recorded for ${entry.display_name} yet.`}
                />
              </Card>
            ))}
          </div>
        )}
      </Card>

      <Card
        title="Stats"
        action={
          editable && pending > 0 ? (
            <div className="row">
              <button type="button" className="button ghost small" onClick={() => setEdits({})} disabled={busy}>
                Discard
              </button>
              <button type="button" className="button small" onClick={save} disabled={busy || invalid}>
                {busy ? "Saving…" : `Save ${pending} change(s)`}
              </button>
            </div>
          ) : editable ? (
            <span className="muted">
              <IconEdit /> Type a new value to correct one
            </span>
          ) : null
        }
        bodyClassName="flush"
      >
        <Table
          head={["Stat", "Value", "Changed", ...(editable ? ["New value"] : [])]}
          align={[undefined, "right"]}
          empty={data.stats.length === 0}
        >
          {data.stats.map((stat) => {
            const result = parsed[stat.stat_key];
            const fieldError = result && "error" in result ? result.error : null;
            const errorId = `stat-error-${stat.stat_key}`;
            return (
              <tr key={stat.stat_key}>
                <td className="wrap">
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
                        className="input input-narrow"
                        aria-label={`New value for ${stat.display_name}`}
                        value={edits[stat.stat_key] ?? ""}
                        onChange={(event) => edit(stat.stat_key, event.target.value)}
                      >
                        <option value="">—</option>
                        <option value="true">yes</option>
                        <option value="false">no</option>
                      </select>
                    ) : (
                      <>
                        <input
                          className="input input-narrow"
                          aria-label={`New value for ${stat.display_name} (${stat.type})`}
                          aria-invalid={Boolean(fieldError)}
                          aria-describedby={fieldError ? errorId : undefined}
                          inputMode={stat.type === "int" ? "numeric" : stat.type === "float" ? "decimal" : "text"}
                          placeholder="—"
                          value={edits[stat.stat_key] ?? ""}
                          onChange={(event) => edit(stat.stat_key, event.target.value)}
                        />
                        {fieldError && (
                          <span id={errorId} className="field-error">
                            {fieldError}
                          </span>
                        )}
                      </>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </Table>
      </Card>

      <Card title="Infos" bodyClassName="flush">
        <Table head={["Info", "Type", "Value"]} empty={data.infos.length === 0}>
          {data.infos.map((info) => (
            <tr key={info.info_key}>
              <td className="wrap">
                {info.display_name} <span className="muted">({info.info_key})</span>
              </td>
              <td className="muted">{info.type}</td>
              <td>{formatValue(info.value)}</td>
            </tr>
          ))}
        </Table>
      </Card>

      {editingMedia && (
        <EntityMediaDialog
          path={path}
          name={data.name}
          currentName={String(data.data?.display_name ?? "")}
          currentImage={String(data.data?.image ?? "")}
          onClose={() => setEditingMedia(false)}
          onSaved={() => {
            setEditingMedia(false);
            reload();
          }}
        />
      )}
    </>
  );
}
