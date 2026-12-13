/**
 * The ladder of badges on a server's overview (the "ladder" section): every badge in the order of the skill it takes,
 * its emblem, that skill and how many players wear it, each a link to its page - so a visitor sees at a glance what
 * there is to climb, and where everybody stands.
 *
 * It reads the badge type's own listing (`.../entity-types/badge/entities`): a server whose packs have no badges has
 * nothing to show, and the section draws nothing. The order is the badges' Skill needed (`min_skill`), the number an
 * admin edits on a badge's page.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityRow, Page } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconLadder } from "./icons";
import { Card, imageSource } from "./ui";

function needed(row: EntityRow): number {
  const value = (row.infos ?? []).find((info) => info.info_key === "min_skill")?.value;
  return typeof value === "number" ? value : Number.MAX_SAFE_INTEGER;
}

export default function BadgeLadder({ serverRef }: { serverRef: string }) {
  const badges = useApi<Page<EntityRow>>(serverPath(serverRef, "/entity-types/badge/entities"), { limit: 50 });
  const rows = [...(badges.data?.items ?? [])].sort((left, right) => needed(left) - needed(right));
  if (badges.error || rows.length === 0) return null;
  const wearers = rows.reduce((sum, row) => sum + (row.players_count ?? 0), 0);
  return (
    <Card
      title={
        <span className="row">
          <IconLadder /> Badges
        </span>
      }
      action={
        <Link className="button ghost small" to={`/servers/${serverRef}/types/badge`}>
          Every badge
        </Link>
      }
    >
      <p className="muted flush ladder-intro">
        {rows.length} badges to climb, from {rows[0].name} to {rows[rows.length - 1].name}. A player's skill decides
        which one they wear{wearers ? `, and ${wearers.toLocaleString()} ${wearers === 1 ? "player wears" : "players wear"} one here` : ""}.
      </p>
      <ol className="badge-ladder">
        {rows.map((row) => {
          const skill = needed(row);
          return (
            <li key={row.target_name}>
              <Link className="badge-step" to={`/servers/${serverRef}/types/badge/${encodeURIComponent(row.target_name)}`}>
                {row.image ? <img src={imageSource(row.image)} alt="" /> : <span className="badge-step-blank" />}
                <span className="badge-step-name">{row.name}</span>
                <span className="badge-step-need">
                  {skill === Number.MAX_SAFE_INTEGER ? "—" : skill === 0 ? "Everyone" : `${skill.toLocaleString()} skill`}
                </span>
                <span className="badge-step-count">
                  {(row.players_count ?? 0).toLocaleString()} {(row.players_count ?? 0) === 1 ? "player" : "players"}
                </span>
              </Link>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}
