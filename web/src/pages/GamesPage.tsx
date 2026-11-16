/**
 * The games, each with its servers.
 *
 * The rule the API hands us as `single_server`: a game with exactly one visible server has no list worth showing,
 * so this page sends the visitor straight to that server. With one game AND one server, `/games` itself redirects
 * — which is what most communities are.
 */
import { Link, Navigate, useParams } from "react-router-dom";

import type { Game } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Card, Empty, ErrorBox, OnlineDot, Spinner, Table } from "../components/ui";

interface GamesPayload {
  items: Game[];
  single_game: string | null;
  players_online: number;
  servers_online: number;
}

export default function GamesPage() {
  const { gameRef } = useParams();
  const games = useApi<GamesPayload>(gameRef ? null : "/api/games", undefined, { refreshMs: 30000 });
  const single = useApi<Game>(gameRef ? `/api/games/${encodeURIComponent(gameRef)}` : null, undefined, {
    refreshMs: 30000,
  });

  const state = gameRef ? single : games;
  if (state.loading && !state.data) return <Spinner />;
  if (state.error) return <ErrorBox error={state.error} onRetry={state.reload} />;

  if (gameRef && single.data) {
    if (single.data.single_server) return <Navigate to={`/servers/${single.data.single_server}`} replace />;
    return <GameCard game={single.data} />;
  }

  const payload = games.data;
  if (!payload) return <Empty />;
  if (payload.items.length === 1 && payload.items[0].single_server) {
    return <Navigate to={`/servers/${payload.items[0].single_server}`} replace />;
  }

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Games</h1>
          <p className="muted">
            {payload.servers_online} server(s) online · {payload.players_online} player(s) playing
          </p>
        </div>
      </header>
      {payload.items.length === 0 ? (
        <Empty>No game is visible to you yet.</Empty>
      ) : (
        payload.items.map((game) => <GameCard key={game.id} game={game} />)
      )}
    </>
  );
}

function GameCard({ game }: { game: Game }) {
  return (
    <Card
      title={
        <span>
          {game.name} <span className="muted">({game.short_name})</span>
          {game.hidden && <Badge>hidden</Badge>}
        </span>
      }
      action={
        <span className="muted">
          {game.servers_online}/{game.servers_count} online · {game.players_online} player(s)
        </span>
      }
    >
      <Table align={[undefined, undefined, "right"]} head={["Server", "Status", "Players", "Map", "Address"]} empty={(game.servers ?? []).length === 0}>
        {(game.servers ?? []).map((server) => (
          <tr key={server.id}>
            <td>
              <Link to={`/servers/${server.short_name}`}>{server.name}</Link>
            </td>
            <td>
              <OnlineDot online={server.is_online} />
            </td>
            <td className="numeric">{server.is_online ? server.players_online : "—"}</td>
            <td className="muted">{server.current_map ?? "—"}</td>
            <td className="muted">{server.address}</td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}
