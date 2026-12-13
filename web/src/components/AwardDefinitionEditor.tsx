/**
 * The award definitions themselves: what a closing period ranks its entities by, and how many it names.
 *
 * The trophy wall answers "who holds this" and shows nothing for an award the daemon cannot resolve. This is
 * the other question — "why is that award not firing" — so the unusable ones are exactly what it leads with.
 * An award naming a stat no plugin has registered is the normal state of a freshly installed pack, and the
 * daemon resolves them again on every registration, so `problem` is a note to read rather than a failure.
 *
 * The value is an expression over the period's own counters — what each entity *gained* while the period was
 * open, by stat key. One line of it is `value_expression`; the full `value_config` is the same if/elif/else
 * shape a stat rule takes, with `variables` evaluated in order before the value, and it is edited as JSON for
 * the same reason a stat's rules are.
 */
import { useMemo, useState } from "react";

import { api, serverPath } from "../api/client";
import type { AwardDefinition, EntityTypeDetail, PeriodKind } from "../api/types";
import { useApi } from "../hooks/useApi";
import { ImageInput } from "./ImageInput";
import JsonEditor from "./JsonEditor";
import { AwardMark } from "./Awards";
import {
  Badge,
  Can,
  Card,
  Field,
  Modal,
  Table,
  errorText,
  formatValue,
  useConfirm,
  useToast,
} from "./ui";

import { SearchPicker, statOptions } from "./SearchPicker";
const EMPTY: AwardDefinition = {
  period_kind: "",
  award_key: "",
  display_name: "",
  description: null,
  entity_type: "player",
  value_expression: "",
  value_config: null,
  image: null,
  sort_order: "desc",
  min_value: 1,
  top_n: 1,
  scope_target: "",
  is_active: true,
};

export default function AwardDefinitionEditor({
  serverRef,
  items,
  kinds,
  entityTypes,
  onChanged,
}: {
  serverRef: string;
  items: AwardDefinition[];
  kinds: PeriodKind[];
  /** The codes an award may rank, so the form offers what this server has instead of a free-text field. */
  entityTypes: string[];
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState<{ award: AwardDefinition; isNew: boolean } | null>(null);
  const [confirmDialog, confirm] = useConfirm();
  const toast = useToast();

  // the ones that are not firing first: that is what somebody opens this page to find
  const sorted = useMemo(
    () => [...items].sort((left, right) => Number(left.usable ?? true) - Number(right.usable ?? true)),
    [items],
  );
  const broken = sorted.filter((award) => award.usable === false).length;

  async function remove(award: AwardDefinition) {
    const ok = await confirm({
      title: `Delete ${award.display_name}?`,
      body: "No period gives it again. The awards it has already given stay: who won what is history.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.delete(
        serverPath(
          serverRef,
          `/award-definitions/${encodeURIComponent(award.period_kind)}/${encodeURIComponent(award.award_key)}`,
        ),
        { scope_target: award.scope_target || "" },
      );
      toast.success(`${award.display_name} deleted`);
      onChanged();
    } catch (caught) {
      toast.failure("Not deleted", errorText(caught));
    }
  }

  return (
    <>
      {confirmDialog}
      <Card
        title="What the periods give out"
        action={
          <div className="row end">
            {broken > 0 && <Badge tone="warn">{broken} not firing</Badge>}
            <Can permission="definitions.manage">
              <button
                type="button"
                className="button small"
                onClick={() =>
                  setEditing({
                    award: { ...EMPTY, period_kind: kinds[0]?.kind ?? "", entity_type: entityTypes[0] ?? "player" },
                    isNew: true,
                  })
                }
              >
                Add an award
              </button>
            </Can>
          </div>
        }
        bodyClassName="flush"
      >
        <Table
          align={[undefined, undefined, undefined, "right", "right", undefined]}
          head={["Award", "Given by", "Ranks by", "Top", "At least", ""]}
          empty={sorted.length === 0}
        >
          {sorted.map((award) => (
            <tr key={`${award.period_kind}.${award.award_key}.${award.scope_target || ""}`}>
              <td>
                <span className="cell-main">
                  <AwardMark src={award.image ?? null} name={award.display_name} size="sm" />
                  <strong>{award.display_name}</strong>
                  <code className="muted">{award.award_key}</code>
                  {!award.is_active && <Badge tone="warn">inactive</Badge>}
                  {award.usable === false && <Badge tone="warn">not firing</Badge>}
                </span>
                {award.problem && <div className="muted">{award.problem}</div>}
              </td>
              <td>
                <span>
                  each <strong>{kinds.find((kind) => kind.kind === award.period_kind)?.display_name ?? award.period_kind}</strong>
                  {award.scope_target && <span className="muted"> · only on {award.scope_target}</span>}
                </span>
              </td>
              <td>
                <code className="truncate">
                  {award.value_expression ?? JSON.stringify(award.value_config?.value ?? award.value_config)}
                </code>
                <div className="muted">
                  {award.entity_type} · {award.sort_order === "asc" ? "lowest wins" : "highest wins"}
                </div>
              </td>
              <td className="numeric">{award.top_n}</td>
              <td className="numeric">{formatValue(award.min_value)}</td>
              <td>
                <Can permission="definitions.manage">
                  <div className="row end">
                    <button
                      type="button"
                      className="button ghost small"
                      onClick={() => setEditing({ award, isNew: false })}
                    >
                      Edit
                    </button>
                    <button type="button" className="button ghost small danger" onClick={() => remove(award)}>
                      Delete
                    </button>
                  </div>
                </Can>
              </td>
            </tr>
          ))}
        </Table>
      </Card>

      {editing && (
        <AwardDefinitionDialog
          serverRef={serverRef}
          award={editing.award}
          isNew={editing.isNew}
          kinds={kinds}
          entityTypes={entityTypes}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            onChanged();
          }}
        />
      )}
    </>
  );
}

function AwardDefinitionDialog({
  serverRef,
  award,
  isNew,
  kinds,
  entityTypes,
  onClose,
  onSaved,
}: {
  serverRef: string;
  award: AwardDefinition;
  isNew: boolean;
  kinds: PeriodKind[];
  entityTypes: string[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [periodKind, setPeriodKind] = useState(award.period_kind);
  const [awardKey, setAwardKey] = useState(award.award_key);
  const [displayName, setDisplayName] = useState(award.display_name);
  const [description, setDescription] = useState(award.description ?? "");
  const [entityType, setEntityType] = useState(award.entity_type);
  // one line or the whole config: exactly one is sent, so the form picks which rather than sending both
  const [advanced, setAdvanced] = useState(award.value_config != null);
  const [expression, setExpression] = useState(award.value_expression ?? "");
  const [config, setConfig] = useState<unknown>(award.value_config ?? { value: award.value_expression || "kills" });
  const [image, setImage] = useState(award.image ?? "");
  const [sortOrder, setSortOrder] = useState(award.sort_order);
  const [minValue, setMinValue] = useState(String(award.min_value));
  const [topN, setTopN] = useState(String(award.top_n));
  const [scopeTarget, setScopeTarget] = useState(award.scope_target || "");
  const [isActive, setIsActive] = useState(award.is_active);
  // the stats of the type it ranks, to insert into "By" by searching their names instead of remembering keys
  const rankedType = useApi<EntityTypeDetail>(
    entityType ? serverPath(serverRef, `/entity-types/${encodeURIComponent(entityType)}`) : null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const body = {
      period_kind: periodKind,
      award_key: awardKey,
      display_name: displayName,
      description: description || null,
      entity_type: entityType,
      value_expression: advanced ? null : expression,
      value_config: advanced ? config : null,
      image: image || null,
      sort_order: sortOrder,
      min_value: Number(minValue),
      top_n: Number(topN),
      scope_target: scopeTarget,
      is_active: isActive,
    };
    try {
      const saved = isNew
        ? await api.post<AwardDefinition>(serverPath(serverRef, "/award-definitions"), body)
        : await api.put<AwardDefinition>(
            serverPath(
              serverRef,
              `/award-definitions/${encodeURIComponent(award.period_kind)}/${encodeURIComponent(award.award_key)}`,
            ),
            body,
            { scope_target: award.scope_target || "" },
          );
      // saved, but the daemon may not be able to resolve it yet: say so instead of a bare success
      if (saved.usable === false) toast.info(`${displayName} saved, but not firing`, saved.problem ?? undefined);
      else toast.success(`${displayName} saved`);
      onSaved();
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  }

  const identityFixed = !isNew;
  return (
    <Modal
      open
      onClose={onClose}
      wide
      title={isNew ? "Add an award" : `Edit ${award.display_name}`}
      footer={
        <div className="row end">
          <button type="button" className="button ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button type="submit" form="award-definition-form" className="button" disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </button>
        </div>
      }
    >
      <form id="award-definition-form" onSubmit={submit} className="stack">
        {error && (
          <div className="notice danger" role="alert">
            {error}
          </div>
        )}

        <Field
          label="Given by"
          htmlFor="award-kind"
          hint={
            identityFixed
              ? "An award's period, key and scope are its identity: to move it, add the new one and delete this."
              : "Every period of this kind gives it when it closes."
          }
        >
          <select
            id="award-kind"
            className="input"
            required
            disabled={identityFixed}
            value={periodKind}
            onChange={(event) => setPeriodKind(event.target.value)}
          >
            {kinds.map((kind) => (
              <option key={kind.kind} value={kind.kind}>
                {kind.display_name}
              </option>
            ))}
          </select>
        </Field>

        <Field label="Key" htmlFor="award-definition-key" hint="Its identity: best_killer, player_of_the_day.">
          <input
            id="award-definition-key"
            className="input mono"
            required
            readOnly={identityFixed}
            maxLength={64}
            pattern="[A-Za-z][A-Za-z0-9_]*"
            placeholder="best_killer"
            value={awardKey}
            onChange={(event) => setAwardKey(event.target.value)}
          />
        </Field>

        <Field label="Name" htmlFor="award-definition-name">
          <input
            id="award-definition-name"
            className="input"
            required
            maxLength={128}
            placeholder="Best killer"
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
          />
        </Field>

        <Field label="Description" htmlFor="award-definition-description" hint="What somebody has to do to win it.">
          <input
            id="award-definition-description"
            className="input"
            maxLength={256}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
        </Field>

        <Field label="Ranks" htmlFor="award-definition-type" hint="What it is an award for: players, maps, weapons…">
          <select
            id="award-definition-type"
            className="input"
            required
            value={entityType}
            onChange={(event) => setEntityType(event.target.value)}
          >
            {entityTypes.map((code) => (
              <option key={code} value={code}>
                {code}
              </option>
            ))}
          </select>
        </Field>

        <Field
          label="By"
          htmlFor="award-definition-value"
          hint="An expression over what each entity GAINED during the period, by stat key — not its all-time value. A stat it cannot read is reported and the award simply does not fire."
        >
          {advanced ? (
            <JsonEditor
              value={config}
              onChange={setConfig}
              label="value_config"
              title='{"value": …, "variables": {…}} — the same if/elif/else shape a stat rule takes'
              validate={(value) =>
                value && typeof value === "object" && !Array.isArray(value) && "value" in value
                  ? null
                  : 'value_config needs a "value"'
              }
            />
          ) : (
            <div className="row nowrap" style={{ alignItems: "stretch" }}>
              <input
                id="award-definition-value"
                className="input mono"
                required
                maxLength={512}
                placeholder="kills + headshots"
                value={expression}
                onChange={(event) => setExpression(event.target.value)}
              />
              <SearchPicker
                className="search-picker-insert"
                ariaLabel="Insert a stat into By"
                value=""
                placeholder="Insert a stat…"
                onChange={(key) =>
                  key && setExpression((current) => (current.trim() ? `${current.trimEnd()} + ${key}` : key))
                }
                options={statOptions(rankedType.data?.stats ?? [])}
              />
            </div>
          )}
        </Field>

        <Field
          label="Use the full configuration"
          htmlFor="award-definition-advanced"
          hint="For variables and conditions — an award only given to somebody who played ten rounds, say. One line is enough for most."
        >
          <input
            id="award-definition-advanced"
            type="checkbox"
            checked={advanced}
            onChange={(event) => {
              const next = event.target.checked;
              // carry the one across rather than making somebody retype it
              if (next) setConfig({ value: expression || "kills" });
              else {
                const value = (config as { value?: unknown } | null)?.value;
                setExpression(typeof value === "string" ? value : expression);
              }
              setAdvanced(next);
            }}
          />
        </Field>

        <div className="grid two">
          <Field label="Winner is the" htmlFor="award-definition-order">
            <select
              id="award-definition-order"
              className="input"
              value={sortOrder}
              onChange={(event) => setSortOrder(event.target.value as "asc" | "desc")}
            >
              <option value="desc">highest value</option>
              <option value="asc">lowest value</option>
            </select>
          </Field>

          <Field label="Ranks named" htmlFor="award-definition-top" hint="1 is a winner; 3 is a podium.">
            <input
              id="award-definition-top"
              className="input"
              type="number"
              required
              min={1}
              max={64}
              value={topN}
              onChange={(event) => setTopN(event.target.value)}
            />
          </Field>
        </div>

        <Field
          label="At least"
          htmlFor="award-definition-min"
          hint="Below this nobody wins it, which is what keeps 'best killer' from going to somebody with one kill on an empty map."
        >
          <input
            id="award-definition-min"
            className="input"
            type="number"
            step="any"
            required
            value={minValue}
            onChange={(event) => setMinValue(event.target.value)}
          />
        </Field>

        <Field
          label="Only on"
          htmlFor="award-definition-scope"
          hint="Empty applies it to every period of the kind. A target name — a map — gives that scope its own version, replacing the general one there. That is how a map gets awards of its own."
        >
          <input
            id="award-definition-scope"
            className="input mono"
            readOnly={identityFixed}
            maxLength={128}
            placeholder="ze_mako_reactor"
            value={scopeTarget}
            onChange={(event) => setScopeTarget(event.target.value)}
          />
        </Field>

        <Field
          label="Picture"
          htmlFor="award-definition-image"
          hint="The trophy on the wall and on a winner's profile. Upload one, or paste a path; the daemon stores the text only."
        >
          <ImageInput
            id="award-definition-image"
            placeholder="/images/awards/best-killer.png"
            value={image}
            onChange={setImage}
            previewName={displayName || awardKey}
          />
        </Field>

        <Field
          label="Active"
          htmlFor="award-definition-active"
          hint="An inactive award is not given out and keeps the ones it has given."
        >
          <input
            id="award-definition-active"
            type="checkbox"
            checked={isActive}
            onChange={(event) => setIsActive(event.target.checked)}
          />
        </Field>
      </form>
    </Modal>
  );
}
