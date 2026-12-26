/**
 * The dialogs that write a server's schema: an entity type, a stat, an info, an entity, an event type.
 *
 * They all follow the same two rules:
 *
 * * **Create posts, edit replaces.** `POST` for a new one, `PUT` for an existing one carrying the whole
 *   definition — which is why these forms always load the current definition into state first. A definition is
 *   replaced as a whole so that removing something (one event from a rule, one role from an event) really removes
 *   it; a merge patch could only ever add.
 * * **A key is not editable.** A stat's values, an info's values and an event's logged events are stored against
 *   its id and found by its key, so renaming one would orphan them. The API refuses it, and the field is
 *   read-only here rather than offering something that will fail.
 *
 * Every form has a JSON view of exactly what it will send: the panel is also how somebody learns the shape of a
 * game pack, and a shape the form cannot express is still editable there.
 */
import { useEffect, useState } from "react";

import { api, serverPath } from "../api/client";
import type {
  EntityTypeDetail,
  EntityTypeSummary,
  EventType,
  ImageFit,
  InfoDefinition,
  RuleReference,
  StatDefinition,
  ValueConfig,
} from "../api/types";
import { useApi } from "../hooks/useApi";
import { groupsOf } from "./CategoryField";
import ValueConfigEditor from "./RuleBuilder";
import { ImageInput } from "./ImageInput";
import JsonEditor, { isPlainObject } from "./JsonEditor";
import ListenersEditor, { type Listener } from "./ListenersEditor";
import { IconPlus, IconTrash } from "./icons";
import { Field, KeyInput, Modal, SwitchRow, Tabs, Thumb, errorText, freeKey, useToast } from "./ui";

import { SearchPicker, infoOptions, statOptions } from "./SearchPicker";
/** Saving state and the error the API gave, shared by every dialog here. */
function useSave(onDone: () => void, what: string) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(run: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError(null);
    try {
      await run();
      toast.success(message);
      onDone();
    } catch (caught) {
      // the API's own message says what is wrong with the definition: show it in the dialog, not only as a toast
      setError(errorText(caught));
      toast.failure(`Could not save the ${what}`, caught);
    } finally {
      setBusy(false);
    }
  }

  return { busy, error, save };
}

function Footer({
  busy,
  onCancel,
  label,
}: {
  busy: boolean;
  onCancel: () => void;
  label: string;
}) {
  return (
    <>
      <button type="button" className="button ghost" onClick={onCancel} disabled={busy}>
        Cancel
      </button>
      <button type="submit" form="schema-form" className="button" disabled={busy}>
        {busy ? "Saving…" : label}
      </button>
    </>
  );
}

/* ======================================================================================
 * Entity types
 * ==================================================================================== */

export function EntityTypeDialog({
  serverRef,
  existing,
  onClose,
  onSaved,
}: {
  serverRef: string;
  /** Null for a new type. */
  existing: EntityTypeSummary | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [code, setCode] = useState(existing?.code ?? "");
  const [displayName, setDisplayName] = useState(existing?.display_name ?? "");
  const [autoCreate, setAutoCreate] = useState(existing?.auto_create ?? false);
  const [keepInMemory, setKeepInMemory] = useState(existing?.keep_in_memory ?? true);
  // who sees it: everyone, staff only (entities.view_restricted) or hidden (hidden.view)
  const [visibility, setVisibility] = useState<"public" | "staff" | "hidden">(
    existing?.hidden ? "hidden" : existing?.restricted ? "staff" : "public",
  );
  const [image, setImage] = useState(existing?.image_setting ?? existing?.image ?? "");
  const [typeImage, setTypeImage] = useState(existing?.type_image_setting ?? "");
  const [imageFit, setImageFit] = useState<ImageFit>(existing?.image_fit ?? "contain");
  const [mainStat, setMainStat] = useState(existing?.main_stat_choice ?? "");
  // what it is a part of (#319): the type, the info of its members the rule reads, and what that info must hold
  const [partOf, setPartOf] = useState(existing?.subtype?.of ?? "");
  const [partInfo, setPartInfo] = useState(existing?.subtype?.info_key ?? "");
  const [partValue, setPartValue] = useState(existing?.subtype?.value ?? "");
  const [partGroups, setPartGroups] = useState(existing?.subtype ? existing.subtype.groups : true);
  // ...or a stat of its members compared with a value (#329): the maps played 50 times
  const [partSource, setPartSource] = useState<"info" | "stat">(existing?.subtype?.source === "stat" ? "stat" : "info");
  const [partOp, setPartOp] = useState(existing?.subtype?.op ?? ">=");
  // a group (a country, a clan): how it is ranked by its members - "<average|total>:<stat key or empty>", or ""
  // for the default, their main stat on average (data.group_ranking)
  const [groupRanking, setGroupRanking] = useState(
    existing?.group_ranking ? `${existing.group_ranking.how ?? "average"}:${existing.group_ranking.stat ?? ""}` : "",
  );
  const [view, setView] = useState<"form" | "json">("form");
  const { busy, error, save } = useSave(onSaved, "entity type");

  // Which stats this type can be ranked by. Only the detail endpoint carries them, and only an existing type
  // has any — a new one is created empty and its stats are added afterwards — so this is one request while the
  // dialog is open rather than a field on every listing row.
  const detail = useApi<EntityTypeDetail>(
    existing ? serverPath(serverRef, `/entity-types/${encodeURIComponent(existing.code)}`) : null,
  );
  // any stored stat: the one chosen becomes the type's main stat, which is always rankable (one per type)
  const ownRankable = (detail.data?.stats ?? []).filter((stat) => !stat.is_derived);
  // what the ranking falls back to when nobody chooses: the same answer the daemon gives
  const fallback = existing?.main_stat ?? null;
  // the types it can be a part of, and the infos of the chosen one: what its rule can read
  const allTypes = useApi<{ items: EntityTypeSummary[] }>(serverPath(serverRef, "/entity-types"));
  const superTypes = (allTypes.data?.items ?? []).filter((type) => type.code !== code && !type.subtype);
  const superDetail = useApi<EntityTypeDetail>(
    partOf ? serverPath(serverRef, `/entity-types/${encodeURIComponent(partOf)}`) : null,
  );
  const superInfos = superDetail.data?.infos ?? [];
  // a filter sub-type (the Nemesis maps) has no entities of its own: it is ranked by one of its super type's
  // stats, its own choice (#347) - Nemesis kills, while the maps are ranked by boss wipes
  const filterPart = Boolean(partOf) && !(partSource === "info" && partGroups);
  const rankable =
    filterPart && ownRankable.length === 0
      ? (superDetail.data?.stats ?? []).filter((stat) => stat.is_leaderboard && !stat.is_derived)
      : ownRankable;
  const superStats = (superDetail.data?.stats ?? []).filter((stat) => !stat.is_derived);
  // a group of its members (a country of players, a clan): ranked by what they did, not by a stat of its own
  const isGroup = Boolean(existing) && partSource === "info" && partGroups && Boolean(partOf);
  // the members' stats a group can be ranked by: the ones that add up (a counter, an amount, a duration)
  const memberRankable = superStats.filter((stat) => ["int", "float", "duration"].includes(stat.type));
  const subtype =
    partOf && partInfo
      ? {
          of: partOf,
          rule:
            partSource === "stat"
              ? statSubtypeRule(partInfo, partOp, partValue)
              : subtypeRule(partInfo, partGroups, partValue),
        }
      : null;

  const body = {
    code,
    display_name: displayName,
    auto_create: autoCreate,
    keep_in_memory: keepInMemory,
    hidden: visibility === "hidden",
    restricted: visibility === "staff",
    image: image || null,
    type_image: typeImage || null,
    image_fit: imageFit,
    main_stat: mainStat || null,
    subtype,
  };

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const { code: _code, ...fields } = body;
    // "average:kills", "average:@players", "average:info:needed"
    const how = groupRanking.split(":")[0];
    const rankStat = groupRanking.slice(how.length + 1);
    const ranking = isGroup ? { group_ranking: groupRanking ? { how, stat: rankStat || null } : {} } : {};
    void save(
      () =>
        existing
          ? api.patch(serverPath(serverRef, `/entity-types/${encodeURIComponent(existing.code)}`), {
              ...fields,
              ...ranking,
            })
          : api.post(serverPath(serverRef, "/entity-types"), body),
      existing ? `${displayName} saved` : `${displayName} added`,
    );
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={existing ? `Edit ${existing.display_name}` : "New entity type"}
      footer={<Footer busy={busy} onCancel={onClose} label={existing ? "Save" : "Add the type"} />}
    >
      <form id="schema-form" onSubmit={submit}>
        <Tabs
          label="How to edit the type"
          asSwitch
          value={view}
          onChange={setView}
          options={[
            { value: "form", label: "Form" },
            { value: "json", label: "JSON" },
          ]}
        />
        {error && (
          <div className="notice danger" role="alert" style={{ marginTop: "1rem" }}>
            {error}
          </div>
        )}

        {view === "json" ? (
          <div style={{ marginTop: "1rem" }}>
            <JsonEditor title="What this dialog will send" value={body} readOnly onChange={() => undefined} />
          </div>
        ) : (
          <div style={{ marginTop: "1rem" }}>
            <div className="field-row">
              <Field
                label="Code"
                htmlFor="type-code"
                hint={
                  existing
                    ? "A type's code cannot change: its entities and definitions are stored against it."
                    : "How rules and the plugin name it: letters, digits and underscores (weapon, map, boss)."
                }
              >
                <input
                  id="type-code"
                  className="input mono"
                  required
                  readOnly={Boolean(existing)}
                  pattern="[A-Za-z0-9_]+"
                  maxLength={64}
                  value={code}
                  onChange={(event) => setCode(event.target.value)}
                />
              </Field>
              <Field label="Name" htmlFor="type-name" hint="What the panel shows: Weapons, Maps, Bosses.">
                <input
                  id="type-name"
                  className="input"
                  required
                  maxLength={128}
                  value={displayName}
                  onChange={(event) => setDisplayName(event.target.value)}
                />
              </Field>
            </div>

            <Field
              label="Default image of its entities"
              htmlFor="type-image"
              hint="A path or a URL shown for every entity of this type that has none of its own. {target_name} (or {target_name_lower}, {target_name_upper}) is replaced by each entity's name, so one pattern gives every entity its own picture. The daemon only stores the text."
            >
              <ImageInput
                id="type-image"
                placeholder="/api/images/games/css/weapons/{target_name_lower}.png"
                value={image}
                onChange={setImage}
                previewName={displayName || code}
                preview={!image.includes("{")}
              />
            </Field>

            {/* A picture is drawn in a box of a shape nobody chose when they picked it, and the two cases want
                opposite treatment: a map's 16:9 screenshot letterboxed into a square avatar is a thin band
                with empty space around it, while a weapon's 2.67:1 silhouette cropped to a square stops being
                a silhouette. So the type says which it is (#196). */}
            <Field
              label="How its pictures sit in their box"
              htmlFor="type-image-fit"
              hint="A listing, a profile and a sidebar all draw an entity's picture in a square. Letterboxed keeps the whole picture, which is what a drawing needs; filled crops to the middle, which is what a screenshot wants."
            >
              <select
                id="type-image-fit"
                className="input"
                value={imageFit}
                onChange={(event) => setImageFit(event.target.value as ImageFit)}
              >
                <option value="contain">Letterboxed — the whole picture, with space around it</option>
                <option value="cover">Filled and cropped to the middle — for screenshots</option>
              </select>
            </Field>

            <Field
              label="Icon of the type itself"
              htmlFor="type-own-image"
              hint="The picture beside this type's name — in the sidebar, in the listing, at the top of its page. A separate setting from the one above, because the two are not the same picture: a pattern that draws every weapon draws nothing for “Weapons”. Left empty, it falls back to the default above when that is a single picture."
            >
              <ImageInput
                id="type-own-image"
                placeholder="/api/images/icons/weapons.svg"
                value={typeImage}
                onChange={setTypeImage}
                previewName={displayName || code}
              />
            </Field>

            {isGroup && (
              <Field
                label="Ranked by"
                htmlFor="type-group-ranking"
                hint="A group is ranked by how many members it has, by a number of its own (what a badge needs), or by what its members did: their average is what one of them holds, so a few regulars are not out-ranked by many newcomers, and their total adds everybody up."
              >
                <SearchPicker
                  id="type-group-ranking"
                  value={groupRanking}
                  onChange={setGroupRanking}
                  emptyLabel={
                    existing?.group_ranking
                      ? "The game pack's own"
                      : `Default: ${
                          existing?.ranked_by_players
                            ? "number of players"
                            : existing?.ranked_by_info
                              ? existing.ranked_by_info.display_name
                              : `average ${existing?.players_main_stat_display_name ?? "main stat"}`
                        }`
                  }
                  options={[
                    { value: "average:@players", label: "Number of players", key: "@players" },
                    ...(detail.data?.infos ?? [])
                      .filter((info) => ["int", "float", "duration"].includes(info.type))
                      .map((info) => ({
                        value: `average:info:${info.info_key}`,
                        label: info.display_name,
                        key: info.info_key,
                        group: "Its own infos",
                      })),
                    { value: "average:", label: "Average main stat (per member)", key: "average" },
                    { value: "total:", label: "Total main stat (every member added up)", key: "total" },
                    ...memberRankable.map((stat) => ({
                      value: `average:${stat.stat_key}`,
                      label: `Average ${stat.display_name}`,
                      key: stat.stat_key,
                      group: "Average of",
                    })),
                    ...memberRankable.map((stat) => ({
                      value: `total:${stat.stat_key}`,
                      label: `Total ${stat.display_name}`,
                      key: stat.stat_key,
                      group: "Total of",
                    })),
                  ]}
                />
              </Field>
            )}

            {existing && (
              <Field
                label="Main stat (ranked by)"
                htmlFor="type-main-stat"
                hint={
                  rankable.length === 0
                    ? "This type has no stat yet. Add one, and it can be ranked."
                    : "The stat this type is ranked by, on its leaderboard and in the Ranking — maps by times played, weapons by kills. Choosing one makes it the type's main stat (one per type) and rankable. Leave it on the default and the stat marked main ranks it."
                }
              >
                <SearchPicker
                  id="type-main-stat"
                  value={mainStat}
                  disabled={rankable.length === 0}
                  onChange={setMainStat}
                  emptyLabel={fallback ? `Default (${fallback})` : "Default (the first leaderboard stat)"}
                  options={statOptions(rankable)}
                />
              </Field>
            )}

            {/* A part of another type (#319): a group of its entities (a country of players), or one filter
                of them (the Nemesis maps). Written to data.subtype as a rule the daemon checks. */}
            <Field
              label="Part of"
              htmlFor="type-part-of"
              hint="Leave it on “nothing” for a type of its own. A country is a part of the players: each country is the players whose country info names it."
            >
              <select
                id="type-part-of"
                className="input"
                value={partOf}
                onChange={(event) => {
                  setPartOf(event.target.value);
                  setPartInfo("");
                }}
              >
                <option value="">Nothing — a type of its own</option>
                {superTypes.map((type) => (
                  <option key={type.code} value={type.code}>
                    {type.display_name} ({type.code})
                  </option>
                ))}
              </select>
            </Field>
            {partOf && (
              <Field label="Decided by" htmlFor="type-part-source">
                <select
                  id="type-part-source"
                  className="input"
                  value={partSource}
                  onChange={(event) => {
                    setPartSource(event.target.value as "info" | "stat");
                    setPartInfo("");
                  }}
                >
                  <option value="info">An info of the {partOf}: a country, a mode</option>
                  <option value="stat">A stat of the {partOf}, compared with a number: the ones played 50 times</option>
                </select>
              </Field>
            )}
            {partOf && partSource === "stat" && (
              <>
                <div className="field-row">
                  <Field
                    label={`Which stat of the ${partOf}`}
                    htmlFor="type-part-stat"
                    hint={superStats.length === 0 && !superDetail.loading ? `'${partOf}' has no stored stat yet.` : undefined}
                  >
                    <SearchPicker
                      id="type-part-stat"
                      required
                      value={partInfo}
                      onChange={setPartInfo}
                      placeholder="Pick a stat"
                      options={statOptions(superStats)}
                    />
                  </Field>
                  <Field label="Is" htmlFor="type-part-op">
                    <select
                      id="type-part-op"
                      className="input"
                      value={partOp}
                      onChange={(event) => setPartOp(event.target.value)}
                    >
                      {[">=", ">", "<=", "<", "==", "!="].map((op) => (
                        <option key={op} value={op}>
                          {op}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="The value" htmlFor="type-part-stat-value" hint="A number; a text only with == or !=.">
                    <input
                      id="type-part-stat-value"
                      className="input"
                      required
                      maxLength={128}
                      value={partValue}
                      onChange={(event) => setPartValue(event.target.value)}
                    />
                  </Field>
                </div>
                {subtype && (
                  <p className="field-hint">
                    Rule: <code>{subtype.rule}</code>
                  </p>
                )}
              </>
            )}
            {partOf && partSource === "info" && (
              <>
                <div className="field-row">
                  <Field
                    label={`Which info of the ${partOf} decides it`}
                    htmlFor="type-part-info"
                    hint={superInfos.length === 0 && !superDetail.loading ? `'${partOf}' has no info yet.` : undefined}
                  >
                    <SearchPicker
                      id="type-part-info"
                      required
                      value={partInfo}
                      onChange={setPartInfo}
                      placeholder="Pick an info"
                      options={infoOptions(superInfos)}
                    />
                  </Field>
                  <Field label="It has to hold" htmlFor="type-part-groups">
                    <select
                      id="type-part-groups"
                      className="input"
                      value={partGroups ? "entity" : "value"}
                      onChange={(event) => setPartGroups(event.target.value === "entity")}
                    >
                      <option value="entity">The name of one of this type's entities — each one is a group</option>
                      <option value="value">One value — this type is those {partOf} only</option>
                    </select>
                  </Field>
                </div>
                {!partGroups && (
                  <Field label="The value" htmlFor="type-part-value" hint="Exactly what the info holds: Nemesis, Knife…">
                    <input
                      id="type-part-value"
                      className="input"
                      required
                      maxLength={128}
                      value={partValue}
                      onChange={(event) => setPartValue(event.target.value)}
                    />
                  </Field>
                )}
                {subtype && (
                  <p className="field-hint">
                    Rule: <code>{subtype.rule}</code>
                  </p>
                )}
              </>
            )}

            <div className="stack tight">
              <SwitchRow
                label="Create entities on sight"
                hint="A target name an event mentions for the first time becomes an entity. Off means only what you (or a pack) added exists — which is what keeps a plugin from filling the table."
                checked={autoCreate}
                onChange={setAutoCreate}
              />
              <SwitchRow
                label="Keep its entities in memory"
                hint="On for anything events read often (weapons, maps). Turn it off for write-once types such as chat messages: they are not cached, and a later read costs one query instead of memory that never gets used again."
                checked={keepInMemory}
                onChange={setKeepInMemory}
              />
            </div>

            <Field
              label="Who sees it"
              htmlFor="type-visibility"
              hint="The type, its pages and its entities. Staff only is for what the people who run the servers read and visitors should not — chat messages, for example: a role sees it with entities.view_restricted (Moderator and Manager have it). Hidden is only for roles with hidden.view. The public pages never see either."
            >
              <select
                id="type-visibility"
                className="input"
                value={visibility}
                onChange={(event) => setVisibility(event.target.value as typeof visibility)}
              >
                <option value="public">Everyone who can browse the entities</option>
                <option value="staff">Staff only — roles with entities.view_restricted</option>
                <option value="hidden">Hidden — roles with hidden.view</option>
              </select>
            </Field>
          </div>
        )}
      </form>
    </Modal>
  );
}

/**
 * The rule of a sub-type (#319, the daemon's entity/subtype.py): the member's info compared with each entity's
 * own name (a group) or with one quoted value (a filter). A value with a single quote in it is double-quoted.
 */
function subtypeRule(infoKey: string, groups: boolean, value: string): string {
  if (groups) return `infos.${infoKey}.target_name == entity.target_name`;
  const quote = value.includes("'") ? '"' : "'";
  return `infos.${infoKey} == ${quote}${value.trim()}${quote}`;
}

/** The rule of a sub-type by a stat (#329): `stats.rounds >= 50`; a text is quoted, and only == or != takes one. */
function statSubtypeRule(statKey: string, op: string, value: string): string {
  const trimmed = value.trim();
  if (/^-?\d+(\.\d+)?$/.test(trimmed)) return `stats.${statKey} ${op} ${trimmed}`;
  const quote = trimmed.includes("'") ? '"' : "'";
  return `stats.${statKey} ${op} ${quote}${trimmed}${quote}`;
}

/* ======================================================================================
 * Stats and infos
 * ==================================================================================== */

/** A category key from its name: "Kill streaks" is `kill_streaks`. */
export function sectionKey(name: string): string {
  return (
    name
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 64) || "category"
  );
}

const NEW_SECTION = "__new";

/**
 * The category a stat or info is shown in (`value_config.section`): one of its type's, or a new one named here,
 * which is created on save (`saveSection`). A new stat or info must have one: the select starts empty.
 */
function SectionField({
  id,
  entityType,
  value,
  newName,
  onChange,
  onNewName,
}: {
  id: string;
  entityType: EntityTypeDetail;
  value: string;
  newName: string;
  onChange: (key: string) => void;
  onNewName: (name: string) => void;
}) {
  const sections = entityType.sections ?? [{ key: "general", name: "General", order: 0 }];
  return (
    <div className="field-row">
      <Field label="Category" htmlFor={id} hint="Where it is shown: a tab of its pages, a menu of !stats.">
        <select id={id} className="input" required value={value} onChange={(event) => onChange(event.target.value)}>
          <option value="" disabled>
            Pick a category…
          </option>
          {sections.map((section) => (
            <option key={section.key} value={section.key}>
              {section.name}
            </option>
          ))}
          <option value={NEW_SECTION}>+ New category…</option>
        </select>
      </Field>
      {value === NEW_SECTION && (
        <Field label="New category" htmlFor={`${id}-new`} hint={newName ? `Key: ${sectionKey(newName)}` : "Weapons, Objectives..."}>
          <input
            id={`${id}-new`}
            className="input"
            required
            maxLength={64}
            value={newName}
            onChange={(event) => onNewName(event.target.value)}
          />
        </Field>
      )}
    </div>
  );
}

/**
 * The section key to save a definition with: the one picked, or the new category - created first, after the
 * type's others (PUT .../sections), when it was named in the form.
 */
async function saveSection(serverRef: string, entityType: EntityTypeDetail, value: string, newName: string): Promise<string> {
  if (value !== NEW_SECTION) return value;
  const key = sectionKey(newName);
  const sections = entityType.sections ?? [{ key: "general", name: "General", order: 0 }];
  if (!sections.some((section) => section.key === key)) {
    await api.put(serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType.code)}/sections`), {
      sections: [...sections.map(({ key: k, name }) => ({ key: k, name })), { key, name: newName.trim() }],
    });
  }
  return key;
}

export function StatDialog({
  serverRef,
  entityType,
  existing,
  reference,
  onClose,
  onSaved,
}: {
  serverRef: string;
  entityType: EntityTypeDetail;
  existing: StatDefinition | null;
  reference: RuleReference | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [statKey, setStatKey] = useState(existing?.stat_key ?? "");
  const [displayName, setDisplayName] = useState(existing?.display_name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [isMain, setIsMain] = useState(existing?.is_main ?? false);
  const [isLeaderboard, setIsLeaderboard] = useState(existing?.is_leaderboard ?? false);
  const [isHidden, setIsHidden] = useState(existing?.is_hidden ?? false);
  const [valueConfig, setValueConfig] = useState<ValueConfig>(
    existing?.value_config ?? { type: "int", initial: 0 },
  );
  const [section, setSection] = useState<string>(existing?.section ?? "");
  const [newSection, setNewSection] = useState("");
  const { busy, error, save } = useSave(onSaved, "stat");
  // value_config.period_tracked, edited here rather than in the rule: it says what the periods keep, not how it changes
  const periodTracked = typeof valueConfig.period_tracked === "boolean" ? valueConfig.period_tracked : null;

  const body = {
    stat_key: statKey,
    display_name: displayName,
    description: description || null,
    value_config: valueConfig,
    is_main: isMain,
    is_leaderboard: isLeaderboard,
    is_hidden: isHidden,
  };

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const base = serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType.code)}/stats`);
    void save(
      async () => {
        const key = await saveSection(serverRef, entityType, section, newSection);
        const sent = { ...body, value_config: { ...valueConfig, section: key } };
        return existing
          ? api.put(`${base}/${encodeURIComponent(existing.stat_key)}`, sent)
          : api.post(base, sent);
      },
      existing ? `${displayName} saved` : `${displayName} added`,
    );
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={existing ? `Edit ${existing.display_name}` : `New stat of ${entityType.display_name}`}
      footer={<Footer busy={busy} onCancel={onClose} label={existing ? "Save the stat" : "Add the stat"} />}
    >
      <form id="schema-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}

        <div className="field-row">
          <Field
            label="Key"
            htmlFor="stat-key"
            hint={
              existing
                ? "A stat's key cannot change: every stored value is found by it."
                : "How rules name it: stats.kills, attacker.stats.kills."
            }
          >
            <input
              id="stat-key"
              className="input mono"
              required
              readOnly={Boolean(existing)}
              pattern="[A-Za-z0-9_]+"
              maxLength={64}
              value={statKey}
              onChange={(event) => setStatKey(event.target.value)}
            />
          </Field>
          <Field label="Name" htmlFor="stat-name" hint="What the panel and the game show.">
            <input
              id="stat-name"
              className="input"
              required
              maxLength={128}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </Field>
        </div>

        <SectionField
          id="stat-section"
          entityType={entityType}
          value={section}
          newName={newSection}
          onChange={setSection}
          onNewName={setNewSection}
        />

        <Field label="Description" htmlFor="stat-description" hint="Optional. Shown next to the stat in the panel.">
          <input
            id="stat-description"
            className="input"
            maxLength={256}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>

        <div className="stack tight">
          <SwitchRow
            label="Can be ranked"
            hint="It gets a leaderboard, and the server can be set to rank its players by it."
            checked={isLeaderboard}
            onChange={setIsLeaderboard}
          />
          <SwitchRow
            label="The main one"
            hint="The stat this type is ranked by. A type has one: making this one main takes it from the other, and a main stat can always be ranked."
            checked={isMain}
            onChange={setIsMain}
          />
          <SwitchRow
            label="Hidden"
            hint="Only serialized for a role with hidden.view: it exists and it counts, the public pages just never show it."
            checked={isHidden}
            onChange={setIsHidden}
          />
          {entityType.is_player && <ScoreboardField id="stat-scoreboard" value={valueConfig} onChange={setValueConfig} />}
        </div>

        {typeof valueConfig.formula !== "string" && (
          <Field
            label="Kept in periods"
            htmlFor="stat-period-tracked"
            hint={
              "What it gains in each map, day or week: the periods' counters, a profile's day by day, the daily " +
              "ranking. Automatic keeps the main and rankable stats. An award that reads it keeps it either way."
            }
          >
            <select
              id="stat-period-tracked"
              className="input"
              value={periodTracked === true ? "always" : periodTracked === false ? "never" : "auto"}
              onChange={(event) => {
                const next = { ...valueConfig };
                if (event.target.value === "auto") delete next.period_tracked;
                else next.period_tracked = event.target.value === "always";
                setValueConfig(next);
              }}
            >
              <option value="auto">
                Automatic ({isMain || isLeaderboard ? "kept: it is main or rankable" : "not kept: neither main nor rankable"})
              </option>
              <option value="always">Always</option>
              <option value="never">Never</option>
            </select>
          </Field>
        )}

        <h4 className="flush">The rule</h4>
        <ValueConfigEditor
          serverRef={serverRef}
          entityTypeCode={entityType.code}
          isPlayerType={entityType.is_player}
          kind="stat"
          value={valueConfig}
          onChange={setValueConfig}
          reference={reference}
          // the groups this type's stats already use, so "comparable within" suggests them instead of being
          // typed from memory. Only the detail payload carries each stat's category, which this dialog has.
          categoryGroups={groupsOf(entityType.stats)}
        />
      </form>
    </Modal>
  );
}

/**
 * Whether a player stat or info is a column of the online scoreboard: its `value_config.scoreboard`, which is
 * `true` or the column's place (1 first). It is part of the rule's JSON like a stat's `category`, so a pack, the
 * JSON view and this switch all write the same key; turning it off removes the key rather than writing false.
 */
function ScoreboardField({
  id,
  value,
  onChange,
}: {
  id: string;
  value: ValueConfig;
  onChange: (value: ValueConfig) => void;
}) {
  return (
    <ColumnFlagField
      id={id}
      flag="scoreboard"
      label="On the online scoreboard"
      hint="A column of the server's 'Online now' list (a yes/no one is a badge beside the name). Once any stat or info of players is on it, the scoreboard shows exactly those."
      value={value}
      onChange={onChange}
    />
  );
}

/**
 * Whether an info is a column of its type's ranking (#274): its `value_config.ranking`, `true` or the column's
 * place. A map's level beside its rounds played, on the Ranking tab and on the listing alike.
 */
function RankingField({
  id,
  value,
  onChange,
}: {
  id: string;
  value: ValueConfig;
  onChange: (value: ValueConfig) => void;
}) {
  return (
    <ColumnFlagField
      id={id}
      flag="ranking"
      label="In the ranking"
      hint="The pack's default for this type's Ranking and Entities tabs. To choose the columns yourself - stats and infos, in any order - use Columns on the table instead: that choice wins over this flag."
      value={value}
      onChange={onChange}
    />
  );
}

/** A `value_config` key that is `true` or a column number (1 first); off removes the key rather than writing false. */
function ColumnFlagField({
  id,
  flag,
  label,
  hint,
  value,
  onChange,
}: {
  id: string;
  flag: "scoreboard" | "ranking";
  label: string;
  hint: string;
  value: ValueConfig;
  onChange: (value: ValueConfig) => void;
}) {
  const raw = (value as Record<string, unknown>)[flag];
  const shown = raw === true || (typeof raw === "number" && raw >= 1);

  function set(next: true | number | null) {
    const { [flag]: _previous, ...rest } = value as Record<string, unknown>;
    onChange((next === null ? rest : { ...rest, [flag]: next }) as ValueConfig);
  }

  return (
    <>
      <SwitchRow
        label={label}
        hint={hint}
        checked={shown}
        onChange={(on) => set(on ? true : null)}
      />
      {shown && (
        <Field label="Column" htmlFor={id} hint="1 is the first column. Empty: after the numbered ones, in the pack's order.">
          <input
            id={id}
            className="input"
            type="number"
            min={1}
            step={1}
            placeholder="after the numbered ones"
            value={typeof raw === "number" ? raw : ""}
            onChange={(event) => {
              const place = Math.trunc(Number(event.target.value));
              set(event.target.value === "" || !Number.isFinite(place) || place < 1 ? true : place);
            }}
          />
        </Field>
      )}
    </>
  );
}

export function InfoDialog({
  serverRef,
  entityType,
  existing,
  reference,
  onClose,
  onSaved,
}: {
  serverRef: string;
  entityType: EntityTypeDetail;
  existing: InfoDefinition | null;
  reference: RuleReference | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [infoKey, setInfoKey] = useState(existing?.info_key ?? "");
  const [displayName, setDisplayName] = useState(existing?.display_name ?? "");
  const [description, setDescription] = useState(existing?.description ?? "");
  const [isHidden, setIsHidden] = useState(existing?.is_hidden ?? false);
  const [valueConfig, setValueConfig] = useState<ValueConfig>(
    existing?.value_config ?? { type: "string", initial: "" },
  );
  const [section, setSection] = useState<string>(existing?.section ?? "");
  const [newSection, setNewSection] = useState("");
  const { busy, error, save } = useSave(onSaved, "info");

  const body = {
    info_key: infoKey,
    display_name: displayName,
    description: description || null,
    value_config: valueConfig,
    is_hidden: isHidden,
  };

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const base = serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType.code)}/infos`);
    void save(
      async () => {
        const key = await saveSection(serverRef, entityType, section, newSection);
        const sent = { ...body, value_config: { ...valueConfig, section: key } };
        return existing ? api.put(`${base}/${encodeURIComponent(existing.info_key)}`, sent) : api.post(base, sent);
      },
      existing ? `${displayName} saved` : `${displayName} added`,
    );
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={existing ? `Edit ${existing.display_name}` : `New info of ${entityType.display_name}`}
      footer={<Footer busy={busy} onCancel={onClose} label={existing ? "Save the info" : "Add the info"} />}
    >
      <form id="schema-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint flush">
          An info describes an entity rather than counting something: a weapon's slot, the server's current map.
          Its type may also be <code>entity_&lt;code&gt;</code>, which stores the target name of another entity.
        </p>

        <div className="field-row">
          <Field
            label="Key"
            htmlFor="info-key"
            hint={existing ? "An info's key cannot change: its stored values are found by it." : "How rules name it: infos.slot."}
          >
            <input
              id="info-key"
              className="input mono"
              required
              readOnly={Boolean(existing)}
              pattern="[A-Za-z0-9_]+"
              maxLength={64}
              value={infoKey}
              onChange={(event) => setInfoKey(event.target.value)}
            />
          </Field>
          <Field label="Name" htmlFor="info-name">
            <input
              id="info-name"
              className="input"
              required
              maxLength={128}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </Field>
        </div>

        <SectionField
          id="info-section"
          entityType={entityType}
          value={section}
          newName={newSection}
          onChange={setSection}
          onNewName={setNewSection}
        />

        <Field label="Description" htmlFor="info-description" hint="Optional.">
          <input
            id="info-description"
            className="input"
            maxLength={256}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>

        <div className="stack tight">
          <SwitchRow
            label="Hidden"
            hint="Only serialized for a role with hidden.view."
            checked={isHidden}
            onChange={setIsHidden}
          />
          {entityType.is_player && <ScoreboardField id="info-scoreboard" value={valueConfig} onChange={setValueConfig} />}
          <RankingField id="info-ranking" value={valueConfig} onChange={setValueConfig} />
        </div>

        <h4 className="flush">The rule</h4>
        <ValueConfigEditor
          serverRef={serverRef}
          entityTypeCode={entityType.code}
          isPlayerType={entityType.is_player}
          kind="info"
          value={valueConfig}
          onChange={setValueConfig}
          reference={reference}
        />
      </form>
    </Modal>
  );
}

/* ======================================================================================
 * One entity, by hand
 * ==================================================================================== */

export function EntityDialog({
  serverRef,
  entityType,
  onClose,
  onSaved,
}: {
  serverRef: string;
  entityType: EntityTypeDetail;
  onClose: () => void;
  onSaved: (targetName: string) => void;
}) {
  const [targetName, setTargetName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [image, setImage] = useState("");
  // the type's infos, each one optional: a blank one is not sent and the entity starts without it
  const [infoValues, setInfoValues] = useState<Record<string, string>>({});
  const { busy, error, save } = useSave(() => onSaved(targetName), "entity");
  const infos = entityType.infos ?? [];
  const parsedInfos = Object.fromEntries(
    infos
      .filter((info) => (infoValues[info.info_key] ?? "").trim() !== "")
      .map((info) => [info.info_key, parseInfoValue(info.type, infoValues[info.info_key])]),
  );
  const invalid = Object.values(parsedInfos).some((result) => "error" in result);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (invalid) return;
    const filled = Object.fromEntries(
      Object.entries(parsedInfos).map(([key, result]) => [key, "value" in result ? result.value : null]),
    );
    void save(
      () =>
        api.post(serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType.code)}/entities`), {
          target_name: targetName,
          display_name: displayName || null,
          image: image || null,
          ...(Object.keys(filled).length > 0 ? { infos: filled } : {}),
        }),
      `${displayName || targetName} added`,
    );
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={`New ${entityType.display_name.replace(/s$/, "").toLowerCase()}`}
      footer={<Footer busy={busy} onCancel={onClose} label="Add it" />}
    >
      <form id="schema-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        <p className="field-hint">
          It starts with every stat at its initial value; set them on its own page afterwards. Its infos can be
          filled in below, or left empty. A type that creates
          entities on sight gets them from the events instead — this is for the ones that do not.
        </p>
        <Field
          label="Target name"
          htmlFor="entity-target"
          hint="The identifier events use for it: ak47, de_dust2, zombie. It cannot change afterwards."
        >
          <input
            id="entity-target"
            className="input mono"
            required
            maxLength={128}
            value={targetName}
            onChange={(event) => setTargetName(event.target.value)}
          />
        </Field>
        <Field label="Name" htmlFor="entity-name" hint="Optional. What the panel shows instead of the target name.">
          <input
            id="entity-name"
            className="input"
            maxLength={128}
            placeholder="AK-47"
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </Field>
        <Field
          label="Image"
          htmlFor="entity-image"
          hint="A path or a URL. Empty falls back to the type's default image."
        >
          <ImageInput
            id="entity-image"
            placeholder="/images/weapons/ak47.png"
            value={image}
            onChange={setImage}
            previewName={displayName || targetName}
          />
        </Field>
        {infos.length > 0 && (
          <>
            <h4 className="flush">Infos</h4>
            <p className="field-hint">Each one is optional: leave it empty and the entity starts without it.</p>
            {infos.map((info) => {
              const id = `entity-info-${info.info_key}`;
              const result = parsedInfos[info.info_key];
              const fieldError = result && "error" in result ? result.error : undefined;
              const linked = info.type.startsWith("entity_");
              return (
                <Field
                  key={info.info_key}
                  label={info.display_name}
                  htmlFor={id}
                  hint={fieldError ?? (info.description || `${info.info_key} · ${info.type}`)}
                >
                  {info.type === "bool" ? (
                    <select
                      id={id}
                      className="input"
                      value={infoValues[info.info_key] ?? ""}
                      onChange={(event) => setInfoValues((all) => ({ ...all, [info.info_key]: event.target.value }))}
                    >
                      <option value="">—</option>
                      <option value="true">yes</option>
                      <option value="false">no</option>
                    </select>
                  ) : (
                    <input
                      id={id}
                      className={`input${linked ? " mono" : ""}`}
                      aria-invalid={Boolean(fieldError)}
                      inputMode={info.type === "int" ? "numeric" : info.type === "float" ? "decimal" : "text"}
                      placeholder={linked ? "a target name" : info.default != null ? String(info.default) : ""}
                      value={infoValues[info.info_key] ?? ""}
                      onChange={(event) => setInfoValues((all) => ({ ...all, [info.info_key]: event.target.value }))}
                    />
                  )}
                </Field>
              );
            })}
          </>
        )}
      </form>
    </Modal>
  );
}

/** An info's value as it is sent, or why the text cannot be one ("2.5" for an int info...). */
function parseInfoValue(type: string, raw: string): { value: unknown } | { error: string } {
  if (type === "bool") return raw === "true" || raw === "false" ? { value: raw === "true" } : { error: "Pick yes or no." };
  if (type !== "int" && type !== "float") return { value: raw };
  const number = Number(raw.trim());
  if (!Number.isFinite(number)) return { error: "Not a number." };
  if (type === "int" && !Number.isSafeInteger(number)) return { error: "A whole number is required." };
  return { value: number };
}

/* ======================================================================================
 * Event types
 * ==================================================================================== */

interface EventDefinition {
  event_name: string;
  event_displayname: string;
  description: string | null;
  event_entity_type: string | null;
  roles: Record<string, string>;
  event_data: Record<string, unknown>;
  event_override_name: string | null;
  dont_save: boolean;
  ignore_min_players: boolean;
  is_active: boolean;
  listeners: Record<string, unknown>[];
}

const FIELD_TYPES = ["int", "float", "string", "bool"];

/** The roles a message can go to: those of a player type. */
function playerRolesOf(
  roles: Record<string, string>,
  entityTypes: { code: string; is_player?: boolean }[],
): string[] {
  return Object.entries(roles)
    .filter(([, code]) => entityTypes.find((type) => type.code === code)?.is_player ?? code === "player")
    .map(([role]) => role);
}

/**
 * The listeners of a **built-in** event (player_connect, player_state...): the one part of it that is not the
 * daemon's. The PUT carries the whole definition like any other; the API saves its `listeners` and nothing else.
 */
export function EventListenersDialog({
  serverRef,
  existing,
  entityTypes,
  onClose,
  onSaved,
}: {
  serverRef: string;
  existing: EventType;
  entityTypes: { code: string; display_name: string; is_player?: boolean }[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [listeners, setListeners] = useState<Listener[]>(
    () => (existing.definition.listeners ?? []) as Listener[],
  );
  const [view, setView] = useState<"form" | "json">("form");
  const { busy, error, save } = useSave(onSaved, "listeners");

  function submit(event: React.FormEvent) {
    event.preventDefault();
    void save(
      () =>
        api.put(serverPath(serverRef, `/event-types/${encodeURIComponent(existing.event_name)}`), {
          ...existing.definition,
          listeners,
        }),
      `The listeners of ${existing.event_name} saved`,
    );
  }

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={`Listeners of ${existing.event_name}`}
      footer={<Footer busy={busy} onCancel={onClose} label="Save the listeners" />}
    >
      <form id="schema-form" onSubmit={submit} className="stack">
        <p className="field-hint flush">
          A built-in event is fired by the daemon itself, which owns its payload and its roles. What it does on its own
          is yours: a message when somebody goes AFK, a greeting with their rank.
        </p>
        <Tabs
          label="How to edit the listeners"
          asSwitch
          value={view}
          onChange={setView}
          options={[
            { value: "form", label: "Form" },
            { value: "json", label: "JSON" },
          ]}
        />
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {view === "json" ? (
          <JsonEditor
            title="The listeners, exactly as they are sent and stored"
            tall
            value={listeners}
            validate={(next) =>
              Array.isArray(next) && next.every((item) => isPlainObject(item))
                ? null
                : "The listeners must be a JSON list of objects"
            }
            onChange={(next) => setListeners(next as Listener[])}
          />
        ) : (
          <ListenersEditor
            value={listeners}
            onChange={setListeners}
            roles={Object.keys(existing.roles)}
            playerRoles={playerRolesOf(existing.roles, entityTypes)}
            fields={Object.keys(existing.fields)}
          />
        )}
      </form>
    </Modal>
  );
}

export function EventTypeDialog({
  serverRef,
  existing,
  entityTypes,
  events,
  onClose,
  onSaved,
}: {
  serverRef: string;
  existing: EventType | null;
  entityTypes: { code: string; display_name: string; is_player?: boolean }[];
  /** Every event of the server: the override picker lists them. */
  events: { event_name: string }[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [definition, setDefinition] = useState<EventDefinition>(() => ({
    event_name: existing?.definition.event_name ?? existing?.event_name ?? "",
    event_displayname: existing?.definition.event_displayname ?? "",
    description: existing?.definition.description ?? null,
    event_entity_type: existing?.definition.event_entity_type ?? null,
    roles: existing?.definition.roles ?? {},
    event_data: existing?.definition.event_data ?? {},
    event_override_name: existing?.definition.event_override_name ?? null,
    dont_save: existing?.definition.dont_save ?? false,
    ignore_min_players: existing?.definition.ignore_min_players ?? false,
    is_active: existing?.definition.is_active ?? true,
    listeners: existing?.definition.listeners ?? [],
  }));
  const [view, setView] = useState<"form" | "json">("form");
  const { busy, error, save } = useSave(onSaved, "event type");

  function set<K extends keyof EventDefinition>(key: K, value: EventDefinition[K]) {
    setDefinition((current) => ({ ...current, [key]: value }));
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    void save(
      () =>
        existing
          ? api.put(serverPath(serverRef, `/event-types/${encodeURIComponent(existing.event_name)}`), definition)
          : api.post(serverPath(serverRef, "/event-types"), definition),
      existing ? `${definition.event_name} saved` : `${definition.event_name} added`,
    );
  }

  const fields = Object.entries(definition.event_data) as [string, Record<string, unknown>][];

  return (
    <Modal
      open
      wide
      onClose={onClose}
      title={existing ? `Edit ${existing.event_name}` : "New event type"}
      footer={<Footer busy={busy} onCancel={onClose} label={existing ? "Save the event" : "Add the event"} />}
    >
      <form id="schema-form" onSubmit={submit} className="stack">
        <Tabs
          label="How to edit the event"
          asSwitch
          value={view}
          onChange={setView}
          options={[
            { value: "form", label: "Form" },
            { value: "json", label: "JSON" },
          ]}
        />
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}

        {view === "json" ? (
          <JsonEditor
            title="The whole definition, exactly as it is sent and stored"
            tall
            value={definition}
            validate={(next) =>
              !isPlainObject(next)
                ? "The definition must be a JSON object"
                : (next.roles != null && !isPlainObject(next.roles)) ||
                    (next.event_data != null && !isPlainObject(next.event_data))
                  ? "roles and event_data must be JSON objects"
                  : null
            }
            onChange={(next) => {
              const parsed = next as EventDefinition;
              setDefinition({ ...parsed, roles: parsed.roles ?? {}, event_data: parsed.event_data ?? {} });
            }}
          />
        ) : (
          <>
            <div className="field-row">
              <Field
                label="Name"
                htmlFor="event-name"
                hint={
                  existing
                    ? "An event's name cannot change: its logged events reference it."
                    : "What the plugin pushes: player_death, bomb_planted."
                }
              >
                <input
                  id="event-name"
                  className="input mono"
                  required
                  readOnly={Boolean(existing)}
                  pattern="[A-Za-z0-9_]+"
                  maxLength={64}
                  value={definition.event_name}
                  onChange={(event) => set("event_name", event.target.value)}
                />
              </Field>
              <Field label="Title" htmlFor="event-title" hint="What the panel shows: Bomb planted.">
                <input
                  id="event-title"
                  className="input"
                  required
                  maxLength={256}
                  value={definition.event_displayname}
                  onChange={(event) => set("event_displayname", event.target.value)}
                />
              </Field>
            </div>

            <Field label="Description" htmlFor="event-description" hint="Optional.">
              <input
                id="event-description"
                className="input"
                maxLength={255}
                value={definition.description ?? ""}
                onChange={(event) => set("description", event.target.value || null)}
              />
            </Field>

            <h4 className="flush">Who takes part</h4>
            <p className="field-hint flush">
              A role is a name the payload carries and rules read: <code>attacker.stats.kills</code>. The stats of
              that entity type are the ones a rule on this event can change.
            </p>
            <div className="stack tight">
              {Object.entries(definition.roles).map(([role, typeCode]) => (
                <div key={role} className="row nowrap">
                  <KeyInput
                    label={`Name of the role ${role}`}
                    value={role}
                    taken={Object.keys(definition.roles)}
                    onRename={(next) => {
                      const roles: Record<string, string> = {};
                      for (const [key, value] of Object.entries(definition.roles)) {
                        roles[key === role ? next : key] = value;
                      }
                      set("roles", roles);
                    }}
                  />
                  <select
                    className="input"
                    aria-label={`Entity type of the role ${role}`}
                    value={typeCode}
                    onChange={(event) => set("roles", { ...definition.roles, [role]: event.target.value })}
                  >
                    {entityTypes.map((type) => (
                      <option key={type.code} value={type.code}>
                        {type.display_name} ({type.code})
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="button quiet small"
                    aria-label={`Remove the role ${role}`}
                    onClick={() => {
                      const { [role]: _removed, ...rest } = definition.roles;
                      set("roles", rest);
                    }}
                  >
                    <IconTrash />
                  </button>
                </div>
              ))}
              <div className="row">
                <button
                  type="button"
                  className="button ghost small"
                  onClick={() =>
                    set("roles", {
                      ...definition.roles,
                      [freeKey("role", Object.keys(definition.roles))]: entityTypes[0]?.code ?? "player",
                    })
                  }
                >
                  <IconPlus /> Add a role
                </button>
              </div>
            </div>

            <h4 className="flush">What the payload carries</h4>
            <p className="field-hint flush">
              Declared fields are type-checked and readable as <code>event.&lt;name&gt;</code>. Declare none and
              any scalar field is accepted, which is handy while a plugin is still being written.
            </p>
            <div className="stack tight">
              {fields.map(([name, spec]) => (
                <div key={name} className="row nowrap">
                  <KeyInput
                    label={`Name of the field ${name}`}
                    value={name}
                    taken={Object.keys(definition.event_data)}
                    onRename={(renamed) => {
                      const next: Record<string, unknown> = {};
                      for (const [key, value] of Object.entries(definition.event_data)) {
                        next[key === name ? renamed : key] = value;
                      }
                      set("event_data", next);
                    }}
                  />
                  <select
                    className="input input-narrow"
                    aria-label={`Type of the field ${name}`}
                    value={String(spec?.type ?? "int")}
                    onChange={(event) =>
                      set("event_data", {
                        ...definition.event_data,
                        [name]: { ...spec, type: event.target.value },
                      })
                    }
                  >
                    {FIELD_TYPES.map((type) => (
                      <option key={type} value={type}>
                        {type}
                      </option>
                    ))}
                  </select>
                  <label className="checkbox inline">
                    <input
                      type="checkbox"
                      checked={Boolean(spec?.required)}
                      onChange={(event) =>
                        set("event_data", {
                          ...definition.event_data,
                          [name]: event.target.checked
                            ? { ...spec, required: true }
                            : Object.fromEntries(Object.entries(spec).filter(([key]) => key !== "required")),
                        })
                      }
                    />
                    required
                  </label>
                  <button
                    type="button"
                    className="button quiet small"
                    aria-label={`Remove the field ${name}`}
                    onClick={() => {
                      const { [name]: _removed, ...rest } = definition.event_data;
                      set("event_data", rest);
                    }}
                  >
                    <IconTrash />
                  </button>
                </div>
              ))}
              <div className="row">
                <button
                  type="button"
                  className="button ghost small"
                  onClick={() =>
                    set("event_data", {
                      ...definition.event_data,
                      [freeKey("field", Object.keys(definition.event_data))]: { type: "int" },
                    })
                  }
                >
                  <IconPlus /> Add a field
                </button>
              </div>
            </div>

            <div className="field-row">
              <Field
                label="Mainly about"
                hint="Informational: which entity type this event is about. Optional."
              >
                <select
                  className="input"
                  aria-label="The entity type this event is about"
                  value={definition.event_entity_type ?? ""}
                  onChange={(event) => set("event_entity_type", event.target.value || null)}
                >
                  <option value="">—</option>
                  {entityTypes.map((type) => (
                    <option key={type.code} value={type.code}>
                      {type.display_name} ({type.code})
                    </option>
                  ))}
                </select>
              </Field>
              <Field
                label="Replaces"
                hint="While this event is active, the one it replaces does not fire at all — how a mod takes over a game's event."
              >
                <select
                  className="input"
                  aria-label="The event this one replaces"
                  value={definition.event_override_name ?? ""}
                  onChange={(event) => set("event_override_name", event.target.value || null)}
                >
                  <option value="">nothing</option>
                  {events
                    .filter((candidate) => candidate.event_name !== definition.event_name)
                    .map((candidate) => (
                      <option key={candidate.event_name} value={candidate.event_name}>
                        {candidate.event_name}
                      </option>
                    ))}
                </select>
              </Field>
            </div>

            <SwitchRow
              label="Active"
              hint="Turn it off to stop the event from firing — no rules, no log entry — without touching what it already logged."
              checked={definition.is_active}
              onChange={(value) => set("is_active", value)}
            />

            <SwitchRow
              label="Keep no log entry"
              hint="The event still happens — its rules, periods and notifications all run — but no row is written to the event log. For the ones nobody reads back one by one: a chat line, a batch of hits, a scoreboard mirror. What it already logged stays."
              checked={definition.dont_save}
              onChange={(value) => set("dont_save", value)}
            />

            <SwitchRow
              label="Count below the minimum"
              hint="Its stats count however empty the server is, ignoring MinPlayers — for something that happened whoever was there, like a boss fight. It also tells the game plugins to keep sending it while they hold back their point events."
              checked={definition.ignore_min_players}
              onChange={(value) => set("ignore_min_players", value)}
            />

            <h4 className="flush">Listeners</h4>
            <p className="field-hint flush">
              What the event does on its own, without a stat: a broadcast on round_start, a bonus for the MVP, a stat
              moved on another entity. They run in order after the event's stat rules.
            </p>
            <ListenersEditor
              value={definition.listeners as Listener[]}
              onChange={(next) => set("listeners", next)}
              roles={Object.keys(definition.roles)}
              playerRoles={playerRolesOf(definition.roles, entityTypes)}
              fields={Object.keys(definition.event_data)}
            />
          </>
        )}
      </form>
    </Modal>
  );
}

/**
 * `PATCH` one entity's name and image. Separate from the value editor on the entity page: a picture is not a
 * stat, and the API takes them in the same request only because they are both "this entity".
 */
export function EntityMediaDialog({
  path,
  name,
  currentName,
  currentImage,
  imageOnly = false,
  steamPath,
  imageSource,
  onClose,
  onSaved,
}: {
  /** The entity's own API path (`/api/servers/{ref}/entities/{code}/{target}`). */
  path: string;
  name: string;
  currentName: string;
  currentImage: string;
  /**
   * Where to `POST` for "fetch this player's picture from Steam" (`.../players/{target}/avatar`). Given only
   * for players, and only useful when the installation has a Steam Web API key - the API says so instead of
   * failing when it has none.
   */
  steamPath?: string;
  /** `data.image_source`: who owns the picture — `"steam"`, `"manual"`, or nothing yet. */
  imageSource?: string;
  /**
   * For a player: only the picture. A player's name is their in-game nickname, which the daemon updates from
   * every connect — a panel field that sets `data.display_name` beside it would be overwritten the next time
   * they play, so it is not offered.
   */
  imageOnly?: boolean;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [displayName, setDisplayName] = useState(currentName);
  const [image, setImage] = useState(currentImage);
  const { busy, error, save } = useSave(onSaved, "entity");
  const [fetching, setFetching] = useState(false);
  const toast = useToast();

  // the dialog is mounted fresh per entity, but a parent that reuses it has to see the new entity's values
  useEffect(() => {
    setDisplayName(currentName);
    setImage(currentImage);
  }, [currentName, currentImage]);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    const body = imageOnly ? { image } : { display_name: displayName, image };
    void save(() => api.patch(path, body), `${name} saved`);
  }

  /**
   * Fetch the picture from Steam now — an action, not a field: the daemon stores it as it fetches it, so there
   * is nothing left to save afterwards. (Typing a picture in the field below and saving is the other direction:
   * it marks the picture as this admin's and the daemon stops touching it.)
   */
  async function fromSteam() {
    if (!steamPath) return;
    setFetching(true);
    try {
      const result = await api.post<{ success: boolean; reason?: string; image?: string }>(steamPath, {});
      if (result.success) {
        toast.success(`${name} now uses their Steam picture`);
        onSaved();
      } else {
        toast.failure("Steam had nothing to give", result.reason ?? "");
      }
    } catch (caught) {
      toast.failure("Could not ask Steam", caught);
    } finally {
      setFetching(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={imageOnly ? `Picture of ${name}` : `Name and image of ${name}`}
      footer={<Footer busy={busy} onCancel={onClose} label="Save" />}
    >
      <form id="schema-form" onSubmit={submit}>
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}
        {!imageOnly && (
          <Field label="Name" htmlFor="media-name" hint="Empty falls back to the target name.">
            <input
              id="media-name"
              className="input"
              maxLength={128}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
            />
          </Field>
        )}
        {steamPath && (
          <div className="row between media-steam">
            <p className="field-hint flush">
              {imageSource === "manual"
                ? "This picture was set here by hand, so the daemon leaves it alone. Clear the field and save to hand it back to Steam."
                : imageSource === "steam"
                  ? "This is their Steam picture, looked up when they connect and refreshed every so often."
                  : "They have no picture yet. The daemon looks one up when they connect, if a Steam Web API key is set."}
            </p>
            <button type="button" className="button ghost small" onClick={fromSteam} disabled={fetching || busy}>
              {fetching ? "Asking Steam…" : "Fetch from Steam"}
            </button>
          </div>
        )}
        <Field
          label="Image"
          htmlFor="media-image"
          hint="A path or a URL. A path is read from the site's root, so /images/… and images/… are the same thing. Empty falls back to the type's default."
        >
          <div className="row">
            <Thumb src={image} name={name} size="lg" rounded={imageOnly} />
            <ImageInput
              id="media-image"
              placeholder={imageOnly ? "/images/players/avatar.png" : "/images/weapons/ak47.png"}
              value={image}
              onChange={setImage}
              preview={false}
              rounded={imageOnly}
            />
          </div>
        </Field>
      </form>
    </Modal>
  );
}
