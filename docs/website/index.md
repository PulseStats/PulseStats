# A tour of the website

The daemon serves the website itself: public stats pages for everybody, and an admin panel for signed-in staff.
Visitors who are not signed in get the **Viewer** role, so they see the stats but nothing about how the daemon runs.

## The pages

| Address | What is there |
|---|---|
| `/` | The dashboard: every server, live. |
| `/games` | The games and their servers. |
| `/servers/<server>` | A server: who is online, what it tracks, the periods running now, totals. |
| `/servers/<server>/players` | The players, ranked; click one for their profile (stats, sessions, awards). |
| `/servers/<server>/types` | Every kind of thing with stats: players, maps, weapons, teams, countries... |
| `/servers/<server>/periods` | Maps, days and weeks, with their own rankings (the open ones are live). |
| `/servers/<server>/awards` | Who holds which award, and every award given. |
| `/servers/<server>/events` | The event log (staff only). |
| `/servers/<server>/schedules`, `/countdowns` | Maintenance jobs and countdowns. |
| `/servers/<server>/config` | The server's configuration, each key with what it does, and its token (staff only). |
| `/servers/<server>/webhooks` | Where its closed periods' awards are posted: a Discord channel, with a test button (staff only). |
| `/website` | The site's name, logo, theme and dashboard notice. |
| `/settings`, `/users`, `/roles`, `/audit` | Administration. |

`<server>` is a server's short name or its id, so `/servers/css1` and `/servers/3` are the same page. Every page is a
real URL: a leaderboard or a player profile can be bookmarked and shared.

## Signing in

Click **Sign in** at the bottom of the sidebar (in the Horizon theme, at the top right of the header). The first account, `admin`, is created on the very first start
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

## Stat changes

A player's profile, any entity's page and a group's page (a clan, a country) have a **Stat changes** tab: every
change of the main stat (skill, in the shipped packs) with the event that caused it, and what each reason added up
to. **Search the changes** narrows both tables together:

- **Reason**, **From** / **Until**, and **Period**: pick a kind (a day, a map, a week…) and then which one, newest
  first, narrowed to From/Until when they are set;
- **Gains or losses**, and the **order** (newest, oldest, biggest gains, biggest losses);
- on a group's page, **Member**: type a name and pick them from the group's players.

The **only** button beside a row's period (or a group row's player) narrows to it in one click, and a reason's name
opens its leaderboard for the same time. The search is in the address, so it can be shared as a link.

## Charts

The dashboard and the server pages chart players per period and new players per hour, and an entity's page charts
its main stats over its last periods. Every chart has a **Show the numbers** toggle with the same series as a table.

## Awards

**Awards** shows *who holds what* (one card per award, with the podium of the last period that gave it) and *every
award given* (the full history, paged and filterable).
