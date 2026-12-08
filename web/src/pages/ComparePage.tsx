/**
 * Players side by side: two to four of them, every stat in a row, the leader of each row marked.
 *
 * "Am I better than my friend" is the one question a profile cannot answer, since a profile only ever shows one
 * of them, and switching tabs between two profiles to compare their K/D is what people did instead. The page is
 * a URL (`?players=a,b`), so a comparison is something to paste in a chat to settle an argument.
 *
 * The leader of a row is the highest value, the way every leaderboard of the server ranks that stat: a pack has
 * no "lower is better", so the page does not guess one for deaths. Under the table, what they did to each
 * other: how many times each of them killed (infected, backstabbed...) the other, from the event log.
 *
 * A player's profile has a Compare button that opens this page with them already picked: the reader picks the
 * other one by name, with the same search as everywhere else.
 */
import { useState, type ReactNode } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { ComparedPlayer, ComparedStat, PlayerComparison } from "../api/types";
import { useApi } from "../hooks/useApi";
import PlayerPicker from "../components/PlayerPicker";
import {
  Card,
  Chip,
  Empty,
  ErrorBox,
  LiveDuration,
  OnlineDot,
  Spinner,
  Table,
  Thumb,
  formatAgo,
  formatDate,
  formatTypedValue,
} from "../components/ui";

/** As many as the API compares at once. */
const MAX_PLAYERS = 4;

export default function ComparePage() {
  const { serverRef = "" } = useParams();
  const [params, setParams] = useSearchParams();
  // the names the reader already knows (the profile the Compare button was on, a pick), until the API names them
  const location = useLocation();
  const [known, setKnown] = useState<Record<string, string>>(
    () => ((location.state as { names?: Record<string, string> } | null)?.names ?? {}),
  );
  const [everyStat, setEveryStat] = useState(false);

  const chosen = (params.get("players") ?? "")
    .split(",")
    .map((name) => name.trim())
    .filter((name, index, all) => name && all.indexOf(name) === index)
    .slice(0, MAX_PLAYERS);
  const setChosen = (next: string[]) => setParams(next.length ? { players: next.join(",") } : {}, { replace: true });

  const { data, error, loading, reload } = useApi<PlayerComparison>(
    chosen.length >= 2 ? serverPath(serverRef, "/players/compare") : null,
    { players: chosen.join(",") },
  );
  const comparison = data && sameOrder(data.players, chosen) ? data : null;
  const nameOf = (target: string) =>
    comparison?.players.find((player) => player.target_name === target)?.name ?? known[target] ?? target;

  const picker =
    chosen.length < MAX_PLAYERS ? (
      <PlayerPicker
        id="compare-player"
        serverRef={serverRef}
        exclude={chosen}
        label="Add a player to the comparison"
        placeholder={chosen.length === 0 ? "A player's name or SteamID" : "Compare with…"}
        onPick={(target, name) => {
          setKnown((before) => ({ ...before, [target]: name }));
          setChosen([...chosen, target]);
        }}
      />
    ) : null;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Compare players</h1>
          <p className="muted">
            <Link to={`/servers/${serverRef}/players`}>players</Link> · up to {MAX_PLAYERS} side by side
          </p>
        </div>
        {chosen.length >= 2 && (
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        )}
      </header>

      <div className="toolbar compare-picks">
        {chosen.map((target) => (
          <Chip key={target} onRemove={() => setChosen(chosen.filter((one) => one !== target))}>
            {nameOf(target)}
          </Chip>
        ))}
        {picker}
      </div>

      {chosen.length < 2 ? (
        <Empty>
          {chosen.length === 0
            ? "Pick two players to put them side by side."
            : `Pick somebody to compare ${nameOf(chosen[0])} with.`}
        </Empty>
      ) : error ? (
        <ErrorBox error={error} onRetry={reload} />
      ) : !comparison ? (
        loading ? <Spinner /> : <Empty />
      ) : (
        <ComparisonView
          comparison={comparison}
          serverRef={serverRef}
          everyStat={everyStat}
          onEveryStat={setEveryStat}
        />
      )}
    </>
  );
}

/** A response is only shown for the players it is about: picking a third one keeps the two on screen meanwhile. */
function sameOrder(players: ComparedPlayer[], chosen: string[]): boolean {
  return players.length === chosen.length && players.every((player, index) => player.target_name === chosen[index]);
}

function ComparisonView({
  comparison,
  serverRef,
  everyStat,
  onEveryStat,
}: {
  comparison: PlayerComparison;
  serverRef: string;
  everyStat: boolean;
  onEveryStat: (value: boolean) => void;
}) {
  const { players, stats } = comparison;
  // the stats a profile leads with (main and leaderboard ones), and every other one behind a switch: a pack can
  // have a hundred, most of them a weapon's headshots
  const leading = stats.filter((stat) => stat.is_main || stat.is_leaderboard);
  const shown = everyStat || leading.length === 0 ? stats : leading;
  const wins = players.map((player) => shown.filter((stat) => stat.best.includes(player.target_name)).length);
  const align = [undefined, ...players.map(() => "right" as const)];
  const head = [
    "",
    ...players.map((player) => (
      <span key={player.target_name} className="compare-player">
        <Thumb src={player.image} name={player.name} size="sm" rounded />
        <Link to={`/servers/${serverRef}/players/${encodeURIComponent(player.target_name)}`} className="truncate">
          {player.name}
        </Link>
        <OnlineDot online={player.online} label="" />
      </span>
    )),
  ];
  // the facts that are not stats, with the leader marked where "more" is plainly better
  const rankPositions = players.map((player) => player.rank?.position ?? null);
  const facts: { label: string; cells: ReactNode[]; best: number[] }[] = [
    {
      label: comparison.ranked_by ? `Rank by ${comparison.ranked_by.display_name}` : "Rank",
      cells: rankPositions.map((position) => (position ? `#${position.toLocaleString()}` : "—")),
      best: leaders(rankPositions.map((position) => (position ? -position : null))),
    },
    {
      label: "Playtime",
      cells: players.map((player) => <LiveDuration key={player.target_name} seconds={player.playtime.total} live={player.online} />),
      best: leaders(players.map((player) => player.playtime.total ?? 0)),
    },
    {
      label: "Awards",
      cells: players.map((player) => `${player.awards_total.toLocaleString()} (${player.awards_first.toLocaleString()} won)`),
      best: leaders(players.map((player) => player.awards_total)),
    },
    {
      label: "First joined",
      cells: players.map((player) => (player.first_joined ? formatDate(player.first_joined, false) : "—")),
      best: [],
    },
    { label: "Last seen", cells: players.map((player) => (player.online ? "now" : formatAgo(player.last_seen))), best: [] },
  ];

  return (
    <>
      <Card title="Who they are" bodyClassName="flush">
        <Table head={head} align={align}>
          {facts.map((fact) => (
            <tr key={fact.label}>
              <th scope="row">{fact.label}</th>
              {fact.cells.map((cell, index) => (
                <td key={index} className={`numeric${fact.best.includes(index) ? " compare-best" : ""}`}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </Table>
      </Card>

      <Card
        title="Stats"
        bodyClassName="flush"
        action={
          leading.length > 0 &&
          leading.length < stats.length && (
            <label className="checkbox">
              <input type="checkbox" checked={everyStat} onChange={(event) => onEveryStat(event.target.checked)} />
              Every stat ({stats.length})
            </label>
          )
        }
      >
        <Table head={head} align={align} empty={shown.length === 0}>
          {shown.map((stat) => (
            <StatRow key={stat.stat_key} stat={stat} players={players} />
          ))}
          <tr className="compare-total">
            <th scope="row">Rows led</th>
            {wins.map((count, index) => (
              <td key={index} className={`numeric${leaders(wins).includes(index) ? " compare-best" : ""}`}>
                {count}
              </td>
            ))}
          </tr>
        </Table>
        <p className="muted compare-note">
          The highest value of a row leads it, the way the server's leaderboards rank that stat.
        </p>
      </Card>

      <HeadToHeadCard comparison={comparison} />
    </>
  );
}

function StatRow({ stat, players }: { stat: ComparedStat; players: ComparedPlayer[] }) {
  return (
    <tr>
      <th scope="row" className="wrap">
        {stat.display_name}
        {stat.is_derived && <span className="muted"> · computed</span>}
      </th>
      {players.map((player, index) => (
        <td
          key={player.target_name}
          className={`numeric${stat.best.includes(player.target_name) ? " compare-best" : ""}`}
        >
          {formatTypedValue(stat.values[index], stat.type)}
        </td>
      ))}
    </tr>
  );
}

/**
 * What they did to each other, per event type. Two players read as a score ("Alice 12 – 8 Bob"); three or four
 * as a grid per event, a row per attacker and a column per victim, since every pair has its own score.
 */
function HeadToHeadCard({ comparison }: { comparison: PlayerComparison }) {
  const { players, head_to_head: duels } = comparison;
  const nameOf = (target: string) => players.find((player) => player.target_name === target)?.name ?? target;
  const times = (counts: { attacker: string; victim: string; times: number }[], attacker: string, victim: string) =>
    counts.find((count) => count.attacker === attacker && count.victim === victim)?.times ?? 0;
  return (
    <Card title="Head to head">
      {duels.events.length === 0 ? (
        <Empty>They have not met yet, or not since the oldest event the server keeps.</Empty>
      ) : players.length === 2 ? (
        <div className="compare-duels">
          {duels.events.map((event) => {
            const [left, right] = players.map((player) => player.target_name);
            const ours = times(event.counts, left, right);
            const theirs = times(event.counts, right, left);
            return (
              <div key={event.event_name} className="compare-duel">
                <span className="compare-duel-label">{event.display_name}</span>
                <span className="compare-duel-score">
                  <span className={ours > theirs ? "compare-best" : undefined}>{nameOf(left)} {ours}</span>
                  <span className="muted"> – </span>
                  <span className={theirs > ours ? "compare-best" : undefined}>{theirs} {nameOf(right)}</span>
                </span>
              </div>
            );
          })}
        </div>
      ) : (
        duels.events.map((event) => (
          <section key={event.event_name} className="compare-matrix">
            <h3>{event.display_name}</h3>
            <Table
              head={["by ↓ / on →", ...players.map((player) => player.name)]}
              align={[undefined, ...players.map(() => "right" as const)]}
            >
              {players.map((attacker) => (
                <tr key={attacker.target_name}>
                  <th scope="row">{attacker.name}</th>
                  {players.map((victim) => (
                    <td key={victim.target_name} className="numeric">
                      {attacker.target_name === victim.target_name ? "—" : times(event.counts, attacker.target_name, victim.target_name)}
                    </td>
                  ))}
                </tr>
              ))}
            </Table>
          </section>
        ))
      )}
      {duels.capped && (
        <p className="muted compare-note">
          Counted from each player's newest {duels.scan_max.toLocaleString()} events: one of them has more than that.
        </p>
      )}
    </Card>
  );
}

/** The indexes of the highest numbers, or none when nothing tells them apart (everybody tied, or one number). */
function leaders(values: (number | null)[]): number[] {
  const numbers = values.filter((value): value is number => value !== null);
  if (numbers.length < 2 || new Set(numbers).size === 1) return [];
  const top = Math.max(...numbers);
  return values.flatMap((value, index) => (value === top ? [index] : []));
}
