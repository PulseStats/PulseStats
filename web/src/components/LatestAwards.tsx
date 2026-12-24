/**
 * What the last period of every kind gave out: the last round, map, day and week, each with its awards and who won
 * them. The bottom of a server's page. The awards page has the ones before; this is only the latest of each.
 *
 * A kind that has given nothing yet is not there, and a server without awards has no card at all.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { LatestAwardsPayload } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { AwardGivenCard } from "./Awards";
import { Card, formatAgo, formatDate } from "./ui";

export default function LatestAwards({ serverRef }: { serverRef: string }) {
  const { can } = useAuth();
  const latest = useApi<LatestAwardsPayload>(
    can("periods.view") ? serverPath(serverRef, "/awards/latest") : null,
    undefined,
    { refreshMs: 60000 },
  );
  const periods = latest.data?.items ?? [];
  if (periods.length === 0) return null;
  return (
    <Card
      title="Latest awards"
      className="spaced"
      action={
        <Link to={`/servers/${serverRef}/awards`} className="button ghost small">
          All awards
        </Link>
      }
    >
      {periods.map((period) => (
        <section key={period.period_id} className="latest-awards" aria-label={period.kind_name}>
          <h3 className="latest-awards-head">
            <Link to={`/servers/${serverRef}/periods/${period.period_id}`}>
              {period.kind_name}
              {period.scope_name && <span className="muted"> · {period.scope_name}</span>}
            </Link>
            <span className="muted nowrap" title={formatDate(period.ended_at)}>
              {formatAgo(period.ended_at)}
            </span>
          </h3>
          <div className="award-given-grid">
            {period.awards.map((given) => (
              <AwardGivenCard key={given.award_key} given={given} serverRef={serverRef} />
            ))}
          </div>
        </section>
      ))}
    </Card>
  );
}
