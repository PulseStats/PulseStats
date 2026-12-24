/**
 * The games, each with its servers and its artwork.
 *
 * The rule the API hands us as `single_server`: a game with exactly one visible server has no list worth showing,
 * so this page sends the visitor straight to that server. With one game AND one server, `/games` itself redirects
 * — which is what most communities are.
 *
 * With `games.manage` it is also where a game is added or edited, and where a server is added to one.
 */
import { useEffect, useId, useState } from "react";
import { Link, Navigate, useParams } from "react-router-dom";

import CurrentMap from "../components/CurrentMap";
import { api } from "../api/client";
import type { Game, ServerSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useSite } from "../site/SiteContext";
import { GameDialog, ServerDialog } from "../components/AdminForms";
import { IconChevronDown, IconEdit, IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Banner,
  Can,
  Card,
  ConnectButton,
  Empty,
  ErrorBox,
  OnlineDot,
  SearchInput,
  Spinner,
  Table,
  Thumb,
  useConfirm,
  useToast,
} from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";

interface GamesPayload {
  items: Game[];
  single_game: string | null;
  players_online: number;
  servers_online: number;
}

const GAMES_SEARCH = { q: "" };

export default function GamesPage() {
  const { gameRef } = useParams();
  const games = useApi<GamesPayload>(gameRef ? null : "/api/games", undefined, { refreshMs: 30000 });
  const single = useApi<Game>(gameRef ? `/api/games/${encodeURIComponent(gameRef)}` : null, undefined, {
    refreshMs: 30000,
  });
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(GAMES_SEARCH);
  const search = url.q;
  const setSearch = (value: string) => setUrl({ q: value });
  const [editing, setEditing] = useState<Game | null>(null);
  const [creating, setCreating] = useState(false);
  const [addingServerTo, setAddingServerTo] = useState<Game | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  const state = gameRef ? single : games;
  const reload = () => (gameRef ? single.reload() : games.reload());

  async function remove(game: Game) {
    const confirmed = await confirm({
      title: `Delete ${game.name}?`,
      body: "Only possible while the game has no server left — a game that owns servers owns their history.",
      confirmLabel: "Delete the game",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(`/api/games/${encodeURIComponent(game.short_name)}`);
      toast.success(`${game.name} deleted`);
      reload();
    } catch (caught) {
      toast.failure(`Could not delete ${game.name}`, caught);
    }
  }

  const dialogs = (
    <>
      {confirmDialog}
      {(creating || editing) && (
        <GameDialog
          existing={editing}
          onClose={() => {
            setCreating(false);
            setEditing(null);
          }}
          onSaved={() => {
            setCreating(false);
            setEditing(null);
            reload();
          }}
        />
      )}
      {addingServerTo && (
        <ServerDialog
          existing={null}
          games={[addingServerTo]}
          defaultGame={addingServerTo.short_name}
          onClose={() => setAddingServerTo(null)}
          onSaved={() => {
            setAddingServerTo(null);
            reload();
          }}
        />
      )}
    </>
  );

  if (state.loading && !state.data) return <Spinner />;
  if (state.error) return <ErrorBox error={state.error} onRetry={reload} />;

  if (gameRef && single.data) {
    if (single.data.single_server) return <Navigate to={`/servers/${single.data.single_server}`} replace />;
    return (
      <>
        <GameCard
          game={single.data}
          startOpen
          collapsible={false}
          onEdit={() => setEditing(single.data)}
          onDelete={() => void remove(single.data!)}
          onAddServer={() => setAddingServerTo(single.data)}
        />
        {dialogs}
      </>
    );
  }

  const payload = games.data;
  if (!payload) return <Empty />;
  if (payload.items.length === 1 && payload.items[0].single_server) {
    return <Navigate to={`/servers/${payload.items[0].single_server}`} replace />;
  }

  const needle = search.trim().toLowerCase();
  const visible = needle
    ? payload.items.filter(
        (game) =>
          game.name.toLowerCase().includes(needle) ||
          game.short_name.toLowerCase().includes(needle) ||
          (game.servers ?? []).some((server) => server.name.toLowerCase().includes(needle)),
      )
    : payload.items;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Games</h1>
          <p>
            {payload.servers_online} server(s) online · {payload.players_online} player(s) playing
          </p>
        </div>
        <Can permission="games.manage">
          <button type="button" className="button" onClick={() => setCreating(true)}>
            <IconPlus /> New game
          </button>
        </Can>
      </header>

      {payload.items.length > 1 && (
        <div className="toolbar">
          <SearchInput value={search} onChange={setSearch} placeholder="Search a game or a server" />
        </div>
      )}

      {payload.items.length === 0 ? (
        <Empty>
          No game is visible to you yet.{" "}
          <Can permission="games.manage">Add one, then add the servers that run it.</Can>
        </Empty>
      ) : visible.length === 0 ? (
        <Empty>Nothing matches “{search}”.</Empty>
      ) : (
        visible.map((game) => (
          <GameCard
            key={game.id}
            game={game}
            // one game has nothing to fold away, and a search that matched a server should show it
            startOpen={
              visible.length === 1 ||
              (needle !== "" && (game.servers ?? []).some((server) => server.name.toLowerCase().includes(needle)))
            }
            onEdit={() => setEditing(game)}
            onDelete={() => void remove(game)}
            onAddServer={() => setAddingServerTo(game)}
          />
        ))
      )}
      {dialogs}
    </>
  );
}

/**
 * One game: its banner, and its servers. When the operator chose it (Website page, Website.FoldGameServers) they
 * are behind "Show servers": a community with several games opens this page to pick one, and a table per game
 * is a long scroll of rows before any choice is made. One game alone (or a game a search matched by one of its
 * servers) starts open. Off, the default, every game lists its servers as it always did.
 */
function GameCard({
  game,
  startOpen = false,
  collapsible = true,
  onEdit,
  onDelete,
  onAddServer,
}: {
  game: Game;
  startOpen?: boolean;
  /** false on the game's own page: its servers are the page, nothing to fold. */
  collapsible?: boolean;
  onEdit: () => void;
  onDelete: () => void;
  onAddServer: () => void;
}) {
  const servers = game.servers ?? [];
  // folded only when the operator asked for it: otherwise every server is listed, as it always was
  const folds = useSite().site.fold_game_servers && collapsible;
  const [open, setOpen] = useState(startOpen || !folds);
  const listId = useId();
  useEffect(() => {
    if (startOpen || !folds) setOpen(true);
  }, [startOpen, folds]);
  return (
    <section style={{ marginBottom: "1.5rem" }}>
      <Banner src={game.image}>
        <Thumb src={game.thumbnail ?? game.image} name={game.name} size="lg" />
        <div style={{ minWidth: 0, flex: 1 }}>
          <h2 style={{ fontSize: "1.2rem" }}>
            {game.name} <span className="muted">({game.short_name})</span>
            {game.hidden && <Badge tone="warn">hidden</Badge>}
          </h2>
          <p className="muted flush">
            {game.servers_online}/{game.servers_count} online · {game.players_online} player(s)
          </p>
          {folds && servers.length > 0 && (
            <button
              type="button"
              className={`button ghost small game-servers-toggle${open ? " open" : ""}`}
              aria-expanded={open}
              aria-controls={listId}
              onClick={() => setOpen(!open)}
            >
              {open ? "Hide servers" : `Show servers (${servers.length})`}
              <IconChevronDown className="game-servers-caret" />
            </button>
          )}
        </div>
        <Can permission="games.manage">
          <div className="row" style={{ alignItems: "flex-start" }}>
            <button type="button" className="button ghost small" onClick={onAddServer}>
              <IconPlus /> Server
            </button>
            <button type="button" className="button ghost small" aria-label={`Edit ${game.name}`} onClick={onEdit}>
              <IconEdit />
            </button>
            <button
              type="button"
              className="button ghost small"
              aria-label={`Delete ${game.name}`}
              onClick={onDelete}
            >
              <IconTrash />
            </button>
          </div>
        </Can>
      </Banner>

      {(open || servers.length === 0) && (
        <Card bodyClassName="flush" className={folds ? "game-servers" : ""}>
          <div id={listId}>
            <Table
              align={[undefined, undefined, "right"]}
              head={["Server", "Status", "Players", "Map", "Address", ""]}
              empty={servers.length === 0}
            >
              {servers.map((server: ServerSummary) => (
                <tr key={server.id}>
                  <td>
                    <span className="cell-main">
                      <Thumb src={server.thumbnail ?? server.image} name={server.name} size="sm" />
                      <Link to={`/servers/${server.short_name}`} className="truncate">
                        {server.name}
                      </Link>
                      {server.disabled && <Badge tone="warn">disabled</Badge>}
                      {server.hidden && <Badge>hidden</Badge>}
                    </span>
                  </td>
                  <td>
                    <OnlineDot online={server.is_online} />
                  </td>
                  <td className="numeric">{server.is_online ? server.players_online : "—"}</td>
                  <td className="muted">
                <CurrentMap server={server} />
              </td>
                  <td className="muted mono">{server.address}</td>
                  <td className="shrink">
                    {/* the address was already here as text to copy by hand, which is the one thing a stats site
                        exists to make unnecessary */}
                    <ConnectButton address={server.address} name={server.name} />
                  </td>
                </tr>
              ))}
            </Table>
          </div>
        </Card>
        )}
    </section>
  );
}
