/**
 * Who a player's stats were against: the players they killed, the players who killed them, the humans they
 * infected. A navbar picks one stat the server can derive from its own rules (GET .../players/{name}/opponents),
 * so a pack that counts a different pair of roles gets its own tabs without the panel naming any stat.
 *
 * The stat is one full-width sortable table: rank, opponent (with their picture), how many times, their share of
 * the stat with a bar, and the opponent's value in the stat this server ranks players by (skill by default). The
 * table names the biggest opponents first; "View all" asks for every opponent of that stat and the table sorts
 * them the same way.
 *
 * An admin (definitions.manage) decides what the tab is: "Customise" picks its stats and their order, or switches
 * the tab off for every profile (the player type's `data.opponents`).
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { api, serverPath } from "../api/client";
import type { Opponent, OpponentSection, OpponentStatChoice, PlayerOpponents } from "../api/types";
import { useApi } from "../hooks/useApi";
import { searchSteam64 } from "../steamId";
import {
  Card,
  Empty,
  ErrorBox,
  Modal,
  SearchInput,
  SwitchRow,
  Spinner,
  Table,
  Tabs,
  Thumb,
  errorText,
  formatTypedValue,
  formatValue,
  useToast,
  type Column,
} from "./ui";

/**
 * The admin's editor of the tab: shown or not, and which stats in which order. The default stats (every two-sided
 * stat but the per-weapon / per-team variants) are listed; ticked ones are shown, top first. "Add a stat" finds any
 * other stat the rules allow - a variant like the AK-47 kills - and puts it in the list. Saving the default stats
 * all ticked in the pack's order stores nothing (the default, which follows the pack when it gains a stat).
 */
function OpponentsSettings({
  serverRef,
  data,
  onClose,
  onSaved,
}: {
  serverRef: string;
  data: PlayerOpponents;
  onClose: () => void;
  onSaved: () => void;
}) {
  const available = data.available ?? [];
  // an API older than the variants sends no `default`: every stat it sends is a default one
  const defaults = available.filter((one) => one.default !== false);
  const chosen = data.settings?.stats ?? null;
  const [show, setShow] = useState(data.settings?.show ?? true);
  // the list in its shown order: the chosen ones first (in the admin's order), then the other default ones unticked
  const [rows, setRows] = useState(() => {
    if (chosen === null) return defaults.map((one) => ({ ...one, on: true }));
    const first = chosen
      .map((key) => available.find((one) => one.stat_key === key))
      .filter((one): one is OpponentStatChoice => Boolean(one))
      .map((one) => ({ ...one, on: true }));
    return [...first, ...defaults.filter((one) => !chosen.includes(one.stat_key)).map((one) => ({ ...one, on: false }))];
  });
  const [adding, setAdding] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const move = (index: number, by: number) =>
    setRows((list) => {
      const target = index + by;
      if (target < 0 || target >= list.length) return list;
      const next = [...list];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });

  // the stats not in the list yet, narrowed by what was typed (name, key or group)
  const listed = new Set(rows.map((row) => row.stat_key));
  const needle = adding.trim().toLowerCase();
  const addable = available
    .filter((one) => !listed.has(one.stat_key))
    .filter(
      (one) =>
        !needle ||
        one.display_name.toLowerCase().includes(needle) ||
        one.stat_key.toLowerCase().includes(needle) ||
        (one.group ?? "").toLowerCase().includes(needle),
    );
  const add = (one: OpponentStatChoice) => setRows((list) => [...list, { ...one, on: true }]);
  // a variant the admin added and no longer wants goes back to the search, rather than staying as an unticked row
  const remove = (key: string) => setRows((list) => list.filter((one) => one.stat_key !== key));

  async function save(value: { show: boolean; stats: string[] | null } | null) {
    setBusy(true);
    setError(null);
    try {
      await api.patch(serverPath(serverRef, "/entity-types/player"), { opponents: value ?? {} });
      toast.success("Saved", "Every player's profile shows the Opponents tab this way now.");
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  const ticked = rows.filter((row) => row.on).map((row) => row.stat_key);
  const isDefault = ticked.length === defaults.length && ticked.every((key, index) => key === defaults[index]?.stat_key);

  return (
    <Modal
      open
      title="Opponents tab"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="button ghost" onClick={() => save(null)} disabled={busy}>
            Reset to default
          </button>
          <span className="spacer" />
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className="button"
            disabled={busy || (show && ticked.length === 0)}
            onClick={() => save({ show, stats: isDefault ? null : ticked })}
          >
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }
    >
      <SwitchRow
        label="Show the Opponents tab"
        hint="Off: no player's profile has it. You still see it, marked hidden, to turn it back on."
        checked={show}
        onChange={setShow}
      />
      {show && (
        <>
          <p className="muted">The stats it lists, top first. Untick one to leave it out.</p>
          {rows.length === 0 ? (
            <Empty>No stat of this server's pack is counted against another player.</Empty>
          ) : (
            <ul className="opponent-settings-list">
              {rows.map((row, index) => (
                <li key={row.stat_key} className="row">
                  <label className="row grow">
                    <input
                      type="checkbox"
                      checked={row.on}
                      onChange={(event) =>
                        setRows((list) =>
                          list.map((one) => (one.stat_key === row.stat_key ? { ...one, on: event.target.checked } : one)),
                        )
                      }
                    />
                    <span>{row.display_name}</span>
                    <code className="muted">{row.stat_key}</code>
                  </label>
                  {row.default === false && (
                    <button type="button" className="button ghost small" onClick={() => remove(row.stat_key)}
                      aria-label={`Remove ${row.display_name}`} title="Remove it from the list">
                      ✕
                    </button>
                  )}
                  <button type="button" className="button ghost small" onClick={() => move(index, -1)}
                    disabled={index === 0} aria-label={`Move ${row.display_name} up`}>
                    ↑
                  </button>
                  <button type="button" className="button ghost small" onClick={() => move(index, 1)}
                    disabled={index === rows.length - 1} aria-label={`Move ${row.display_name} down`}>
                    ↓
                  </button>
                </li>
              ))}
            </ul>
          )}
          {ticked.length === 0 && <p className="muted">Tick at least one stat, or switch the tab off.</p>}
          {available.length > rows.length && (
            <div className="opponent-settings-add">
              <div className="field">
                <label htmlFor="opponents-add-stat">Add a stat</label>
                <input
                  id="opponents-add-stat"
                  className="input"
                  type="search"
                  value={adding}
                  onChange={(event) => setAdding(event.target.value)}
                  placeholder="A weapon, a team, a stat's name or key"
                />
              </div>
              <p className="muted">
                The per-weapon and per-team stats (the AK-47 kills, say) are not in the tab unless added here. A stat
                that is not offered either does not involve another player or is computed from other stats.
              </p>
              {addable.length === 0 ? (
                <p className="muted">No other stat matches.</p>
              ) : (
                <ul className="opponent-settings-list opponent-settings-addable">
                  {addable.slice(0, 30).map((one) => (
                    <li key={one.stat_key} className="row">
                      <span className="grow">
                        {one.display_name} <code className="muted">{one.stat_key}</code>
                      </span>
                      <button type="button" className="button ghost small" onClick={() => add(one)}
                        aria-label={`Add ${one.display_name}`}>
                        Add
                      </button>
                    </li>
                  ))}
                  {addable.length > 30 && (
                    <li className="muted">and {addable.length - 30} more: type to narrow them</li>
                  )}
                </ul>
              )}
            </div>
          )}
        </>
      )}
      {error && <ErrorBox error={error} />}
    </Modal>
  );
}

function compareOpponents(left: Opponent, right: Opponent, by: string): number {
  if (by === "name") return left.name.localeCompare(right.name);
  const valueOf = (one: Opponent) => {
    if (by === "count") return one.count;
    if (by === "share") return one.share;
    if (by === "main") return one.main_stat_value;
    return one.rank;
  };
  const leftValue = valueOf(left);
  const rightValue = valueOf(right);
  if (typeof leftValue === "number" && typeof rightValue === "number") return leftValue - rightValue;
  return String(leftValue ?? "").localeCompare(String(rightValue ?? ""), undefined, { numeric: true });
}

function OpponentTable({
  serverRef,
  targetName,
  section,
  mainStat,
}: {
  serverRef: string;
  targetName: string;
  section: OpponentSection;
  mainStat: PlayerOpponents["main_stat"];
}) {
  const [expanded, setExpanded] = useState(false);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{ by: string; desc: boolean }>({ by: "rank", desc: false });
  const path = serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/opponents`);
  const count = section.opponents_count;
  const hasMore = count > section.opponents.length;
  const needle = search.trim().toLowerCase();
  // any spelling of a SteamID finds that one opponent: STEAM_1:…, [U:1:…], a profile link, the account id
  const steam64 = searchSteam64(search);
  // a search looks through every opponent, not only the top ones: it asks for all of them, as "View all" does
  const wantAll = expanded || (needle !== "" && hasMore);
  const full = useApi<PlayerOpponents>(wantAll ? path : null, { stat: section.stat_key, all: true });
  const loaded = wantAll ? full.data?.sections[0] : undefined;
  const current = loaded ?? section;
  const loadingAll = wantAll && full.loading && !loaded;
  // by their name or their SteamID; an opponent keeps their rank in the whole list, so a match still says where they are
  const rows = current.opponents
    .filter(
      (opponent) =>
        !needle ||
        opponent.name.toLowerCase().includes(needle) ||
        opponent.target_name?.toLowerCase().includes(needle) ||
        (opponent.target_name !== null && opponent.target_name === steam64),
    )
    .sort((left, right) => {
      const order = compareOpponents(left, right, sort.by) * (sort.desc ? -1 : 1);
      return order !== 0 ? order : left.rank - right.rank;
    });

  const columns: Column[] = [
    { label: "Rank", sort: "rank", align: "right", numeric: false },
    { label: "Player", sort: "name", numeric: false },
    { label: section.display_name, sort: "count", align: "right", numeric: true },
    { label: "Share", sort: "share", align: "right", numeric: true },
    ...(mainStat
      ? [{ label: mainStat.display_name, sort: "main", align: "right" as const, numeric: true }]
      : []),
  ];

  return (
    <Card
      title={section.display_name}
      action={<span className="muted">{formatValue(section.total)} counted</span>}
      className="opponent-card page-enter"
      bodyClassName="flush"
    >
      {section.description && <p className="opponent-description muted">{section.description}</p>}
      {count > 1 && (
        <div className="opponent-search">
          <SearchInput value={search} onChange={setSearch} placeholder="Find an opponent by name or SteamID" />
        </div>
      )}
      <Table
        columns={columns}
        sort={{ ...sort, onSort: (by, desc) => setSort({ by: by ?? "rank", desc }) }}
        empty={rows.length === 0}
      >
        {rows.map((opponent) => (
          <tr key={`${opponent.target_name}:${opponent.rank}`}>
            <td className="numeric">
              <span className={`opponent-rank${opponent.rank <= 3 ? " top" : ""}`}>{opponent.rank}</span>
            </td>
            <td>
              <span className="opponent-player">
                <Thumb src={opponent.image} name={opponent.name} size="xs" rounded />
                {opponent.target_name === null ? (
                  <span className="truncate muted">{opponent.name}</span>
                ) : (
                  <Link
                    className="truncate"
                    to={`/servers/${serverRef}/players/${encodeURIComponent(opponent.target_name)}`}
                    title={opponent.name}
                  >
                    {opponent.name}
                  </Link>
                )}
              </span>
            </td>
            <td className="numeric">{formatValue(opponent.count)}</td>
            <td className="numeric">
              <span
                className="opponent-share-cell"
                title={`${(opponent.share * 100).toFixed(1)}% of ${section.display_name}`}
              >
                <span>
                  {opponent.share > 0 && opponent.share < 0.005
                    ? "<1%"
                    : `${Math.round(opponent.share * 100)}%`}
                </span>
                <span className="opponent-share-track" aria-hidden="true">
                  <span style={{ width: `${Math.min(100, Math.max(0, opponent.share * 100))}%` }} />
                </span>
              </span>
            </td>
            {mainStat && (
              <td className="numeric">{formatTypedValue(opponent.main_stat_value, mainStat.type)}</td>
            )}
          </tr>
        ))}
      </Table>
      <footer className="period-stat-foot opponent-foot">
        <span className="muted">
          {needle
            ? `${rows.length} of ${count} opponent${count === 1 ? "" : "s"} match${rows.length === 1 ? "es" : ""}`
            : `Showing ${rows.length} of ${count} opponent${count === 1 ? "" : "s"}`}
        </span>
        <span className="spacer" />
        {loadingAll && <span className="muted">Loading…</span>}
        {wantAll && full.error && (
          <>
            <span className="muted opponent-error">{errorText(full.error)}</span>
            <button type="button" className="button quiet small" onClick={full.reload}>
              Retry
            </button>
          </>
        )}
        {(hasMore || expanded) && !loadingAll && !needle && (
          <button type="button" className="button quiet small" onClick={() => setExpanded((value) => !value)}>
            {expanded ? `Show top ${section.opponents.length}` : `View all ${count}`}
          </button>
        )}
      </footer>
    </Card>
  );
}

export default function PlayerOpponents({ serverRef, targetName }: { serverRef: string; targetName: string }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [customising, setCustomising] = useState(false);
  const { can } = useAuth();
  const { data, error, loading, reload } = useApi<PlayerOpponents>(
    serverPath(serverRef, `/players/${encodeURIComponent(targetName)}/opponents`),
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const customise = can("definitions.manage") && data.settings ? (
    <button type="button" className="button ghost small" onClick={() => setCustomising(true)}>
      Customise
    </button>
  ) : null;
  const dialog = customising && (
    <OpponentsSettings
      serverRef={serverRef}
      data={data}
      onClose={() => setCustomising(false)}
      onSaved={() => {
        setCustomising(false);
        // the profile's tab list follows the switch on its next load; this tab follows at once
        reload();
      }}
    />
  );

  if (data.sections.length === 0) {
    return (
      <Card title="Who their stats were against" action={customise}>
        <Empty>
          {data.hidden
            ? "An admin switched this tab off: no profile shows it."
            : "No stat of theirs has been counted against another player yet."}
        </Empty>
        {dialog}
      </Card>
    );
  }

  const active = data.sections.find((section) => section.stat_key === selected) ?? data.sections[0];

  return (
    <>
      {data.capped && (
        <div className="notice" role="status">
          They took part in more than {data.scan_max.toLocaleString()} counted events, so only their newest{" "}
          {data.scan_max.toLocaleString()} were read.
        </div>
      )}
      <div className="toolbar opponent-toolbar">
        <Tabs
          value={active.stat_key}
          onChange={setSelected}
          options={data.sections.map((section) => ({
            value: section.stat_key,
            label: section.display_name,
            count: section.opponents_count,
          }))}
          label="Which stat"
          wrap
        />
        <span className="spacer" />
        {customise}
      </div>
      {dialog}
      <OpponentTable
        key={`${targetName}:${active.stat_key}`}
        serverRef={serverRef}
        targetName={targetName}
        section={active}
        mainStat={data.main_stat}
      />
    </>
  );
}
