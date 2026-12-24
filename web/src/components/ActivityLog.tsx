/**
 * The Activity tab of a server's page: what happened on it, newest first - who joined and left, who killed whom, the
 * maps, their nominations, the boss fights. The sentences are the API's (each pack words its own events); this draws
 * them with every player, map and weapon a link, and asks again every ten seconds while the newest are on screen.
 *
 * It is searched by name (a player, a map, a weapon, a boss) and narrowed to one kind of thing, both kept in the
 * address. A line that has details opens them: how long a map or a round was and who was best in it, who hit a boss.
 */
import { useId, useState, type ComponentType, type ReactNode } from "react";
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
import {
  Card,
  Empty,
  ErrorBox,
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

/** The groups the packs that come with PulseStats use; one a pack makes up gets the plain mark. */
const ICONS: Record<string, ComponentType> = {
  joins: IconPlayers,
  kills: IconKill,
  infections: IconInfection,
  bosses: IconBoss,
  maps: IconMap,
  nominations: IconTrophy,
  rounds: IconFlag,
  objectives: IconFlag,
};

function title(group: string): string {
  return group.charAt(0).toUpperCase() + group.slice(1).replace(/_/g, " ");
}

export default function ActivityLog({ serverRef }: { serverRef: string }) {
  const [url, setUrl] = useUrlState({ q: "", group: "" });
  const [page, setPage] = useState(0);
  const q = useDebounced(url.q).trim();
  const log = useApi<ActivityPage>(
    serverPath(serverRef, "/activity-log"),
    { group: url.group || undefined, q: q || undefined, limit: PAGE, offset: page * PAGE },
    { refreshMs: page === 0 ? 10000 : undefined },
  );
  const items = log.data?.items ?? [];

  return (
    <Card title="Activity" action={page === 0 && !q ? <span className="activity-live">live</span> : undefined} className="spaced">
      <div className="activity-tools">
        <SearchInput
          value={url.q}
          onChange={(next) => {
            setUrl({ q: next });
            setPage(0);
          }}
          placeholder="Player, SteamID, map, weapon, boss…"
          label="Search the activity"
        />
        <Tabs
          value={url.group}
          onChange={(next) => {
            setUrl({ group: next });
            setPage(0);
          }}
          options={[
            { value: "", label: "Everything" },
            ...(log.data?.groups ?? (url.group ? [url.group] : [])).map((one) => ({ value: one, label: title(one) })),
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
        <Empty>{q ? `Nothing with “${q}” in it.` : "Nothing here yet."}</Empty>
      ) : (
        <ol className="activity-log">
          {items.map((item, index) => (
            <ActivityRow
              key={item.id}
              item={item}
              serverRef={serverRef}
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
function Parts({ parts, serverRef }: { parts: ActivityPart[]; serverRef: string }) {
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

function ActivityRow({ item, serverRef, day }: { item: ActivityItem; serverRef: string; day: string | null }) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  const Mark = ICONS[item.group] ?? IconPulse;
  // a map that begins is what everything above it happened on: a banner, over its picture when it has one
  const banner = item.event === "map_start";
  const picture = banner ? imageSource(item.parts.find((part) => part.image)?.image) : undefined;
  return (
    <li className="activity-item">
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
          <Details id={item.id} serverRef={serverRef} />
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

function Details({ id, serverRef }: { id: number; serverRef: string }) {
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
        <Link className="button ghost small" to={`/servers/${serverRef}/periods/${period.id}`}>
          Everything of this {period.display_name.toLowerCase()}
        </Link>
      )}
    </>
  );
}
