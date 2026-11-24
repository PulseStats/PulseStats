/**
 * A log about one player, on their profile: their chat history (#202).
 *
 * The rows already existed and were already reachable — a chat message is an entity of a log type with an info
 * naming who sent it, so the Chat type's own listing takes `?info=player&info_value=<steamid>`. What was
 * missing is that a profile never said so, and *"what has this player said"* meant going to the Chat type and
 * filtering it by hand.
 *
 * So this is that listing, on the page where the question is asked. Which types appear is the daemon's answer
 * (`logs` on the profile: the log types with an info pointing at a player), not a code compared here, so a pack
 * that logs commands or reports per player gets its own section without a line of this changing.
 *
 * Newest first, and the info that points back at this player is dropped: every row of the section is about
 * them, so a column repeating their name in each one says nothing. `display` is the name to print and `value`
 * the target name to link with — a column of SteamIDs is not a chat log anybody can read.
 */
import { useState } from "react";
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityRow, InfoColumn, LogType, Page } from "../api/types";
import { useApi } from "../hooks/useApi";
import {
  Card,
  Empty,
  ErrorBox,
  Pager,
  Spinner,
  Table,
  formatAgo,
  formatDate,
  formatTypedValue,
} from "./ui";

const PAGE = 50;

export function PlayerLogTable({
  serverRef,
  targetName,
  log,
}: {
  serverRef: string;
  targetName: string;
  log: LogType;
}) {
  const [offset, setOffset] = useState(0);
  const { data, error, loading, reload } = useApi<Page<EntityRow> & { infos?: InfoColumn[] }>(
    serverPath(serverRef, `/entity-types/${encodeURIComponent(log.entity_type)}/entities`),
    { info: log.info_key, info_value: targetName, limit: PAGE, offset, order: "desc" },
  );

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;

  // the column naming this player is every row's own subject: it would be their name, repeated
  const columns = (data?.infos ?? []).filter((column) => column.info_key !== log.info_key);
  const rows = data?.items ?? [];

  return (
    <Card
      title={`${log.display_name} from this player`}
      action={<span className="muted">{(data?.total ?? 0).toLocaleString()} in total</span>}
      bodyClassName="flush"
    >
      {rows.length === 0 ? (
        <Empty>Nothing from this player has been recorded here.</Empty>
      ) : (
        <>
          <Table
            columns={[{ label: "When" }, ...columns.map((column) => ({ label: column.display_name }))]}
            empty={false}
          >
            {rows.map((row) => (
              <tr key={row.id}>
                <td className="muted nowrap" title={formatDate(row.created_at)}>
                  {formatAgo(row.created_at)}
                </td>
                {columns.map((column) => {
                  const info = (row.infos ?? []).find((one) => one.info_key === column.info_key);
                  const blank = info?.value === null || info?.value === undefined || info.value === "";
                  const href =
                    column.entity_type && !blank
                      ? column.entity_type === "player"
                        ? `/servers/${serverRef}/players/${encodeURIComponent(String(info!.value))}`
                        : `/servers/${serverRef}/types/${encodeURIComponent(column.entity_type)}/${encodeURIComponent(String(info!.value))}`
                      : null;
                  return (
                    <td key={column.info_key} className={column.entity_type ? "nowrap" : "wrap"}>
                      {blank ? (
                        <span className="muted">—</span>
                      ) : href ? (
                        <Link to={href} title={String(info!.value)}>
                          {info!.display ?? formatTypedValue(info!.value, info!.type)}
                        </Link>
                      ) : (
                        formatTypedValue(info!.value, info!.type)
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </Table>
          <Pager total={data?.total ?? 0} limit={data?.limit ?? PAGE} offset={offset} onChange={setOffset} />
        </>
      )}
    </Card>
  );
}
