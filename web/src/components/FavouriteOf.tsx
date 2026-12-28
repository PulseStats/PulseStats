/**
 * "The favourite of 214 players": how many players have a weapon, a team or a map as their own favourite, and the way
 * to who they are (the Players page, ?favourite=weapon:ak47). The counts are the server's, for every favourite its
 * pack declares (GET .../players/favourites), asked for on their own so that no page waits for them.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { FavouriteHolders } from "../api/types";
import { useApi } from "../hooks/useApi";
import { favouriteLabel } from "./Favourites";
import { Stat } from "./ui";
import { IconPlayerNew } from "./icons";

/** The favourites that name an entity of `entityType` (all of them without one); null asks for nothing. */
export function useFavouriteHolders(serverRef: string, entityType: string | null | undefined): FavouriteHolders[] {
  const found = useApi<{ items: FavouriteHolders[] }>(
    entityType === null ? null : serverPath(serverRef, "/players/favourites"),
    { entity_type: entityType },
  );
  return found.data?.items ?? [];
}

/** The players page narrowed to who has it as their favourite. */
export function favouriteHref(serverRef: string, group: string, targetName: string): string {
  return `/servers/${serverRef}/players?favourite=${encodeURIComponent(`${group}:${targetName}`)}`;
}

/** How many of a favourite's players have this one, as a link to them; a plain 0 when nobody does. */
export function FavouriteCount({
  holders,
  targetName,
  serverRef,
}: {
  holders: FavouriteHolders;
  targetName: string;
  serverRef: string;
}) {
  const players = holders.entities.find((entity) => entity.target_name === targetName)?.players ?? 0;
  if (players === 0) return <span className="muted">0</span>;
  return (
    <Link to={favouriteHref(serverRef, holders.group, targetName)} title="Who they are">
      {players.toLocaleString()}
    </Link>
  );
}

/** One entity's tiles: how many players prefer it, and its place among the others of its type. */
export function FavouriteOfTiles({
  serverRef,
  entityType,
  targetName,
}: {
  serverRef: string;
  entityType: string;
  targetName: string;
}) {
  const favourites = useFavouriteHolders(serverRef, entityType);
  if (favourites.length === 0) return null;
  return (
    <div className="stats-row">
      {favourites.map((holders) => {
        const at = holders.entities.findIndex((entity) => entity.target_name === targetName);
        const players = at < 0 ? 0 : holders.entities[at].players;
        // equal counts share a place
        const place = 1 + holders.entities.filter((entity) => entity.players > players).length;
        return (
          <Stat
            key={holders.group}
            icon={<IconPlayerNew />}
            label={`${favouriteLabel(holders)} of`}
            value={
              <>
                <FavouriteCount holders={holders} targetName={targetName} serverRef={serverRef} />{" "}
                <span className="muted">{players === 1 ? "player" : "players"}</span>
              </>
            }
            hint={
              players > 0
                ? `#${place} of ${holders.entities.length} · ${Math.round((100 * players) / holders.players)}% of the players`
                : "nobody's favourite yet"
            }
          />
        );
      })}
    </div>
  );
}
