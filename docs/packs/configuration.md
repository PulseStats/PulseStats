# Configuration explained

!!! abstract "In short"
    - Everything a pack does with numbers and words is a **config key** with a value: `MinRoundSeconds` is `120`.
    - Change one on the server's **Configuration**, **Formulas** or **Notifications** page. It applies to the next event, with
      no restart.
    - Your value stays when the pack is loaded again. **Reset** (or *Remove override*) goes back to the pack's.

## Where each key is

A key is on one of three pages of the server, which need the `servers.manage` permission:

| Page | What is on it | Example |
|---|---|---|
| **Configuration** | Switches, limits, lists and sentences | `MinRoundSeconds`, `MilestoneKills`, `css_zescape.boss_reward_who` |
| **Formulas** | What something is worth: amounts, and values that are worked out | `skill.headshot`, `css_zescape.map_win_payout` |
| **Notifications** | The chat messages | `notify.skill.player_death.attacker` |

The search of each page finds a key by its name and by what it does.

## Which value wins

The first of these that has the key:

1. A **[config group](../guides/config-groups.md)** that is on now: double points this weekend.
2. The **server's own value**, typed on its pages.
3. The **settings for every server**: `ServerConfig_Default.*` on the **Settings** page.
4. The **pack's default**, the one on the pack's page here. Every server of the game shares it.
5. The default the plugin or the daemon has.

## The kinds of values

| Kind | How it is written | Example |
|---|---|---|
| Number | `10`, `0.25`, `-15` | `skill.killed_a_hostage` is `-15`: it takes points away |
| Switch | `true` or `false` | `MilestoneAnnounce` |
| Text | as it is | `ChatTag` is `{green}[PulseStats]{default}` |
| One of several words | the word | `css_zescape.map_win_who` is `alive` or `team` |
| List of numbers | commas between them | `MilestoneKills` is `100, 250, 500` |
| Formula | an expression, or cases | see [Formulas explained](formulas.md) |

A number can be replaced by a formula and a formula by a number. `css_zescape.map_win_points` can be `25`, or
`40 if server.players >= 50 else 25`.

## The keys most packs share

| Key | Default | |
|---|---|---|
| `MinRoundSeconds` | `120` | A round shorter than this counts nothing for anybody, and the chat says so. Lower it for short rounds. `0` counts every round. |
| `MainPlayerStat` | `skill` | What players are ranked by: `!rank`, `!top`, the players page. |
| `ChatTag` | `{green}[PulseStats]{default}` | The tag before every chat message. Put your community's name here. |
| `MilestoneAnnounce` | `true` | Tells everybody when a player reaches a round number or earns a badge. |
| `MilestoneKills` | `100, 250, 500, 1000...` | Which kill counts are announced. One number (`1000`) is every multiple of it. Empty: none. |
| `TeamKillPenalty` | `10` | Skill lost for killing a teammate. |
| `skill.award_given` | `10` | Skill for winning an award. The zombie packs give none. |

The packs of the classic games, where a kill moves points between two players, have these too. The two zombie packs do not:

| Key | Default | |
|---|---|---|
| `skill.kill_base_points` | `5` | What a kill between two equal players is worth. |
| `SkillMaxChange` | `25` | The most one kill can give. |
| `SkillMode` | `0` | What the victim loses of what the attacker got: `0` all, `1` three quarters, `2` half, `3` a quarter, `4` nothing. |
| `SkillRatioCap` | `0` | Above `0`, the difference in skill counts less: the ratio is held between 0.7 and 1.4. |

## The keys of every server, whatever its pack

These are the daemon's. Set them for every server on **Settings** (`ServerConfig_Default.<key>`), or for one server on its
**Configuration** page. Each one in full: [Settings](../reference/settings.md).

| Key | Default | |
|---|---|---|
| `MinPlayers` | `0` | No stats while fewer players than this are on. |
| `MinPlayersActive` | `true` | Only those who are playing count for it, not AFK players or spectators. |
| `MinPlayersBot` | `false` | Bots count for it too. |
| `IncludeBotsPlayers` | `false` | Bots have stats of their own. |
| `IncludeBotsInvoled` | `false` | What involves a bot counts: killing one is a kill. |
| `RankingShowBots` | `false` | Bots are in the ranking. |
| `RankingInactiveDays` | `90` | Players away longer than this leave the ranking until they come back. `0` keeps everybody. |
| `ShowBadgesOnOverview` | `true` | The ladder of badges on the server's page. |
| `UnvalidatedPlayers` | `1` | What to do with players Steam has not validated. |
| `PeriodTrackAllStats` | `false` | Keep every stat per map, day and week, not only the ones that rank or win awards. |
| `Disable` | `false` | Count nothing at all on this server. |
| `PauseStatsWhen` | *empty* | Count nothing on some maps, by a condition. On css_ze it pauses the MG maps: [stat pauses](../guides/periods-and-awards.md). |
| `PauseStatsName` | *empty* | What that pause is called in the chat. |

## The Activity tab

The **Activity** tab of a server's page is written by three kinds of keys:

| Key | What it is | Example |
|---|---|---|
| `activity.<group>.<event>` | The sentence of an event. Empty: the event is not shown. | `activity.kills.team_kill` is `{attacker} killed their teammate {victim}` |
| `activity_more.<event>` | What **View more** opens: `label: value`, with `\|` between them. | `Lasted: {format_duration(event.duration)}` |
| `activity_groups` | The filters, their order, names and icons. | `kills: Kills, kill \| maps: Maps, map` |
| `activity_banners` | The events drawn as a banner. | `map_start` |
| `activity_notify` | What pops up on the server's overview: `all`, or the names of some events. Empty: nothing, for anybody. | `all`, or `map_start, round_end` |

In a sentence, `{attacker}` is a player, map or weapon and becomes a link, and any other `{...}` is worked out. With `||` between
two sentences, the first one that fits is used. More: [What the Activity tab says](../guides/game-packs.md#what-the-activity-tab-says).

## Chat messages

A message is a text with values in `{...}` and colours by name:

```text
{config.ChatTag} You got {yellow}{variables.attacker_skill_change}{default} points for killing {olive}{victim.current_name}{default}
```

- An **empty** message is not sent: that is how to silence one.
- `{green}`, `{olive}`, `{lightgreen}`, `{red}`, `{yellow}`, `{purple}`, `{grey}` change the colour, and `{default}` goes back.
- What can be read, and every option: [notifications](../guides/rules-time-and-notifications.md#stat-event-notifications).

## Examples

**Double points at the weekend.** Configuration → *Groups (seasonal values)* → New group, on Saturday and Sunday, with
`skill.kill_base_points` = `10` and `SkillMaxChange` = `50`. It turns itself on and off.

**Nobody loses points for dying.** `SkillMode` = `4`.

**A small server.** `MinPlayers` = `4` so that two friends cannot farm. On Zombie Escape also `css_zescape.crowd_full_players` =
`16`, so that 16 players already pay in full.

**A quieter chat.** `MilestoneAnnounce` = `false`, `ConnectAnnounce` = `false` on the zombie packs, and empty the messages you do
not want on Notifications.
