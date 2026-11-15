# PulseStats panel (`web/`)

The website and admin panel of PulseStats: React 19 + TypeScript + Vite, talking to the daemon's web API
(`pulsestats/api/web/`, served by the daemon itself on `WebAPI.port`, 5000 by default).

No UI framework, no state library, no CSS framework — the panel is tables, cards and forms over one JSON API, and
every dependency would have been more code than the app. What it does have:

| | |
|---|---|
| `src/api/client.ts` | the only place that calls `fetch`; turns an error response into an `ApiError` with the API's own message |
| `src/api/types.ts` | the response shapes (not exhaustive on purpose: an unknown new field must never break a page) |
| `src/auth/AuthContext.tsx` | who is signed in and `can("servers.manage")` — asked by every component |
| `src/hooks/useApi.ts` | `useApi()` (GET with loading/error/reload, optional polling), `useDebounced`, `useStored` |
| `src/components/ui.tsx` | `<Can>`, `<Card>`, `<Table>`, `<Pager>`, badges, and the value/date formatting |
| `src/components/Layout.tsx` | the sidebar: server picker, permission-filtered navigation, theme toggle |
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
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;   # the API throttles logins per real IP
        proxy_set_header Host $host;
    }

    location / {
        root /srv/pulsestats/web/dist;
        try_files $uri /index.html;        # the panel is a single-page app: unknown paths go to index.html
    }
}
```

Nothing else to configure: the cookie is first-party, and `WebAPI.CORSOrigins` is not involved.

**Two origins.** Build with `VITE_API_BASE=https://api.example.com`, add the panel's origin to
`WebAPI.CORSOrigins`, and set `WebAPI.SessionCookieSecure` to `true` (the browser refuses a cross-site cookie
otherwise). Keep `WebAPI.host` on `127.0.0.1` and put a TLS proxy in front; the API is HTTP only by design.

## How the pages are organised

```
/                                   dashboard: every server, live, in one request (/api/overview)
/games                              games and their servers (redirects when there is only one of each)
/servers/:ref                       a server: online players, what it tracks, running periods, totals
/servers/:ref/players               players (database) + /:targetName for a profile
/servers/:ref/types                 every entity type: players, maps, weapons, teams, countries…
/servers/:ref/types/:code           one type: ranking, all entities, definitions
/servers/:ref/types/:code/:target   one entity: every stat and info, editable with entities.manage
/servers/:ref/periods[/:id]         periods and their counters/awards (open ones are live)
/servers/:ref/awards                every award the server gave
/servers/:ref/events                the raw event log (needs events.view)
/servers/:ref/schedules             maintenance schedules
/servers/:ref/config                per-server configuration, and the game-server token
/settings /users /roles /audit      the panel's administration
/login                              sign in
```

`:ref` is a server's `short_name` or its id — the API accepts both, so `/servers/css1` and `/servers/3` are the
same page. Every page is a real URL: a leaderboard or a player profile can be bookmarked and shared.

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
* **Themes are CSS variables.** `data-theme="dark" | "light"` on `<html>`; `src/styles.css` defines both palettes
  and nothing else branches on the theme.

## Adding a page

1. Add the route in `src/App.tsx` (and, if it belongs in the sidebar, in `Layout.tsx` with its permission).
2. Load with `useApi<T>(path, query)`; type the response in `src/api/types.ts`.
3. Render with `<Card>` / `<Table>` / `<Pager>`, and `<Can>` around anything that writes.
4. Writes go through `api.post/patch/put/delete` and then `reload()`; show the API's error message as it is.

The API's interactive documentation (every route, parameter and response) is at `http://127.0.0.1:5000/docs`
while the daemon runs — that is the reference for what the panel can show.
