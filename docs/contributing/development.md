# Development setup

!!! abstract "In short"
    - A recent Python 3 for the daemon (the tests run on 3.13), Node.js 22 for the website, a MySQL for running it for real.
    - The tests need no database: they run the daemon against an in-memory one.

## 1. Get the code

```bash
git clone https://github.com/PulseStats/PulseStats.git
cd PulseStats
```

## 2. The daemon (Python)

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
```

`requirements.txt` is what the daemon needs; `requirements-dev.txt` adds the check tools (ruff, coverage), pinned.

## 3. A database to run it against

The quickest is a throwaway MySQL in Docker:

```bash
docker run -d --name pulsestats-dev-db -p 3306:3306 \
    -e MYSQL_DATABASE=pulsestats -e MYSQL_USER=pulsestats -e MYSQL_PASSWORD=dev -e MYSQL_ROOT_PASSWORD=dev \
    mysql:8.4
```

Then a `.env` at the root of the checkout:

```bash
PULSESTATS_DB_HOST=127.0.0.1
PULSESTATS_DB_PASSWORD=dev
PULSESTATS_WEB_ADMIN_PASSWORD=admin-dev-password
```

## 4. Run the daemon

```bash
python -m pulsestats
```

It creates the tables, applies the migrations, and listens for game servers on `127.0.0.1:27132` and for the website
on `127.0.0.1:5000` (the interactive API documentation is at `http://127.0.0.1:5000/docs`). Ctrl+C stops it cleanly.

To have something send events without a game server:

```bash
python pulsestats_test_client.py --token <a server's token>
```

## 5. Run the website

```bash
cd web
npm install
npm run dev            # http://localhost:5173, reloads on save
```

The dev server forwards `/api` to the daemon on `127.0.0.1:5000`, so sign in with `admin` and the password from
`.env`. See [The website's code](website-code.md).

## 6. Check your change

```bash
ruff check .                                   # lint
python -m pytest tests/test_<area>.py          # the tests of what you changed
cd web && npm run build                        # the website type-checks and builds
```

The whole test suite takes several minutes: run the files of what you changed while you work. Details in
[Tests and CI](testing.md).

## Changing the database

`schema.sql` only creates tables (`CREATE TABLE IF NOT EXISTS`). To change an existing table, add a numbered file
to `migrations/` (`019_add_something.sql`): the daemon applies each one once, in name order, when it starts, and
records it in `pulsestats_schema_migrations`.

## Releasing

The daemon, the website and the plugins share one version:

```bash
python tools/version.py 1.2.0     # pulsestats/__init__.py, web/package.json, PULSESTATS_VERSION in pulsestats.inc
git commit -am "chore: 1.2.0" && git push
git tag v1.2.0 && git push origin v1.2.0
```

The tag also runs `ci.yml`, which publishes the Docker image as `1.2.0`, `1.2` and `latest`: `latest`, what the installer
downloads, only moves with a release (a push to main publishes `main`).

The tag runs `.github/workflows/release.yml`: it checks the tag matches `tools/version.py`, builds the website and the
plugins and publishes the release with `pulsestats-1.2.0.tar.gz` (the daemon, the built website and the shipped pictures without the uploads: what **Settings → Version** installs),
`pulsestats-plugins-1.2.0.zip` and one `pulsestats-plugins-<game>.zip` per game of `pulsestats/plugin_packages.json`
(`tools/package_plugins.py`: the core, the game's plugin, the commands and a README; a new game plugin goes in that file). Run again on the same tag (a re-run, or the tag moved), it replaces the assets of the
release that exists instead of failing; its notes stay as they were. Prefer a new version to moving a published tag:
a daemon that already installed the release does not download it again.
