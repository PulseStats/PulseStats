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
| `src/components/Layout.tsx` | the sidebar (a drawer on phones): server picker, permission-filtered navigation, theme toggle |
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
password comes from `PULSESTATS_WEB_ADMIN_PASSWORD`, or is generated and written to the log **once**:

```
Panel: administrator 'admin' created with the password  k7Qf…  (shown once; change it after signing in)
```

Other scripts:

```bash
npm run build        # type-check and bundle into web/dist/
npm run preview      # serve the built bundle locally
npm run typecheck    # tsc --noEmit
```

## Deploy it

`npm run build` produces static files in `web/dist/`. Two sane setups:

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
/servers/:ref/players               players (database) + /:targetName for a profile
/servers/:ref/types                 every entity type: players, maps, weapons, teams, countries…
/servers/:ref/types/:code           one type: ranking, all entities, the definitions editor, its JSON
/servers/:ref/types/:code/:target   one entity: every stat and info, its name and image, editable with entities.manage
/servers/:ref/periods[/:id]         periods and their counters/awards (open ones are live)
/servers/:ref/awards                every award the server gave
/servers/:ref/events                event types (the schema, editable) and the raw log (needs events.view)
/servers/:ref/schedules             maintenance schedules
/servers/:ref/config                per-server configuration, and the game-server token (needs servers.manage)
/settings /users /roles /audit      the panel's administration
/login                              sign in (`?next=/servers/css1` comes back there afterwards)
```

`:ref` is a server's `short_name` or its id — the API accepts both, so `/servers/css1` and `/servers/3` are the
same page. Every page is a real URL: a leaderboard or a player profile can be bookmarked and shared.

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
leave a broken-image glyph in every row of a table. `<Banner>` is the wide version at the top of a server's or a
game's page, and a page without one keeps its shape.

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
* **Themes are CSS variables.** With no choice stored the palette follows the system (`prefers-color-scheme`);
  the sidebar's toggle cycles System / Light / Dark and pins `data-theme="dark" | "light"` on `<html>` (a small
  script in `index.html` applies it before the first paint). `src/styles.css` defines both palettes and nothing
  else branches on the theme.
* **Confirmations are dialogs, not `window.confirm`.** `const [dialog, confirm] = useConfirm()`, render `{dialog}`
  once, and say in the dialog what the action will do.
* **A write that worked says so in a toast.** `useToast()`: `toast.success("Saved")`, `toast.failure("Could not
  save", caught)`. A notice pushed above a table moves everything down, and a page that reloads after saving
  throws it away. An error toast stays until it is dismissed; a success disappears on its own. A dialog *also*
  shows the API's message inline, because that is where the mistake is.
* **Phones get the same pages, not fewer.** The sidebar is a drawer, a dialog is a bottom sheet with room for the
  home bar, a toolbar's controls each take a full row, and a wide table scrolls inside its own `.table-wrap`
  rather than widening the page. There is no mobile-only page and no hidden column.

## Adding a page

1. Add the route in `src/App.tsx` (and, if it belongs in the sidebar, in `Layout.tsx` with its permission).
2. Load with `useApi<T>(path, query)`; type the response in `src/api/types.ts`.
3. Render with `<Card>` / `<Table>` / `<Pager>` (or `<Tile>` for a grid), put the filters in a `.toolbar` with
   `<SearchInput>` and `<AdvancedSearch>`, and wrap anything that writes in `<Can>`.
4. Writes go through `api.post/patch/put/delete`, then `reload()` and a toast; show the API's error message as it
   is — "your role is missing `definitions.manage`" and "'kills' is this server's main player stat" are the answer,
   not something to replace with "Something went wrong".

The API's interactive documentation (every route, parameter and response) is at `http://127.0.0.1:5000/docs`
while the daemon runs — that is the reference for what the panel can show.
