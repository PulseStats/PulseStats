# PulseStats panel (`web/`)

The website and admin panel of PulseStats: React 19 + TypeScript + Vite, talking to the daemon's web API
(`pulsestats/api/web/`, served by the daemon itself on `WebAPI.port`, 5000 by default).

No UI framework, no state library, no CSS framework — the panel is tables, cards and forms over one JSON API, and
every dependency would have been more code than the app. What it does have:

| | |
|---|---|
| `src/api/client.ts` | the only place that calls `fetch`; turns an error response into an `ApiError` with the API's own message, sends `X-Requested-With`, and signals a 401 |
| `src/api/types.ts` | the response shapes (not exhaustive on purpose: an unknown new field must never break a page) |
| `src/auth/AuthContext.tsx` | who is signed in and `can("servers.manage")` — asked by every component; notices a session that ended |
| `src/hooks/useApi.ts` | `useApi()` (GET with loading/error/reload, optional polling, aborted when the page moves on), `useDebounced`, `useStored` |
| `src/components/ui.tsx` | `<Can>`, `<Card>`, `<Tile>`, `<Table>`, `<Pager>`, `<Modal>` / `useConfirm()`, `<SearchInput>` / `<AdvancedSearch>`, `<Field>` / `<SwitchRow>`, `<Tabs>`, `<Thumb>` / `<Banner>`, `useToast()`, badges and the value/date formatting |
| `src/components/icons.tsx` | the icons, as inline SVG: twenty line icons that inherit `currentColor` and the font size of whatever they sit in, instead of an icon package |
| `src/components/Layout.tsx` | the sidebar (a drawer on phones): the servers of the game being browsed, permission-filtered navigation, the theme picker, and its fold into a rail of icons (`data-sidebar`, the visitor's choice) |
| `src/components/Masthead.tsx` | the same navigation as a header across the top, for a theme laid out that way (`layout: "top"`, Horizon): menus, the server's pages as tabs, the account menu |
| `src/site/themes.ts` | the themes (id, name, light or dark, layout) and which one a page is shown in: forced, the visitor's choice, the site's default (`DEFAULT_THEME`, Armory) |
| `src/components/RuleBuilder.tsx` | the rule editor: the form half of a stat's or an info's `value_config` |
| `src/components/JsonEditor.tsx` | a textarea that edits one JSON object, with its parse error under it |
| `src/components/SchemaForms.tsx` | the dialogs that write a schema: entity type, stat, info, entity, event type |
| `src/components/AdminForms.tsx` | the dialogs that add or edit a game and a server (and show a new server's token once) |
| `src/pages/` | one file per page, each mapped to a URL in `src/App.tsx` |

## Run it

```bash
cd web
npm install
npm run dev          # http://localhost:5173
```

`npm run dev` proxies `/api` to `http://127.0.0.1:5000` (the daemon's web API), so the browser sees a single
origin and the session cookie works with no CORS setup. Point it elsewhere with `PULSESTATS_API_URL` in
`web/.env` (see `.env.example`).

Then start the daemon (`python -m pulsestats` in the repository root) and sign in. The first administrator is
created on the daemon's first start: its username is `WebAPI.BootstrapAdminUsername` (default `admin`) and its
password comes from `PULSESTATS_WEB_ADMIN_PASSWORD`, or is generated and written to `updates/admin-password.txt`
(readable by the daemon's user only; the log says where, never the password itself):

```
Panel: administrator 'admin' created with a generated password, written to /…/updates/admin-password.txt (…)
```

Other scripts:

```bash
npm run build        # type-check and bundle into web/dist/
npm run preview      # serve the built bundle locally
npm run typecheck    # tsc --noEmit
npm test             # the unit tests (web/tests)
```

## Deploy it

**With Docker.** The root `Dockerfile` builds the panel and the daemon serves it itself (`WebAPI.PanelPath`), on
the same port as the API: `./install.sh` at the root sets up that image with MySQL, see the
[installation docs](https://pulsestats.github.io/PulseStats-docs/install/docker/). `web/Dockerfile` is the panel alone behind Caddy, forwarding `/api/` to
the daemon named by `PULSESTATS_API` (`host:port`, default `daemon:5000`), for a setup that keeps them apart. It
runs as `nobody` on `:8080`, and believes `X-Forwarded-For` only from the proxies in
`PULSESTATS_WEB_TRUSTED_PROXIES` (space separated, e.g. `172.17.0.1`; none by default).

**From the daemon, without Docker.** `npm run build`, then set `WebAPI.PanelPath` to `web/dist` (or
`PULSESTATS__WebAPI__PanelPath=web/dist` in the environment) and restart: the daemon serves the panel on
`WebAPI.port`, with no other web server. The build writes a `.br` and a `.gz` next to every bundle, which the daemon
sends to the browsers that take them.

Otherwise `npm run build` produces static files in `web/dist/`. Two sane setups:

**One origin (recommended).** Serve `dist/` and forward `/api` to the daemon from the same host name, e.g. nginx:

```nginx
server {
    server_name stats.example.com;

    location /api/ {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header X-Forwarded-For $remote_addr;   # the real client IP (never append to what the client sent)
        proxy_set_header Host $host;
    }

    location / {
        root /srv/pulsestats/web/dist;
        try_files $uri /index.html;        # the panel is a single-page app: unknown paths go to index.html
    }
}
```

Nothing else to configure: the cookie is first-party, and `WebAPI.CORSOrigins` is not involved.

**Two origins, same site.** Build with `VITE_API_BASE=https://api.example.com`, add the panel's origin to
`WebAPI.CORSOrigins`, and set `WebAPI.SessionCookieSecure` to `true`. Keep `WebAPI.host` on `127.0.0.1` and put a
TLS proxy in front; the API is HTTP only by design.

This only works when the panel and the API are on the **same site** (the same registrable domain, e.g.
`stats.example.com` and `api.example.com`): the session cookie is `SameSite=Lax`, and a browser never attaches a
Lax cookie to a `fetch` from another site. A panel on `example.net` talking to an API on `example.com` signs in
and then looks signed out on every request. For that, use the one-origin setup above.

Every request also carries `X-Requested-With: PulseStats` (the API requires it on writes, as CSRF protection), so
with two origins the browser sends a CORS preflight first: `WebAPI.CORSOrigins` must list the panel's origin.

## How the pages are organised

```
/                                   dashboard: every server, live, in one request (/api/overview)
/games                              games and their servers (redirects when there is only one of each)
/servers/:ref                       a server: online players, what it tracks, running periods, totals
/servers/:ref/players               players, ranked by the server's own stat + /:targetName for a profile
                                    (a profile has its own tabs: ?tab=stats|sessions|awards|identity)
/servers/:ref/types                 every entity type: players, maps, weapons, teams, countries…
/servers/:ref/types/:code           one type: ranking, all entities, the definitions editor, its JSON
/servers/:ref/types/:code/:target   one entity: every stat and info, its name and image, editable with entities.manage
/servers/:ref/periods[/:id]         periods and their counters/awards (open ones are live)
/servers/:ref/awards                every award the server gave
/servers/:ref/events                event types (the schema: definitions.manage) and the raw log (events.view)
/servers/:ref/schedules             maintenance schedules
/servers/:ref/config                per-server configuration, and the game-server token (needs servers.manage)
/website                            what the public site looks like: name, theme, accent, dashboard notice
/settings /users /roles /audit      the panel's administration
/login                              sign in (`?next=/servers/css1` comes back there afterwards)
```

`:ref` is a server's `short_name` or its id — the API accepts both, so `/servers/css1` and `/servers/3` are the
same page. Every page is a real URL: a leaderboard or a player profile can be bookmarked and shared.

Every route also carries the permission it needs (`RequirePermission` in `src/App.tsx`). The sidebar already
leaves out what a role may not use, but a link is not a lock: without the guard, typing `/servers/css1/config`
mounted the configuration editor and only replaced it once the API answered 403, which reads as "I can see the
server's settings". The API's own check is still the one that matters — this is about not showing somebody a
page that was never theirs.

Some of what is on a page is behind a permission for the same reason the page is: it is about the daemon rather
than about the game (#224). A visitor is not shown how big the entity cache is, which events move a stat, what
a server's events are called, whether a type is kept in memory, or a player's SteamID in the three spellings
that exist to be pasted into a config. The README at the root lists them with the permission each one needs.

## Editing a schema

With `definitions.manage`, the panel is a schema editor: entity types, stat and info definitions with their rules,
and event types. Three decisions shaped it, and they are worth knowing before changing `RuleBuilder.tsx`:

1. **The object is the state; the form is a view of it.** Every control edits `value_config` immutably and hands
   the whole object up, so the Form and JSON views cannot disagree, and a key the form does not know about (one
   added to the daemon tomorrow) is carried through untouched instead of dropped on the next save.
2. **What the form cannot express, it does not touch.** `isSimpleBlock()` decides whether one event's rule fits the
   form — a single block, flat `if`/`elif`/`else` branches, no `{variable, value}` wrapper. Anything else is shown
   as read-only JSON for that event with the JSON tab one click away: rendering an approximation and then saving
   the approximation would silently rewrite somebody's rule.
3. **The server validates, not the form.** `POST .../rule-check` compiles the config through the real
   `ValueResolver` and answers valid/why-not without saving. The form prevents typos; re-implementing the
   validator here would mean two definitions of what a rule may say, and the panel's would lag.

What every field may name comes from one request, `GET .../rule-reference`: the events of *this* server with their
roles and payload fields, the entity types with their stats and infos, the config keys, the operations, the
functions an expression may call, the colour tags a message may use. So the suggestions under an expression are
the ones that actually resolve on this server — and a rule naming an event the server does not have yet is kept
and reported, not refused (a pack is often loaded before the plugin that pushes its events).

Keys are never editable. A stat's values, an info's values and an event's logged events are stored against its id
and found by its key, so renaming one would orphan them: the API refuses it, and the field is read-only rather
than offering something that will fail. Deleting a stat does delete its values — the dialog says so in those words.

## Searching

Every listing has a search box, and most have an `<AdvancedSearch>` disclosure next to it with the filters that
page can offer. Two rules:

* **A filter is a query, never a filter applied to the page after it arrived.** Otherwise the pager still offers
  pages the filter removed, and anything past the first page is invisible to it. Each filter here maps to a
  parameter the API narrows with SQL, so `total` follows.
* **A closed panel is not a hidden filter.** `<AdvancedSearch activeCount={n}>` shows how many are set, because a
  filter you forgot you set is the one that makes a page look empty.

A date field gives a local moment; convert it with `new Date(value).toISOString()` before sending, since the API
takes an instant and the daemon stores UTC.

## Images

A game, a server, an entity type and an entity can each carry a picture, and the daemon only stores the text —
there is no upload. `<Thumb>` renders one with a fallback that matters more than the image: most entities will
never have one, so "no image" has to look deliberate rather than broken. It shows the first letters on a tint
derived from the name, and a URL that fails to load falls back to the same thing, so an image that moved does not
leave a broken-image glyph in every row of a table.

A picture nobody here chose has to behave anyway, so both components pin what they can:

* `<Thumb>` is a square of a fixed size with **every** dimension pinned — `inline-size`, `min-inline-size` and
  `max-inline-size` together, plus `aspect-ratio` — because a flex or grid child with only `width` set can still
  be stretched by its container, which is how one very wide logo used to take a whole table row with it. Its
  image is `object-fit: contain` by default, so a logo far wider than it is tall is letterboxed and stays
  recognisable instead of being cropped to its middle; `fit="cover"` is for a photo-like image with no edges
  worth keeping.
* **A stored path is resolved from the site root.** People write `images/servers/css1.png`, and a browser
  resolves that against the *page*: the same value loaded on `/` and `/games` and 404'd on `/servers/css1`,
  where it became `/servers/images/servers/css1.png`. `imageSource()` prefixes the `/`; an absolute URL, a
  protocol-relative one and a `data:` URI are left alone.
* A picture is editable wherever one is shown: `<EntityMediaDialog>` sets an entity's name and image, and with
  `imageOnly` (a player's About tab) only the picture — a player's name is their in-game nickname, which the
  daemon rewrites on their next connect, so offering a field for it would be offering to lose an edit.
* `<Banner>` is the wide version at the top of a server's or a game's page. Its image is absolutely positioned,
  so however big the file is it is a background and nothing it does changes the layout; the header's height
  comes from its own content (between `min-height` and `max-height`) and the artwork is centred and cropped to
  that band. A page without one keeps its shape.

## Listings: the stat, and which way it is going

A listing of players or of entities is a ranking, not a directory. `GET .../players`, `.../entities` and
`.../leaderboard` each carry two extra things:

* `stats` — the columns the page fills, in order: the stat the daemon itself ranks by (`Server.main_stat`, the
  same one `!top` uses in game), then the type's other main stats.
* `stats[].trend` on every row — how much that stat moved over the last `trend_days` (7 by default), summed from
  `pulsestats_period_stats`, which is what the daemon already writes per period. There is no history table.

The player entity type is left out of the entity-type listings for anyone without `definitions.manage`:
players have a page of their own with their ranking and their profiles, and a second door labelled "Players"
leading to a bare entity listing only makes the menu ambiguous. Somebody editing the schema still needs it,
since that is where a player's stats and rules are defined.

`<StatCell>` renders a value with its `<Trend>` beside it. The case to keep in mind is `trend: null`: no period
recorded a change, which is **not** a trend of zero (they played and gained nothing). A null draws no arrow at
all, because a flat zero for everyone who is away would say something untrue about them. Colour is never the
only channel — the arrow glyph and the amount are text, and the title says over how long.

`?sort=stat` ranks a page of players by that stat; a server whose players have no rankable stat answers 400 and
the page falls back to "last seen" rather than showing an error about a sort nobody chose.

The players page also ranks **one day**. Its day picker lists "All time" and then the days `GET .../players/daily`
says there is a daily period for — today and up to 28 days back, newest first, and only those: a day the daemon
was not running is not offered as an empty table. Choosing one switches the table to that endpoint, where every
column is what the stat *gained* that day (signed and coloured like a profile's Daily tab) instead of what it
stands at. A header click picks the stat the day is ranked by, always best first. The advanced filters (last
seen, sessions, online) describe a player's whole history, so they are hidden while a day is shown. The picker
is absent on a server whose pack declares no daily window.

## Charts

`src/components/Chart.tsx` draws them, and there is no charting library: every series here is one measure over
an ordered axis, which is a path and a few ticks. The endpoints are in `pulsestats/api/web/routes/charts.py`:

```
GET /api/servers/:ref/charts/players?kind=map&limit=30        players per period (map/day/week/month…)
GET /api/servers/:ref/charts/new-players?hours=24             first-time joins per hour, every hour filled in
GET /api/servers/:ref/charts/entities/:code/:target           one entity's main stats over the last periods
GET /api/overview/charts?limit=20&hours=24                    all of the above for every server, in one request
```

The kinds a server offers come from its own period types, so the switch above a chart lists the periods that
actually exist (`map`, `day`, `week`, `month`…) rather than a hardcoded set, finest first.

A new server is the case to keep in mind: with one closed map session there is one point, and with none there
is the empty state. Neither is a broken chart.

**Which kind an entity is charted over is a property of the entity, not of the server.** A server defining maps,
days and weeks says nothing about which of them ever counted a given player: picking the server's finest kind
and hoping drew three empty charts for everybody whose history happened to sit under another one. So the entity
history reads the kinds that entity has rows under first and charts one of those; `kinds[].rows` says how many
each would draw, and the picker disables the ones that would draw nothing.

The rules the charts follow:

* **A bar starts at zero; a line is framed on its own values.** A bar's length *is* the value, so a cut-off
  baseline misstates every bar. A line says where the value went, and a skill stat that starts players at 1000
  is a flat line pinned to the top of a 0–1200 chart — which hides the only thing the chart was drawn to show.
  `baseline="zero"` forces a zero floor on a line where "how big" matters more than "which way".
* **One series, one hue.** The line is the accent with a 10% wash under it, and there is never a second y-axis:
  two measures are two charts. Attendance and new players sit side by side for that reason.
* **Small multiples, not many lines.** The dashboard draws a pair of charts per server rather than every server
  as a series on one axis — servers have wildly different player counts, and one chart with eight lines on it
  would only say which server is biggest, which the table above it already says.
* **Nothing is labelled twice.** The axis carries the values, the end of the line carries the latest one, the
  hover tooltip carries the rest. A number on every point is noise.
* **One point is a figure, not a chart.** A single value has no trend to draw, and drawing it anyway puts a lone
  dot in the middle of an empty plot — which reads as broken rather than as "one map session so far". `Chart`
  renders it as the number it is and becomes a chart as soon as there is a second point.
* **The numbers are reachable without the picture.** Every chart has a "Show the numbers" toggle rendering the
  same series as a table, which is also what a screen reader gets (`aria-describedby`).
* **Empty buckets are filled in by the API, not by the browser.** A chart that skipped the hours nobody joined
  would draw a flat line over them and lie about when nobody joined.

## Periods, nested

A pack gives each period kind a `level` — a week is wider than a day, which is wider than a map. A flat list
newest-first mixes four kinds into one stream and never says which map belonged to which day, so the page starts
at the roots (`?roots=true`: the periods that are inside no other) and each row opens to show what ran inside it
(`?parent_id=`). A level is only fetched when somebody opens it, so a week with four hundred maps under it costs
nothing until it is asked for. `children_count` on a row is what tells the page there is anything to open.

## Awards

Two views of the same rows. **Who holds what** (`/awards/showcase`) is one card per award with the podium of the
last period that gave it — gold, silver, bronze, the winner larger than the runners-up, an award nobody has won
still on the wall and marked as such. **Every award given** is the old log, paged and filterable.

The wall exists because the log answers the wrong question: it is newest-first, so one busy award fills the
first page and every other award is invisible. "Who holds this" is what people actually ask.

Medal colour is never the only channel: each medal has its own glyph and a visually hidden "1st" / "2nd" / "3rd"
beside it, and past third a rank is a plain number rather than a fourth colour nobody can name.

## The site's own settings

`Website.*` are rows of `pulsestats_settings` like everything else, with one difference that matters: the API
reads them **on every request** instead of at startup, so saving them is live. An announcement nobody sees until
the daemon is restarted is not an announcement, and a theme is certainly not worth a restart.

`GET /api/website` is public — a visitor who is not signed in is exactly who the title, the theme and the notice
are for — and `SiteProvider` reads it once per load. It drives:

* the name in the sidebar, the top bar and the browser tab;
* the **logo** beside the name, and the **browser tab icon** — both a path or a URL, the same as every other
  picture here (`imageSource()` resolves a bare path from the site root). No logo falls back to the first letter
  of the name, deliberately, the way `<Thumb>` falls back to initials; the tab icon's `<link>` is created on
  demand, since `index.html` ships without one;
* the accent colour, by overriding the `--accent` tokens on `<html>`, so one row recolours links, buttons and
  every chart line at once;
* the **default** theme, and whether it is **forced**. Three layers (`site/themes.ts`): a forced theme is
  everyone's and hides the sidebar's picker; otherwise the visitor's own choice (the picker, kept in their
  browser) wins, and without one they get the operator's default — Armory unless they chose another, `system`
  meaning Dark or Light as their device prefers. Un-forcing hands visitors back the choice they had made: it is ignored, never deleted.
* the **imported themes** (#229, `components/CustomThemes.tsx`): import a `.css` file, or start from the starter
  file (every variable with the values of the theme it is based on), edit it with a live check and a sample
  painted in it (`POST /api/website/themes/preview` saves nothing), try it on the page, save. They join the
  picker and the default theme's choices like the built-in ones;
* the dashboard notice, and whether the dashboard shows its games section and its per-server graphs.

Editing is `/website`, behind `settings.view` to open and `settings.manage` to save.

The body the form posts is built with `onlySiteFields()` rather than from whatever state it holds. `PUT` answers
with the new settings *and* with `success` and `changed`; merging that answer straight back into the state put
those two keys into the draft, and the next save posted them — which the API refused, field by field, with
"Extra inputs are not permitted". Everything entering the site state goes through that filter now, so the
response can grow a field without the form posting it back.

## Permissions

The panel renders itself from `GET /api/auth/me`, which answers for visitors too (they get the role named by
`WebAPI.AnonymousRole`, `Viewer` by default — that is how the public stats pages work without a login).

```tsx
const { can } = useAuth();
can("players.manage");                                  // in logic

<Can permission="settings.manage">
  <button onClick={save}>Save</button>                  {/* in markup */}
</Can>
```

Hiding a button is a courtesy, never the protection: the API checks the same permission on every request, and a
403 says which permission was missing. Roles and their permissions are edited in the panel (`/roles`), and the
checkbox grid is built from the API's catalog, so a permission added to the daemon appears there on its own.

## Conventions

* **One request per page where possible.** The dashboard and the server page are single endpoints on purpose; a
  page that fans out into ten calls is a page that is slow on a 300 ms connection.
* **Live things poll, history does not.** Who is online and the open periods refresh every 10–15 s (`refreshMs`);
  listings and profiles load when you open them and have a Refresh button.
* **The API formats nothing.** It sends numbers and ISO timestamps; `formatValue`, `formatDate`, `formatAgo` and
  `formatDuration` in `components/ui.tsx` are the only place that decides how they read.
* **Errors are shown, not swallowed.** `<ErrorBox>` prints the API's message, including "your role is missing
  `x.manage`" — a blank page with a console error is never acceptable.
* **Themes are CSS variables.** Every colour, shadow, radius and font in `src/styles.css` is a token, and a theme
  is one `[data-theme="<id>"]` block redefining them. There are six: Armory (the default, `DEFAULT_THEME`),
  Horizon, Dark, Nebula, Light and Sandstone. The theme goes on `<html>` as `data-theme` (a small script in
  `index.html` applies it before the first paint, from localStorage, so there is no flash), and no `data-theme`
  at all means "follow `prefers-color-scheme`" between Dark and Light (the operator's `system`). Nothing else
  branches on the theme: a component that needs a colour asks for a token, the charts included, and a thumbnail's
  tint takes only its hue from the name. Two themes are more than a palette, and say so where they do it:
  **Armory**'s own structure (cut panels, condensed type) is a scoped section at the end of `styles.css`, and
  **Horizon** has its components there too plus `layout: "top"` in `themes.ts`, which makes `Layout.tsx` draw
  `Masthead.tsx` in place of the sidebar on a computer. The sidebar's rail of icons is every theme's, the
  visitor's choice. **Adding a theme** is an entry in
  `src/site/themes.ts`, its block in `src/styles.css`, and its id in `WEBSITE_THEMES`
  (`pulsestats/api/web/schemas.py`), which is what the daemon accepts; `tests/test_panel_styles.py` fails when
  the three disagree. An **imported** theme (#229) is the same block written by an operator, served by the
  daemon as `/api/website/themes.css` (cached in localStorage for the first paint): it goes on `<html>` with
  `data-base-theme="<built-in id>"` beside its `data-theme`, every built-in block also matches its base
  attribute, so what the imported file does not set comes from that base.
* **Confirmations are dialogs, not `window.confirm`.** `const [dialog, confirm] = useConfirm()`, render `{dialog}`
  once, and say in the dialog what the action will do.
* **A write that worked says so in a toast.** `useToast()`: `toast.success("Saved")`, `toast.failure("Could not
  save", caught)`. A notice pushed above a table moves everything down, and a page that reloads after saving
  throws it away. An error toast stays until it is dismissed; a success disappears on its own. A dialog *also*
  shows the API's message inline, because that is where the mistake is.
* **Phones get the same pages, not fewer.** The sidebar is a drawer, a dialog is a bottom sheet with room for the
  home bar, a toolbar's controls each take a full row, and a wide table scrolls sideways inside its own
  `.table-wrap` rather than widening the page. Only sideways, on every screen: the page is the one thing that
  scrolls up and down, so the wheel or a finger on a table never gets stuck in it. There is no mobile-only page and no hidden column.

## Adding a page

1. Add the route in `src/App.tsx`, wrapped in `guarded([...])` with the permission it needs (and, if it belongs
   in the sidebar, in `Layout.tsx` with the same one).
2. Load with `useApi<T>(path, query)`; type the response in `src/api/types.ts`.
3. Render with `<Card>` / `<Table>` / `<Pager>` (or `<Tile>` for a grid), put the filters in a `.toolbar` with
   `<SearchInput>` and `<AdvancedSearch>`, and wrap anything that writes in `<Can>`.
4. Writes go through `api.post/patch/put/delete`, then `reload()` and a toast; show the API's error message as it
   is — "your role is missing `definitions.manage`" and "'kills' is this server's main player stat" are the answer,
   not something to replace with "Something went wrong".

The API's interactive documentation (every route, parameter and response) is at `http://127.0.0.1:5000/docs`
while the daemon runs — that is the reference for what the panel can show.
