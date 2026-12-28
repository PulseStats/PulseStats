# Tests and CI

## Running the tests

```bash
python -m pytest tests/test_<area>.py          # one area: fast
python -m unittest discover -s tests -t .      # everything: several minutes
```

The tests need no MySQL and no network: they start a real daemon (real TCP server) against an in-memory database.

| What you changed | Run |
|---|---|
| a game plugin or a pack | `tests/test_plugin_contract.py`, `tests/test_pack_scenarios.py` |
| rules and expressions | `tests/test_config_formulas.py`, `tests/test_loops.py` |
| the web API | `tests/test_web_api.py` (the biggest: several minutes) |
| settings | `tests/test_config.py` |
| the website's styles | `tests/test_panel_styles.py` |
| the website's code | `cd web && npm test` (`web/tests`: what the editors write back, links, columns, formats) |

## What the special tests check

- **`test_plugin_contract.py`** reads the SourceMod plugins' source and checks it against the daemon: the protocol
  version, and that every event, event field and info a plugin sends is declared in its pack.
- **`test_plugin_json.py`** compiles the string encoder of `pulsestats_core` as C++ (skipped without a C++ compiler)
  and checks that the daemon can read what it writes for any bytes a player can put in a name or a chat line.
- **`test_pack_scenarios.py`** runs the scenarios each pack carries in its own `tests` section
  ([A pack's own tests](../guides/game-packs.md#a-packs-own-tests-tests)). `tests/packs.py` gives every test the
  packs: `ALL_PACKS`, `load_pack`, `start_pack_server`.
- **`test_web_api.py`** drives the web API's ASGI app directly (`tests/WebClient.py`) over the in-memory daemon.
- **`test_panel_styles.py`** checks that `web/src/styles.css` parses: a lost `}` is only a warning for the build,
  but it silently switches off every rule after it.

## Other checks

```bash
ruff check .                                              # lint (pyproject.toml)
python tools/import_pack_to_defaults.py --pack games/css_ze.json --dry-run    # a pack is valid
cd web && npm run build                                   # the website type-checks and builds
mkdocs build --strict                                     # the docs: no broken link or anchor
python tools/ci_db_smoke.py                               # the whole flow against a real MySQL
```

## CI

| Workflow | Checks |
|---|---|
| `ci.yml` | ruff, every pack, the workflows (actionlint), both Dockerfiles (hadolint), both compose files, the installers; the website build; a real MySQL; then the Docker image, installed with `install.sh --build` |
| `tests.yml` | the tests on Python 3.13 (with coverage), only on demand: when a PR is approved, when the `run-tests` label is added to one, or by hand (Actions → Tests → Run workflow). A tag runs them too, and neither the release nor its Docker image is published when they fail |
| `sourcemod.yml` | compiles every plugin with `spcomp -E` (a warning fails it) |
| `docs.yml` | builds this site with `--strict` |

Dependabot opens a weekly pull request for the GitHub Actions and for `requirements-dev.txt`.
