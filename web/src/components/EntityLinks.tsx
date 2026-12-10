/**
 * "Most FN P90 kills" on the P90's page: the rankings an entity links to (`data.links` of the entity or of its type,
 * see the daemon's entity/links.py).
 *
 * A player's profile says which weapon is their favourite; this is the other side of the same stats - the weapon's
 * page saying who uses it most, the team's who plays it most, the map's who did the most on it. Each block is the
 * first rows of a ranking the panel already has, so "See all" opens that ranking whole: the players page sorted by
 * the stat, a type's Ranking tab, or the map's own Players tab sorted by the column.
 *
 * Nothing is drawn while there is nothing to rank: an entity whose type links to nothing, or whose rankings are all
 * still empty, keeps the page it had.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityLink, EntityLinks as EntityLinksPayload } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, OnlineDot, Table, Thumb, formatTypedValue } from "./ui";

/**
 * Where a ranking is shown whole. A stat ranking opens the ranked type's Ranking tab, which shows the stat as its
 * value column; a reader without `definitions.view` (that page's permission) gets the players page sorted by it.
 */
export function linkHref(
  serverRef: string,
  code: string,
  targetName: string,
  link: EntityLink,
  canSeeTypes = true,
): string {
  const order = link.order === "asc" ? "&order=asc" : "";
  if (link.source === "breakdown") {
    return (
      `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}` +
      `?tab=players&sort=${encodeURIComponent(link.stat_key)}${order}`
    );
  }
  if (link.is_player && !canSeeTypes) {
    return `/servers/${serverRef}/players?stat=${encodeURIComponent(link.stat_key)}${order}`;
  }
  return `/servers/${serverRef}/types/${encodeURIComponent(link.entity_type)}?stat=${encodeURIComponent(link.stat_key)}${order}`;
}

function rowHref(serverRef: string, link: EntityLink, targetName: string): string {
  return link.is_player
    ? `/servers/${serverRef}/players/${encodeURIComponent(targetName)}`
    : `/servers/${serverRef}/types/${encodeURIComponent(link.entity_type)}/${encodeURIComponent(targetName)}`;
}

export default function EntityLinks({
  serverRef,
  code,
  targetName,
}: {
  serverRef: string;
  code: string;
  targetName: string;
}) {
  const { can } = useAuth();
  const { data, error, reload } = useApi<EntityLinksPayload>(
    serverPath(serverRef, `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/links`),
  );
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  const links = data?.items ?? [];
  // a page of empty blocks says nothing: one ranking with somebody in it is worth showing the empty ones beside it
  if (!links.some((link) => link.items.length > 0)) return null;
  return (
    <section className="entity-links" aria-label="Rankings">
      <div className="links-grid">
        {links.map((link) => (
          <Card
            key={link.key}
            title={link.display_name}
            bodyClassName="flush"
            action={
              link.items.length > 0 && (
                <Link className="small" to={linkHref(serverRef, code, targetName, link, can("definitions.view"))}>
                  See all →
                </Link>
              )
            }
          >
            {link.items.length === 0 ? (
              <Empty>Nobody yet.</Empty>
            ) : (
              <Table
                align={["right", undefined, "right"]}
                head={["#", link.entity_type_display_name, link.stat.display_name]}
                headHidden
              >
                {link.items.map((row) => (
                  <tr key={row.target_name}>
                    <td className="numeric muted">{row.position}</td>
                    <td>
                      <span className="cell-main">
                        {link.is_player && <OnlineDot online={row.online} label="" />}
                        <Thumb
                          src={row.image}
                          name={row.name}
                          size="xs"
                          rounded={link.is_player}
                          fit={link.image_fit}
                        />
                        <Link className="truncate" to={rowHref(serverRef, link, row.target_name)}>
                          {row.name}
                        </Link>
                      </span>
                    </td>
                    <td className="numeric">{formatTypedValue(row.value, link.stat.type)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
        ))}
      </div>
    </section>
  );
}
