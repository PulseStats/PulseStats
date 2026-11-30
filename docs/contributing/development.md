# Development

```bash
pip install -r requirements.txt -r requirements-dev.txt     # the daemon, then the pinned check tools (ruff, coverage)
python -m unittest discover -s tests -t .     # unit and end-to-end tests: a real TCP server, an in-memory database
ruff check .                                  # lint (settings in pyproject.toml)
python -m coverage run -m unittest discover -s tests -t . && python -m coverage report    # the same tests, with coverage
python tools/ci_db_smoke.py                   # the whole flow against a real MySQL (PULSESTATS_DB_* variables)
```

The panel has its own checks (see [`web/README.md`](https://github.com/Dolly132/PulseStats-Dev/blob/main/web/README.md)):

```bash
cd web && npm install
npm run typecheck                             # tsc --noEmit
npm run build                                 # type-check and bundle into web/dist/
```

`tests/test_web_api.py` covers the web API end to end without MySQL and without an HTTP server: the ASGI app is
driven directly (`tests/WebClient.py`) over the in-memory daemon, with `tests/MemoryWebRepository.py` standing in for
the panel's tables.

`tests/test_plugin_contract.py` reads the SourceMod plugins' source and checks them against the daemon: the protocol
version and push limits of `pulsestats_core.sp`, and for each game plugin that its `FALLBACK_SCHEMA` is valid and the
same as its pack in `games/`, and that every event, event key and info it sends is declared there. Which packs a
plugin goes with is the packs' own `tests.plugins` ([A pack's own tests](../guides/game-packs.md#a-packs-own-tests-tests)).

**The packs in the tests** (#146). `tests/packs.py` is how a test reaches them: `ALL_PACKS` (every file of `games/`),
`load_pack`, and `start_pack_server`, a daemon running one pack the way a clone of the defaults sets a server up
(its config, period types, awards, schema and seeded entities). A test about "every pack" loops over `ALL_PACKS`
rather than naming the three that ship, and what one pack's rules must do is a scenario in that pack, run by
`tests/test_pack_scenarios.py`. `tests/test_integration.py`'s `IntegrationBase` stays the css_default server most
of the suite is written against.

`tests/test_panel_styles.py` checks that `web/src/styles.css` parses: braces that balance, no comment left open
and no selector nested inside another rule. A lost `}` there is only a *warning* from `npm run build`, and what
the browser does with the rules after it is nothing at all - which is how one dropped character switched off a
hundred and thirty lines of styling across two pages (#194).

CI (`.github/workflows/`):
- `ci.yml`: ruff, validation of every `games/*.json`, actionlint on the workflows, hadolint on both Dockerfiles and a
  check of both compose files; the documentation site (`mkdocs build --strict`); the tests on Python 3.11 / 3.12 / 3.13 (coverage in the run summary on 3.12); the MySQL
  smoke test; then the Docker image (amd64 + arm64), pushed to `ghcr.io/<owner>/<repo>` from `main` and `v*` tags;
- `sourcemod.yml`: compiles the plugins with SourceMod 1.12 (a warning fails the build) and keeps the `.smx` files as an
  artifact.

Dependabot (`.github/dependabot.yml`) opens one weekly pull request for the actions and one for `requirements-dev.txt`.

GitHub does not block merging a pull request whose checks failed on this repository (a private repository needs GitHub
Pro for branch protection), so look at the checks before merging.

Schema changes: `schema.sql` can only create tables. Change an existing table with a numbered file in `migrations/`
(`001_add_column.sql`), applied once in name order and recorded in `pulsestats_schema_migrations`.

Layout: `pulsestats/` the daemon (`core/` config, database, repository, TCP server · `api/game/` the requests ·
`server/` · `entity/` · `event/` · `player/` · `period/` · `resolvers/` the rule engine · `utils/`) · `schema.sql` and
`migrations/` · `games/` packs · `tools/` import, clone, smoke test · `tests/` · `sourcemod/` the plugins ·
`pulsestats_images/` flags, weapons and hitgroup pictures for the website, served under `/api/images/` (copied into
the Docker image; uploads go to a volume) · `docs/` this documentation site (`mkdocs.yml`).
