/**
 * The best of a server, one of each (#305): its top player, map, weapon, hit group, country, clan — whatever
 * the pack tracks. Each is the first row of that type's own ranking (its main stat, the one its leaderboard opens
 * on), so the card says nothing the leaderboards do not, it only puts the tops of them side by side.
 *
 * A type with nothing to rank by, a log (chat) and the server itself are left out; a type the viewer may not
 * read, or with nobody ranked yet, simply has no tile.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityTypeSummary, LeaderboardRow } from "../api/types";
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
      type.main_stat &&
      !type.is_server &&
      !type.is_log &&
      can(type.is_player ? "players.view" : "entities.view"),
  );
  if (ranked.length === 0) return null;
  return (
    <Card title="The best of this server">
      <div className="best-grid">
        {ranked.map((type) => (
          <BestOf key={type.code} serverRef={serverRef} type={type} />
        ))}
      </div>
    </Card>
  );
}

function BestOf({ serverRef, type }: { serverRef: string; type: EntityTypeSummary }) {
  const top = useApi<{ items: LeaderboardRow[] }>(
    serverPath(serverRef, `/entity-types/${encodeURIComponent(type.code)}/leaderboard`),
    { limit: 1 },
  );
  const row = top.data?.items?.[0];
  if (!row) return null;
  const to = type.is_player
    ? `/servers/${serverRef}/players/${encodeURIComponent(row.target_name)}`
    : `/servers/${serverRef}/types/${encodeURIComponent(type.code)}/${encodeURIComponent(row.target_name)}`;
  const picture = imageSource(row.image);
  return (
    <Link className="best-tile" to={to}>
      {picture && <img src={picture} alt="" className="best-image" loading="lazy" />}
      <span className="best-text">
        <span className="muted">#1 of {type.display_name}</span>
        <strong className="truncate">{row.name}</strong>
        <span className="muted">
          {formatValue(row.value)} {type.main_stat_display_name ?? type.main_stat}
        </span>
      </span>
    </Link>
  );
}
