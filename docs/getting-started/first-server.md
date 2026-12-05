# Connect a game server

!!! tip "Which plugin and which pack?"
    [Install for your game](../game-servers/install-by-game.md) has one line per game: the plugin to copy and the pack to load.

This page connects a game server to a PulseStats you just installed, using a Counter-Strike: Source server as the
example. It takes about fifteen
minutes. Other games work the same way with their own plugin and game pack.

## 1. Add the game and the server

1. Sign in to the website as `admin`.
2. Open **Games** in the sidebar and click **New game**. Fill in:
    - **Name**: `Counter-Strike: Source`
    - **Short name**: `css` (letters, digits and `_`; it appears in URLs)
3. On the new game's card, click **+ Server** and fill in:
    - **Name**: what visitors see, e.g. `My Zombie Escape`
    - **Short name**: `ze1` (used in URLs, `/servers/ze1`)
    - **Address** and **Port**: the game server's public IP and port, e.g. `203.0.113.10` and `27015`
    - **Game pack**: your game's pack (the table below). It is picked for you when the game's short name is the
      pack's (`css`, `tf2`, `l4d2`...), and loaded into the server the moment it is created
4. Save. The website shows the server's **token** once:

    !!! warning "Copy the token now"
        Only its fingerprint is stored, so it can never be shown again. If you lose it, open the server's
        **Configuration** page and click **New token**: the old one stops working at once, and a game server still
        connected with it is disconnected.

The daemon loads the new server immediately: no restart.

## 2. Load a game pack

A new server knows nothing about the game yet. A **game pack** gives it its entity types, stats, events, rules,
periods and awards in one click. If you picked one in step 1, it is already loaded: the dialog that showed the token
said what went in, and this step is only for loading another one later.

1. Open the server (its name in the sidebar).
2. Click **Load a pack** and choose:

| Your server runs | Pack | Game plugin |
|---|---|---|
| Counter-Strike: Source (classic modes) | `css_default.json` | `pulsestats_css` |
| a zombie mod with ZombieReloaded (Zombie Riot, Zombie Plague...) | `css_zombie.json` | `pulsestats_zombie` |
| Team Fortress 2 | `tf2.json` | `pulsestats_tf2` |
| Left 4 Dead / Left 4 Dead 2 | `l4d.json` / `l4d2.json` | `pulsestats_l4d` |
| Day of Defeat: Source | `dods.json` | `pulsestats_dods` |
| Counter-Strike: Global Offensive | `csgo.json` | `pulsestats_csgo` |
| Half-Life 2: Deathmatch | `hl2mp.json` | `pulsestats_source` |
| Half-Life 2 Capture the Flag | `hl2ctf.json` | `pulsestats_source` |
| Insurgency: Modern Infantry Combat | `insmod.json` | `pulsestats_insmod` |
| Zombie Panic! Source | `zps.json` | `pulsestats_source` |
| Age of Chivalry | `aoc.json` | `pulsestats_source` |
| NeoTokyo | `nts.json` | `pulsestats_source` |
| CSPromod | `csp.json` | `pulsestats_source` |
| Fistful of Frags | `fof.json` | `pulsestats_source` |
| Fortress Forever | `ff.json` | `pulsestats_source` |
| The Hidden: Source | `hidden.json` | `pulsestats_source` |
| Battle Grounds 2 | `bg2.json` | `pulsestats_source` |
| Stargate: The Last Stand | `sgtls.json` | `pulsestats_source` |
| Dystopia | `dystopia.json` | `pulsestats_source` |
| Nuclear Dawn | `nd.json` | `pulsestats_nd` |
| Pirates, Vikings and Knights II | `pvkii.json` | `pulsestats_pvkii` |
| GoldenEye: Source | `ges.json` | `pulsestats_ges` |
| Dino D-Day | `dinodday.json` | `pulsestats_dinodday` |
| another Source game or mod (see [Supported games](../game-servers/games.md)) | its own pack, or `source_default.json` | its own plugin, or `pulsestats_source` |
| Zombie Escape | `css_ze.json` | `pulsestats_zombie` + srcdslab's `BossHP` (2.1.0 or newer) |

You can change anything the pack defined later. See [Game packs](../guides/game-packs.md).

## 3. Allow the server's IP

The daemon only accepts game servers whose IP is in **PulseStats.WhitelistedIPs** (plus `127.0.0.1`).

1. Open **Settings**, find `PulseStats.WhitelistedIPs` and set it to a JSON list:

    ```json
    ["203.0.113.10"]
    ```

    Ranges work too: `["203.0.113.0/24", "198.51.100.7"]`.

2. Restart the daemon so it reads the new value:

    ```bash
    docker compose restart pulsestats
    ```

!!! note "Game server on the same machine as Docker?"
    Its connection reaches the container from Docker's network, not from `127.0.0.1`. Add Docker's private range:
    `["172.16.0.0/12"]`. See the [FAQ](../help/faq.md#the-game-server-is-on-the-same-machine-as-pulsestats-what-do-i-whitelist).

## 4. Install the plugins

On the game server (SourceMod 1.12 or newer):

1. Install the **socket extension**:
   [srcdslab/sm-ext-socket releases](https://github.com/srcdslab/sm-ext-socket/releases). Copy its
   `extensions/` files into `addons/sourcemod/extensions/`.
2. Copy the plugins into `addons/sourcemod/plugins/`:
    - `pulsestats_core.smx` (always)
    - **one** game plugin, the one of your game: `pulsestats_css.smx`, `pulsestats_zombie.smx`, `pulsestats_source.smx`
      or another game's own (see the table above)
    - `pulsestats_commands.smx` (optional: `!stats`, `!top`, `!rank`...)
    - for Zombie Escape: srcdslab's BossHP 2.1.0 or newer, from [its releases](https://github.com/srcdslab/sm-plugin-BossHP/releases)
3. Restart the map (or the server) once. This creates `cfg/sourcemod/pulsestats_core.cfg`.
4. Edit `cfg/sourcemod/pulsestats_core.cfg`:

    ```text
    sm_pulsestats_host "203.0.113.5"        // the machine that runs PulseStats
    sm_pulsestats_port "27132"
    sm_pulsestats_token "the-token-you-copied"
    ```

5. In the server console: `sm_pulsestats_reconnect` (or change the map).

Where the `.smx` files come from, and everything else about the plugins: [Install the plugins](../game-servers/install.md).

## 5. Check

- In the game server console, `sm_pulsestats_status` shows **ready** and the server id.
- `docker compose logs pulsestats` shows `Server My Zombie Escape (...) authenticated successfully.`
- On the website, the server's dot in the sidebar turns green and the players appear under **Online now**.
- Play a round: your kills and damage show up in chat and on your profile.

Something is not working? [Troubleshooting](../help/troubleshooting.md) has a checklist for exactly this step.

## What next

- [Make it reachable over HTTPS with a domain name](../install/reverse-proxy.md).
- [Give players their country flag](../help/faq.md#how-do-i-show-the-players-country-and-flag) and their
  [Steam picture](../help/faq.md#how-do-i-show-the-players-steam-avatars).
- Change the points of a kill, add a stat: [Rules and expressions](../guides/rules.md).
- Customise the website: [Customising the website](../website/customising.md).
- Add staff accounts: [Users, roles and permissions](../website/users-and-roles.md).
