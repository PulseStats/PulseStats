/**
 * "Only for" has "Leader", "Players needed" is at most 30: conditions on any info of a type, in the advanced search of
 * its entities. Each one is `key:op:value`, as the API takes it (`?info_filter=`), and all of them hold.
 *
 * What an info can be is offered from what its entities hold (`.../infos/{key}/choices`), so nobody has to know that the
 * maps say "VIP, Leader" to look for the ones a leader may nominate.
 */
import { useId } from "react";

import { serverPath } from "../api/client";
import type { InfoDefinition } from "../api/types";
import { useApi } from "../hooks/useApi";
import { IconPlus, IconTrash } from "./icons";

/** The most the API takes at once. */
const MAX_FILTERS = 8;

const TEXT_OPS = [
  ["has", "contains"],
  ["is", "is"],
  ["not", "is not"],
  ["lacks", "does not contain"],
  ["empty", "is empty"],
  ["filled", "is not empty"],
];
const NUMBER_OPS = [
  ["min", "is at least"],
  ["max", "is at most"],
  ["is", "is"],
  ["not", "is not"],
  ["empty", "is 0 or empty"],
  ["filled", "is not 0"],
];
const TIME_OPS = [
  ["min", "is after"],
  ["max", "is before"],
  ["empty", "is never"],
  ["filled", "is set"],
];
const BOOL_OPS = [["is", "is"]];
const ENTITY_OPS = [
  ["is", "is"],
  ["not", "is not"],
  ["empty", "is empty"],
  ["filled", "is not empty"],
];

interface Parsed {
  key: string;
  op: string;
  value: string;
}

export function parseInfoFilter(text: string): Parsed {
  const [key = "", op = "", ...rest] = text.split(":");
  return { key, op, value: rest.join(":") };
}

/** Whether it narrows anything: one whose value is still to be typed does not. */
export function isSetInfoFilter(text: string): boolean {
  const { op, value } = parseInfoFilter(text);
  return op === "empty" || op === "filled" || value.trim() !== "";
}

function opsOf(info: InfoDefinition | undefined): string[][] {
  if (info?.entity_type_code) return ENTITY_OPS;
  if (info?.type === "time") return TIME_OPS;
  if (info?.type === "bool") return BOOL_OPS;
  return info && ["int", "float", "duration"].includes(info.type) ? NUMBER_OPS : TEXT_OPS;
}

/** A unix time as a date field writes it, in the reader's own time, and back. A link may hold no date: an empty field. */
function toLocal(seconds: string): string {
  if (!seconds) return "";
  const date = new Date(Number(seconds) * 1000);
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return Number.isNaN(local.getTime()) ? "" : local.toISOString().slice(0, 16);
}
function fromLocal(text: string): string {
  const time = new Date(text).getTime();
  return Number.isNaN(time) ? "" : String(Math.floor(time / 1000));
}

export default function InfoFilters({
  serverRef,
  typeCode,
  infos,
  value,
  onChange,
}: {
  serverRef: string;
  typeCode: string;
  infos: InfoDefinition[];
  value: string[];
  onChange: (next: string[]) => void;
}) {
  if (infos.length === 0) return null;
  const start = (info: InfoDefinition) => `${info.info_key}:${opsOf(info)[0][0]}:${info.type === "bool" ? "true" : ""}`;
  return (
    <div className="field info-filters">
      <span className="field-label">Its infos</span>
      {value.map((text, index) => (
        <FilterRow
          key={index}
          serverRef={serverRef}
          typeCode={typeCode}
          infos={infos}
          filter={parseInfoFilter(text)}
          start={start}
          onChange={(next) => onChange(value.map((one, at) => (at === index ? next : one)))}
          onRemove={() => onChange(value.filter((_, at) => at !== index))}
        />
      ))}
      {value.length < MAX_FILTERS && (
        <button type="button" className="button ghost small" onClick={() => onChange([...value, start(infos[0])])}>
          <IconPlus /> {value.length === 0 ? "Filter by an info" : "And another one"}
        </button>
      )}
    </div>
  );
}

function FilterRow({
  serverRef,
  typeCode,
  infos,
  filter,
  start,
  onChange,
  onRemove,
}: {
  serverRef: string;
  typeCode: string;
  infos: InfoDefinition[];
  filter: Parsed;
  start: (info: InfoDefinition) => string;
  onChange: (next: string) => void;
  onRemove: () => void;
}) {
  const listId = useId();
  const info = infos.find((one) => one.info_key === filter.key);
  const ops = opsOf(info);
  const valueless = filter.op === "empty" || filter.op === "filled";
  const typed = info?.type === "string" || Boolean(info?.entity_type_code);
  const choices = useApi<{ items: { value: string; name: string | null; total: number }[] }>(
    typed && !valueless
      ? serverPath(serverRef, `/entity-types/${encodeURIComponent(typeCode)}/infos/${encodeURIComponent(filter.key)}/choices`)
      : null,
  );
  const set = (changes: Partial<Parsed>) => {
    const next = { ...filter, ...changes };
    onChange(`${next.key}:${next.op}:${next.value}`);
  };
  const label = info?.display_name ?? filter.key;
  return (
    <div className="info-filter">
      <select
        className="input"
        aria-label="Which info"
        value={filter.key}
        onChange={(event) => {
          const next = infos.find((one) => one.info_key === event.target.value);
          if (next) onChange(start(next));
        }}
      >
        {!info && <option value={filter.key}>{filter.key}</option>}
        {infos.map((one) => (
          <option key={one.info_key} value={one.info_key}>
            {one.display_name}
          </option>
        ))}
      </select>
      <select className="input" aria-label={`How ${label} compares`} value={filter.op} onChange={(event) => set({ op: event.target.value })}>
        {ops.map(([op, text]) => (
          <option key={op} value={op}>
            {text}
          </option>
        ))}
      </select>
      {valueless ? (
        <span />
      ) : info?.type === "bool" ? (
        <select className="input" aria-label={label} value={filter.value} onChange={(event) => set({ value: event.target.value })}>
          <option value="true">Yes</option>
          <option value="false">No</option>
        </select>
      ) : info?.type === "time" ? (
        <input
          className="input"
          type="datetime-local"
          aria-label={label}
          value={toLocal(filter.value)}
          onChange={(event) => set({ value: fromLocal(event.target.value) })}
        />
      ) : (
        <>
          <input
            className="input"
            type={typed ? "text" : "number"}
            step="any"
            aria-label={label}
            list={typed ? listId : undefined}
            placeholder={info?.type === "duration" ? "Seconds" : info?.entity_type_code ? "Name or target name" : "Value"}
            value={filter.value}
            onChange={(event) => set({ value: event.target.value })}
          />
          {typed && (
            <datalist id={listId}>
              {(choices.data?.items ?? []).map((one) => (
                <option key={one.value} value={one.value}>
                  {`${one.name && one.name !== one.value ? `${one.name} · ` : ""}${one.total.toLocaleString()}`}
                </option>
              ))}
            </datalist>
          )}
        </>
      )}
      <button type="button" className="button quiet small" aria-label={`Remove the filter on ${label}`} title="Remove" onClick={onRemove}>
        <IconTrash />
      </button>
    </div>
  );
}
