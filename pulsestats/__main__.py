"""
__main__.py      run with:   python -m pulsestats

[CHANGED] No --config-dir and no config.json: the database connection comes from environment variables
(PULSESTATS_DB_HOST / _PORT / _USER / _PASSWORD / _NAME, see core/Config.py) and every other setting is read from the
table `pulsestats_settings`. Logging starts with PULSESTATS_LOG_LEVEL and is re-configured from the database settings.

[FIX] `run()` executed at import time (no `if __name__ == "__main__"` guard) and the imports used a
`src2.pulsestats` root that does not match the package name.
[CHANGED] asyncio.run() + try/finally instead of new_event_loop()/run_forever(): Ctrl+C / SIGTERM now
flush all stats and close everything before exiting (the original just stopped).
"""
from __future__ import annotations

import asyncio
import logging
import signal
import sys

from pulsestats.core.Config import Config, ConfigError
from pulsestats.core.DatabaseHandler import DatabaseError
from pulsestats.core.PulseStatsHandler import PulseStatsHandler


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
    try:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)  # type: ignore[union-attr]
    except (NotImplementedError, AttributeError, RuntimeError):
        pass

    await handler.start()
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
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
