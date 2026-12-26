# Player signatures

!!! abstract "In short"
    - **Signatures** are pictures of a player's stats (an SVG drawn by the web API) to paste on a forum or a clan page. A player's profile has a **Share these stats** card that gives the code to paste.


`GET /api/servers/{ref}/players/{target}/signature.svg` draws one player's stats as a picture, for a forum
signature or a clan page, and a **Share these stats** card on their profile hands over the HTML, BBCode and
Markdown to paste it.

| Parameter | |
|---|---|
| `?theme=pulse` | Which of the website's themes to draw it in: `pulse`, `aurora`, `dark`, `light`, `nebula`, `sandstone`, `armory`, `horizon`. Left out, the server's default. |
| `?stats=kills,@activity` | Which columns it shows and **in which order** — up to **sixteen**: stat keys, and the Players ranking's own `@activity`, `@playtime`, `@active_playtime`. The profile's card is a picker for it, and the number on a chosen column is its place. Empty means the server's default, else the columns a listing of players leads with, this server's ranked stat first. |
| `?bars=1` | Under each column that has one, the bar the Players ranking draws for it (a type's *Columns* bars, `data.ranking_bars`): yellow under its "high", red under its "low". Left out, the server's default. |
| `?activity=1`, `?activity_days=14` (left out, the server's default) | A bar per day under the stats: how long they played each day, scaled to **their own** busiest day, over 7 to 31 days. "Do they still play here" is what a signature on a clan page is really asked, and no column of totals answers it — a player with 400 hours who stopped in March looks exactly like one who is there every night. A session counts on the day it started, and the sitting somebody is in right now is not in it (its seconds are written when they disconnect). |
| `?favourites=1` / `0` | The player's favourites (their team, weapon, hit group, map: what the profile shows) with a picture each, beside the stats. The card is then 680 units wide and its stats a list, in two columns past six of them. Left out, the server's default: drawn. `0` is the narrow card with a tile per stat. |

**The server's default** is what a card draws for anything its link does not say: a manager (`definitions.manage`)
picks a theme, columns, bars, the chart and the favourites on any profile's share card and presses *Make this the server's default*
(`PUT /api/servers/{ref}/players/signature-defaults`, kept as the player type's `data.signature`). The share card
only puts into the link what the reader changed, so a card pasted without a choice of its own follows the default
when it changes. With nothing set, a card is dark, with the favourites and the
stats the profile's tiles lead with (`overview_tiles`), else the server's columns, no bars and no chart.

**The card is as tall as what it carries.** Without the favourites, four stats is one row and the 150 units every signature was drawn
at, so an older snippet keeps drawing the same picture; the fifth stat starts a second row of four
and the card grows by 52 units, the chart adds 50 more. Nothing is rescaled to fit — a figure is the same size
on a card with sixteen stats as on one with two, because the alternative is sixteen figures nobody can read.
Sixteen is where it stops: past that the thing being asked for is a profile page, which exists and is one
click away through the link around the image. The profile's own payload carries `signature.stats` (what the
card draws when nothing is picked) and `signature.max_stats`, so the panel's picker starts from the real
defaults — picking a fifth stat is "those four plus one" rather than a guess that silently replaces them.

An unknown key is **ignored rather than refused**, and a list with nothing usable in it falls back to the
default. That is deliberate for an endpoint whose job is to be an `<img>` in a page somebody else controls: a
pack that renames a stat would otherwise turn every signature pasted before the rename into a broken-image icon
in a forum nobody can go back and edit. A hidden stat is dropped the same way rather than named in an error,
since a 400 would confirm the key exists.

It is an image and nothing more — `<img src=".../signature.svg">` — which is what makes it embeddable at all,
and it is **live**: the next person to load that forum thread gets the stats as they are then, not as they were
the day it was pasted.

**SVG rather than PNG.** The daemon's dependencies deliberately stay small (mysql-connector, fastapi, uvicorn,
dotenv, geoip2) and rasterising would add Pillow to them for one endpoint; an SVG is text, so it costs nothing
to build and nothing to cache; and it stays sharp on a phone, which is where small type in a 480px bitmap
actually becomes unreadable.

That choice is also the constraint `pulsestats/api/web/signature.py` is shaped by. **An SVG loaded through
`<img>` is sealed** — the browser gives it no network and no script — so there is no web font and no stylesheet,
and the player's avatar is **embedded** rather than linked: `<image href="https://avatars.steamstatic.com/…">`
draws nothing in a sealed document, so `pulsestats/api/web/avatar_data.py` turns the stored picture into a
`data:` URI and the bytes become part of the file. A path is read from under `WebAPI.ImagesPath`; an **https**
URL is fetched once and cached for an hour. A player with no picture, or one that could not be read, keeps the
initials on a tinted disc — the same fallback the panel's `Thumb` draws, down to the hue arithmetic.

`data.image` is a free-text field an operator can type anything into, and this is the one place the daemon
reads it as an *address*, so: **https only** (`http://169.254.169.254/…` is a cloud metadata endpoint, and
fetching it would mean base64-ing the answer into a public SVG), to a **public address** (a name that resolves
to a loopback, private or link-local address is refused before anything is sent, and a redirect is followed only
to another https URL, checked the same way), the response has to **be** an image (an `image/*` content type
*and* a recognised magic number), a 256 KB cap, six seconds for the whole fetch, and a path that resolves outside
the images folder is refused. Every failure falls back to the initials rather than to an error.

Every value that reaches the markup is escaped: a player types their own name in-game, and a name containing
`</text><script>` has to come out as characters.

It carries only what the public profile carries — the name, the main stats, the rank and the playtime. Never an
IP, never a hidden stat, and a player with `hide_profile` is a 404 here exactly as they are on their profile:
the one place a privacy flag must not leak is the one that renders on a page you do not control. `hide_rank`
draws no position rather than "unranked". `Cache-Control` is a minute, because a signature in a busy thread is
fetched by every reader who scrolls past it.
