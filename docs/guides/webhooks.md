# Webhooks (Discord announcements)

!!! abstract "In short"
    - A **webhook** posts the awards of every closed period to your community's Discord (or to any URL that takes
      JSON): "Week is over on My ZE server", with each award's podium.
    - One message per closed period, its awards batched in it, and you choose which kinds of period post: the
      days and the weeks, not every map.
    - Set it up on the panel's **Webhooks** page of a server (`servers.manage`), and press **Send a test message**.

Players want to see who won the week without opening the website, and a community lives in its Discord. So the
daemon posts there itself, the moment a period closes and hands out its awards — the one moment only the daemon
sees. A bot polling the website would announce late, or twice.

## Setting one up

1. In Discord: the channel's **Edit Channel → Integrations → Webhooks → New Webhook**, then **Copy Webhook URL**.
2. In the panel: the server's **Webhooks** page, **Add a webhook**. Paste the URL, give it a name, and tick the
   periods it announces (none ticked is every kind that gives awards — on a 24/7 server, every map too).
3. **Send a test message**: a made-up week with one award, in the real layout. The row then says whether it
   worked, and Discord's own reason when it did not ("Unknown Webhook" is a webhook somebody deleted).

A server can have several: the weeks in `#hall-of-fame`, the maps in `#match-results`.

A webhook keeps a period type you delete, shown as *(deleted)* when you edit it, and announces it again if you add
the type back. Untick it to forget it; with nothing left ticked the webhook announces every period.

## What is posted

| Format | Body |
|---|---|
| `discord` (the default) | `content` with the headline and one embed: a field per award with its podium (`1. **Alice** — 42`), how long the period lasted and how many played. Names are escaped (a `*name*` stays a name) and **mentions are disabled** (`allowed_mentions`), so a player called `@everyone` pings nobody. Cut to Discord's limits: 25 awards, 6000 characters. |
| `json` | The announcement as data, for a bot or a script: `{"event": "period_closed", "text", "server": {id, name, short_name}, "period": {id, kind, name, level, scope, scope_type, scope_name, started_at, ended_at, duration, players, offline}, "awards": [{award_key, award_name, rank, entity_type, target_name, winner, value}]}`. A test message has `"event": "test"`. Times are UTC ISO 8601. |

`winner` is the name the entity had when the period closed (a player's last name, a map's display name);
`target_name` is its key (a SteamID64 for a player). A player who hid their rank or their profile keeps their place and
their value, but `winner` is `Hidden player` and `target_name` is `null`.

A period that gave no awards posts nothing, and nor does a period closed at startup (the stale periods a restart
finds): those fire no events either.

## When it fails

Posting is **best effort**, and never in the way of a close:

* It runs in a task and threads of its own, after the period is written and its events fired, with a deadline of a few
  seconds. A slow or dead Discord holds nothing.
* A daemon that stops finishes the posts under way, for 10 seconds at most; what is left then is dropped, with a
  warning in the log.
* A failure (a deleted webhook, a typo, Discord's rate limit) is a **warning** in the log and `last_error` on the
  webhook's row, which the panel shows. It is not retried: the next period posts as usual.
* A redirect is not followed: a webhook answers, it does not send the daemon elsewhere.

## The URL is a secret

Whoever has a Discord webhook URL can post in that channel as anything. So:

* only `servers.manage` (the permission that already holds the server's token) can see or change webhooks;
* the API **never answers the URL**, not even to an administrator: it answers `url_masked` (`https://discord.com/…wxyz`,
  the host and the last four characters). Editing a webhook leaves its URL alone unless you paste a new one;
* the log and the audit log name a webhook by its name and the masked URL.

It is stored as typed in `pulsestats_webhooks.url`, so whoever can read the database can read it, like the rest of
the database.

**https only, to a public host.** The URL is a field somebody types, and a daemon that POSTs wherever it is told is
a way into its own network (`http://169.254.169.254/` is a cloud's metadata endpoint). The same guard as the
player avatars (`pulsestats/utils/outbound.py`, #418): `http://`, `localhost`, private, loopback and link-local
addresses and names like `*.internal` are refused when saved, and the address actually connected to is checked
again on every post, so a name that later resolves to an internal address gets nothing.

## In the database

```sql
-- the days and weeks of server 1 in Discord
INSERT INTO pulsestats_webhooks (server_id, name, url, format, period_kinds)
VALUES (1, 'hall-of-fame', 'https://discord.com/api/webhooks/…', 'discord', 'day,week');
```

| Column | |
|---|---|
| `name` | The operator's handle, unique per server. |
| `url` | https, to a public host. Never answered by the API. |
| `format` | `discord` or `json`. |
| `period_kinds` | The kinds it announces, comma-separated; `NULL` is every kind. |
| `is_active` | Off keeps the row and posts nothing (a test message still goes). |
| `last_sent_at`, `last_ok`, `last_error` | The last post, a real one or a test. |

The daemon reads the rows when a period closes, so a change in the panel or in SQL applies to the next close
without a restart.
