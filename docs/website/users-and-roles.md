# Staff accounts and roles

!!! abstract "In short"
    - Who may do what on the website. A **role** is a list of permissions; every account has one role.
    - Four roles exist from the start: **Administrator**, **Manager**, **Moderator** and **Viewer**. Visitors who are not signed in get Viewer.


## Users, roles and permissions

Four tables: `pulsestats_web_roles`, `pulsestats_web_users`, `pulsestats_web_sessions`, `pulsestats_web_audit`.

A role owns a list of permissions; a route asks for exactly one (`servers.manage`, `players.view`...). `"*"` is
everything and `"servers.*"` is a whole group, so a role can say "everything about servers, including what we add
later". `GET /api/roles/permissions` returns the catalog with a description per permission, which is what the panel's
role editor renders.

In the panel, **Users → New user** and **Roles → New role** / **Edit** open a form in a dialog. A new user is given
a name, a username and a password (with a button to show it and a strength meter), and a role picked from cards that
say what each one allows. A role's permissions are switches grouped by area, each group with an **Everything** switch
(its wildcard, `servers.*`, plus by name the few that wildcard does not cover: `hidden.view` in the panel's group,
`roles.view`, `roles.manage` and `audit.view` in the users') and a count of what is on. What was done, or why the API refused it, comes as a
notification; a refusal while filling a form stays in the dialog, beside what can be fixed.

The built-in roles are created on the first start (editable, not deletable):

| Role | What it is for |
|---|---|
| **Administrator** | everything, including panel users and settings (it always keeps `*`) |
| **Manager** | runs the servers: schema, entities, players, schedules, countdowns, server configuration, hidden servers |
| **Moderator** | watches the servers and moderates players (privacy flags), sees player IPs, the event log and the staff-only entity types |
| **Viewer** | read-only, and the role visitors get when they are not signed in (`WebAPI.AnonymousRole`) |

`WebAPI.AnonymousRole` is what makes the public stats pages work: a request without a session is not an error, it
is simply a viewer with that role's permissions. Set it to `""` and the whole site needs a login. Hidden games,
hidden servers and hidden stats are only ever serialized for someone holding `hidden.view` (hiding a game hides its
servers too), and player IPs (plus the profiles of players who set `hide_profile`) need `players.view_sensitive`.
Without it such a player is **Hidden player** wherever a row about somebody else has to stay (the opponents of a profile,
the chat log), and no search or filter finds them by their name or their SteamID.

**Players and the other entities.** Deleting an entity takes `entities.manage`; a player, whose whole history goes too, takes
`players.manage` as well. Correcting a player's values takes `entities.manage` and `players.view`. So a role that looks after the weapons and the maps (`entities.manage`) cannot delete a player.

**Staff-only entity types.** An entity type's editor (**Who sees it**) keeps a type for staff: the chat messages, for
example, read by the people who moderate and not by every visitor. Such a type (`data.restricted`) is left out of the
listings, of a profile's chat history and favourites, of the periods' counters, of the awards and of the server's best,
and its pages are a 404, for every role without `entities.view_restricted` (or `hidden.view`, which sees everything).
Moderator and Manager have it, Viewer does not. A role created by an older version does not have it yet: give it to the
Moderator role (and any role of your own that is staff) in the role editor. **Hidden** in the same list is the stricter
choice, for `hidden.view` only: the event log leaves such a type's roles out for a role that reads the log without it.
Either survives the plugin applying its pack again on the next connect.

What a period is about is always public: with the maps' type kept for staff or hidden, the periods, their awards and the
charts still name the map each one was played on. Only the type's own pages and listings are closed.

A filter sub-type (the Nemesis maps of the maps) follows the type it filters. What another entity says about itself
stays: a player's `clan` is an info of the player, with its own hidden flag.

**What a visitor is not shown about the daemon**. The site is stats; how the daemon goes about producing
them is the team's business, and a reader has no use for it. So the operator half of it is behind a permission
rather than on the public pages:

| What | Who sees it |
|---|---|
| `GET /api/overview`'s `entities_cached` and its `daemon` block (the flush interval, the port the game servers connect to) | `settings.view` |
| The event types a server knows — the "Events" page's schema half, and the card of them on a server's overview | `definitions.manage` (the raw log beside it needs `events.view`, so the page as a whole is staff-only) |
| Which events move a stat, a definition's `hidden` / `derived` / `scoreboard` flags, "in memory", "not cached", "no auto-create", a type's JSON | `definitions.manage` |

A player's SteamID in its other three spellings (`STEAM_X:Y:Z` as the game's servers write it, `[U:1:N]`, the account id) is on their profile's
About for everybody: each is worked out from the SteamID64 the page already shows.

The numbers themselves are untouched: a stat means the same thing to a visitor and to an administrator, and the
panel's own pages simply have one tile, one column or one card fewer.

On the very first start, when there is no user yet, an administrator is created: username
`WebAPI.BootstrapAdminUsername` (default `admin`), password from `PULSESTATS_WEB_ADMIN_PASSWORD` or generated and
written to `updates/admin-password.txt` (`/app/updates/admin-password.txt` in Docker), which only the daemon's user can
read. It is never in the log; only when the file cannot be written is it printed once on stderr. Change it after the
first sign-in and delete the file. Passwords are stored as PBKDF2-SHA256; a login returns an opaque session token (cookie
for the browser, `Authorization: Bearer <token>` for a script) of which only the SHA-256 is stored, the same way a
game server's token is. Every write is recorded in `pulsestats_web_audit` with who did it and from where; a setting
that is a credential (`Steam.WebAPIKey`) is masked there, down to its last four characters.

A few rules keep the permissions honest:

* A role or a user can only be given what the person doing it holds: `users.manage` or `roles.manage` alone cannot
  create an administrator, and a user can only be edited by someone whose role covers theirs. `*` is only covered by
  `*`: a role with every single permission is not an administrator and cannot make one.
* The `WebAPI.*`, `PulseStats.*` and `Logging.*` settings (who gets in, where the daemon listens and logs, which game
  servers may connect) can only be written by a role with `*`.
* A browser write (session cookie) must carry an `X-Requested-With` header, which the panel always sends and another
  site cannot add: that is the CSRF protection on top of the `SameSite=Lax` cookie. A script using
  `Authorization: Bearer` does not need it.
* Failed sign-ins are throttled (`WebAPI.MaxLoginAttemptsPerMinute`, 10 by default) per client address, and per
  address and username: signing in to your own account clears your address, not the guesses it made at another
  one. An IPv6 address counts by its /64. A sign-in is counted as soon as it starts, so parallel requests do not
  get around it, and only a couple of passwords are checked at a time, so a burst of logins queues instead of
  slowing the whole website down. The current password asked for when you change yours counts as a sign-in too.
* A username is never locked for everybody: when it fails ten times the limit in a minute, from many addresses,
  only the addresses that already failed for it are refused. You can always sign in with the right password from
  an address that has not been guessing.
* The client address is the TCP peer, or the `X-Forwarded-For` of a proxy listed in `WebAPI.TrustedProxies`;
  behind nginx use `proxy_set_header X-Forwarded-For $remote_addr;` so the client cannot prepend an address of
  its choice.
