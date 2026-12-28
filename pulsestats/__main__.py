"""
__main__.py      run with:   python -m pulsestats

There is no config file: the database connection comes from environment variables
(PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME, see core/Config.py) and every other setting is read from the
table `pulsestats_settings`. Logging starts with PULSESTATS_LOG_LEVEL and is re-configured from the database settings.
Ctrl+C and SIGTERM flush all stats and close everything before exiting.
"""
from __future__ import annotations

import asyncio
import logging
import signal
import sys

from pulsestats import updater

updater.relaunch()   # a newer release installed from the website (updater.py) runs instead of this code

from pulsestats.core.Config import Config, ConfigError  # noqa: E402
from pulsestats.core.DatabaseHandler import DatabaseError, DatabaseUnreachable  # noqa: E402
from pulsestats.core.PulseStatsHandler import PulseStatsHandler  # noqa: E402


def setup_logging(level: str = "INFO", output: str = "default", fmt: str | None = None, datefmt: str | None = None) -> None:
    mapping = logging.getLevelNamesMapping()
    handler: logging.Handler = logging.StreamHandler() if output == "default" else logging.FileHandler(output, encoding="utf-8")
    handler.setFormatter(logging.Formatter(fmt or Config.DEFAULTS["Logging"]["format"], datefmt=datefmt or Config.DEFAULTS["Logging"]["datefmt"]))
    logging.basicConfig(level=mapping.get(str(level).upper(), logging.INFO), handlers=[handler], force=True)


async def run(config: Config) -> None:
    handler = PulseStatsHandler(config)                  # connects, applies schema.sql, reads the settings table
    section = config["Logging"]                          # now the real logging settings are known
    setup_logging(section["level"], section["output"], section["format"], section["datefmt"])

    # SIGTERM (systemd/docker) behaves like Ctrl+C. add_signal_handler does not exist on Windows;
    # there asyncio.run already turns Ctrl+C into a cancellation of this task.
    task = asyncio.current_task()
    updater.set_main_task(task)
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)  # type: ignore[union-attr]
    except (NotImplementedError, AttributeError, RuntimeError):
        pass

    await handler.start()
    updater.started()
    try:
        await handler.serve_forever()
    finally:
        await handler.shutdown()


def main() -> int:
    try:
        config = Config.from_env()
    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 1
    setup_logging(config.bootstrap.get("log_level", "INFO"))

    try:
        asyncio.run(run(config))
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    except (DatabaseError, ConfigError) as e:
        # a wrong password / missing driver / invalid setting is an operator problem, not a crash with a traceback
        logging.getLogger("pulsestats").error("%s: %s", type(e).__name__, e)
        if isinstance(e, DatabaseUnreachable):
            updater.start_not_counted()
        return 1
    # an update was installed from the website: a non-zero code makes systemd (Restart=on-failure) start us again
    return updater.RESTART_EXIT_CODE if updater.restart_requested() else 0


if __name__ == "__main__":
    sys.exit(main())
