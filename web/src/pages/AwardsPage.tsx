/**
 * The trophy wall: one card per award, with whoever holds it right now.
 *
 * A single list of every award ever given, newest first, answers the wrong question — one busy award fills the
 * page and the rest are invisible. Who holds each award is the question people ask, so each award gets its own
 * card with the podium of the last period that gave it: gold, silver and bronze, the winner larger than the
 * rest. The full log is still here, one tab across.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Award, AwardShowcase, Page } from "../api/types";
import { useApi } from "../hooks/useApi";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Pager,
  SearchInput,
  Spinner,
  Table,
  Tabs,
  Thumb,
  formatAgo,
  formatValue,
} from "../components/ui";

interface AwardsPayload extends Page<Award> {
  definitions: { award_key: string; display_name: string; period_kind: string; entity_type: string; top_n: number }[];
}

type Tab = "wall" | "log";

/** Gold, silver, bronze — then nothing: fourth place is a rank, not a medal. */
const MEDALS: Record<number, { label: string; className: string }> = {
  1: { label: "1st", className: "gold" },
  2: { label: "2nd", className: "silver" },
  3: { label: "3rd", className: "bronze" },
};

export default function AwardsPage() {
  const { serverRef = "" } = useParams();
  const [tab, setTab] = useState<Tab>("wall");
  const [search, setSearch] = useState("");
  const [awardKey, setAwardKey] = useState("");
  const [offset, setOffset] = useState(0);

  const wall = useApi<{ items: AwardShowcase[] }>(tab === "wall" ? serverPath(serverRef, "/awards/showcase") : null);
  const log = useApi<AwardsPayload>(tab === "log" ? serverPath(serverRef, "/awards") : null, {
    award_key: awardKey || undefined,
    limit: 50,
    offset,
  });

  const needle = search.trim().toLowerCase();
  const cards = (wall.data?.items ?? []).filter(
    (entry) =>
      !needle ||
      entry.display_name.toLowerCase().includes(needle) ||
      entry.award_key.toLowerCase().includes(needle) ||
      entry.winners.some((winner) => (winner.name ?? "").toLowerCase().includes(needle)),
  );
  const held = (wall.data?.items ?? []).filter((entry) => entry.winners.length > 0).length;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Awards</h1>
          <p>
            {tab === "wall"
              ? `${held} of ${(wall.data?.items ?? []).length} award(s) currently held on ${serverRef}`
              : `${(log.data?.total ?? 0).toLocaleString()} award(s) ever given on ${serverRef}`}
          </p>
        </div>
      </header>

      <div className="toolbar">
        <Tabs
          value={tab}
          onChange={setTab}
          options={[
            { value: "wall", label: "Who holds what" },
            { value: "log", label: "Every award given" },
          ]}
          label="How to show the awards"
          idPrefix="awards"
        />
        {tab === "wall" ? (
          <SearchInput value={search} onChange={setSearch} placeholder="An award or a winner" />
        ) : (
          <select
            className="input input-filter"
            aria-label="Award"
            value={awardKey}
            onChange={(event) => {
              setAwardKey(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All awards</option>
            {(log.data?.definitions ?? []).map((definition) => (
              <option key={`${definition.period_kind}.${definition.award_key}`} value={definition.award_key}>
                {definition.display_name} ({definition.period_kind})
              </option>
            ))}
          </select>
        )}
        <span className="spacer" />
        <button
          type="button"
          className="button ghost small"
          onClick={() => (tab === "wall" ? wall.reload() : log.reload())}
        >
          Refresh
        </button>
      </div>

      {tab === "wall" &&
        (wall.error ? (
          <ErrorBox error={wall.error} onRetry={wall.reload} />
        ) : wall.loading && !wall.data ? (
          <Spinner />
        ) : cards.length === 0 ? (
          <Empty>
            {needle ? `Nothing matches “${search}”.` : "This server defines no awards yet."}
          </Empty>
        ) : (
          <div className="award-wall">
            {cards.map((entry) => (
              <AwardCard key={entry.award_key} entry={entry} serverRef={serverRef} />
            ))}
          </div>
        ))}

      {tab === "log" && (
        <Card bodyClassName="flush">
          {log.error ? (
            <ErrorBox error={log.error} onRetry={log.reload} />
          ) : log.loading && !log.data ? (
            <Spinner />
          ) : (
            <>
              <Table
                align={[undefined, "right", undefined, "right"]}
                head={["Award", "Rank", "Winner", "Value", "Period", "When"]}
                empty={(log.data?.items ?? []).length === 0}
              >
                {(log.data?.items ?? []).map((award, index) => (
                  <tr key={index}>
                    <td>{award.display_name}</td>
                    <td className="numeric">
                      <Medal rank={award.rank} />
                    </td>
                    <td>
                      {award.target_name ? (
                        <Link to={`/servers/${serverRef}/players/${encodeURIComponent(award.target_name)}`}>
                          {award.name ?? award.target_name}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="numeric">{formatValue(award.value)}</td>
                    <td className="muted">
                      {award.period_id ? (
                        <Link to={`/servers/${serverRef}/periods/${award.period_id}`}>
                          {award.period_kind}
                          {award.period_scope_target_name ? ` · ${award.period_scope_target_name}` : ""}
                        </Link>
                      ) : (
                        award.period_kind
                      )}
                    </td>
                    <td className="muted">{formatAgo(award.period_ended_at)}</td>
                  </tr>
                ))}
              </Table>
              <Pager total={log.data?.total ?? 0} limit={log.data?.limit ?? 50} offset={offset} onChange={setOffset} />
            </>
          )}
        </Card>
      )}
    </>
  );
}

/**
 * The rank as a medal where there is one, and as a plain number past third.
 *
 * The winner wears a crown and the runners-up a numbered medallion, so the rank is legible from the shape and
 * from the digit inside it — the metal colour is the third channel, never the only one.
 */
function Medal({ rank }: { rank: number }) {
  const medal = MEDALS[rank];
  if (!medal) return <span className="muted rank-plain">#{rank}</span>;
  return (
    <span className={`medal ${medal.className}`} title={`${medal.label} place`}>
      <span aria-hidden="true">{rank === 1 ? "♛" : rank}</span>
      <span className="visually-hidden">{medal.label} place</span>
    </span>
  );
}

function AwardCard({ entry, serverRef }: { entry: AwardShowcase; serverRef: string }) {
  const [winner, ...runnersUp] = entry.winners;
  const href = (target: string | null, type: string | null): string | null => {
    const code = type ?? entry.entity_type;
    if (target === null) return null;
    if (code === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
    // without a type there is no page to link to: the name alone beats a link that 404s
    return code ? `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(target)}` : null;
  };

  return (
    <article className={`award-card${winner ? "" : " vacant"}`}>
      <header className="award-card-head">
        <div style={{ minWidth: 0 }}>
          <h3 className="truncate" title={entry.display_name}>
            {entry.display_name}
          </h3>
          <p className="muted flush">
            {entry.period_kind ?? "—"}
            {entry.scope_target ? ` · ${entry.scope_target}` : ""}
            {entry.times_awarded > 0 && ` · given ${entry.times_awarded.toLocaleString()}×`}
          </p>
        </div>
        {!entry.defined && <Badge tone="warn">retired</Badge>}
        {entry.defined && !entry.is_active && <Badge>inactive</Badge>}
      </header>

      {winner ? (
        <>
          <div className="award-winner">
            <Medal rank={winner.rank} />
            <Thumb
              src={winner.image}
              name={winner.name ?? winner.target_name ?? "?"}
              size="md"
              rounded={(winner.entity_type ?? entry.entity_type) === "player"}
            />
            <div style={{ minWidth: 0, flex: 1 }}>
              <div className="award-winner-name truncate">
                {href(winner.target_name, winner.entity_type) ? (
                  <Link to={href(winner.target_name, winner.entity_type)!}>{winner.name ?? winner.target_name}</Link>
                ) : (
                  (winner.name ?? "—")
                )}
              </div>
              <div className="award-winner-label muted">holds it</div>
            </div>
            <div className="award-winner-value">{formatValue(winner.value)}</div>
          </div>

          {runnersUp.length > 0 && (
            <ul className="award-runners">
              {runnersUp.map((runner) => (
                <li key={runner.rank}>
                  <Medal rank={runner.rank} />
                  <span className="truncate" style={{ flex: 1 }}>
                    {href(runner.target_name, runner.entity_type) ? (
                      <Link to={href(runner.target_name, runner.entity_type)!}>
                        {runner.name ?? runner.target_name}
                      </Link>
                    ) : (
                      (runner.name ?? "—")
                    )}
                  </span>
                  <span className="award-runner-value">{formatValue(runner.value)}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <p className="muted award-vacant">Nobody has won this yet.</p>
      )}

      <footer className="award-card-foot muted">
        {entry.period?.id ? (
          <Link to={`/servers/${serverRef}/periods/${entry.period.id}`}>
            {entry.period.scope_target_name ?? entry.period.kind} · {formatAgo(entry.period.ended_at)}
          </Link>
        ) : (
          "—"
        )}
      </footer>
    </article>
  );
}
