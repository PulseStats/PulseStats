"""
updater.py - installing a newer release from the website, without reinstalling.

A release is never written over the installation. `install()` downloads the release's archive
(`pulsestats-<version>.tar.gz`, published by .github/workflows/release.yml) into `updates/<version>/` and the daemon
restarts; on start `relaunch()` (the first thing `python -m pulsestats` does) runs the newest release found there
when it is newer than the installed code. So:

* nothing the operator owns is touched: the database, the uploaded pictures (`pulsestats_images/uploads`), the
  geoip folder and the game packs loaded on the servers stay where they are;
* the pictures the release ships (its `pulsestats_images/`: flags, hit groups, every game's weapons and maps) are
  served before the installation's own folder, which still answers for the uploads and anything else
  (`images_folders`);
* rebuilding the Docker image or `git pull` of a newer version simply wins (it is newer), and an older folder in
  `updates/` is then ignored; deleting `updates/<version>/` goes back to the installed code;
* a new release that never manages to start is given up after a few tries (`relaunch`), for the one that ran before.

Python only (stdlib): it runs before anything else is imported.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

from pulsestats import REPOSITORY_URL, __version__

# exit code that asks the service manager for a restart (systemd Restart=on-failure, Docker restart: unless-stopped)
RESTART_EXIT_CODE = 75
_ENV_RELEASE = "PULSESTATS_RELEASE"     # set in a relaunched daemon: the release folder it runs from
_ENV_ORIGIN = "PULSESTATS_ORIGIN"       # ...and the installation it was launched from
_ENV_UPDATES = "PULSESTATS_UPDATES"     # where releases are installed (default: <installation>/updates)
# In a release's folder: how many times it was started without ever being ready, or "ok" once it was (started()).
_STARTS_FILE = ".starts"
_MAX_STARTS = 3

_restart_requested = False
_main_task: asyncio.Task | None = None


def parse(version: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3); anything that is not a version sorts first."""
    found = re.match(r"v?(\d+(?:\.\d+)*)", str(version or "").strip())
    return tuple(int(part) for part in found.group(1).split(".")) if found else ()


def origin_root() -> Path:
    """The installation (the folder holding pulsestats/), also from inside a relaunched release."""
    return Path(os.environ.get(_ENV_ORIGIN) or Path(__file__).resolve().parents[1])


def updates_dir() -> Path:
    return Path(os.environ.get(_ENV_UPDATES) or origin_root() / "updates")


def running_release() -> Path | None:
    value = os.environ.get(_ENV_RELEASE)
    return Path(value) if value else None


def _installed_releases() -> list[tuple[tuple[int, ...], Path]]:
    found = []
    try:
        for folder in updates_dir().iterdir():
            version_file = folder / "VERSION"
            if folder.is_dir() and not folder.name.startswith(".") and version_file.is_file():
                found.append((parse(version_file.read_text().strip()), folder))
    except OSError:
        pass
    return sorted(found)


def _starts(release: Path) -> int | None:
    """How many times a release was started and never was ready; None for one that was ready once."""
    try:
        text = (release / _STARTS_FILE).read_text().strip()
    except OSError:
        return 0
    return int(text) if text.isdigit() else None


def _note_starts(release: Path, value: int | str) -> None:
    try:
        (release / _STARTS_FILE).write_text(f"{value}\n")
    except OSError:
        pass                                             # updates/ is read-only: nothing is counted, nothing given up


def started() -> None:
    """The daemon is ready: the release it runs from works, and no later failure to start is held against it."""
    if release := running_release():
        _note_starts(release, "ok")


def start_not_counted() -> None:
    """This start failed for a reason that is not the release's (the database is not there yet): do not count it."""
    release = running_release()
    if release and (starts := _starts(release)):
        _note_starts(release, starts - 1)


def _release_to_run() -> Path | None:
    """
    The newest installed release that is newer than this code. One that was started _MAX_STARTS times and never was
    ready is skipped: the service manager would start it again forever, while the version before it works.
    """
    for version, folder in reversed(_installed_releases()):
        if version <= parse(__version__):
            break
        if (_starts(folder) or 0) < _MAX_STARTS:
            return folder.resolve()
        print(f"PulseStats: the update in {folder} did not start {_MAX_STARTS} times in a row, it is not used any more "
              "(install it again from the website to retry)", file=sys.stderr, flush=True)
    return None


def relaunch() -> None:
    """Run the newest installed release instead of this code, when there is a newer one. Returns when there is not."""
    if running_release():
        return
    release = _release_to_run()
    if release is None:
        return
    starts = _starts(release)
    if starts is not None:
        _note_starts(release, starts + 1)
    env = dict(os.environ)
    paths = [str(release)] + ([str(release / "deps")] if (release / "deps").is_dir() else [])
    env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    env[_ENV_RELEASE] = str(release)
    env[_ENV_ORIGIN] = str(origin_root())
    env[_ENV_UPDATES] = str(updates_dir())
    env["PULSESTATS_SCHEMA"] = str(release / "schema.sql")
    env["PULSESTATS_MIGRATIONS"] = str(release / "migrations")
    if env.get("PULSESTATS__WebAPI__PanelPath") and (release / "web" / "dist").is_dir():
        env["PULSESTATS__WebAPI__PanelPath"] = str(release / "web" / "dist")
    # -P: the current folder (the installation, in Docker) must not come before the release on sys.path
    argv = [sys.executable, "-P", "-m", "pulsestats", *sys.argv[1:]]
    print(f"PulseStats {__version__} is installed; running the update in {release}", file=sys.stderr, flush=True)
    if os.name == "nt":                                  # no real exec on Windows
        sys.exit(subprocess.call(argv, env=env))
    os.execve(sys.executable, argv, env)


def panel_folder(configured: Path) -> Path:
    """The built panel of the running release when WebAPI.PanelPath points at the installation's web/dist."""
    release = running_release()
    if release and configured == (origin_root() / "web" / "dist").resolve() and (release / "web/dist/index.html").is_file():
        return release / "web" / "dist"
    return configured


def images_folders(configured: Path) -> list[Path]:
    """
    The folders WebAPI.ImagesPath is served from, first match wins. Running an installed release while the setting
    names the installation's `pulsestats_images/` (the default), that is the release's copy first - the pictures
    its packs name, which an older installation does not have - then the installation's, which keeps the uploads
    (the release archive has none). Anything else is the configured folder alone.
    """
    release = running_release()
    shipped = release / "pulsestats_images" if release else None
    if shipped is not None and shipped.is_dir() and configured == (origin_root() / "pulsestats_images").resolve():
        return [shipped.resolve(), configured]
    return [configured]


# --- GitHub releases ------------------------------------------------------------------------------------------

def _repo() -> str:
    return "/".join(REPOSITORY_URL.rstrip("/").split("/")[-2:])


def _get(url: str, timeout: float = 15) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "PulseStats-updater"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https only, fixed host)
        return response.read()


def asset_name(version: str) -> str:
    return f"pulsestats-{version}.tar.gz"


def latest_release() -> dict[str, Any]:
    """The newest published release: {version, tag, url, notes, published_at, asset_url, asset_digest}."""
    data = json.loads(_get(f"https://api.github.com/repos/{_repo()}/releases/latest"))
    version = str(data.get("tag_name", "")).lstrip("v")
    asset = next((a for a in data.get("assets", []) if a.get("name") == asset_name(version)), None)
    return {"version": version, "tag": data.get("tag_name"), "url": data.get("html_url"),
            "notes": data.get("body") or "", "published_at": data.get("published_at"),
            "asset_url": asset.get("browser_download_url") if asset else None,
            "asset_digest": asset.get("digest") if asset else None}


def status() -> dict[str, Any]:
    current = __version__
    result: dict[str, Any] = {"current": current, "repository": REPOSITORY_URL, "latest": None,
                              "update_available": False, "can_install": False, "error": None,
                              "running_release": str(running_release()) if running_release() else None}
    try:
        latest = latest_release()
    except Exception as e:  # noqa: BLE001 - offline, rate limited, no release yet: say so, do not fail the page
        result["error"] = f"Could not check for updates: {e}"
        return result
    result["latest"] = {key: latest[key] for key in ("version", "tag", "url", "notes", "published_at")}
    result["update_available"] = parse(latest["version"]) > parse(current)
    result["can_install"] = result["update_available"] and bool(latest["asset_url"])
    return result


def _requirements(root: Path) -> str:
    try:
        return (root / "requirements.txt").read_text().strip()
    except OSError:
        return ""


def _check_digest(data: bytes, digest: str | None) -> None:
    """The archive is the one GitHub lists ("sha256:<hex>"; a release published before mid-2025 has no digest)."""
    algorithm, _, expected = str(digest or "").partition(":")
    if algorithm == "sha256" and hashlib.sha256(data).hexdigest() != expected.lower():
        raise RuntimeError("the downloaded archive is not the published one (its sha256 differs): try again")


def install(log: list[str]) -> str:
    """Download and install the latest release into updates/<version>/. Returns the version; raises on failure."""
    latest = latest_release()
    version = latest["version"]
    if parse(version) <= parse(__version__):
        raise RuntimeError(f"{__version__} is already the latest version")
    if not latest["asset_url"]:
        raise RuntimeError(f"release {latest['tag']} has no {asset_name(version)} to install")
    base = updates_dir()
    base.mkdir(parents=True, exist_ok=True)
    staging = base / f".staging-{version}"
    archive = base / f".{asset_name(version)}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    try:
        log.append(f"Downloading {latest['asset_url']}")
        data = _get(latest["asset_url"], timeout=120)
        _check_digest(data, latest["asset_digest"])
        archive.write_bytes(data)
        with tarfile.open(archive) as tar:
            tar.extractall(staging, filter="data")       # refuses absolute paths, '..', links out of the folder
        if not (staging / "pulsestats" / "__init__.py").is_file():
            raise RuntimeError("the archive holds no pulsestats/ package")
        current_code = running_release() or origin_root()
        if _requirements(staging) != _requirements(current_code):
            log.append("requirements.txt changed: installing the Python packages")
            done = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q",
                                   "--target", str(staging / "deps"), "-r", str(staging / "requirements.txt")],
                                  capture_output=True, text=True, timeout=900)
            if done.returncode:
                raise RuntimeError(f"pip install failed: {(done.stderr or done.stdout)[-1500:]}")
        elif (current_code / "deps").is_dir():
            shutil.copytree(current_code / "deps", staging / "deps")
        (staging / "VERSION").write_text(version + "\n")
        target = base / version
        shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        archive.unlink(missing_ok=True)
    # keep the new release and the one running now (a way back); older ones go
    keep = {target.resolve(), (running_release() or target).resolve()}
    for _, folder in _installed_releases():
        if folder.resolve() not in keep:
            shutil.rmtree(folder, ignore_errors=True)
    log.append(f"Installed {version} in {target}")
    return version


# --- restarting -----------------------------------------------------------------------------------------------

def set_main_task(task: asyncio.Task | None) -> None:
    global _main_task
    _main_task = task


def request_restart(delay: float = 1.0) -> bool:
    """Stop the daemon cleanly (stats flushed) and exit with RESTART_EXIT_CODE so the service manager starts it again."""
    global _restart_requested
    if _main_task is None:
        return False
    _restart_requested = True
    asyncio.get_running_loop().call_later(delay, _main_task.cancel)
    return True


def restart_requested() -> bool:
    return _restart_requested
