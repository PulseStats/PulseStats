/**
 * A player, found by name: what is typed searches the server's players (`GET .../players?search=`), and a pick
 * hands back their SteamID and name. The SteamID is what the API is given, never what anybody types.
 *
 * The stat changes' member filter (#500) was the first of these, narrowed to one group's players; comparing
 * players is the second, over the whole server, so the field lives here rather than twice. `exclude` leaves out
 * the players already picked, which a comparison needs: Alice against Alice is not a comparison.
 */
import { useState } from "react";

import { serverPath } from "../api/client";
import type { Page, PlayerRow } from "../api/types";
import { useApi, useDebounced } from "../hooks/useApi";

export default function PlayerPicker({
  serverRef,
  onPick,
  id,
  group,
  exclude = [],
  placeholder = "A player's name or SteamID",
  empty = "No player is called that.",
  label,
}: {
  serverRef: string;
  onPick: (target: string, name: string) => void;
  /** The input's id: its suggestions are `${id}-list`, so two pickers on one page do not share a list. */
  id: string;
  /** Only the members of this group of players (#319): the type of the group and its target name. */
  group?: { type: string; target: string };
  exclude?: string[];
  placeholder?: string;
  empty?: string;
  /** The accessible name, for a field with no <label> of its own (a <label htmlFor={id}> is better). */
  label?: string;
}) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const typed = useDebounced(text.trim());
  const found = useApi<Page<PlayerRow>>(open && typed ? serverPath(serverRef, "/players") : null, {
    search: typed,
    group_type: group?.type,
    group: group?.target,
    sort: "name",
    order: "asc",
    limit: 8,
  });
  const rows = (found.data?.items ?? []).filter((row) => !exclude.includes(row.target_name));
  const listId = `${id}-list`;
  return (
    <div className="picker">
      <input
        id={id}
        className="input"
        autoComplete="off"
        placeholder={placeholder}
        aria-label={label}
        value={text}
        role="combobox"
        aria-expanded={open && rows.length > 0}
        aria-controls={listId}
        onFocus={() => setOpen(true)}
        // after a pick's click has landed
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        onKeyDown={(event) => event.key === "Escape" && setOpen(false)}
        onChange={(event) => {
          setText(event.target.value);
          setOpen(true);
        }}
      />
      {open && typed && (
        <ul id={listId} className="picker-list" role="listbox">
          {found.loading && rows.length === 0 && <li className="muted">Searching…</li>}
          {!found.loading && rows.length === 0 && <li className="muted">{empty}</li>}
          {rows.map((row) => (
            <li key={row.target_name} role="option" aria-selected={false}>
              <button
                type="button"
                onClick={() => {
                  onPick(row.target_name, row.name);
                  setText("");
                  setOpen(false);
                }}
              >
                {row.name} <span className="muted mono">{row.target_name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
