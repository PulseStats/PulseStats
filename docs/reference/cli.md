# Commands and tools

## The daemon

```bash
python -m pulsestats            # from the repository root (the Docker image runs exactly this)
```

Ctrl+C or SIGTERM disconnect the game servers and write everything in memory before exiting.

## Pack tools (`tools/`)

| Command | |
|---|---|
| `python tools/import_hlstats.py --server <name> --hlstats-server <id>` | Copy one HLstats server into a server (the website's **Import from HLstats** does it too): see [Coming from HLstatsX](../install/from-hlstats.md). `--dry-run` only reports. |
| `python tools/import_pack_to_defaults.py --pack games/css_ze.json` | Import a pack into its game's **defaults** (the template new servers are cloned from). `--dry-run` only validates it. |
| `tools/clone_defaults.sql` | Copy a game's defaults into a server. |
| `python tools/ci_db_smoke.py` | The whole flow against a real MySQL (CI uses it). |
| `python tools/load_test.py` | Push a lot of events at a daemon to see how it holds up. |
| `python pulsestats_test_client.py` | A fake game server for trying the protocol by hand. |

With Docker, run them inside the container: `docker compose exec pulsestats python tools/import_pack_to_defaults.py ...`.
See [Game packs](../guides/game-packs.md).

## Game server console

| Command | |
|---|---|
| `sm_pulsestats_status` | The connection, the server id, every player's state, and whether stats are counted (MinPlayers). |
| `sm_pulsestats_reconnect` | Reconnect now (after changing `sm_pulsestats_host` / `_port` / `_token`). |
| `sm_pulsestats_pause [1\|0]` | Pause (or renew the pause of) the ranking for an event, or resume it; no argument shows it. Flag `h`. See [Pausing the ranking for an event](../game-servers/configuration.md#pausing-the-ranking-for-an-event). |

The player commands are on [Player commands](../game-servers/commands.md).

## Docker

```bash
./install.sh                                   # install, or upgrade after git pull
docker compose ps                              # what runs, and its health
docker compose logs -f pulsestats              # the daemon's log
docker compose restart pulsestats              # apply a setting that needs a restart
docker compose exec db mysql -upulsestats -p pulsestats
docker compose down                            # stop (data kept)
```
