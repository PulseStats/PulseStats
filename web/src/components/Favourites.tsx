/**
 * "Favourite team: Zombies. Favourite weapon: AK-47."
 *
 * A pack has many stats on one type that are each really about one entity of another type: `infections` is
 * about the zombies, `humans_time` about the humans, `damage_weapon_ak47` about the ak47. Tagging each with
 * `value_config.category` says so, and the daemon then adds them up per group and answers which one wins
 * (see the daemon's entity/stat/stat.py and EntityType.favourites).
 *
 * This renders those answers. Each tile links to the winning entity's own page, because "favourite map:
 * ze_frostdrake" is a thing you then want to click. A group where everything is still zero says so instead of
 * naming the alphabetically first entity, which would be an answer nobody asked for.
 *
 * The group's label is the entity type's display name when the pack did not name a group of its own; when it
 * did - a pack asking "favourite team by time" and "favourite team by kills" at once - the group's own name is
 * what tells the two tiles apart, so it is shown.
 */
import { Link } from "react-router-dom";

import type { Favourite } from "../api/types";
import { Card, Empty, Thumb } from "./ui";

/**
 * The pack's own title when it gave one ("Favourite team"); otherwise a group name the pack did not choose is
 * just the entity type, and then the type's own label reads better.
 */
export function favouriteLabel(favourite: Pick<Favourite, "display_name" | "group"> & {
  entity_type?: string;
  entity_type_display_name: string | null;
}): string {
  if (favourite.display_name) return favourite.display_name;
  if (favourite.entity_type === undefined || favourite.group === favourite.entity_type) {
    return favourite.entity_type_display_name ?? favourite.entity_type ?? favourite.group;
  }
  return favourite.group.replace(/_/g, " ");
}

export default function Favourites({
  favourites,
  serverRef,
  title = "Favourites",
  player,
}: {
  favourites: Favourite[];
  serverRef: string;
  title?: string;
  /** A player's SteamID: each tile's label then opens that favourite's own page (podium, whole ranking). */
  player?: string;
}) {
  if (favourites.length === 0) return null;
  return (
    <Card title={title}>
      <div className="stats-row flush">
        {favourites.map((favourite) => {
          const href =
            favourite.target_name &&
            `/servers/${serverRef}/types/${encodeURIComponent(favourite.entity_type)}` +
              `/${encodeURIComponent(favourite.target_name)}`;
          return (
            <div className="favourite" key={favourite.group}>
              {player ? (
                <Link
                  className="muted favourite-label"
                  to={`/servers/${serverRef}/players/${encodeURIComponent(player)}/favourites/${encodeURIComponent(favourite.group)}`}
                  title="The whole ranking"
                >
                  {favouriteLabel(favourite)} →
                </Link>
              ) : (
                <span className="muted favourite-label">{favouriteLabel(favourite)}</span>
              )}
              {favourite.target_name === null ? (
                <Empty>Nothing yet</Empty>
              ) : (
                <span
                  className="cell-main"
                  title={`From ${favourite.stat_keys.join(", ")} · ${favourite.ranking
                    .map((row) => `${row.name ?? row.target_name}: ${Math.round(row.value).toLocaleString()}`)
                    .join(" · ")}`}
                >
                  <Thumb
                    src={favourite.image}
                    name={favourite.name ?? favourite.target_name}
                    size="xs"
                    fit={favourite.image_fit}
                  />
                  {href ? (
                    <Link to={href} className="truncate">
                      {favourite.name ?? favourite.target_name}
                    </Link>
                  ) : (
                    <span className="truncate">{favourite.name ?? favourite.target_name}</span>
                  )}
                </span>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}
