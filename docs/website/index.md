# The website

The daemon serves the website itself: public stats pages for everybody, and an admin panel for signed-in staff.
Visitors who are not signed in get the **Viewer** role, so they see the stats but nothing about how the daemon runs.

## The pages


```text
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

`:ref` is a server's short name or its id, so `/servers/css1` and `/servers/3` are the same page. Every page is a
real URL: a leaderboard or a player profile can be bookmarked and shared.

## Signing in

Click **Sign in** at the bottom of the sidebar. The first account, `admin`, is created on the very first start
(see [Quick start](../getting-started/quick-start.md#3-sign-in)). Add more accounts on **Panel users** and choose what
they may do with **Roles**: see [Users, roles and permissions](users-and-roles.md).

## What a visitor sees and what staff see

The menu only shows what your role may use, and the web API checks the same permission on every request. A
visitor never sees:

- the event log and the event types (the schema),
- which events move a stat, or whether a type is kept in memory,
- a player's IPs or the extra spellings of their SteamID,
- the server configuration and its token,
- the administration pages (Settings, Panel users, Roles, Audit log, Game packs).

## Searching

Every listing has a search box, and most have an **advanced search** with the filters that page offers (dates,
periods, online only...). A filter narrows the query itself, so the pager and the total always match it.

## Charts

The dashboard and the server pages chart players per period and new players per hour, and an entity's page charts
its main stats over its last periods. Every chart has a **Show the numbers** toggle with the same series as a table.

## Awards

**Awards** shows *who holds what* (one card per award, with the podium of the last period that gave it) and *every
award given* (the full history, paged and filterable).
