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
import type {
  EntityLink,
  EntityLinkPage,
  EntityLinkRow,
  EntityLinkSummary,
  EntityLinks as EntityLinksPayload,
} from "../api/types";
import { useState } from "react";

import { useApi } from "../hooks/useApi";
import { Card, Empty, ErrorBox, OnlineDot, Pager, Spinner, Table, Thumb, formatTypedValue } from "./ui";

/**
 * Where a ranking is shown whole. A stat ranking opens the ranked type's Ranking tab, which shows the stat as its
 * value column; a reader without `definitions.view` (that page's permission) gets the players page sorted by it.
 */
export function linkHref(
  serverRef: string,
  code: string,
  targetName: string,
  link: EntityLink,
): string {
  const order = link.order === "asc" ? "&order=asc" : "";
  if (link.source === "breakdown") {
    return (
      `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}` +
      `?tab=players&sort=${encodeURIComponent(link.stat_key)}${order}`
    );
  }
  // only the ones that name this entity (#777): the ranked type's entities, narrowed to them and sorted by the stat
  if (link.info) {
    return (
      `/servers/${serverRef}/types/${encodeURIComponent(link.entity_type)}` +
      `?info=${encodeURIComponent(link.info)}&info_value=${encodeURIComponent(targetName)}` +
      `&stat=${encodeURIComponent(link.stat_key)}${order}`
    );
  }
  // players: the players page ranked by that stat - their playtime, activity, badge and the rest beside it
  if (link.is_player) {
    return `/servers/${serverRef}/players?sort=stat&stat=${encodeURIComponent(link.stat_key)}${order}`;
  }
  return `/servers/${serverRef}/types/${encodeURIComponent(link.entity_type)}?stat=${encodeURIComponent(link.stat_key)}${order}`;
}

function rowHref(serverRef: string, link: EntityLinkSummary, targetName: string): string {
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
                <Link className="small" to={linkHref(serverRef, code, targetName, link)}>
                  See all →
                </Link>
              )
            }
          >
            {link.items.length === 0 ? (
              <Empty>Nobody yet.</Empty>
            ) : (
              <RankingRows serverRef={serverRef} link={link} rows={link.items} headHidden />
            )}
          </Card>
        ))}
      </div>
    </section>
  );
}

/** The rows of one ranking: its position, who (linked to their page) and their value. */
function RankingRows({
  serverRef,
  link,
  rows,
  headHidden = false,
}: {
  serverRef: string;
  link: EntityLinkSummary;
  rows: EntityLinkRow[];
  headHidden?: boolean;
}) {
  return (
    <Table
      align={["right", undefined, "right"]}
      head={["#", link.entity_type_display_name, link.stat.display_name]}
      headHidden={headHidden}
    >
      {rows.map((row) => (
        <tr key={row.target_name}>
          <td className="numeric muted">{row.position}</td>
          <td>
            <span className="cell-main">
              {link.is_player && <OnlineDot online={row.online} label="" />}
              <Thumb src={row.image} name={row.name} size="xs" rounded={link.is_player} fit={link.image_fit} />
              <Link className="truncate" to={rowHref(serverRef, link, row.target_name)}>
                {row.name}
              </Link>
            </span>
          </td>
          <td className="numeric">{formatTypedValue(row.value, link.stat.type)}</td>
        </tr>
      ))}
    </Table>
  );
}

/**
 * One ranking whole, paged: the entity page's own tab for it, beside Overview and Stats. The block on the Overview
 * is its first rows; this is everybody in it.
 */
export function EntityLinkRanking({
  serverRef,
  code,
  targetName,
  linkKey,
}: {
  serverRef: string;
  code: string;
  targetName: string;
  linkKey: string;
}) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<EntityLinkPage>(
    serverPath(
      serverRef,
      `/entities/${encodeURIComponent(code)}/${encodeURIComponent(targetName)}/links/${encodeURIComponent(linkKey)}`,
    ),
    { offset, limit: 50 },
  );
  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;
  return (
    <Card title={data.display_name} bodyClassName="flush">
      {data.items.length === 0 ? (
        <Empty>Nobody yet.</Empty>
      ) : (
        <RankingRows serverRef={serverRef} link={data} rows={data.items} />
      )}
      <Pager total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
    </Card>
  );
}
