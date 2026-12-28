# How stats work

This page explains, in plain words, what PulseStats does with what happens on your server. You do not need it to
install PulseStats, but it makes everything on the website easier to understand.

## From a kill to a leaderboard

Say Alice kills Bob with an AK-47:

1. The game server's **plugin** sees the kill and sends it to PulseStats as an **event** called `player_death`, saying
   who the attacker was (Alice), who the victim was (Bob), and the weapon (AK-47).
2. PulseStats looks at its **rules** for `player_death`. For example: *the attacker's Kills go up by 1*, *the victim's
   Deaths go up by 1*, *the attacker's Skill goes up by 5*.
3. It applies them: Alice now has one more kill and 5 more skill points, Bob one more death.
4. Alice sees *"You got 5 points (1,005) for killing Bob"* - what it gave, then their points now in chat.
5. The website's leaderboards, Alice's and Bob's profiles, and the AK-47's page all show the new numbers.

## The words you will see

| Word | Meaning | Example |
|---|---|---|
| **Stat** | A number PulseStats keeps about something. | Kills, Deaths, Skill, Damage, Playtime |
| **Entity** | Something stats are kept about. | a player, a map, a weapon, a team, a boss |
| **Entity type** | A kind of entity. | Players, Maps, Weapons |
| **Event** | Something that happened on the server, sent by the plugin. | a kill, a round ending, a boss dying |
| **Rule** | What an event does to a stat. | "on a kill, the attacker's Kills + 1" |
| **Game pack** | A ready-made set of entity types, stats, events and rules for one game mode. | `css_ze.json` for Zombie Escape |
| **Main stat** | The stat players are ranked by. | Skill |

The [Glossary](../help/glossary.md) has every term. What each game's pack counts and what it is worth, in full: [Game
packs](../packs/index.md).

## Where the rules come from

You do not write rules to get started. When you add a server, you **load a game pack** for its game mode, and the
pack brings everything: the stats, the rules, the awards and the numbers they use.

| Game mode | Pack |
|---|---|
| Counter-Strike: Source (classic modes) | `css_default.json` |
| Zombie mods (Zombie Riot, Zombie Plague...) | `css_zombie.json` |
| Zombie Escape | `css_ze.json` |

After that, everything the pack set up can be changed on the website. The most common changes are in
[Common tasks](recipes.md).

## Points: the numbers the rules use

The rules of the shipped packs do not contain their numbers directly. They read them from the server's
**Configuration** page: for example the Zombie Escape pack's rule for killing a zombie reads
`css_zescape.zombie_kill_skill_points`. Every fixed amount of points is one of these keys, named after the stat and
the event: `skill.planted_the_bomb` (10 on CS:S), `skill.kill_streak_5`, `skill.award_given` (the winner of an
award), `team_points.round_win`, and on CS:S `skill.cts_win` and the like for what each player of a winning team
gets. A negative value takes points away (`skill.killed_a_hostage` is -15). To change how much something is worth,
change that value: no rule editing needed, and a [config group](config-groups.md) can change it for a while. See
[Change how many points something is worth](recipes.md#change-how-many-points-something-is-worth).

## Live and saved

PulseStats keeps the busy players and things in memory, so the numbers change the instant something happens, and
saves them to the database every few seconds. If PulseStats restarts, nothing is lost: it saves everything before it
stops. If the game server cannot reach PulseStats for a while, the plugin keeps the events and sends them when it is
back.

## When stats are not counted

- **Too few players.** If you set a minimum number of players (`MinPlayers`), nothing is counted below it, so two
  friends cannot farm points on an empty server at night. It is off (`0`) by default. Only the humans who are playing
  count towards it, not the AFK players, the spectators or the bots (`MinPlayersActive`, `MinPlayersBot`), and every
  round start says in the chat that stats are paused and how many more players it takes. A kill streak only counts
  the kills that were counted: the kills from before the minimum was reached do not pay out later. The time of a
  visit is the exception: it counts in full when the player leaves, however few are left by then.
- **A round that ended too fast.** The game plugins send how long each round lasted with its `round_end`
  (`duration`, in seconds, from their own round start), and every shipped pack's `round_end` rules count only
  when it is at least `MinRoundSeconds` (**120** by default, a pack config value on a server's **Configuration**
  page; `0` counts every round). A shorter round adds no round and no round win to anybody, and the pack's
  `round_end` listener says so in the chat: "This round lasted 45s: shorter than 120s, it does not count." It is
  all in the packs (`event.duration >= config.MinRoundSeconds` in each rule): a pack of your own decides the same
  way, or not at all. The two zombie packs leave its top defenders and top infectors out too. A round whose start the plugin did not see (loaded mid-round) sends no duration and counts.
- **Bots.** Bots and events involving bots are ignored, unless you turn them on in **Settings**: killing a bot gives
  no kill, no headshot and no kill streak.

## Time windows: maps, days, weeks

Besides the all-time numbers, PulseStats also counts every stat per **map played**, per **day** and per **week**,
each with its own leaderboard, and gives **awards** when each one ends. See [Seasons, periods and awards](seasons-and-awards.md).

## Going further

To write your own rules (with conditions, formulas, messages) or a pack for another game, read the
[Reference](../reference/index.md), starting with [Rules and expressions](rules.md).
