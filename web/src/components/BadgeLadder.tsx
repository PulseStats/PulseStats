/**
 * The ladder of badges on a server's overview (the "ladder" section, shown unless the server's ShowBadgesOnOverview
 * is off): every badge in its order on the ladder, its emblem, what it takes and how many players wear it, each a
 * link to its page - so a visitor sees at a glance what there is to climb, and where everybody stands.
 *
 * It reads the badge type's own listing (`.../entity-types/badge/entities`): a server whose packs have no badges has
 * nothing to show, and the section draws nothing. What a badge takes is its two infos, edited on its page - its
 * Stat (`stat`: skill unless it says otherwise, playtime, kills...) and how much of it it Needs (`needed`) - and its
 * place is its Order. `stats` (the server's `badges.stats`) names those stats and says their type, so a play time
 * reads "10h played" and not "36000".
 *
 * A server can have several ladders, which a player climbs at once - the badges (skill) and the playtime badges -:
 * the overview draws one of these per ladder (the server's `badges.ladders`), `entityType` naming its type.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityRow, Page } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconLadder } from "./icons";
import { Card, formatTypedValue, imageSource } from "./ui";

type BadgeStats = Record<string, { display_name: string; type: string }>;

function info(row: EntityRow, key: string): unknown {
  return (row.infos ?? []).find((item) => item.info_key === key)?.value;
}

function numberInfo(row: EntityRow, key: string): number | null {
  const value = info(row, key);
  return typeof value === "number" ? value : null;
}

/** "Everyone", "1,500 skill", "10h Play time": what one badge takes. */
function requirement(row: EntityRow, stats: BadgeStats): string {
  const needed = numberInfo(row, "needed") ?? numberInfo(row, "min_skill");
  if (needed === null) return "—";
  if (needed <= 0) return "Everyone";
  const key = typeof info(row, "stat") === "string" && info(row, "stat") ? String(info(row, "stat")) : "skill";
  const stat = stats[key];
  const name = (stat?.display_name ?? key).toLowerCase();
  return `${formatTypedValue(needed, stat?.type ?? "int")} ${name}`;
}

export default function BadgeLadder({
  serverRef,
  stats = {},
  entityType = "badge",
  title = "Badges",
}: {
  serverRef: string;
  stats?: BadgeStats;
  entityType?: string;
  title?: string;
}) {
  const badges = useApi<Page<EntityRow>>(
    serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType)}/entities`),
    { limit: 50 },
  );
  const place = (row: EntityRow) => [numberInfo(row, "order") ?? Number.MAX_SAFE_INTEGER,
    numberInfo(row, "needed") ?? numberInfo(row, "min_skill") ?? 0];
  const rows = [...(badges.data?.items ?? [])].sort((left, right) => {
    const [a, b] = [place(left), place(right)];
    return a[0] - b[0] || a[1] - b[1];
  });
  if (badges.error || rows.length === 0) return null;
  const wearers = rows.reduce((sum, row) => sum + (row.players_count ?? 0), 0);
  const kinds = new Set(rows.map((row) => String(info(row, "stat") || "skill")));
  const decides = kinds.size === 1 ? `A player's ${(stats[[...kinds][0]]?.display_name ?? [...kinds][0]).toLowerCase()}`
    : "What a player has reached";
  return (
    <Card
      title={
        <span className="row">
          <IconLadder /> {title}
        </span>
      }
      action={
        <Link className="button ghost small" to={`/servers/${serverRef}/types/${entityType}`}>
          Every badge
        </Link>
      }
    >
      <p className="muted flush ladder-intro">
        {rows.length} badges to climb, from {rows[0].name} to {rows[rows.length - 1].name}. {decides} decides which
        one they wear{wearers ? `, and ${wearers.toLocaleString()} ${wearers === 1 ? "player wears" : "players wear"} one here` : ""}.
      </p>
      <ol className="badge-ladder">
        {rows.map((row) => (
          <li key={row.target_name}>
            <Link
              className="badge-step"
              to={`/servers/${serverRef}/types/${entityType}/${encodeURIComponent(row.target_name)}`}
            >
              {row.image ? <img src={imageSource(row.image)} alt="" /> : <span className="badge-step-blank" />}
              <span className="badge-step-name">{row.name}</span>
              <span className="badge-step-need">{requirement(row, stats)}</span>
              <span className="badge-step-count">
                {(row.players_count ?? 0).toLocaleString()} {(row.players_count ?? 0) === 1 ? "player" : "players"}
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </Card>
  );
}
