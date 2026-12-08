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
