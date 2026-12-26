/**
 * The Activity tab of a server's page: what happened on it, newest first - who joined and left, who killed whom, the
 * maps, their nominations, the boss fights. The sentences, the filters with their order, names and icons, and the
 * banners are the API's (each game pack chooses its own); this draws them with every player, map and weapon a link, and asks again every ten seconds while the newest are on screen.
 *
 * It is searched by name (a player, a map, a weapon, a boss) and narrowed to one kind of thing, both kept in the
 * address. A line that has details opens them: how long a map or a round was and who was best in it, who hit a boss.
 */
import { useId, useRef, useState, type ComponentType, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { ActivityDetails, ActivityItem, ActivityPage, ActivityPart } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi, useDebounced } from "../hooks/useApi";
import { useUrlState } from "../hooks/useUrlState";
import {
  IconBoss,
  IconChevronDown,
  IconFlag,
  IconInfection,
  IconKill,
  IconMap,
  IconPlayers,
  IconPulse,
  IconTrophy,
} from "./icons";
import PeriodFilter from "./PeriodFilter";
import {
  AdvancedSearch,
  Card,
  Empty,
  ErrorBox,
  Field,
  SearchInput,
  SoftImage,
  Spinner,
  Tabs,
  Thumb,
  formatDate,
  formatDuration,
  formatTypedValue,
  imageSource,
} from "./ui";

const PAGE = 50;

/** The icons a pack can give a group (`activity_groups`). */
export const ACTIVITY_ICONS: Record<string, ComponentType> = {
  players: IconPlayers,
  kill: IconKill,
  infection: IconInfection,
  boss: IconBoss,
  map: IconMap,
  trophy: IconTrophy,
  flag: IconFlag,
  pulse: IconPulse,
  // the groups' own names, for a pack loaded before it could choose
  joins: IconPlayers,
  kills: IconKill,
  infections: IconInfection,
  bosses: IconBoss,
  maps: IconMap,
  nominations: IconTrophy,
  rounds: IconFlag,
  objectives: IconFlag,
};

/** The advanced search, in the address with the rest. A day and a time are the reader's own. */
const FILTERS = { by: "", to: "", event: "", period: "", since: "", until: "" };

function asMoment(value: string): string | undefined {
  const moment = value ? new Date(value) : null;
  return moment && !Number.isNaN(moment.getTime()) ? moment.toISOString() : undefined;
}

export default function ActivityLog({ serverRef }: { serverRef: string }) {
  const { can } = useAuth();
  const [url, setUrl] = useUrlState({ q: "", group: "", ...FILTERS });
  const [page, setPage] = useState(0);
  const search = (changes: Partial<typeof url>) => {
    setUrl(changes);
    setPage(0);
  };
  const [q, by, to] = [useDebounced(url.q).trim(), useDebounced(url.by).trim(), useDebounced(url.to).trim()];
  const query = {
    group: url.group || undefined,
    q: q || undefined,
    by: by || undefined,
    to: to || undefined,
    event: url.event || undefined,
    period: url.period || undefined,
    since: asMoment(url.since),
    until: asMoment(url.until),
    limit: PAGE,
    offset: page * PAGE,
  };
  const log = useApi<ActivityPage>(serverPath(serverRef, "/activity-log"), query, { refreshMs: page === 0 ? 10000 : undefined });
  const items = log.data?.items ?? [];
  const tabs = log.data?.group_tabs ?? [];
  const active = Object.keys(FILTERS).filter((key) => url[key as keyof typeof FILTERS]).length;

  // The list comes in again when what is asked for changed and its answer is here - not while the old one is still on
  // screen, and not at a refresh, where only the new lines do (their own .activity-item animation).
  const asked = JSON.stringify(query);
  const shown = useRef({ asked: "", data: undefined as unknown, turn: 0 });
  if (log.data && log.data !== shown.current.data) {
    shown.current = { asked, data: log.data, turn: shown.current.turn + (shown.current.asked === asked ? 0 : 1) };
  }
  const waiting = log.loading && shown.current.asked !== asked;

  return (
    <Card title="Activity" action={page === 0 && !q && !active ? <span className="activity-live">live</span> : undefined} className="spaced">
      <div className="activity-tools">
        <div className="activity-search">
          <SearchInput
            value={url.q}
            onChange={(next) => search({ q: next })}
            placeholder="Player, SteamID, map, weapon, boss…"
            label="Search the activity"
          />
          <AdvancedSearch activeCount={active} onClear={() => search(FILTERS)}>
            <Field label="Who did it">
              <input className="input" value={url.by} placeholder="The killer, the nominator…" onChange={(event) => search({ by: event.target.value })} />
            </Field>
            <Field label="To whom">
              <input className="input" value={url.to} placeholder="The one killed, infected…" onChange={(event) => search({ to: event.target.value })} />
            </Field>
            <Field label="What happened">
              <select className="input" value={url.event} onChange={(event) => search({ event: event.target.value, group: "" })}>
                <option value="">Anything</option>
                {tabs.map(({ group, name }) => (
                  <optgroup key={group} label={name}>
                    {(log.data?.events ?? [])
                      .filter((one) => one.group === group)
                      .map((one) => (
                        <option key={one.event} value={one.event}>
                          {one.display_name}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </select>
            </Field>
            {can("periods.view") && (
              <Field label="On a map, a round, a day…">
                <PeriodFilter
                  serverRef={serverRef}
                  value={url.period}
                  onChange={(next) => search({ period: next })}
                  since={asMoment(url.since)}
                  until={asMoment(url.until)}
                />
              </Field>
            )}
            <Field label="From">
              <input className="input" type="datetime-local" value={url.since} onChange={(event) => search({ since: event.target.value })} />
            </Field>
            <Field label="Until">
              <input className="input" type="datetime-local" value={url.until} onChange={(event) => search({ until: event.target.value })} />
            </Field>
          </AdvancedSearch>
        </div>
        <Tabs
          value={url.group}
          onChange={(next) => search({ group: next, event: "" })}
          options={[
            { value: "", label: "Everything" },
            ...(log.data ? tabs : url.group ? [{ group: url.group, name: url.group }] : []).map((one) => ({ value: one.group, label: one.name })),
          ]}
          label="What to show"
          asSwitch
          wrap
        />
      </div>
      {log.error ? (
        <ErrorBox error={log.error} onRetry={log.reload} />
      ) : !log.data ? (
        <Spinner />
      ) : items.length === 0 ? (
        <Empty>{q || active ? "Nothing matches that search." : "Nothing here yet."}</Empty>
      ) : (
        <ol key={shown.current.turn} className={waiting ? "activity-log waiting" : "activity-log"}>
          {items.map((item, index) => (
            <ActivityRow
              key={item.id}
              item={item}
              icon={tabs.find((tab) => tab.group === item.group)?.icon ?? item.group}
              index={index}
              serverRef={serverRef}
              onPeriod={(period) => search({ ...FILTERS, q: "", group: "", period: String(period) })}
              // the day over the first line of each
              day={index === 0 || dayOf(items[index - 1]) !== dayOf(item) ? dayOf(item) : null}
            />
          ))}
        </ol>
      )}
      {(page > 0 || log.data?.has_more) && (
        <div className="row" style={{ justifyContent: "space-between" }}>
          <button type="button" className="button quiet small" disabled={page === 0} onClick={() => setPage(page - 1)}>
            Newer
          </button>
          <button type="button" className="button quiet small" disabled={!log.data?.has_more} onClick={() => setPage(page + 1)}>
            Older
          </button>
        </div>
      )}
    </Card>
  );
}

function dayOf(item: ActivityItem): string {
  return new Date(item.at).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

/** A sentence: its texts, and its entities as links with their pictures. */
export function Parts({ parts, serverRef }: { parts: ActivityPart[]; serverRef: string }) {
  return (
    <>
      {parts.map((part, index) =>
        part.target_name && part.entity_type ? (
          <Link
            key={index}
            className="activity-entity"
            to={
              part.entity_type === "player"
                ? `/servers/${serverRef}/players/${encodeURIComponent(part.target_name)}`
                : `/servers/${serverRef}/types/${encodeURIComponent(part.entity_type)}/${encodeURIComponent(part.target_name)}`
            }
          >
            {part.entity_type === "player" ? (
              <Thumb src={part.image} name={part.text} size="xs" rounded />
            ) : (
              <SoftImage src={part.image} className="activity-picture" />
            )}
            {part.text}
          </Link>
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </>
  );
}

function ActivityRow({
  item,
  icon,
  index,
  serverRef,
  day,
  onPeriod,
}: {
  item: ActivityItem;
  icon: string;
  index: number;
  serverRef: string;
  day: string | null;
  onPeriod: (period: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  const Mark = ACTIVITY_ICONS[icon] ?? IconPulse;
  // a map that begins is what everything above it happened on: a banner, over its picture when it has one
  const banner = item.banner === true;
  const picture = banner ? imageSource(item.parts.find((part) => part.image)?.image) : undefined;
  return (
    <li className="activity-item" style={{ "--row": Math.min(index, 14) } as CSSProperties}>
      {day && <h3 className="activity-day">{day}</h3>}
      <div className={`activity-line ${item.group}${banner ? " banner" : ""}${open ? " open" : ""}`}>
        {picture && <span className="activity-backdrop" style={{ backgroundImage: `url("${encodeURI(picture)}")` }} aria-hidden="true" />}
        <span className="activity-mark" aria-hidden="true">
          <Mark />
        </span>
        <span className="activity-text">
          <Parts parts={item.parts} serverRef={serverRef} />
        </span>
        {item.more && (
          <button
            type="button"
            className="activity-more"
            aria-expanded={open}
            aria-controls={panel}
            onClick={() => setOpen(!open)}
          >
            {open ? "View less" : "View more"} <IconChevronDown />
          </button>
        )}
        <time className="muted" dateTime={item.at} title={formatDate(item.at)}>
          {new Date(item.at).toLocaleTimeString()}
        </time>
      </div>
      {open && (
        <div className="activity-details" id={panel}>
          <Details id={item.id} serverRef={serverRef} onPeriod={onPeriod} />
        </div>
      )}
    </li>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Details({ id, serverRef, onPeriod }: { id: number; serverRef: string; onPeriod: (period: number) => void }) {
  const { can } = useAuth();
  const { data, error, reload } = useApi<ActivityDetails>(serverPath(serverRef, `/activity-log/${id}`));
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Spinner />;
  const { facts, list, period } = data;
  if (facts.length === 0 && list.length === 0 && !period) return <p className="muted">Nothing more was kept of it.</p>;
  const lasted = facts.some((fact) => fact.label === "Lasted");
  return (
    <>
      <dl className="activity-facts">
        {facts.map((fact) => (
          <Fact key={fact.label} label={fact.label}>
            <Parts parts={fact.parts} serverRef={serverRef} />
          </Fact>
        ))}
        {period && (
          <>
            {!lasted && period.duration_seconds != null && (
              <Fact label={period.is_open ? "Running for" : "Lasted"}>{formatDuration(period.duration_seconds)}</Fact>
            )}
            {period.players_count > 0 && <Fact label="Players">{period.players_count.toLocaleString()}</Fact>}
            {period.numbers.map((one) => (
              <Fact key={one.stat_key} label={one.display_name}>
                {formatTypedValue(one.value, one.type)}
              </Fact>
            ))}
          </>
        )}
      </dl>
      {list.length > 0 && (
        <ol className="activity-list">
          {list.map((parts, index) => (
            <li key={index}>
              <Parts parts={parts} serverRef={serverRef} />
            </li>
          ))}
        </ol>
      )}
      {period && period.stat && period.top.length > 0 && (
        <>
          <h4>Best of it, by {period.stat.display_name}</h4>
          <ol className="activity-list">
            {period.top.map((one) => (
              <li key={one.player.target_name}>
                <Parts parts={[one.player]} serverRef={serverRef} />{" "}
                <strong className={one.value < 0 ? "daily-gain down" : "daily-gain up"}>
                  {one.value > 0 ? "+" : ""}
                  {formatTypedValue(one.value, period.stat!.type)}
                </strong>
              </li>
            ))}
          </ol>
        </>
      )}
      {period && can("periods.view") && (
        <div className="row">
          <button type="button" className="button ghost small" onClick={() => onPeriod(period.id)}>
            What happened in this {period.display_name.toLowerCase()}
          </button>
          <Link className="button ghost small" to={`/servers/${serverRef}/periods/${period.id}`}>
            Its stats
          </Link>
        </div>
      )}
    </>
  );
}
