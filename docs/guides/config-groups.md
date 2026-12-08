# Config groups (seasonal values)

!!! abstract "In short"
    - A **config group** sets config values only some of the time: double points every Christmas, a weekend happy
      hour, a tournament next Saturday.
    - While a group is on, its values win over the server's own. When it goes off, the server goes back to what it
      was, and nobody has to remember to change anything back.
    - Make one on the website: open a server, then **Configuration → Groups (seasonal values) → New group**.

## What a group is

A group has:

| | |
|---|---|
| **Name** | Its handle, unique on the server (`christmas`). Rules can ask whether it is on: `"christmas" in server.config_groups`. |
| **What it sets** | Config keys and the values they have while the group is on: `SkillMode = 2`, `MinPlayers = 0`. A key the server does not have yet is fine (`XmasMessage`): a pack's rules and messages read it as `config.XmasMessage`. A key the server has keeps its type (a number stays a number). |
| **Mode** | *On its schedule*, *On now* (until somebody turns it off) or *Off* (kept for next time). |
| **Schedule** | See below. |
| **Priority** | When two groups that are on set the same key, the higher priority wins (then the name). |

## The schedule

Every part is optional, and every part that is filled in has to hold. **All times are UTC**, like the
[periods](periods-and-awards.md).

| Part | Example | |
|---|---|---|
| **From / Until** | 12 Dec 2026 18:00 – 12 Dec 2026 23:00 | A window. The *until* moment is not part of it. |
| **Every year** | 20 Dec – 3 Jan | With *every year* on, only the month, day and time of *From* and *Until* count, so the group comes back every year. A window may cross the new year. |
| **Only on** | Sat, Sun | Only on those days of the week. |
| **Every day from / to** | 20:00 – 02:00 | Only between those times. A range whose end is before its start runs past midnight, and the hours after midnight belong to the day it **started** on: *Friday, 20:00 – 02:00* is on at 01:00 on Saturday, and off at 01:00 on Friday. |

The panel has ready-made schedules for Christmas, Halloween, weekends and an evening happy hour.

The daemon reads and checks the groups every 30 seconds (so a row you add, change or delete in SQL needs no restart),
after every change made in the panel, and when it starts (so a group whose window started while the daemon was down is
on at once). Each change is written to the log:
`[css1] config group 'christmas' is on`.

## Where the values come from

A group that is on is the strongest layer of a server's configuration:

1. the config groups that are on now
2. the server's own values (overrides)
3. the `ServerConfig_Default.*` settings
4. the game's defaults (its pack's `server_config`)
5. the defaults a plugin registered

On the **Values** tab, a key a group sets says so (*group: christmas*) and shows the value the server goes back
to when the group is off. A group's values are never written into the server's own values. They are also left
out of a pack generated from the server, so a pack made in December does not keep Christmas all year.

A group can also set the daemon's own switches, `MinPlayers` for example. The game plugin hears about the change
the way it does when you edit the value by hand.

## Examples

Double points over the holidays, with a message the pack's round-start notice can show:

```sql
INSERT INTO pulsestats_config_groups (server_id, name, config_values, yearly, starts_at, ends_at)
VALUES (1, 'christmas', '{"SkillMode": 2, "XmasMessage": "{green}Merry Christmas: double points!"}',
        1, '2000-12-20 00:00:00', '2000-01-03 00:00:00');
```

No minimum number of players on Friday and Saturday nights:

```sql
INSERT INTO pulsestats_config_groups (server_id, name, config_values, weekdays, daily_from, daily_until)
VALUES (1, 'weekend_nights', '{"MinPlayers": 0}', '[4, 5]', '20:00', '02:00');
```

A rule that does something only while a group is on:

```json
"enabled": "\"christmas\" in server.config_groups"
```

A row written by hand that is not valid (a schedule with no condition at all, half a daily range) is skipped,
and the log says why. The panel does not accept one.
