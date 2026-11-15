/**
 * Every entity type of a server — players, maps, weapons, teams, countries, bosses, the server itself. Whatever
 * the game pack defines is here, because the daemon has no fixed list: a type is data.
 */
import { Link, useParams } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityTypeSummary } from "../api/types";
import { useApi } from "../hooks/useApi";
import { Badge, Card, Empty, ErrorBox, Spinner } from "../components/ui";

export default function EntityTypesPage() {
  const { serverRef = "" } = useParams();
  const { data, error, loading, reload } = useApi<{ items: EntityTypeSummary[] }>(serverPath(serverRef, "/entity-types"));

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data || data.items.length === 0) return <Empty>This server has no entity type yet.</Empty>;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Entity types</h1>
          <p className="muted">Everything {serverRef} keeps stats for. Each type has its own stats, infos and ranking.</p>
        </div>
      </header>

      <div className="grid">
        {data.items.map((type) => (
          <Card
            key={type.id}
            title={
              <Link to={`/servers/${serverRef}/types/${type.code}`}>
                {type.display_name} <span className="muted">({type.code})</span>
              </Link>
            }
          >
            <div className="row" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: "1.3rem" }}>{(type.entities_count ?? 0).toLocaleString()}</strong>
              <span className="muted">entities</span>
              {type.is_player && <Badge tone="info">players</Badge>}
              {!type.auto_create && <Badge>no auto-create</Badge>}
              {!type.keep_in_memory && <Badge>not cached</Badge>}
            </div>
            <p className="muted" style={{ margin: 0 }}>
              {type.stats_count} stat(s) · {type.infos_count} info(s)
              {type.main_stat && (
                <>
                  {" · ranked by "}
                  <code>{type.main_stat}</code>
                </>
              )}
            </p>
          </Card>
        ))}
      </div>
    </>
  );
}
