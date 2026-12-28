# A tour of the website

The daemon serves the website itself: public stats pages for everybody, and an admin panel for signed-in staff.
Visitors who are not signed in get the **Viewer** role, so they see the stats but nothing about how the daemon runs.

## The pages

| Address | What is there |
|---|---|
| `/` | The dashboard: every server, live. |
| `/games` | The games and their servers. |
| `/servers/<server>` | A server: who is online, its best, its badges, the periods running now, totals and how many of each type it knows. |
| `/servers/<server>/players` | The players, ranked; click one for their profile (stats, sessions, awards). |
| `/servers/<server>/badges` | Every badge ladder - skill, playtime, the ones you made -, what each badge takes and how many wear it. Staff with `definitions.manage` make, change and delete them here ([Badges](../guides/stat-presentation.md#badges-a-ladder-of-what-the-players-reach)). |
| `/servers/<server>/compare?players=a,b` | Two to four players side by side: every stat with the leader of each row marked, their ranks, playtime and awards, and how many times they killed each other. A profile's **Compare** button opens it with that player picked. |
| `/servers/<server>/types` | Every kind of thing with stats: players, maps, weapons, teams, countries... Clans and countries are ranked by what their players did: their **average** by default. Each column says whether it is an average or a total, and clicking its header ranks by it. Staff choose the default ranking and the table's columns (an *Average* or a *Total* of any of the members' stats) on the type's page. |
| `/servers/<server>/periods` | Maps, days and weeks, with their own rankings (the open ones are live). |
| `/servers/<server>/awards` | Who holds which award, and every award given. |
| `/servers/<server>/events` | The event log (staff only). |
| `/servers/<server>/schedules`, `/countdowns` | Maintenance jobs and countdowns. |
| `/servers/<server>/config` | The server's configuration, each key with what it does, and its token (staff only). The formulas and notifications are not listed here: they have pages of their own. |
| `/servers/<server>/formulas` | The values the server's stats are counted with ("Points for a kill", "Base points for a kill"...), by category: change a number, reset it to the pack's, add one (staff, `servers.manage`). See [Game packs](../guides/game-packs.md). |
| `/servers/<server>/notifications` | The chat messages the server sends, by category: change their words and colours, with the line drawn the way the game's chat draws it (staff, `servers.manage`). |
| `/servers/<server>/webhooks` | Where its closed periods' awards are posted: a Discord channel, with a test button (staff only). |
| `/website` | The site's name, logo, theme and dashboard notice. |
| `/settings`, `/users`, `/roles`, `/audit` | Administration. |

`<server>` is a server's short name or its id, so `/servers/css1` and `/servers/3` are the same page. Every page is a
real URL: a leaderboard or a player profile can be bookmarked and shared. A type's page opens on one of its tabs with
`?tab=definitions` (or `ranking`, `entities`, `json`).

## Normal and Advanced mode

Staff who manage a server have a **Normal / Advanced** switch at the bottom of the menu, remembered by their browser
(Normal by default):

- **Normal** is for a manager: names, plain words and numbers. The Formulas page changes numbers, the Notifications
  page changes words and colours, and a value worked out by an expression or by conditions shows as "Conditions · 3
  cases" or "Expression" rather than as code.
- **Advanced** (developer) shows everything: the config keys, the expressions and the if / elif / else conditions,
  what reads each value, adding, deleting and copying. The menu gathers Formulas and Notifications under
  **Developer**.

## Stats in categories

Every stat and info is in a **category** of its type (General, Combat, Weapons, Teams...), and the main stat (a
player's skill) in none. An entity's page shows the main stat first, then its stats and its infos in a tab per
category. A type's **Definitions** tab lists them by category too, with a search over names, keys and descriptions,
and manages the categories (added, renamed, ordered, removed when empty). A new stat or info is given a category -
picked, or created in the same form - and its event rules pick their messages from the Notifications page and their
values' formulas from the Formulas page (a new one is made on that page first). See
[Game packs](../guides/game-packs.md#categories-sections).

## Deleting a server

A server's page has **Delete**, for whoever manages servers. It deletes the server **with all its data** - its players
and their stats, events, periods, awards, definitions and settings - after two warnings: what goes with it (its
players, events and sessions counted), then the server's short name typed to confirm. A server that is connected
right now is refused; to only stop one from counting and keep its history, edit it and turn it off instead.

## Comparing players

A player's profile has a **Compare** button. It opens `/servers/<server>/compare` with that player already picked;
type a name or a SteamID to add the other one (up to four). The address is the comparison
(`?players=7656...,7656...`), so it can be pasted in a chat to settle who is better.

- **Who they are**: their rank by the stat the server ranks by, their playtime, their awards (and how many of them
  they won outright), when they first joined and when they were last here.
- **Stats**: the stats a profile leads with, or every stat with the **Every stat** switch. The highest value of a row
  leads it and is highlighted, the way the server's leaderboards rank that stat; a row everybody ties leads nobody.
  **Rows led** counts the rows each player leads.
- **Head to head**: what they did *to each other*, for every event whose roles are an `attacker` and a `victim` who
  are both players (a kill, an infection, a backstab): two players read as a score, three or four as a grid. It is
  counted from the event log, so it covers the events the server still keeps (`CleanupTimeDays`), and from each
  player's newest 20,000 events at most.

Privacy is the profile's: a player who hid their profile cannot be compared by anybody who could not open it, and a
hidden rank shows no position.

## Signing in

Click **Sign in** at the bottom of the sidebar (in the Horizon theme, at the top right of the header). The first account, `admin`, is created on the very first start
(see [Quick start](../getting-started/quick-start.md#3-sign-in)). Add more accounts on **Panel users** and choose what
they may do with **Roles**: see [Users, roles and permissions](users-and-roles.md).

## What a visitor sees and what staff see

The menu only shows what your role may use, and the web API checks the same permission on every request. A
visitor never sees:

- the event log and the event types (the schema),
- which events move a stat, or whether a type is kept in memory,
- a player's IPs,
- the server configuration and its token,
- the administration pages (Settings, Panel users, Roles, Audit log, Game packs).

## Searching

Every listing has a search box, and most have an **advanced search** with the filters that page offers (dates,
periods, online only...). A filter narrows the query itself, so the pager and the total always match it.

### Find a player on every server

The **Find a player** box in the sidebar (the magnifier when the sidebar is folded to icons, beside the account
menu in a theme laid out across the top) looks for somebody on every server and game at once. Type a name, or
paste a SteamID in any spelling - `STEAM_1:0:123`, `[U:1:246]`, a SteamID64, a Steam profile link or the bare
account id - and press Enter. A server's Players page, its days, the awards' winner search and a profile's
opponents take every spelling too. The results list each person once, with their avatar and a chip per server they play on: the game, their
value of the stat that server ranks by and when they were last there. A chip opens their profile on that server;
the **Game** and **Server** selects narrow the search. On a server's Players page, **Search all servers** beside
the search box carries what you typed to the same page.

Names that match exactly come first, then names that start with what you typed, then names that only contain it,
newest first in each, and after them the players who only *used* a name like it before: their result says
which ("once called ..."). With `players.view_sensitive` you can also type an IP address, or its start
(`203.0.113.`): whoever has it now or ever had it is found, with the address that matched. The servers searched
are the ones you can see (hidden servers only with `hidden.view`), and a player who hid their profile is not
found unless your role has `players.view_sensitive`.

The search box of a server's **Players** page works the same way: a name finds the players who use it now or used
it before, and for `players.view_sensitive` the start of an IP address finds whoever has or had it.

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

## Rankings on an entity's page

A weapon's, team's, hit group's or map's page shows **who leads in what is about it**: "Most FN P90 kills" on the
P90, "Most Time as a CT" and "Most Kills as a CT" on the counter-terrorists, "Most kills on de_dust2" on the map
(ranked by what each player did on that map). Each ranking appears twice:

- on the page's **Overview**, a block with its first rows and **See all →**;
- as a **tab of its own** in the page's tab bar, beside Overview and Stats: the whole ranking, paged.

Whoever has none of it is left out (the P90's ranking lists who killed with it, not everybody), and a player who
hid their profile or their rank is left out as on the leaderboards. The shipped packs give every weapon, team, hit
group and map its rankings.

**Changing them** needs `definitions.manage` for a type and `entities.manage` for one entity:

- **For every entity of a type**: **Entity types → a type → Definitions → Rankings on its pages**. Add, remove,
  reorder and edit the rankings: what is ranked (players, most of the time), by one stat or by every stat about the
  entity, the title, the order and how many rows the Overview shows. Your choice is kept over the pack's, and
  **Back to the pack's** undoes it.
- **For one entity**: the **Rankings** button at the top of its page. **From its type** has a switch per ranking
  every entity of the type shows: switch one off to hide it on this page only. **Its own** adds rankings for this
  entity alone, shown first.

How a pack declares them is in [How stats are presented](../guides/stat-presentation.md#rankings-on-an-entitys-page-links).

## Charts

The dashboard and the server pages chart players per period and new players per hour, and an entity's page charts
its main stats over its last periods. On a server's page the players-per-period chart counts **Everyone** who played
in each map (or day, week...) by default. **At start** counts only the players on the server when it began, and
**At end** the ones still there when it ended: de_dust2 began with 60, cs_italy after it with 50. Every chart has a **Show the numbers** toggle with the same series as a table.

## Awards

**Awards** shows *who holds what* (one card per award, with the podium of the last period that gave it) and *every
award given* (the full history, paged and filterable).
