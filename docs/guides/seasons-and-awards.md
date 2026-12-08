# Seasons, periods and awards

## Periods

A **period** is a window of time in which PulseStats counts stats separately, on top of the all-time totals. Each
period has its own leaderboard, so a newcomer can win "this week" even if they are far from the top all-time.

The shipped game packs come with these:

| Period | Starts | Ends |
|---|---|---|
| **Map** | when a map starts | when it ends |
| **Round** | when a round starts | when it ends |
| **Day** | every day at 00:00 UTC | 24 hours later |
| **Week** | every Monday at 00:00 UTC | 7 days later |

On the website, open a server and **Periods** to see the ones running now (with live numbers) and every past one.
Periods fit inside each other: a map belongs to the day it was played in, a day to its week.

## Awards

An **award** is given automatically to the best players (or maps, or anything else) of a period when it ends. For
example: *best zombie killer of the map*, *player of the week*, *most played map of the day*.

Open a server, then **Awards**: *who holds what* shows the current winner of every award, and the history lists
every award ever given. Players also see their awards on their profile and with `!awards` in game.

### Finding awards

The **Awards** page can answer most questions about who won what. Every search is part of the page's address, so
you can copy the link and send it to someone.

- **Search every award** lists every award given, newest first. Narrow it by:
    - **who won it** (a name or a SteamID),
    - **the award**, picked from the list or found by typing part of its name (*killer* finds every killer award),
    - **More filters**: the kind of period (map, day, week) and then **one** of its recent periods - say, the map
      that was played an hour ago -, the map it was won on, what won it (players, maps, weapons, clans), the
      placing, and a date range.

    You can also read it **oldest first** or by **highest value** (the biggest winning scores first: pick one award
    for this).
- **Leaders** is the medal table: who has won the most, with their gold, silver and bronze medals, most golds first.
  The same filters work here, so you can see *who won the most this month*, *who won the most on ze_mako* or
  *which map wins "map of the day" most often*. **Their awards** on each row opens the list of what they won.
  Players who hid their rank or their profile are not in the medal table, as on the leaderboard.

A player who hid their rank or their profile keeps the awards they win: the place and the value stay on the podium, under
the name **Hidden player**, with no picture and no link. They are left out of what ranks people (who holds an award, the
counters of a period), and searching their name finds nothing. Staff with `players.view_sensitive` see who it is.

Awards are also one click away from the pages they are about:

- a **period**'s page (a map that was played) has **See these awards in the awards log**,
- a **map**'s, a weapon's or a clan's page has an **Awards** tab: the awards it won and, for a map, the awards won
  on it, with **Who won the most here**,
- a **player**'s profile has an **Awards** tab you can search by award, kind of period and dates.

### Add an award

**Awards → Add an award**, then choose:

- the **period** it is given for (map, day, week...),
- **what is ranked**: a stat (`kills`) or a formula over stats (`kills + headshots * 2`),
- **how many** winners (the top 3, say),
- optionally a **minimum** value to be ranked at all.

It is given the next time such a period ends.

## Seasons

A season is a longer period, like 30 days, with its own rankings and awards. Add one in **Periods → Add a period**,
with a length in days. See [Run a 30-day season](recipes.md#run-a-30-day-season).

If you want to **wipe** the stats at the start of a season instead (everyone back to zero), use a
[schedule](schedules.md) with the *reset stats* action. Most servers prefer a season period: the all-time stats stay,
and the season ranking restarts on its own.

## Seasonal events (double points at Christmas)

To change **how** points are counted for a while — double points over the holidays, no minimum number of players
on weekend nights — use a [config group](config-groups.md). It turns itself on and off on a schedule, every year
if you want, and the server goes back to its normal values afterwards.

## How long history is kept

The numbers of past periods are kept for 90 days by default (`PeriodCleanupTimeDays` in **Settings**). The periods
themselves and their awards are kept forever.

## More detail

The full description (events that open and close a period, nesting, what exactly is stored, award formulas):
[Periods and awards (reference)](periods-and-awards.md).
