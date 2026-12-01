/**
 * Import from HLstats: move an HLstats server's stats into a PulseStats server, from the browser.
 *
 * An HLstats database holds many games and many servers, and what a server IS in it is a row of hlstats_Servers
 * (`serverId`). So the page goes in that order:
 *
 * 1. **The database**: where it is. The credentials are sent with each request and stored nowhere.
 * 2. **The HLstats server**, picked by its name and address:port. Its game decides whose players, weapons and maps
 *    come with it; a game several HLstats servers share has its players' totals shared too, and the page says so.
 * 3. **The PulseStats server** to put them in. PulseStats has one game per server: a different game than the
 *    HLstats one is allowed (the stats are matched by key) but flagged, and a dry run shows what would map.
 * 4. **How**: what to do with players already here, which totals to take, the event log, the IPs.
 *
 * The import runs in the background on the daemon (GET /api/hlstats/imports/{id} is polled for its progress), and
 * the daemon keeps running: what it holds in memory gets its new values there (see routes/hlstats.py).
 */
import { useEffect, useMemo, useState } from "react";

import { api } from "../api/client";
import { Badge, Card, ErrorBox, Field, SwitchRow, Table, errorText, formatAgo, useConfirm } from "../components/ui";

interface HlServer {
  id: number;
  name: string;
  address: string;
  port: number;
  public_address: string;
  game: string;
  game_name: string;
  realgame: string;
  kills: number;
  game_servers: number;
  game_players: number | null;
}

interface Target {
  id: number;
  short_name: string;
  name: string;
  game: string | null;
  is_online: boolean;
  players_online: number;
}

interface Listing {
  version: string;
  servers: HlServer[];
  targets: Target[];
}

interface Job {
  id: string;
  server: string;
  hlstats_server_id: number;
  status: "running" | "done" | "failed" | "cancelled";
  error: string | null;
  options: { dry_run: boolean; existing: string; player_scope: string };
  started_at: string;
  finished_at: string | null;
  progress: { done: number; total: number } | null;
  log: string[];
  report: Record<string, unknown> & {
    unmapped?: Record<string, number>;
    mapped?: string[];
    entities?: Record<string, number>;
  } | null;
}

const CONNECTION = { host: "127.0.0.1", port: 3306, user: "hlstats", password: "", database: "hlstats", prefix: "hlstats" };

const REPORT_LINES: [string, string][] = [
  ["players_read", "HLstats players read"],
  ["players_created", "Players created"],
  ["players_updated", "Players updated"],
  ["players_skipped", "Already here, left alone"],
  ["bots_or_invalid", "Bots / no Steam id (skipped)"],
  ["merged", "HLstats rows merged into one account"],
  ["names", "Names of the name history"],
  ["ips", "IPs of the IP history"],
  ["stats_written", "Stat values written"],
];

export default function HlstatsImportPage() {
  const [connection, setConnection] = useState(CONNECTION);
  const [listing, setListing] = useState<Listing | null>(null);
  const [connecting, setConnecting] = useState(false);
  const [connectError, setConnectError] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [hlServer, setHlServer] = useState<number | null>(null);
  const [target, setTarget] = useState<number | null>(null);
  const [existing, setExisting] = useState("skip");
  const [scope, setScope] = useState("game");
  const [withEvents, setWithEvents] = useState(true);
  const [withIps, setWithIps] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  const [confirmDialog, confirm] = useConfirm();

  const set = (key: keyof typeof CONNECTION, value: string) =>
    setConnection((current) => ({ ...current, [key]: key === "port" ? Number(value) || 0 : value }));

  async function connect() {
    setConnecting(true);
    setConnectError(null);
    try {
      const found = await api.post<Listing>("/api/hlstats/servers", connection);
      setListing(found);
      setHlServer(found.servers.length === 1 ? found.servers[0].id : null);
      setTarget(found.targets.length === 1 ? found.targets[0].id : null);
    } catch (caught) {
      setListing(null);
      setConnectError(errorText(caught));
    } finally {
      setConnecting(false);
    }
  }

  const chosen = listing?.servers.find((server) => server.id === hlServer) ?? null;
  const into = listing?.targets.find((server) => server.id === target) ?? null;
  const running = job?.status === "running";

  // a game several HLstats servers share: the players' totals of the game are theirs together
  useEffect(() => {
    if (chosen) setScope(chosen.game_servers > 1 ? scope : "game");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chosen?.id]);

  // follow the job while it runs
  useEffect(() => {
    if (!job || job.status !== "running") return;
    const timer = window.setTimeout(async () => {
      try {
        setJob(await api.get<Job>(`/api/hlstats/imports/${job.id}`));
      } catch {
        // keep the last answer; the next tick tries again
      }
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [job]);

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const servers = listing?.servers ?? [];
    if (!needle) return servers;
    return servers.filter((server) =>
      [server.name, `${server.address}:${server.port}`, server.public_address, server.game, server.game_name]
        .some((text) => text.toLowerCase().includes(needle)),
    );
  }, [listing, filter]);

  const gameMismatch =
    chosen && into?.game
      ? ![chosen.game, chosen.realgame].map((game) => game.toLowerCase()).includes(into.game.toLowerCase())
      : false;

  async function start(dryRun: boolean) {
    if (!chosen || !into) return;
    if (!dryRun) {
      const ok = await confirm({
        title: `Import ${chosen.name || chosen.address} into ${into.name}?`,
        body: (
          <>
            <p>
              Players, weapons, maps and the server's totals are written into <strong>{into.name}</strong>
              {existing === "replace" ? ", replacing the values of players already there" : ""}
              {existing === "add" ? ", adding to the values of players already there" : ""}. HLstats is only read.
            </p>
            <p className="muted">Back up the PulseStats database first: an import cannot be undone from here.</p>
          </>
        ),
        confirmLabel: "Import",
      });
      if (!ok) return;
    }
    setStartError(null);
    try {
      setJob(
        await api.post<Job>("/api/hlstats/imports", {
          ...connection,
          hlstats_server_id: chosen.id,
          server: into.id,
          existing,
          player_scope: scope,
          with_events: withEvents,
          with_ips: withIps,
          dry_run: dryRun,
        }),
      );
    } catch (caught) {
      setStartError(errorText(caught));
    }
  }

  async function cancel() {
    if (job) setJob(await api.post<Job>(`/api/hlstats/imports/${job.id}/cancel`));
  }

  return (
    <>
      {confirmDialog}
      <header className="page-head">
        <div>
          <h1>Import from HLstats</h1>
          <p className="muted">
            Move an HLstats server's players and stats into a PulseStats server. Every kind of HLstats works: HLstats
            1.x, HLstatsX and HLstatsX:CE.
          </p>
        </div>
      </header>

      <Card title="1. The HLstats database">
        <div className="grid">
          <Field label="Host" htmlFor="hl-host">
            <input id="hl-host" className="input" value={connection.host} onChange={(e) => set("host", e.target.value)} />
          </Field>
          <Field label="Port" htmlFor="hl-port">
            <input
              id="hl-port"
              className="input input-narrow"
              inputMode="numeric"
              value={connection.port}
              onChange={(e) => set("port", e.target.value)}
            />
          </Field>
          <Field label="Database" htmlFor="hl-db">
            <input id="hl-db" className="input" value={connection.database} onChange={(e) => set("database", e.target.value)} />
          </Field>
          <Field label="User" htmlFor="hl-user">
            <input id="hl-user" className="input" value={connection.user} onChange={(e) => set("user", e.target.value)} />
          </Field>
          <Field label="Password" htmlFor="hl-password" hint="Sent with each request, stored nowhere.">
            <input
              id="hl-password"
              className="input"
              type="password"
              autoComplete="off"
              value={connection.password}
              onChange={(e) => set("password", e.target.value)}
            />
          </Field>
          <Field label="Table prefix" htmlFor="hl-prefix" hint="hlstats, unless you changed it at install.">
            <input id="hl-prefix" className="input" value={connection.prefix} onChange={(e) => set("prefix", e.target.value)} />
          </Field>
        </div>
        <div className="row">
          <button type="button" className="button" onClick={connect} disabled={connecting || running}>
            {connecting ? "Connecting…" : listing ? "Connect again" : "Connect"}
          </button>
          {listing && <Badge tone="online">{listing.version}</Badge>}
          {listing && <span className="muted">{listing.servers.length} server(s)</span>}
        </div>
        {connectError && <ErrorBox error={connectError} />}
      </Card>

      {listing && (
        <Card
          title="2. The HLstats server to import"
          action={
            listing.servers.length > 6 ? (
              <input
                className="input input-filter"
                placeholder="Name, IP:port or game"
                aria-label="Filter the HLstats servers"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
              />
            ) : undefined
          }
          bodyClassName="flush"
        >
          <Table
            head={["", "Server", "Address", "Game", "Kills"]}
            align={[undefined, undefined, undefined, undefined, "right"]}
            empty={shown.length === 0}
          >
            {shown.map((server) => (
              <tr
                key={server.id}
                className={server.id === hlServer ? "stat-change-chosen" : undefined}
                onClick={() => setHlServer(server.id)}
                style={{ cursor: "pointer" }}
              >
                <td className="shrink">
                  <input
                    type="radio"
                    name="hlstats-server"
                    aria-label={`Import ${server.name}`}
                    checked={server.id === hlServer}
                    onChange={() => setHlServer(server.id)}
                  />
                </td>
                <td className="wrap">
                  <span className="cell-main">{server.name || `Server ${server.id}`}</span>
                  <span className="muted"> #{server.id}</span>
                </td>
                <td className="mono">
                  {server.address}:{server.port}
                  {server.public_address && server.public_address !== `${server.address}:${server.port}` && (
                    <div className="muted">{server.public_address}</div>
                  )}
                </td>
                <td>
                  {server.game_name} <span className="muted">({server.game})</span>
                  {server.game_servers > 1 && (
                    <div className="muted">shared with {server.game_servers - 1} other server(s)</div>
                  )}
                </td>
                <td className="numeric">{server.kills.toLocaleString()}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      {listing && chosen && (
        <Card title="3. The PulseStats server to import into">
          <Field label="Server" htmlFor="ps-target">
            <select
              id="ps-target"
              className="input"
              value={target ?? ""}
              onChange={(e) => setTarget(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">Pick one…</option>
              {listing.targets.map((server) => (
                <option key={server.id} value={server.id}>
                  {server.name} ({server.short_name}{server.game ? `, ${server.game}` : ""})
                </option>
              ))}
            </select>
          </Field>
          {gameMismatch && into && (
            <div className="notice warn">
              {into.name} is a <strong>{into.game}</strong> server and this HLstats server is <strong>{chosen.game}</strong>.
              Stats are matched by key, so only what both games call the same way comes over: try a dry run first.
            </div>
          )}
          {into?.is_online && into.players_online > 0 && (
            <div className="notice">
              {into.players_online} player(s) are on {into.name} right now. The import works while it runs, but a
              player who joins during it may keep their old values for what they change meanwhile: an empty server is
              best.
            </div>
          )}
        </Card>
      )}

      {listing && chosen && into && (
        <Card title="4. How">
          <div className="grid">
            <Field label="Players already in PulseStats" htmlFor="hl-existing">
              <select id="hl-existing" className="input" value={existing} onChange={(e) => setExisting(e.target.value)}>
                <option value="skip">Leave them alone</option>
                <option value="add">Add HLstats' counts to theirs</option>
                <option value="replace">Replace with HLstats' values</option>
              </select>
            </Field>
            <Field
              label="Players' totals"
              htmlFor="hl-scope"
              hint={
                chosen.game_servers > 1
                  ? `HLstats keeps one total per game, and ${chosen.game_servers} servers share ${chosen.game}.`
                  : `${chosen.name || "This server"} is the only ${chosen.game} server: the game's totals are its own.`
              }
            >
              <select id="hl-scope" className="input" value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="game">The whole game's (complete)</option>
                <option value="server" disabled={chosen.game_servers <= 1}>
                  This server's only (from its event log)
                </option>
              </select>
            </Field>
          </div>
          {scope === "server" && (
            <div className="notice warn">
              This server's own totals are counted from HLstats' event log, which it deletes after DeleteDays (28 days
              by default): only that much history comes over, and the skill stays the game's.
            </div>
          )}
          <SwitchRow
            label="Counts from the event log"
            hint="Kills per weapon, actions (bomb plants, kill streaks…), hit groups and connections, as far back as HLstats still has events."
            checked={withEvents}
            onChange={setWithEvents}
          />
          <SwitchRow
            label="IP history"
            hint="The IPs players connected from. Personal data: leave it off unless you need it."
            checked={withIps}
            onChange={setWithIps}
          />
          <div className="row">
            <button type="button" className="button ghost" onClick={() => start(true)} disabled={running}>
              Dry run
            </button>
            <button type="button" className="button" onClick={() => start(false)} disabled={running}>
              Import
            </button>
            <span className="muted">A dry run reads everything and reports what would be written.</span>
          </div>
          {startError && <ErrorBox error={startError} />}
        </Card>
      )}

      {job && <JobCard job={job} onCancel={cancel} />}
    </>
  );
}

function JobCard({ job, onCancel }: { job: Job; onCancel: () => void }) {
  const tone = job.status === "done" ? "online" : job.status === "failed" ? "offline" : job.status === "running" ? "info" : "warn";
  const percent = job.progress && job.progress.total ? Math.round((job.progress.done / job.progress.total) * 100) : null;
  const unmapped = Object.entries(job.report?.unmapped ?? {});
  return (
    <Card
      title={`${job.options.dry_run ? "Dry run" : "Import"} into ${job.server}`}
      action={
        <div className="row">
          <Badge tone={tone}>{job.status}</Badge>
          {job.status === "running" && (
            <button type="button" className="button ghost small" onClick={onCancel}>
              Stop
            </button>
          )}
        </div>
      }
    >
      <p className="muted">
        Started {formatAgo(job.started_at)}
        {job.finished_at ? `, finished ${formatAgo(job.finished_at)}` : ""}
        {job.progress ? ` · ${job.progress.done.toLocaleString()} / ${job.progress.total.toLocaleString()} players` : ""}
      </p>
      {percent !== null && job.status === "running" && (
        <progress max={100} value={percent} style={{ width: "100%" }} aria-label="Import progress" />
      )}
      {job.error && <ErrorBox error={job.error} />}
      {job.report && (
        <Table head={["", ""]} headHidden align={[undefined, "right"]}>
          {REPORT_LINES.map(([key, label]) => (
            <tr key={key}>
              <td>{label}</td>
              <td className="numeric">{Number(job.report?.[key] ?? 0).toLocaleString()}</td>
            </tr>
          ))}
          {Object.entries(job.report.entities ?? {}).map(([code, count]) => (
            <tr key={code}>
              <td>{code === "server" ? "The server's totals" : `${code}s`}</td>
              <td className="numeric">{count.toLocaleString()}</td>
            </tr>
          ))}
        </Table>
      )}
      {unmapped.length > 0 && (
        <details>
          <summary>
            {unmapped.length} kind(s) of HLstats values had no stat of that key here, and were left out
          </summary>
          <p className="muted">Add stats of these keys to the server's pack and import again to bring them over.</p>
          <ul className="mono">
            {unmapped.slice(0, 60).map(([key, count]) => (
              <li key={key}>
                {key} <span className="muted">×{count}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {job.log.length > 0 && (
        <details open={job.status !== "done"}>
          <summary>Log</summary>
          <pre className="mono" style={{ whiteSpace: "pre-wrap", maxHeight: 240, overflow: "auto" }}>
            {job.log.join("\n")}
          </pre>
        </details>
      )}
    </Card>
  );
}
