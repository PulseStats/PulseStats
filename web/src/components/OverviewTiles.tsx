/**
 * The tiles at the top of one entity's page, and the admin's editor of them (data.overview_tiles, #545).
 *
 * A profile, a map's page and a country's page each answer with `tiles`: which stats, infos and values of the page
 * itself (a playtime, a rank) lead it, in their order. Without a choice that is the defaults every page always had;
 * with one it is exactly what an admin picked. A page draws its own stats and its own values, which differ from one
 * page to the next; the info tile and the editor are the same everywhere and live here.
 */
import { Link } from "react-router-dom";

import { serverPath } from "../api/client";
import type { EntityDetail, EntityTypeDetail } from "../api/types";
import { useApi } from "../hooks/useApi";
import { ChoiceEditor, decodeColumn } from "./RankingColumns";
import { ErrorBox, Modal, Spinner, Stat, flagOf, formatTypedValue } from "./ui";

type Info = EntityDetail["infos"][number];

/** The page's own tiles, as data.overview_tiles names them ("@playtime"). */
const BUILTIN_TILES = {
  rank: "Rank",
  players: "Players",
  playtime: "Playtime",
  active_playtime: "Active playtime",
  activity: "Activity",
  last_seen: "Last seen",
  created: "First joined",
  awards: "Awards",
};

/** Which of them each page has: the daemon's serializers.OVERVIEW_BUILTINS_OF. */
const PAGE_TILES: Record<"player" | "entity" | "group", (keyof typeof BUILTIN_TILES)[]> = {
  player: ["rank", "playtime", "active_playtime", "activity", "last_seen", "created", "awards"],
  entity: ["rank"],
  group: ["players", "playtime"],
};

/**
 * An info as a page shows it: an info that points at another entity (their clan, their country) by that entity's
 * name, linking to its page - not by the Steam group's id or the code it stores.
 */
export function InfoValue({ info, serverRef }: { info: Info; serverRef: string }) {
  const text = info.display ?? formatTypedValue(info.value, info.type);
  if (!info.entity_type || typeof info.value !== "string" || !info.value) return <>{text}</>;
  const to =
    info.entity_type === "player"
      ? `/servers/${serverRef}/players/${encodeURIComponent(info.value)}`
      : `/servers/${serverRef}/types/${encodeURIComponent(info.entity_type)}/${encodeURIComponent(info.value)}`;
  return (
    <Link to={to} title={info.value}>
      {text}
    </Link>
  );
}

export function InfoTile({ info, serverRef }: { info: Info; serverRef: string }) {
  const flag = flagOf(info.value);
  return (
    <Stat
      label={info.display_name}
      value={
        <>
          {flag && <span aria-hidden="true">{flag} </span>}
          <InfoValue info={info} serverRef={serverRef} />
        </>
      }
    />
  );
}

export function RankTile({ rank }: { rank: EntityDetail["rank"] }) {
  return <Stat label="Rank" value={rank?.position ? `#${rank.position}` : "—"} hint={rank && `by ${rank.display_name}`} />;
}

/** "Overview tiles": mounted while it is open, it reads the type to know what can be added and what was saved. */
export function OverviewTilesEditor({
  serverRef,
  entity,
  page,
  onClose,
  onSaved,
}: {
  serverRef: string;
  entity: EntityDetail;
  page: keyof typeof PAGE_TILES;
  onClose: () => void;
  onSaved: () => void;
}) {
  const type = useApi<EntityTypeDetail>(serverPath(serverRef, `/entity-types/${encodeURIComponent(entity.type)}`));
  if (!type.data) {
    return (
      <Modal open onClose={onClose} title={`Overview tiles · ${entity.type_display_name}`}>
        {type.error ? <ErrorBox error={type.error} onRetry={type.reload} /> : <Spinner />}
      </Modal>
    );
  }
  const saved = type.data.data?.overview_tiles;
  const builtins = PAGE_TILES[page].filter((key) => page !== "group" || key !== "playtime" || entity.group_of === "player");
  return (
    <ChoiceEditor
      open
      onClose={onClose}
      onSaved={onSaved}
      serverRef={serverRef}
      code={entity.type}
      field="overview_tiles"
      title={`Overview tiles · ${type.data.display_name}`}
      noun="tile"
      max={16}
      // a group counts nothing of its own: its stats are its members', the ones that add up
      stats={page === "group" ? (entity.players_stats ?? []) : type.data.stats}
      infos={type.data.infos}
      builtins={builtins.map((key) => ({ key, label: BUILTIN_TILES[key] }))}
      builtinsLabel="The page itself"
      // what was saved, not what this page shows of it: a tile left out here must not be lost by the next save
      current={
        Array.isArray(saved)
          ? saved.filter((one): one is string => typeof one === "string").map(decodeColumn)
          : (entity.tiles ?? [])
      }
      chosen={Array.isArray(saved)}
      intro={
        <>
          The tiles at the top of every page of this type ({type.data.display_name}), in order: any stat (computed ones
          too){page === "group" ? " of its members, added up," : ""} or info, and the page's own values. The charts of the
          overview follow the stats chosen here, when the periods keep their history.
        </>
      }
    />
  );
}
