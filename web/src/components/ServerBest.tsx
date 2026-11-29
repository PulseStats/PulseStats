/**
 * The best of a server, one of each (#305): its top player, map, weapon, hit group, country, clan — whatever
 * the pack tracks. Each is the first row of that type's own ranking (its main stat, the one its leaderboard opens
 * on), so the card says nothing the leaderboards do not, it only puts the tops of them side by side.
 *
 * A country or a clan has no stat of its own: its #1 is the one whose players together have the most of the stat
 * the server ranks players by (`players_main_stat`, #318), the first row of its own listing.
 *
 * A type with nothing to rank by, a log (chat) and the server itself are left out; a type the viewer may not
 * read, or with nobody ranked yet, simply has no tile.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { CombinedStat, EntityTypeSummary, LeaderboardRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Card, formatValue, imageSource } from "./ui";

export default function ServerBest({ serverRef }: { serverRef: string }) {
  const { can } = useAuth();
  const types = useApi<{ items: EntityTypeSummary[] }>(
    can("definitions.view") || can("players.view") ? serverPath(serverRef, "/entity-types") : null,
  );
  const ranked = (types.data?.items ?? []).filter(
    (type) =>
      (type.main_stat || type.players_main_stat) &&
      !type.is_server &&
      !type.is_log &&
      can(type.is_player ? "players.view" : "entities.view"),
  );
  if (ranked.length === 0) return null;
  return (
    <Card title="The best of this server">
      <div className="best-grid">
        {ranked.map((type) =>
          type.main_stat ? (
            <BestOf key={type.code} serverRef={serverRef} type={type} />
          ) : (
            <BestGroup key={type.code} serverRef={serverRef} type={type} />
          ),
        )}
      </div>
    </Card>
  );
}

/** A country or a clan: the first row of its listing, ranked by its players' main stat added up (#318). */
function BestGroup({ serverRef, type }: { serverRef: string; type: EntityTypeSummary }) {
  const top = useApi<{
    items: (LeaderboardRow & { players_stats?: CombinedStat[] })[];
    players_sorted_by?: string | null;
  }>(serverPath(serverRef, `/entity-types/${encodeURIComponent(type.code)}/entities`), { limit: 1 });
  const row = top.data?.items?.[0];
  const by = top.data?.players_sorted_by;
  const value = row?.players_stats?.find((stat) => stat.stat_key === by);
  if (!row || !value || !value.value) return null;
  return (
    <Tile
      to={`/servers/${serverRef}/types/${encodeURIComponent(type.code)}/${encodeURIComponent(row.target_name)}`}
      image={row.image}
      label={type.display_name}
      name={row.name}
      value={value.value}
      unit={value.display_name}
    />
  );
}

function BestOf({ serverRef, type }: { serverRef: string; type: EntityTypeSummary }) {
  const top = useApi<{ items: LeaderboardRow[] }>(
    serverPath(serverRef, `/entity-types/${encodeURIComponent(type.code)}/leaderboard`),
    // the server's best player is a person: a bot topping the ranking is not who the card is about
    type.is_player ? { limit: 1, bots: "without" } : { limit: 1 },
  );
  const row = top.data?.items?.[0];
  if (!row) return null;
  const to = type.is_player
    ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
    : `/servers/${serverRef}/types/${encodeURIComponent(type.code)}/${encodeURIComponent(row.target_name)}`;
  return (
    <Tile
      to={to}
      image={row.image}
      label={type.display_name}
      name={row.name}
      value={row.value}
      unit={type.main_stat_display_name ?? type.main_stat ?? ""}
    />
  );
}

function Tile({ to, image, label, name, value, unit }: {
  to: string; image: string | null | undefined; label: string; name: string; value: unknown; unit: string;
}) {
  const picture = imageSource(image);
  return (
    <Link className="best-tile" to={to}>
      {picture && <img src={picture} alt="" className="best-image" loading="lazy" />}
      <span className="best-text">
        <span className="muted">#1 of {label}</span>
        <strong className="truncate">{name}</strong>
        <span className="muted">
          {formatValue(value)} {unit}
        </span>
      </span>
    </Link>
  );
}
