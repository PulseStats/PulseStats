/**
 * A player, found by name: what is typed searches the server's players (`GET .../players?search=`), and a pick
 * hands back their SteamID and name. The SteamID is what the API is given, never what anybody types.
 *
 * The stat changes' member filter (#500) was the first of these, narrowed to one group's players; comparing
 * players is the second, over the whole server, so the field lives here rather than twice. `exclude` leaves out
 * the players already picked, which a comparison needs: Alice against Alice is not a comparison.
 *
 * The focus stays in the field: the arrows move through the list, Enter picks, Escape closes it.
 */
import { useEffect, useState, type KeyboardEvent } from "react";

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
  const [active, setActive] = useState(0);
  useEffect(() => setActive(0), [found.data]);
  const listed = open && typed !== "" && rows.length > 0;
  const chosen = Math.min(active, rows.length - 1);

  function pick(row: PlayerRow) {
    onPick(row.target_name, row.name);
    setText("");
    setOpen(false);
  }

  function onKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape" && open && typed) {
      // the list's own: a dialog it is in must not close with it
      event.stopPropagation();
      setOpen(false);
    } else if (listed && event.key === "ArrowDown") {
      event.preventDefault();
      setActive(Math.min(rows.length - 1, chosen + 1));
    } else if (listed && event.key === "ArrowUp") {
      event.preventDefault();
      setActive(Math.max(0, chosen - 1));
    } else if (listed && event.key === "Enter") {
      event.preventDefault();
      pick(rows[chosen]);
    }
  }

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
        aria-expanded={listed}
        aria-controls={listId}
        aria-activedescendant={listed ? `${listId}-${chosen}` : undefined}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKey}
        onChange={(event) => {
          setText(event.target.value);
          setOpen(true);
        }}
      />
      {open && typed && (
        // a press on the list leaves the focus in the field, whose blur closes the list
        <ul id={listId} className="picker-list" role="listbox" onMouseDown={(event) => event.preventDefault()}>
          {found.loading && rows.length === 0 && <li className="muted">Searching…</li>}
          {!found.loading && rows.length === 0 && <li className="muted">{empty}</li>}
          {rows.map((row, index) => (
            <li key={row.target_name} id={`${listId}-${index}`} role="option" aria-selected={index === chosen}>
              <button type="button" tabIndex={-1} onClick={() => pick(row)}>
                {row.name} <span className="muted mono">{row.target_name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
