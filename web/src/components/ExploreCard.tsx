/**
 * "Explore" on the dashboard: what there is to see here, one tile each - the ranking, the badges, the clans and the
 * countries, the awards, two players side by side, the maps and the weapons - each a link into the server it is about.
 * A visitor who came for one number finds the rest of the site; an admin sees what PulseStats gives their players.
 *
 * Only what the visitor may open is offered, and only when there is a server to open it on (the first one listed, or
 * the only one).
 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import { IconAwards, IconGames, IconLadder, IconPlayers, IconPulse, IconTrophy, IconTypes } from "./icons";
import { Card } from "./ui";

interface Tile {
  to: string;
  icon: ReactNode;
  title: string;
  text: string;
  permission?: string;
}

export default function ExploreCard({ serverRef }: { serverRef: string | null }) {
  const { can } = useAuth();
  if (!serverRef) return null;
  const server = `/servers/${encodeURIComponent(serverRef)}`;
  const tiles: Tile[] = [
    { to: `${server}/players`, icon: <IconTrophy />, title: "The ranking", text: "Every player by skill, today's too, with their trend.", permission: "players.view" },
    { to: `${server}/types/badge`, icon: <IconLadder />, title: "Badges", text: "Twelve steps from Recruit to Legend: see who wears which.", permission: "entities.view" },
    { to: `${server}/types/clan`, icon: <IconPlayers />, title: "Clans and countries", text: "Groups ranked by what their players do together.", permission: "entities.view" },
    { to: "/awards", icon: <IconAwards />, title: "Awards", text: "Who won the map, the day and the week.", permission: "periods.view" },
    { to: `${server}/compare`, icon: <IconPulse />, title: "Compare players", text: "Two to four players side by side, and who killed whom.", permission: "players.view" },
    { to: `${server}/types/map`, icon: <IconTypes />, title: "Maps and weapons", text: "What is played most, and who is best on each.", permission: "entities.view" },
    { to: "/games", icon: <IconGames />, title: "Games and servers", text: "Every server, who is on it, and how to join.", permission: undefined },
  ];
  const shown = tiles.filter((tile) => !tile.permission || can(tile.permission));
  if (shown.length === 0) return null;
  return (
    <Card title="Explore">
      <div className="explore-grid">
        {shown.map((tile) => (
          <Link key={tile.title} className="explore-tile" to={tile.to}>
            <span className="explore-icon">{tile.icon}</span>
            <span className="explore-title">{tile.title}</span>
            <span className="explore-text">{tile.text}</span>
          </Link>
        ))}
      </div>
    </Card>
  );
}
