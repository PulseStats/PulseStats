# Common tasks

Ready-made answers to what people most often want to change. Each one says where to click on the website; the JSON
shows what the website writes, which is also what you would put in a [game pack](game-packs.md).

!!! tip "Where things are on the website"
    Open a server in the sidebar. **Configuration** holds the numbers its rules read. **Entity types → a type →
    Definitions** holds its stats and their rules. **Periods** and **Awards** hold the period types and the award
    definitions. You need an account whose role can manage them (an Administrator or a Manager).

## Change how many points something is worth

The shipped packs keep their numbers in the server's **config**, so most changes are one value:

1. Open the server, then **Configuration**.
2. Find the key, e.g. `css_zescape.zombie_kill_skill_points` (Zombie Escape: points for killing a zombie), and
   change its value. Each key says what it does under its name, and the search finds a key by that text too.
3. Save. It applies to the next event, no restart.

The keys a pack reads are listed in its `server_config` section. A rule reads one as
`config.css_zescape.zombie_kill_skill_points`.

## Add a simple counter

"Count every player's kills on de_dust2":

1. **Entity types → Players → Definitions → New stat**.
2. Key `dust2_kills`, name *Kills on Dust II*, type *int*, initial `0`, tick *Leaderboard* to rank players by it.
3. Add a rule: on event `player_death`, participant `attacker`, operation *increment*, value:

```json
{
  "entity_type": "player", "stat_key": "dust2_kills", "display_name": "Kills on Dust II", "is_leaderboard": true,
  "value_config": {
    "type": "int", "initial": 0,
    "events": {
      "player_death": {
        "role": "attacker",
        "increment": [
          { "if": "map.target_name == 'de_dust2' and attacker.target_name != victim.target_name", "then": 1 }
        ]
      }
    }
  }
}
```

`map` is a participant of `player_death`, like `attacker`, `victim` and `weapon` (the event type lists them). The
condition also skips suicides; without an `else`, nothing changes when it is false. Use **Check** before saving.
More: [Rules and expressions](rules.md).

## Add a ratio (K/D)

A **derived** stat is computed when it is read, from the other stats, and never stored:

```json
{
  "entity_type": "player", "stat_key": "kdr", "display_name": "K/D",
  "value_config": { "type": "float", "initial": 0, "formula": "round(stats.kills / stats.deaths, 2)" }
}
```

A division by zero gives `0`, so a player with no deaths yet is not an error.

## Give an award every week

"The three players with the most kills each week":

1. **Awards → Add an award**.
2. Period *week*, entity type *player*, value `kills`, keep the top **3**.

```json
{ "period_kind": "week", "award_key": "killer_of_the_week", "display_name": "Killer of the week",
  "entity_type": "player", "value_expression": "kills", "top_n": 3 }
```

It is given when the week ends (Monday 00:00 UTC) and shown on the **Awards** page and the winners' profiles. An award can rank any expression over the
stats (`kills + headshots * 2`) and any entity type (the map played most this week). More:
[Periods and awards](periods-and-awards.md#awards).

## Show who uses a weapon the most

The shipped packs already do it for every weapon, team, hit group and map: open a weapon's page and the **Most …
kills** blocks are on its Overview, each with a tab of its own. To change them:

1. **Entity types → Weapons → Definitions → Rankings on its pages → Edit**.
2. **Add a ranking**: ranks *Players*, by *Every stat about it* (every player stat tagged as being about that
   weapon: its kills, its headshots), or by *One stat* with a key such as `kills_{target_name}`, which is
   `kills_p90` on the P90's page and `kills_ak47` on the AK-47's.
3. Give it a title if you want one (`Best with the {name}`), and save. Every weapon's page has it now.

To change only one weapon, open its page and use **Rankings** at the top: switch off a ranking its type gives it,
or add one of its own. In a pack, the same thing is `data.links` on the type or `links` on one entity:

```json
{"code": "weapon", "data": {"links": [{"entity_type": "player", "category": "weapon"}]}}
{"entity_type": "weapon", "target_name": "p90", "links": [
  {"entity_type": "player", "stat_key": "kills_p90", "display_name": "Most P90 kills"}]}
```

See [Rankings on an entity's page](stat-presentation.md#rankings-on-an-entitys-page-links) for every option.

## Run a 30-day season

Add a period type that lasts 30 days. Its rankings restart every 30 days while the all-time stats keep growing:

1. **Periods → Add a period**.
2. Kind `season`, name *Season*, every **30** days, level **50** (wider than a week).

```json
{ "kind": "season", "display_name": "Season", "interval_days": 30, "level": 50 }
```

Then give it awards like the weekly one above. If you prefer to really **reset** stats on a date, use a
[schedule](schedules.md) with the `reset_stats` action.

## Clean out players who stopped playing

A [schedule](schedules.md) with the `delete_entities` action, entity type `player`, `older_than_days` = `90`, every
24 hours: **Schedules → New schedule**.

## Count stats when the server is almost empty

By default every player counts. If you set `MinPlayers` (so that 2 players farming each other at night do not
count), raise it in **Settings → `ServerConfig_Default.MinPlayers`** for every server, or per server in its
**Configuration**. `sm_pulsestats_status` on the game server says whether stats are counted right now.

## Change the chat message after a kill

The messages players see are part of each stat's rule (`notification`), with placeholders and colours:

```json
"notification": {
  "attacker": "{config.ChatTag} You got {yellow}{variables.attacker_skill_change}{default} point(s) for killing {victim.current_name}"
}
```

Edit it in the stat's rule on the website. Every placeholder and colour: [Stat event
notifications](rules-time-and-notifications.md#stat-event-notifications). The tag at the start is the config value
`ChatTag`.

## Announce milestones ("Alice just reached 1,000 kills!")

The shipped packs already do: a player's kills going over a round number, and a badge earned ("Alice just earned the
Veteran badge!"), are announced to everybody. On a server's **Configuration**, `MilestoneAnnounce` turns it on or off,
and `MilestoneKills` are the numbers, a list (`100, 500, 1000`) or one number for every multiple of it (`1000`); empty
announces nothing. The points are announced as the badges they earn: move a badge's **Needed** to move the line. To announce another stat, give it a `notification` of its own: [a stat's own
notification](rules-time-and-notifications.md#a-stats-own-notification-milestones).

## Make a copy of a server's setup for another server

**Game packs → Make a pack** turns a server's definitions and config into a pack, saved in `games/`. Then **Load a
pack** on the other server. See [Game packs](game-packs.md).

## Add a staff account

**Panel users → New user**, then choose a role: **Moderator** to watch servers and moderate players, **Manager** to
run the servers and their stats, **Administrator** for everything. See
[Users, roles and permissions](../website/users-and-roles.md).

## Make the website private

**Settings → `WebAPI.AnonymousRole`** = empty, then `docker compose restart pulsestats`. Every page then needs a login.
