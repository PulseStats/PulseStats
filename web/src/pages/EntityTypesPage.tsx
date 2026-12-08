/**
 * Every entity type of a server — players, maps, weapons, teams, countries, bosses, the server itself. Whatever
 * the game pack defines is here, because the daemon has no fixed list: a type is data.
 *
 * With `definitions.manage` it is also where a type is added, renamed or removed. A type with entities cannot be
 * deleted and the API says so; the dialog does not pretend otherwise.
 *
 * Two types are left out for everyone who cannot edit the schema, and both for the same reason: they are a
 * second, worse door to a page that already exists.
 *
 * **Players** have a page of their own, with their ranking, their trends and their profiles; a listing labelled
 * "Players" that leads to a bare entity table only makes the menu ambiguous. **Server** holds exactly one
 * entity — the server whose page the reader is already on — and its stats are on that overview, so as a browsable
 * "type" it is a tile promising a collection and delivering a row. Somebody editing the schema needs both, since
 * that is where their stats, infos and rules are defined, so for them they stay.
 */
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { api, serverPath } from "../api/client";
import type { EntityTypeSummary } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useApi } from "../hooks/useApi";
import { EntityTypeDialog } from "../components/SchemaForms";
import { IconEdit, IconPlus, IconTrash } from "../components/icons";
import {
  Badge,
  Can,
  Empty,
  ErrorBox,
  isBrowsableType,
  SearchInput,
  Spinner,
  Thumb,
  Tile,
  useConfirm,
  useToast,
} from "../components/ui";
import { useUrlState } from "../hooks/useUrlState";

const TYPES_SEARCH = { q: "" };

export default function EntityTypesPage() {
  const { serverRef = "" } = useParams();
  const { can } = useAuth();
  const { data, error, loading, reload } = useApi<{ items: EntityTypeSummary[] }>(
    serverPath(serverRef, "/entity-types"),
  );
  const schemaEditor = can("definitions.manage");
  // the search is in the URL, so a link carries it (#271)
  const [url, setUrl] = useUrlState(TYPES_SEARCH);
  const search = url.q;
  const setSearch = (value: string) => setUrl({ q: value });
  const [editing, setEditing] = useState<EntityTypeSummary | null>(null);
  const [creating, setCreating] = useState(false);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  // the list is one request and never long: filtering it here is instant and costs no round trip
  const types = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const items = (data?.items ?? []).filter((type) => isBrowsableType(type, schemaEditor));
    if (!needle) return items;
    return items.filter(
      (type) => type.code.toLowerCase().includes(needle) || type.display_name.toLowerCase().includes(needle),
    );
  }, [data, search, schemaEditor]);
  const visible = (data?.items ?? []).filter((type) => isBrowsableType(type, schemaEditor)).length;

  async function remove(type: EntityTypeSummary) {
    const confirmed = await confirm({
      title: `Delete ${type.display_name}?`,
      body: (
        <>
          <p>
            Its stat and info definitions go with it — and so does every value ever stored for them. The type can
            only be deleted while it has no entity and no event type uses it.
          </p>
          <p className="muted">This cannot be undone.</p>
        </>
      ),
      confirmLabel: "Delete the type",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.delete(serverPath(serverRef, `/entity-types/${encodeURIComponent(type.code)}`));
      toast.success(`${type.display_name} deleted`);
      reload();
    } catch (caught) {
      toast.failure(`Could not delete ${type.display_name}`, caught);
    }
  }

  if (loading && !data) return <Spinner />;
  if (error) return <ErrorBox error={error} onRetry={reload} />;

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Entity types</h1>
          <p>
            Everything {serverRef} keeps stats for. Each type has its own stats, infos and ranking — and its own
            entities.
          </p>
        </div>
        <div className="row">
          <Can permission="definitions.manage">
            <button type="button" className="button" onClick={() => setCreating(true)}>
              <IconPlus /> New type
            </button>
          </Can>
        </div>
      </header>

      <div className="toolbar">
        <SearchInput value={search} onChange={setSearch} placeholder="Search a type by name or code" />
        <span className="spacer" />
        <span className="muted">
          {types.length} of {visible}
        </span>
      </div>

      {visible === 0 ? (
        <Empty>
          This server has no entity type yet. The plugin registers them when it connects, or add one here.
        </Empty>
      ) : types.length === 0 ? (
        <Empty>No type matches “{search}”.</Empty>
      ) : (
        <div className="grid">
          {types.map((type) => (
            <Tile key={type.id}>
              <div className="tile-head">
                <Thumb src={type.type_image} name={type.display_name} size="md" />
                <div style={{ minWidth: 0 }}>
                  <div className="tile-title">
                    <Link to={`/servers/${serverRef}/types/${type.code}`}>{type.display_name}</Link>
                  </div>
                  <code className="muted">{type.code}</code>
                </div>
              </div>

              <div className="row">
                <strong className="big-number">{(type.entities_count ?? 0).toLocaleString()}</strong>
                <span className="muted">entities</span>
                {type.is_player && <Badge tone="info">players</Badge>}
                {/* whether a type auto-creates its entities and whether they are kept in memory are
                    settings of the daemon, and they read as warnings to somebody who did not set them (#224) */}
                <Can permission="definitions.manage">
                  {!type.auto_create && <Badge>no auto-create</Badge>}
                  {!type.keep_in_memory && <Badge>not cached</Badge>}
                </Can>
                {type.hidden && <Badge tone="warn">hidden</Badge>}
                {type.restricted && !type.hidden && <Badge tone="warn">staff only</Badge>}
              </div>

              <div className="tile-foot">
                <span>
                  {type.stats_count} stat(s) · {type.infos_count} info(s)
                </span>
                {type.main_stat && (
                  <span>
                    ranked by <code>{type.main_stat}</code>
                  </span>
                )}
                <Can permission="definitions.manage">
                  <span className="spacer" />
                  <button
                    type="button"
                    className="button quiet small"
                    aria-label={`Edit ${type.display_name}`}
                    onClick={() => setEditing(type)}
                  >
                    <IconEdit />
                  </button>
                  <button
                    type="button"
                    className="button quiet small"
                    aria-label={`Delete ${type.display_name}`}
                    onClick={() => void remove(type)}
                  >
                    <IconTrash />
                  </button>
                </Can>
              </div>
            </Tile>
          ))}
        </div>
      )}

      {confirmDialog}
      {(creating || editing) && (
        <EntityTypeDialog
          serverRef={serverRef}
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
    </>
  );
}
