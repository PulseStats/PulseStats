/**
 * The search box for a player on every server at once (GET /api/players/search), in the sidebar and in the
 * header of a theme laid out across the top. A community with several servers - or several games - used to
 * have one Players page per server and no way to ask "where does this person play"; typing here and pressing
 * Enter opens the results page (/search?q=), which lists each person once with a chip per server.
 *
 * It is a form and not a live dropdown on purpose: the results page is a link that can be sent, it has the game
 * and server filters, and a request per keystroke from every page of the site is not worth what it saves.
 */
import { useEffect, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { IconSearch } from "./icons";

export default function GlobalSearch({ className = "", placeholder = "Find a player" }: {
  className?: string;
  placeholder?: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const [text, setText] = useState("");
  // the box is a way IN to the results page: once there, the page's own search box is the one to use
  useEffect(() => {
    if (location.pathname !== "/search") setText("");
  }, [location.pathname]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const query = text.trim();
    navigate(query ? `/search?q=${encodeURIComponent(query)}` : "/search");
  };

  return (
    <form className={`search global-search ${className}`} role="search" onSubmit={submit}>
      <IconSearch />
      <input
        className="input"
        type="search"
        aria-label="Find a player on every server (a name or a SteamID)"
        placeholder={placeholder}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
    </form>
  );
}
