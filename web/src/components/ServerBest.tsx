/**
 * The best of a server, one of each (#305): its top player, map, weapon, hit group, country, clan — whatever
 * the pack tracks. Each is the first row of that type's own ranking (its main stat, the one its leaderboard opens
 * on), so the card says nothing the leaderboards do not, it only puts the tops of them side by side.
 *
 * A country or a clan has no stat of its own: its #1 is the first row of its own listing, ranked by its players'
 * stat (`players_main_stat`, #318) on average or added up, as the type says (`players_ranking_how`).
 *
 * A type with nothing to rank by, a log (chat) and the server itself are left out; a type the viewer may not
 * read, or with nobody ranked yet, simply has no tile.
 *
 * All of it is one request (GET .../best), which the API answers from the same rankings and keeps for a minute:
 * the card used to ask for the types and then one ranking per type on every view of the page.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Card, formatValue, imageSource } from "./ui";

/** One tile of GET /api/servers/{ref}/best: the #1 of one type and the value it is #1 by. */
interface BestTile {
  code: string;
  display_name: string;
  is_player: boolean;
  target_name: string;
  name: string;
  image: string | null;
  value: unknown;
  unit: string;
}

export default function ServerBest({ serverRef }: { serverRef: string }) {
  const { can } = useAuth();
  const best = useApi<{ items: BestTile[] }>(
    can("players.view") || can("entities.view") ? serverPath(serverRef, "/best") : null,
  );
  const tiles = best.data?.items ?? [];
  if (tiles.length === 0) return null;
  return (
    <Card title="The best of this server">
      <div className="best-grid">
        {tiles.map((tile) => (
          <Tile
            key={tile.code}
            to={
              tile.is_player
                ? `/servers/${serverRef}/players/${encodeURIComponent(tile.target_name)}`
                : `/servers/${serverRef}/types/${encodeURIComponent(tile.code)}/${encodeURIComponent(tile.target_name)}`
            }
            image={tile.image}
            label={tile.display_name}
            name={tile.name}
            value={tile.value}
            unit={tile.unit}
          />
        ))}
      </div>
    </Card>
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
