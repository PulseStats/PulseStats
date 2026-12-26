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

import type { Favourite, FavouriteRanked, ImageFit } from "../api/types";
import { Card, Empty, Thumb, formatTypedValue } from "./ui";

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

/** How many of a ranking the card itself lists; the rest are on the favourite's page. */
const SHOWN = 5;

function Named({
  entry,
  type,
  fit,
  serverRef,
}: {
  entry: Pick<FavouriteRanked, "target_name" | "name" | "image">;
  type: string;
  fit?: ImageFit;
  serverRef: string;
}) {
  const name = entry.name ?? entry.target_name;
  return (
    <>
      <Thumb src={entry.image} name={name} size="xs" fit={fit} />
      <Link
        to={`/servers/${serverRef}/types/${encodeURIComponent(type)}/${encodeURIComponent(entry.target_name)}`}
        className="truncate"
      >
        {name}
      </Link>
    </>
  );
}

export default function Favourites({
  favourites,
  serverRef,
  title = "Favourites",
  owner,
  all = false,
}: {
  favourites: Favourite[];
  serverRef: string;
  title?: string;
  /** The page they are on ("/players/<id>", "/types/map/<name>"): each label opens that favourite's own page under it. */
  owner: string;
  /** List everything each one ranks, not only the first: every team that won on a map. */
  all?: boolean;
}) {
  if (favourites.length === 0) return null;
  return (
    <Card title={title}>
      <div className="stats-row flush">
        {favourites.map((favourite) => {
          const shown = all ? favourite.ranking.slice(0, SHOWN) : [];
          const more = all ? favourite.ranking.length - shown.length : 0;
          const page = `/servers/${serverRef}${owner}/favourites/${encodeURIComponent(favourite.group)}`;
          return (
            <div className="favourite" key={favourite.group}>
              <Link className="muted favourite-label" to={page} title="The whole ranking">
                {favouriteLabel(favourite)} →
              </Link>
              {favourite.target_name === null ? (
                <Empty>Nothing yet</Empty>
              ) : all ? (
                <>
                  {shown.map((entry) => (
                    <span key={entry.target_name} className="cell-main favourite-entry">
                      <Named entry={entry} type={favourite.entity_type} fit={favourite.image_fit} serverRef={serverRef} />
                      <strong className="numeric">
                        {entry.type ? formatTypedValue(entry.value, entry.type) : Math.round(entry.value).toLocaleString()}
                      </strong>
                    </span>
                  ))}
                  {more > 0 && (
                    <Link to={page} className="muted">
                      {more} more
                    </Link>
                  )}
                </>
              ) : (
                <span
                  className="cell-main"
                  title={`From ${favourite.stat_keys.join(", ")} · ${favourite.ranking
                    .map((row) => `${row.name ?? row.target_name}: ${row.type ? formatTypedValue(row.value, row.type) : Math.round(row.value).toLocaleString()}`)
                    .join(" · ")}`}
                >
                  <Named
                    entry={{ target_name: favourite.target_name, name: favourite.name, image: favourite.image }}
                    type={favourite.entity_type}
                    fit={favourite.image_fit}
                    serverRef={serverRef}
                  />
                </span>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}
