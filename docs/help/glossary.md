# Glossary

| Term | Meaning |
|---|---|
| **Daemon** | The PulseStats process (`python -m pulsestats`): receives the events, runs the rules, stores the stats, serves the website. |
| **Game server** | A Source dedicated server running SourceMod and the PulseStats plugins. |
| **Server** | A game server *as PulseStats knows it*: a row with a token, its own definitions and its own stats. |
| **Game** | A group of servers of the same game (`css`). Holds the **defaults** new servers can be cloned from. |
| **Token** | The secret a game server presents when it connects (`sm_pulsestats_token`). Only its SHA-256 is stored. |
| **Entity type** | A kind of thing stats are kept about: `player`, `map`, `weapon`, `team`, `boss`, `country`... |
| **Entity** | One of them: a player, `de_dust2`, the AK-47. Identified by its *target name*. |
| **Stat** | A number kept about an entity (`kills`, `skill`, `damage`). Changed by **rules**. |
| **Info** | A non-numeric value kept about an entity (a player's name, current team, country). |
| **Event** | Something that happened, sent by a plugin (`player_death`, `round_end`) or by the daemon (`period_end`). Has **roles** (`attacker`, `victim`...) pointing at entities. |
| **Rule** | What an event does to a stat: `"player_death": {"role": "attacker", "increment": 1}`. Written in the stat's `value_config`. |
| **Expression** | The small Python-like language rules use: `event.damage * config.multiplier`. |
| **Derived stat** | A stat computed from others on the fly (`kdr = kills / deaths`), never stored. |
| **Main stat** | The stat players (or any type) are ranked by by default, e.g. `skill`. |
| **Server config** | Values rules read, per server (`config.css_zescape.zombie_kill_skill_points`). |
| **Game pack** | A JSON file (`games/*.json`) with every definition of a game: types, stats, events, rules, periods, awards, config. |
| **Period** | A window stats are also counted in: a map, a round, a day, a week. Has its own rankings. |
| **Award** | Given to the best entities of a period when it ends (best killer of the map...). |
| **Session** | One visit of a player, from connect to disconnect, with its active / AFK / spectator time. |
| **Breakdown** | A player's stats per map, kept apart from their totals. |
| **Ranking (link)** | A ranking shown on an entity's page, by a stat about that entity: "Most FN P90 kills" on the P90. A block on its Overview and a tab of its own; set per type or per entity. |
| **Schedule** | Periodic maintenance: delete inactive entities, reset stats. |
| **MinPlayers** | The number of players under which no stats are counted: by default the humans who are playing (not AFK, not spectating), see `MinPlayersActive` and `MinPlayersBot`. |
| **Flush** | The daemon writing what changed in memory to MySQL, every few seconds. |
| **Panel** | The admin half of the website. |
