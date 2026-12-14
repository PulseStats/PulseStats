/**
 * "Which period": its kind (a map, a day, a week), then a search - every place a search can be narrowed to a time
 * spent in one (a log's messages, the stat changes, the awards).
 *
 * A map period is one time a map was played, and "on ze_mako" is what somebody means far more often than "the
 * third time ze_mako was played on Tuesday". So a kind whose periods are about something (a map) offers its names
 * first - `map:ze_mako`, every map period on ze_mako - and then the recent periods themselves, each by its name
 * and when it started; a kind about nothing (a day, a week) offers its periods. Both are searched by typing.
 *
 * The value is what the API takes as `?period=`: a period's id, or `<kind>:<name>`.
 */
import { useEffect, useState } from "react";

import { serverPath } from "../api/client";
import type { Period } from "../api/types";
import { useApi } from "../hooks/useApi";
import { SearchPicker, type PickOption } from "./SearchPicker";
import { formatDate } from "./ui";

interface Kind {
  kind: string;
  display_name: string;
  scope_role?: string | null;
}

interface Scope {
  target_name: string;
  periods: number;
  last_started_at: string | null;
}

/** The kind a value names: "map" of "map:ze_mako"; nothing for a period's id. */
export function periodFilterKind(value: string): string {
  return /^\d+$/.test(value) ? "" : value.split(":")[0];
}

export default function PeriodFilter({
  serverRef,
  value,
  onChange,
  since,
  until,
  id,
  currentLabel,
  kind: controlledKind,
  onKindChange,
}: {
  serverRef: string;
  value: string;
  onChange: (value: string) => void;
  /** the recent periods offered are those of this time, when the search has one */
  since?: string;
  until?: string;
  id?: string;
  /** what a period id chosen elsewhere (a link) is called, when it is not one of the recent ones */
  currentLabel?: string;
  /** the kind, when it is a filter of its own (the awards: "only what maps gave") */
  kind?: string;
  onKindChange?: (kind: string) => void;
}) {
  const [ownKind, setOwnKind] = useState(periodFilterKind(value));
  const kind = controlledKind ?? ownKind;
  const setKind = (next: string) => (onKindChange ? onKindChange(next) : setOwnKind(next));
  const named = periodFilterKind(value);
  useEffect(() => {
    if (named && controlledKind === undefined) setOwnKind(named);
  }, [named, controlledKind]);
  const kinds = useApi<{ kinds: Kind[] }>(serverPath(serverRef, "/periods"), { limit: 1 });
  const chosen = (kinds.data?.kinds ?? []).find((entry) => entry.kind === kind);
  const scopes = useApi<{ items: Scope[] }>(
    chosen?.scope_role ? serverPath(serverRef, "/periods/scopes") : null,
    { kind },
  );
  const recent = useApi<{ items: Period[] }>(
    kind ? serverPath(serverRef, "/periods") : null,
    { kind, since, until, limit: 100 },
  );
  if (kinds.error) return <span className="muted">You may not see the periods.</span>;

  const kindName = chosen?.display_name ?? kind;
  const options: PickOption[] = [
    ...(scopes.data?.items ?? []).map((scope) => ({
      value: `${kind}:${scope.target_name}`,
      label: scope.target_name,
      key: "",
      group: `Every ${kindName.toLowerCase()} on…`,
      note: `${scope.periods.toLocaleString()}×`,
    })),
    ...(recent.data?.items ?? []).map((period) => ({
      value: String(period.id),
      label: [period.scope_target_name, formatDate(period.started_at)].filter(Boolean).join(" · "),
      key: "",
      group: chosen?.scope_role ? "One time it was played" : `One ${kindName.toLowerCase()}`,
      note: period.is_open ? "now" : undefined,
    })),
  ];
  if (value && !options.some((option) => option.value === value)) {
    options.unshift({ value, label: currentLabel ?? (value.includes(":") ? value.split(":").slice(1).join(":") : `#${value}`), key: "" });
  }

  return (
    <div className="period-filter">
      <select
        id={id}
        className="input"
        aria-label="Period kind"
        value={kind}
        onChange={(event) => {
          setKind(event.target.value);
          if (value && !onKindChange) onChange("");
        }}
      >
        <option value="">{value && !named ? "The one chosen" : "Any time"}</option>
        {(kinds.data?.kinds ?? []).map((entry) => (
          <option key={entry.kind} value={entry.kind}>
            {entry.display_name}
          </option>
        ))}
      </select>
      {(kind || value) && (
        <SearchPicker
          ariaLabel="Which one"
          options={options}
          value={value}
          onChange={onChange}
          emptyLabel={kind ? `Any ${kindName.toLowerCase()}` : "Any"}
          searchPlaceholder={chosen?.scope_role ? `A ${chosen.scope_role} or a date…` : "A date…"}
        />
      )}
    </div>
  );
}
