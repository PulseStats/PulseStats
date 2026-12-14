# Player commands

!!! abstract "In short"
    - What players can type in chat: `!stats`, `!rank`, `!badge`, `!top`, `!getstats`, `!session`, `!awards`, `!periods`, `!clan`, `!clans`, `!country`, `!countries` and `!ps_settings`. They need `pulsestats_commands.smx`.


## Player commands (`pulsestats_commands`)

| Command | |
|---|---|
| `!stats [player]` | Open a stats menu for you or an online player. Stats are ordered by their most recent modification (persisted across daemon restarts); selecting a leaderboard stat opens its top 10. For a player the menu also ends in their awards, their visit and the period being played, which are the three questions a total does not answer - the same menus `!awards`, `!session` and `!periods` open, and reaching them this way costs no cooldown. |
| `!rank [player]` | Where they stand in the server's own ranking (`main_player_stat`), as one line in chat: `#412 of 9,004`. `!top` says who the best ten are, which answers nothing for the four hundredth player. Somebody who hides their rank has no position to anybody but themselves and an admin, and neither has somebody whose stat has no value yet - "no position" rather than 0th. On a server with badges the line ends with the badge they wear. |
| `!badge [player]` | The badge they wear and its place on the ladder, and the next badge up: which stat it is about and how much of it it takes, beside what they have now (`Next: Elite at 3000 Skill (now 2450)`). Badges are optional: on a server without them it says so. Also `!psbadge`. |
| `!top [stat]` | Open the top players menu. Without `stat`, the daemon uses this server's `main_player_stat` (else the player stat with `is_main`). Supply a leaderboard stat key to rank by another stat. Players hiding their rank or profile are omitted. Select a result to open that player's details. |
| `!getstats <type> [target]` | Without `target`, open the entity leaderboard by that type's main stat (`!getstats map`, `!getstats weapon`). With a target, open its stats (`!getstats map de_dust2`, `!getstats player <name or SteamID64>`, `!getstats server`). Selecting a leaderboard stat opens that stat's top 10. Entity infos are shown only to users with `ADMFLAG_GENERIC`. A **sub-type** works too: `!getstats nemesis_maps` ranks only the maps its rule holds (by its own main stat when it has one), and each entry opens as a map. `!getstats country` is `!countries`, and `!getstats country FR` opens that country. |
| `!clan [player]` | Their clan (Steam group), as its page on the website shows it, in sections: **Players** (its members, best first by the server's main stat; select one to open them), **Their stats** (every stat of its players together and per player, in the pack's categories: Weapon, Team...), **Favourites** (their favourite team, weapon, map... all together) and **About** (its place among the clans, how many players, its Steam link, its infos). Every section has Back. A group of another type's entities (a pack's own grouping sub-type) works the same, its members named after their type. |
| `!clans` | The best clans, by what their players did together in the server's main stat. Select one to open it. |
| `!country [player]` | Their country, the same way as `!clan`: its players, their stats together and per player, their favourites, its place. |
| `!countries` | The best countries, by what their players did together in the server's main stat. Select one to open it. |
| `!getserver` | Open this server's stats and the main player stat used by `!top`. Server infos and config are shown only to users with `ADMFLAG_GENERIC`. |
| `!awards [player]` | The awards they have won, newest first, each with the place they took, the map it was won on and the value. An award is announced once as it is given and then never mentioned again, so a player who was away that evening had no way to learn they had won anything. An award whose definition has since been deleted is still listed: winning it happened. |
| `!session [player]` | (also `!pssession` and `!ps_session`) **This visit, and only this visit**: how long they have been here and how much of it playing, where they stand in the server's ranking and how many places they have gained or lost since they connected, and every stat that moved with what it moved from and by. A duration is printed as a duration ("+1m 54s", not "+114"). It used to answer with the open map period and the awards that period would give, which is a different question - a period is a map, a day or a week, and a visit is none of those: somebody who joined halfway through a map and stayed for three had no period that covered their visit. A player who has left has no session, and the reply says so. After a daemon restart mid-visit the session counts from the restart, and the first line says "Counted for" instead of "Here for" rather than overstating what it knows. |
| `!periods` | The period being played: how long it has been open, how many are in it, what each entity has gained in it, and the awards it would give if it ended here. Those counters live in the daemon's memory until the period closes, so "what is happening this map" has no other answer. Every other open window (today, this week) is an entry that opens the same menu for it. This is where the periods and the awards went when `!session` became about the visit. |
| `!ps_settings` | Toggle independently whether your rank and profile details are hidden. The choices persist across reconnects; you can always view your own stats, and generic admins can view hidden profiles. Hiding either option excludes you from public leaderboards. |

Successful player lookups are shown as paginated menus rather than chat/console replies. Leaderboard results can be selected to
open the entity stats menu; console invocations still print their results because SourceMod menus require a player.

Cvars (`cfg/sourcemod/pulsestats_commands.cfg`): `sm_pulsestats_commands_cooldown` (`3`, seconds between two commands
of a player: each one is a request to the daemon, and a leaderboard writes the unsaved stats first),
`sm_pulsestats_commands_menu_cooldown` (`1`, seconds between two menu steps that ask the daemon again - an entry of
a leaderboard, a stat of `!stats` - which do not charge the command's cooldown),
`sm_pulsestats_top_count` (`10`, entries in a leaderboard menu).
