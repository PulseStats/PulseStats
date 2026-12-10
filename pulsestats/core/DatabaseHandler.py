"""
core/DatabaseHandler.py

Handles the MYSQL database connection and applies the startup mysql or migrations if found.

"""
from __future__ import annotations

import functools
import logging
import random
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Generator, Sequence, TypeVar

from pulsestats.core.Config import Config
from pulsestats.utils.sql import split_sql_statements

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_]+$")

# How long a worker thread waits for a free pooled connection before the call fails.
_ACQUIRE_TIMEOUT = 30.0

# A pooled connection unused for longer than this is pinged (and reconnected) before it is handed out; one used
# more recently is handed out as it is. Pinging every time was one more round trip per query: with the database on
# another host (15 ms away), a third of what the reset below had left (measured 10/12/2026).
_PING_AFTER_IDLE = 30.0


class DatabaseError(RuntimeError):
    pass


# InnoDB gives up on a transaction that deadlocked (1213) or waited too long for a lock (1205), and asks for it to
# be run again. The flush, the session rows and the periods of several servers write at the same moment, so under
# load this happens (a session row lost to "Deadlock found when trying to get lock" in a load test of 16 servers).
_LOCK_CONFLICT_ERRNOS = frozenset({1205, 1213})
_LOCK_CONFLICT_RETRIES = 3

_F = TypeVar("_F", bound=Callable[..., Any])


def retry_on_lock_conflict(func: _F) -> _F:
    """
    Run `func` again (up to _LOCK_CONFLICT_RETRIES times, after a short random pause) when MySQL rolled its
    transaction back for a deadlock or a lock wait timeout. Only for a function that is ONE transaction (or one
    statement): the failed attempt was rolled back as a whole, so running it again cannot write anything twice.
    """
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        for attempt in range(_LOCK_CONFLICT_RETRIES + 1):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                if attempt == _LOCK_CONFLICT_RETRIES or getattr(e, "errno", None) not in _LOCK_CONFLICT_ERRNOS:
                    raise
                time.sleep(0.02 * (attempt + 1) + random.random() * 0.03)
        raise AssertionError("unreachable")
    return wrapper  # type: ignore[return-value]


def _check_identifier(name: str) -> str:
    if not _IDENTIFIER.fullmatch(name):          # match() would let a final "\n" through `$`
        raise DatabaseError(f"Invalid SQL identifier: {name!r}")
    return name


class DatabaseHandler:
    def __init__(self, config: Config, auto_connect: bool = True, pool_name: str = "pulsestats",
                 pool_size: int | None = None):
        """
        `pool_name`/`pool_size` let the web API open its own, smaller pool next to the daemon's: mysql-connector's
        pool does not wait for a free connection (it raises "pool exhausted"), so the panel must not share it.
        """
        self.logger = logging.getLogger(self.__class__.__name__)
        self.config = config
        self._pool: Any = None
        # mysql-connector's pool never waits: with every connection busy, get_connection raises "pool exhausted".
        # The daemon's database work runs in worker threads (asyncio.to_thread), many more of them than the pool
        # has connections, so under load the extra calls failed instead of waiting their turn - a load test with
        # eight servers lost requests, session rows and the opening and closing of map periods that way. This
        # semaphore has one slot per connection: a worker waits for one (at most _ACQUIRE_TIMEOUT seconds).
        self._slots: threading.BoundedSemaphore | None = None
        # the underlying connection (its id) -> when it went back to the pool (connection()); 0 = ping it first
        self._returned_at: dict[int, float] = {}
        self._pool_name = pool_name
        self._pool_size = pool_size
        if auto_connect:
            self.connect()

    # ----------------------------------------------------------------------------------
    # Connection pool
    # ----------------------------------------------------------------------------------
    def connect(self) -> None:
        try:
            from mysql.connector import pooling # To make sure that the mysql connector module exists
        except ImportError as e:
            raise DatabaseError("mysql-connector-python is not installed (pip install -r requirements.txt)") from e

        settings = dict(self.config["Database"])
        pool_size = int(settings.pop("pool_size", 5))
        if self._pool_size is not None:
            pool_size = self._pool_size
        pool_size = max(1, min(pool_size, 32))
        try:
            self._pool = pooling.MySQLConnectionPool(
                pool_name=self._pool_name,
                pool_size=pool_size,
                # Not on every return: resetting a session is COM_RESET_CONNECTION and then the charset, the time
                # zone and autocommit sent again, ~60 ms of the ~110 every query cost against a database 15 ms away
                # (10/12/2026, MariaDB 10.11). connection() puts back what a reset was for: it rolls an open
                # transaction back, and resets the session itself after an error or when asked.
                pool_reset_session=False,
                charset="utf8mb4",
                time_zone="+00:00",
                autocommit=False,
                **settings,
            )
        except Exception as e:
            raise DatabaseError(f"Could not connect to the database: {e}") from e
        self._slots = threading.BoundedSemaphore(pool_size)
        self.logger.info("Database pool '%s' ready (%s@%s/%s)", self._pool_name, settings.get("user"),
                         settings.get("host"), settings.get("database"))

    @contextmanager
    def connection(self, reset: bool = False) -> Generator[Any]:
        """
        A pooled connection, for the block. It is pinged first only when it sat unused for _PING_AFTER_IDLE or
        the last use failed. When it goes back: a transaction left open is rolled back (a read opens one, as
        autocommit is off, and the next user would read that old snapshot), and after an error - or with
        `reset`, for statements that may change the session, the migrations' `SET @...` - the session is reset.
        """
        if self._pool is None or self._slots is None:
            raise DatabaseError("Database is not connected")
        if not self._slots.acquire(timeout=_ACQUIRE_TIMEOUT):
            raise DatabaseError(f"No database connection became free within {_ACQUIRE_TIMEOUT:.0f} s "
                                f"(pool '{self._pool_name}')")
        try:
            conn = self._pool.get_connection()
            key = id(getattr(conn, "_cnx", conn))
            failed = True
            try:
                if time.monotonic() - self._returned_at.get(key, 0.0) > _PING_AFTER_IDLE:
                    conn.ping(reconnect=True, attempts=3, delay=1)
                yield conn
                failed = False
            finally:
                self._put_back(conn, key, reset or failed)
        finally:
            self._slots.release()

    def _put_back(self, conn: Any, key: int, reset: bool) -> None:
        returned_at = time.monotonic()
        try:
            if reset:
                conn.reset_session()
            elif getattr(conn, "in_transaction", False):
                conn.rollback()
        except Exception as e:      # a connection that broke: the next one to take it pings and reconnects it
            self.logger.debug("Database connection not reset (%s), it is pinged before its next use", e)
            returned_at = 0.0
        finally:
            self._returned_at[key] = returned_at
            conn.close()

    @contextmanager
    def transaction(self) -> Generator[Any]:
        with self.connection() as conn:
            cursor = conn.cursor(dictionary=True)
            try:
                yield cursor
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cursor.close()

    def close(self) -> None:
        """Called on shutdown. (MySQLConnectionPool has no close(); connections close with the process.)"""
        self._pool = None

    # ----------------------------------------------------------------------------------
    # Query helpers
    # ----------------------------------------------------------------------------------
    def fetch_all(self, query: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            cursor = conn.cursor(dictionary=True)
            try:
                cursor.execute(query, params or ())
                return list(cursor.fetchall())
            finally:
                cursor.close()

    def fetch_one(self, query: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
        rows = self.fetch_all(query, params)
        return rows[0] if rows else None

    @retry_on_lock_conflict
    def execute(self, query: str, params: Sequence[Any] | None = None) -> int:
        """Run one write statement and commit. Returns affected rows."""
        with self.transaction() as cursor:
            cursor.execute(query, params or ())
            return cursor.rowcount

    def select_table(
        self,
        table_name: str,
        columns: str = "*",
        condition: str | None = None,
        params: Sequence[Any] | None = None,
    ) -> list[dict[str, Any]]:
        if columns != "*":
            columns = ", ".join(_check_identifier(c.strip()) for c in columns.split(","))
        query = f"SELECT {columns} FROM {_check_identifier(table_name)}"
        if condition:
            query += f" WHERE {condition}"
        return self.fetch_all(query, params)

    def update_table(
        self,
        table_name: str,
        data: dict[str, Any],
        condition: str,
        params: Sequence[Any] | None = None,
    ) -> int:
        if not data:
            return 0
        assignments = ", ".join(f"{_check_identifier(col)} = %s" for col in data)
        query = f"UPDATE {_check_identifier(table_name)} SET {assignments} WHERE {condition}"
        return self.execute(query, [*data.values(), *(params or ())])

    # ----------------------------------------------------------------------------------
    # Schema + migrations
    # ----------------------------------------------------------------------------------
    def apply_schema(self) -> None:
        schema_path = self.config.path("sql_schema")
        try:
            script = schema_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise DatabaseError(f"Schema file not found: {schema_path}") from None

        statements = split_sql_statements(script)
        if not statements:
            raise DatabaseError(f"Schema file is empty: {schema_path}")

        self._run_statements(statements)
        self.logger.info("Schema applied (%d statements)", len(statements))
        self._apply_migrations()

    def _run_statements(self, statements: list[str]) -> None:
        with self.connection(reset=True) as conn:
            cursor = conn.cursor()
            try:
                for statement in statements:
                    try:
                        cursor.execute(statement)
                    except Exception as e:
                        raise DatabaseError(f"SQL statement failed: {e}\n--> {statement[:200]}") from e
                conn.commit()
            finally:
                cursor.close()

    def _apply_migrations(self) -> None:
        folder: Path = self.config.path("sql_migrations")
        if not folder.is_dir():
            return
        for file in sorted(folder.glob("*.sql")):
            version = file.stem
            if self.fetch_one("SELECT 1 AS x FROM pulsestats_schema_migrations WHERE version = %s", (version,)):
                continue
            self.logger.info("Applying migration %s", version)
            self._run_statements(split_sql_statements(file.read_text(encoding="utf-8")))
            self.execute("INSERT INTO pulsestats_schema_migrations (version) VALUES (%s)", (version,))
