/**
 * One award's own page: what it is, whose it is, and every time it has been handed out.
 *
 * The awards page has three readings of the same table and none of them is this one. The wall is a page of
 * awards with the last winner of each; "by period" is a page of periods; the log is a flat feed that can be
 * filtered to one award but has no identity — no picture, no total, and no answer to the question somebody
 * opens a trophy for, which is *whose it is*. "Who holds best killer" is one map's answer; this page is every
 * map's.
 *
 * Two cards, in the order the question is asked: the record (who has taken it, how often, when they last did)
 * and then the history (every period that gave it, newest first, with the time and the whole podium). The
 * history is paged, because a nightly award on a year-old server is hundreds of entries and the record above
 * it already summarises them.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { AwardHistoryPayload, AwardHolder, AwardWinner } from "../api/types";
import { useApi } from "../hooks/useApi";
import { AwardMark, Medal } from "../components/Awards";
import {
  Badge,
  Card,
  Empty,
  ErrorBox,
  Pager,
  Spinner,
  Stat,
  Table,
  Thumb,
  formatAgo,
  formatDate,
  formatValue,
} from "../components/ui";

/** How many periods of the history one page shows. A screenful of podiums, not a screenful of rows. */
const PAGE = 20;

export default function AwardPage() {
  const { serverRef = "", awardKey = "" } = useParams();
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<AwardHistoryPayload>(
    serverPath(serverRef, `/awards/${encodeURIComponent(awardKey)}/history`),
    { limit: PAGE, offset },
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Empty />;

  const award = data.award;
  const kind = data.period_kinds.find((entry) => entry.kind === award.period_kind);
  /**
   * Where a name links to. Not every award is won by a player — a pack can rank maps, teams or bosses — and a
   * winner with no type at all has no page to link to, where the name alone beats a link that 404s.
   */
  const href = (target: string | null, type: string | null): string | null => {
    const code = type ?? award.entity_type;
    if (target === null) return null;
    if (code === "player") return `/servers/${serverRef}/players/${encodeURIComponent(target)}`;
    return code ? `/servers/${serverRef}/types/${encodeURIComponent(code)}/${encodeURIComponent(target)}` : null;
  };
  const who = (entrant: AwardWinner | AwardHolder) => {
    const link = href(entrant.target_name, entrant.entity_type);
    const name = entrant.name ?? entrant.target_name ?? "—";
    return link ? <Link to={link}>{name}</Link> : <>{name}</>;
  };
  const newest = data.items[0];

  return (
    <>
      <header className="page-head">
        <div className="row" style={{ minWidth: 0 }}>
          <AwardMark src={award.image} name={award.display_name} size="lg" />
          <div style={{ minWidth: 0 }}>
            <h1 className="truncate">{award.display_name}</h1>
            <p className="muted">
              <Link to={`/servers/${serverRef}/awards`}>awards</Link>
              {" · "}
              {kind?.display_name ?? award.period_kind ?? "no period"}
              {award.scope_target ? ` · only on ${award.scope_target}` : ""}
              {award.entity_type ? ` · ranks ${award.entity_type}` : ""}
            </p>
          </div>
        </div>
        <div className="row nowrap">
          {!award.defined && <Badge tone="warn">retired</Badge>}
          {award.defined && !award.is_active && <Badge>inactive</Badge>}
          <button type="button" className="button ghost small" onClick={reload}>
            Refresh
          </button>
        </div>
      </header>

      {award.description && <p className="muted">{award.description}</p>}

      <div className="stats-row">
        <Stat label="Given" value={award.times_awarded.toLocaleString()} />
        {/* periods, not placings: one period hands out a whole podium */}
        <Stat label={kind ? `${kind.display_name}s that gave it` : "Periods"} value={data.total.toLocaleString()} />
        <Stat label="Who has placed" value={data.holders.length.toLocaleString()} />
        <Stat label="Last given" value={newest ? formatAgo(newest.ended_at) : "never"} />
      </div>

      <Card
        title="Whose it is"
        action={<span className="muted">by the firsts they have taken</span>}
      >
        <Table
          align={[undefined, undefined, "right", "right", "right", undefined]}
          head={["", "Who", "Won", "Placed", "Best", "Last won"]}
          empty={data.holders.length === 0}
        >
          {data.holders.map((holder, index) => (
            <tr key={holder.entity_id}>
              {/* the medal is the standing in THIS list, which for the top three is what it looks like */}
              <td>
                <Medal rank={index + 1} />
              </td>
              <td>
                <span className="cell-main">
                  <Thumb
                    src={holder.image}
                    name={holder.name ?? holder.target_name ?? "?"}
                    size="xs"
                    rounded={(holder.entity_type ?? award.entity_type) === "player"}
                  />
                  <span className="truncate">{who(holder)}</span>
                </span>
              </td>
              <td className="numeric">{holder.won.toLocaleString()}</td>
              <td className="numeric">{holder.podiums.toLocaleString()}</td>
              <td className="numeric">
                {holder.best_value != null ? formatValue(holder.best_value) : <span className="muted">—</span>}
              </td>
              <td className="muted">{holder.last_won ? formatAgo(holder.last_won) : "—"}</td>
            </tr>
          ))}
        </Table>
        {data.holders.length === 0 && <Empty>Nobody has won this yet.</Empty>}
      </Card>

      <Card
        title="Every time it was given"
        action={<span className="muted">newest first</span>}
      >
        {data.items.length === 0 ? (
          <Empty>
            {award.defined
              ? "This award has never been given. It is handed out when a period of its kind closes."
              : "No period ever gave this award."}
          </Empty>
        ) : (
          <>
            <ul className="award-history-list">
              {data.items.map((entry) => (
                <li key={entry.period_id} className="award-given">
                  {/* the head is the *time*: on this page the trophy is already known and the date is what
                      tells two entries apart. The map it was won on sits at the other end, where the trophy's
                      name sits on the card this shape is borrowed from. */}
                  <header className="award-given-head">
                    <Link to={`/servers/${serverRef}/periods/${entry.period_id}`} className="award-given-name">
                      {formatDate(entry.ended_at)}
                    </Link>
                    <span className="muted nowrap">{formatAgo(entry.ended_at)}</span>
                    <span className="spacer" />
                    {entry.scope_target_name &&
                      (entry.scope_entity_type ? (
                        <Link
                          to={`/servers/${serverRef}/types/${encodeURIComponent(
                            entry.scope_entity_type,
                          )}/${encodeURIComponent(entry.scope_target_name)}`}
                          className="award-given-scope truncate"
                        >
                          {entry.scope_name ?? entry.scope_target_name}
                        </Link>
                      ) : (
                        <span className="award-given-scope truncate">
                          {entry.scope_name ?? entry.scope_target_name}
                        </span>
                      ))}
                  </header>
                  <ul className="award-given-winners">
                    {entry.winners.map((winner) => (
                      <li key={`${winner.rank}-${winner.target_name}`}>
                        <Medal rank={winner.rank} />
                        <Thumb
                          src={winner.image}
                          name={winner.name ?? winner.target_name ?? "?"}
                          size="xs"
                          rounded={(winner.entity_type ?? award.entity_type) === "player"}
                        />
                        <span className="truncate">{who(winner)}</span>
                        <span className="spacer" />
                        <span className="award-given-value">{formatValue(winner.value)}</span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
            <Pager total={data.total} limit={data.limit} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
