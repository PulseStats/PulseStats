/**
 * Where a player's main stat came from (#363): every gameplay change of it, with the event that caused it.
 *
 * "1,100 skill" says how good somebody is and nothing about why. The daemon logs each change of the stat the
 * server ranks players by (`GET .../players/{id}/stat-changes`), so this tab answers it twice: the reasons
 * first, each with what it added up to (an infection +2, three hundred times), then the changes themselves,
 * newest first, each with the period it happened in (the map it was on). A reason's name opens its leaderboard -
 * who got the most from it - and "Only these" narrows the log to it.
 *
 * Every entity page has it too, for its type's main stat (a weapon's kills, a map's rounds). A group of players
 * (a clan, a country) has the same tab (#385): its members' changes together, each row
 * saying whose it was.
 *
 * It can be searched (#500): a reason, a time range, the period a change was made in (a map, but also the day or
 * the week around it), gains or losses only, the order, and on a group's page one member. The reasons table
 * follows the same search, so "where did the points come from this week" is one filter away. The search is in
 * the address bar (`sc_*`), so it is a link somebody can send.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import { useApi, useDebounced } from "../hooks/useApi";
import type { Page, Period, PlayerRow } from "../api/types";
import { useUrlState } from "../hooks/useUrlState";
import { AdvancedSearch, Card, ErrorBox, Field, Pager, Spinner, Table, formatAgo, formatDate } from "./ui";

interface Reason {
  reason: string;
  name: string;
  total: number;
  changes: number;
  gained: number;
  lost: number;
}

interface Change {
  id: number;
  reason: string;
  name: string;
  delta: number;
  value: number;
  changed_at: string;
  /** the finest period open when it happened: the map it was on (null when none was open) */
  period?: { id: number; kind: string; kind_name: string; label: string } | null;
  /** a group's changes only: whose it was, null for a player who hid their profile */
  player?: { target_name: string; name: string } | null;
}

interface Payload {
  stat: { stat_key: string; display_name: string } | null;
  reasons: Reason[];
  items: Change[];
  total: number;
  limit: number;
  offset: number;
  /** what the search was narrowed to: the period, named */
  search?: { period: { id: number; kind_name: string; label: string } | null };
}

type Direction = "" | "gained" | "lost";
type Order = "newest" | "oldest" | "gained" | "lost";

// prefixed: the tab lives on pages that keep searches of their own in the address bar
const SEARCH = {
  sc_reason: "",
  sc_since: "",
  sc_until: "",
  sc_period: "",
  sc_direction: "",
  sc_order: "newest",
  sc_player: "",
  sc_player_name: "",
};

function asMoment(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

const number = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 2 });

function Signed({ value }: { value: number }) {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return (
    <span className={`daily-gain ${value > 0 ? "up" : value < 0 ? "down" : ""}`}>
      {sign}
      {number(Math.abs(value))}
    </span>
  );
}

export default function StatChanges({
  serverRef,
  targetName,
  path,
  code = "player",
  group,
}: {
  serverRef: string;
  targetName: string;
  /** another endpoint of the same shape: a group's, `/entities/{type}/{name}/stat-changes` (#385) */
  path?: string;
  /** the type whose entities a reason's leaderboard ranks: this entity's, or a group's members' */
  code?: string;
  /** a group page: its leaderboards are of its members only */
  group?: { type: string; target: string };
}) {
  const rankingOf = (reason: string) => {
    const query = new URLSearchParams({ reason });
    if (group) {
      query.set("group_type", group.type);
      query.set("group", group.target);
    }
    // the leaderboard of the same time (#500): who got the most from it this week, on that map
    const since = asMoment(url.sc_since);
    const until = asMoment(url.sc_until);
    if (since) query.set("since", since);
    if (until) query.set("until", until);
    if (url.sc_period) query.set("period", url.sc_period);
    return `/servers/${serverRef}/types/${encodeURIComponent(code)}/reasons?${query}`;
  };
  const [offset, setOffset] = useState(0);
  const [url, setUrl] = useUrlState(SEARCH);
  const reason = url.sc_reason;
  const direction = url.sc_direction as Direction;
  const order = url.sc_order as Order;
  const search = (changes: Partial<Record<keyof typeof SEARCH, string>>) => {
    setUrl(changes);
    setOffset(0);
  };
  const page = useApi<Payload>(serverPath(serverRef, path ?? `/players/${encodeURIComponent(targetName)}/stat-changes`), {
    limit: 50,
    offset,
    reason: reason || undefined,
    since: asMoment(url.sc_since),
    until: asMoment(url.sc_until),
    period: url.sc_period || undefined,
    direction: direction || undefined,
    order: order === "newest" ? undefined : order,
    player: (group && url.sc_player) || undefined,
  });
  const filters = [url.sc_since, url.sc_until, url.sc_period, direction, group ? url.sc_player : ""].filter(
    Boolean,
  ).length;
  const clear = () =>
    search({ sc_since: "", sc_until: "", sc_period: "", sc_direction: "", sc_player: "", sc_player_name: "" });

  if (page.error) return <ErrorBox error={page.error} onRetry={page.reload} />;
  if (!page.data) return <Spinner />;
  const { stat, reasons, items } = page.data;
  if (!stat) {
    return (
      <Card title="Stat changes">
        <p className="muted flush">This server ranks these by no stat, so there is nothing to explain.</p>
      </Card>
    );
  }
  const ofGroup = Boolean(group) || items.some((change) => change.player !== undefined);
  const choose = (next: string) => search({ sc_reason: next === reason ? "" : next });
  const period = page.data.search?.period ?? null;
  const memberName = url.sc_player
    ? url.sc_player_name ||
      (items.find((change) => change.player?.target_name === url.sc_player)?.player?.name ?? url.sc_player)
    : "";

  return (
    <>
      <div className="toolbar">
        <AdvancedSearch activeCount={filters} onClear={clear} label="Search the changes">
          <Field label="Reason" htmlFor="sc-reason">
            <select
              id="sc-reason"
              className="input"
              value={reason}
              onChange={(event) => search({ sc_reason: event.target.value })}
            >
              <option value="">Every reason</option>
              {reasons.map((entry) => (
                <option key={entry.reason} value={entry.reason}>
                  {entry.name}
                </option>
              ))}
              {reason && !reasons.some((entry) => entry.reason === reason) && <option value={reason}>{reason}</option>}
            </select>
          </Field>
          <Field label="From" htmlFor="sc-since" hint="In your timezone.">
            <input
              id="sc-since"
              className="input"
              type="datetime-local"
              value={url.sc_since}
              onChange={(event) => search({ sc_since: event.target.value })}
            />
          </Field>
          <Field label="Until" htmlFor="sc-until">
            <input
              id="sc-until"
              className="input"
              type="datetime-local"
              value={url.sc_until}
              onChange={(event) => search({ sc_until: event.target.value })}
            />
          </Field>
          <Field label="Gains or losses" htmlFor="sc-direction">
            <select
              id="sc-direction"
              className="input"
              value={direction}
              onChange={(event) => search({ sc_direction: event.target.value })}
            >
              <option value="">Both</option>
              <option value="gained">Only what was gained</option>
              <option value="lost">Only what was lost</option>
            </select>
          </Field>
          <Field label="Order" htmlFor="sc-order">
            <select
              id="sc-order"
              className="input"
              value={order}
              onChange={(event) => search({ sc_order: event.target.value })}
            >
              <option value="newest">Newest first</option>
              <option value="oldest">Oldest first</option>
              <option value="gained">Biggest gains first</option>
              <option value="lost">Biggest losses first</option>
            </select>
          </Field>
          <Field label="Period" htmlFor="sc-period-kind" hint="A day, a map, a week…: the changes made while it was open.">
            <PeriodPicker
              serverRef={serverRef}
              value={url.sc_period}
              since={asMoment(url.sc_since)}
              until={asMoment(url.sc_until)}
              onChange={(id) => search({ sc_period: id })}
            />
          </Field>
          {group && (
            <Field label="Member" htmlFor="sc-player" hint="Type a name and pick them.">
              <MemberPicker
                serverRef={serverRef}
                group={group}
                selected={url.sc_player ? memberName : ""}
                onChange={(target, name) => search({ sc_player: target, sc_player_name: name })}
              />
            </Field>
          )}
        </AdvancedSearch>
        {period && (
          <button
            type="button"
            className="button ghost small"
            title="Every period"
            onClick={() => search({ sc_period: "" })}
          >
            {period.kind_name}: {period.label} ×
          </button>
        )}
        {group && url.sc_player && (
          <button type="button" className="button ghost small" title="Every member" onClick={() => search({ sc_player: "", sc_player_name: "" })}>
            {memberName} ×
          </button>
        )}
      </div>
      <Card title={`Where the ${stat.display_name.toLowerCase()} came from`} bodyClassName="flush">
        <Table
          head={["Reason", "Times", "Gained", "Lost", "Total", ""]}
          align={[undefined, "right", "right", "right", "right", "right"]}
          empty={reasons.length === 0}
        >
          {reasons.map((entry) => (
            <tr key={entry.reason} className={entry.reason === reason ? "stat-change-chosen" : undefined}>
              <td>
                <Link to={rankingOf(entry.reason)} title={`Who got the most from ${entry.name}`}>
                  {entry.name}
                </Link>
              </td>
              <td className="numeric">{entry.changes.toLocaleString()}</td>
              <td className="numeric">{entry.gained ? <Signed value={entry.gained} /> : "—"}</td>
              <td className="numeric">{entry.lost ? <Signed value={-entry.lost} /> : "—"}</td>
              <td className="numeric">
                <Signed value={entry.total} />
              </td>
              <td className="numeric">
                <button
                  type="button"
                  className="button ghost small"
                  aria-pressed={entry.reason === reason}
                  onClick={() => choose(entry.reason)}
                >
                  {entry.reason === reason ? "Every reason" : "Only these"}
                </button>
              </td>
            </tr>
          ))}
        </Table>
      </Card>

      <Card
        title={`Changes (${page.data.total.toLocaleString()})${reason ? ` · ${reasons.find((entry) => entry.reason === reason)?.name ?? reason}` : ""}`}
        action={
          reason ? (
            <button type="button" className="button ghost small" onClick={() => choose(reason)}>
              Every reason
            </button>
          ) : undefined
        }
        bodyClassName="flush"
      >
        <Table
          head={["When", ...(ofGroup ? ["Player"] : []), "Reason", "Where", "Change", stat.display_name]}
          align={[undefined, ...(ofGroup ? [undefined] : []), undefined, undefined, "right", "right"]}
          empty={items.length === 0}
        >
          {items.map((change) => (
            <tr key={change.id}>
              <td className="muted nowrap" title={formatDate(change.changed_at)}>
                {formatAgo(change.changed_at)}
              </td>
              {ofGroup && (
                <td>
                  {change.player ? (
                    <span className="row nowrap">
                      <Link to={`/servers/${serverRef}/players/${encodeURIComponent(change.player.target_name)}`}>
                        {change.player.name}
                      </Link>
                      {group && url.sc_player !== change.player.target_name && (
                        <button
                          type="button"
                          className="button quiet small"
                          title={`Only ${change.player.name}'s changes`}
                          onClick={() =>
                            search({ sc_player: change.player?.target_name ?? "", sc_player_name: change.player?.name ?? "" })
                          }
                        >
                          only
                        </button>
                      )}
                    </span>
                  ) : (
                    <span className="muted">a hidden player</span>
                  )}
                </td>
              )}
              <td>
                <Link to={rankingOf(change.reason)}>{change.name}</Link>
              </td>
              <td className="wrap">
                {change.period ? (
                  <span className="row nowrap">
                    <Link to={`/servers/${serverRef}/periods/${change.period.id}`} title={change.period.kind_name}>
                      <span className="muted">{change.period.kind_name}:</span> {change.period.label}
                    </Link>
                    {String(change.period.id) !== url.sc_period && (
                      <button
                        type="button"
                        className="button quiet small"
                        title={`Only the changes made during ${change.period.label}`}
                        onClick={() => search({ sc_period: String(change.period?.id ?? "") })}
                      >
                        only
                      </button>
                    )}
                  </span>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
              <td className="numeric">
                <Signed value={change.delta} />
              </td>
              <td className="numeric">{number(change.value)}</td>
            </tr>
          ))}
        </Table>
        <Pager total={page.data.total} limit={page.data.limit} offset={offset} onChange={setOffset} />
      </Card>
    </>
  );
}

/**
 * A group's member, found by name (#500): what is typed searches the group's players (`/players?search=` with
 * the group), and picking one filters by them. The SteamID is what the API is given, never what anybody types.
 */
function MemberPicker({
  serverRef,
  group,
  selected,
  onChange,
}: {
  serverRef: string;
  group: { type: string; target: string };
  selected: string;
  onChange: (target: string, name: string) => void;
}) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const typed = useDebounced(text.trim());
  const found = useApi<Page<PlayerRow>>(open && typed ? serverPath(serverRef, "/players") : null, {
    search: typed,
    group_type: group.type,
    group: group.target,
    sort: "name",
    order: "asc",
    limit: 8,
  });
  if (selected && !open) {
    return (
      <div className="row nowrap">
        <span className="input picker-chosen">{selected}</span>
        <button type="button" className="button ghost small" onClick={() => onChange("", "")}>
          Every member
        </button>
      </div>
    );
  }
  const rows = found.data?.items ?? [];
  return (
    <div className="picker">
      <input
        id="sc-player"
        className="input"
        autoComplete="off"
        placeholder="A member's name"
        value={text}
        role="combobox"
        aria-expanded={open && rows.length > 0}
        aria-controls="sc-player-list"
        onFocus={() => setOpen(true)}
        // after a pick's click has landed
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(event) => event.key === "Escape" && setOpen(false)}
        onChange={(event) => {
          setText(event.target.value);
          setOpen(true);
        }}
      />
      {open && typed && (
        <ul id="sc-player-list" className="picker-list" role="listbox">
          {found.loading && rows.length === 0 && <li className="muted">Searching…</li>}
          {!found.loading && rows.length === 0 && <li className="muted">No member is called that.</li>}
          {rows.map((row) => (
            <li key={row.target_name} role="option" aria-selected={false}>
              <button
                type="button"
                onClick={() => {
                  onChange(row.target_name, row.name);
                  setText("");
                  setOpen(false);
                }}
              >
                {row.name} <span className="muted mono">{row.target_name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

interface PeriodPage extends Page<Period> {
  kinds: { kind: string; display_name: string }[];
}

/**
 * A period, picked as people think of one (#500): its kind (a day, a map, a week…), then which one - the newest
 * first, narrowed to the From/Until of the search when it has them, so "a map of last Tuesday" is two picks.
 */
function PeriodPicker({
  serverRef,
  value,
  since,
  until,
  onChange,
}: {
  serverRef: string;
  value: string;
  since?: string;
  until?: string;
  onChange: (id: string) => void;
}) {
  const [kind, setKind] = useState("");
  const kinds = useApi<PeriodPage>(serverPath(serverRef, "/periods"), { limit: 1 });
  const list = useApi<PeriodPage>(kind ? serverPath(serverRef, "/periods") : null, { kind, since, until, limit: 100 });
  if (kinds.error) return <span className="muted">You may not see the periods.</span>;
  const label = (period: Period) =>
    [period.scope_target_name, formatDate(period.started_at), period.is_open ? "(now)" : ""].filter(Boolean).join(" · ");
  const periods = list.data?.items ?? [];
  return (
    <div className="row nowrap">
      <select
        id="sc-period-kind"
        className="input"
        aria-label="Period kind"
        value={kind}
        onChange={(event) => setKind(event.target.value)}
      >
        <option value="">{value ? "Chosen below" : "Any time"}</option>
        {(kinds.data?.kinds ?? []).map((entry) => (
          <option key={entry.kind} value={entry.kind}>
            {entry.display_name}
          </option>
        ))}
      </select>
      {kind && (
        <select
          className="input"
          aria-label="Which one"
          value={periods.some((period) => String(period.id) === value) ? value : ""}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">{list.loading ? "Loading…" : periods.length ? "Which one?" : "None in that time"}</option>
          {periods.map((period) => (
            <option key={period.id} value={String(period.id)}>
              {label(period)}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}
