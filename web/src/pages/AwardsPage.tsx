/**
 * Every award a server has given: the hall of fame. Filterable by award key, because "who was best killer this
 * month" is the question people actually ask.
 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { Award, Page } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Card, ErrorBox, Pager, Spinner, Table, formatAgo, formatValue } from "../components/ui";

interface AwardsPayload extends Page<Award> {
  definitions: { award_key: string; display_name: string; period_kind: string; entity_type: string; top_n: number }[];
}

export default function AwardsPage() {
  const { serverRef = "" } = useParams();
  const [awardKey, setAwardKey] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<AwardsPayload>(serverPath(serverRef, "/awards"), {
    award_key: awardKey || undefined,
    limit: 50,
    offset,
  });

  const definitions = data?.definitions ?? [];
  return (
    <>
      <header className="page-head">
        <div>
          <h1>Awards</h1>
          <p>
            {(data?.total ?? 0).toLocaleString()} award(s) given on {serverRef}
          </p>
        </div>
      </header>

      <div className="toolbar">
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
          {definitions.map((definition) => (
            <option key={`${definition.period_kind}.${definition.award_key}`} value={definition.award_key}>
              {definition.display_name} ({definition.period_kind})
            </option>
          ))}
        </select>
        <span className="spacer" />
        <button type="button" className="button ghost small" onClick={reload}>
          Refresh
        </button>
      </div>

      <Card bodyClassName="flush">
        {error ? (
          <ErrorBox error={error} onRetry={reload} />
        ) : loading && !data ? (
          <Spinner />
        ) : (
          <>
            <Table align={[undefined, "right", undefined, "right"]} head={["Award", "Rank", "Winner", "Value", "Period", "When"]} empty={(data?.items ?? []).length === 0}>
              {(data?.items ?? []).map((award, index) => (
                <tr key={index}>
                  <td>{award.display_name}</td>
                  <td className="numeric">#{award.rank}</td>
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
            <Pager total={data?.total ?? 0} limit={data?.limit ?? 50} offset={offset} onChange={setOffset} />
          </>
        )}
      </Card>
    </>
  );
}
