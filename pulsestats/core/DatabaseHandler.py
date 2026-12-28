"""
core/DatabaseHandler.py

Handles the MYSQL database connection and applies the startup mysql or migrations if found.

"""
from __future__ import annotations

import contextlib
import json
import functools
import logging
import queue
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

try:
    from mysql.connector.connection import MySQLConnection
    from mysql.connector.cursor import MySQLCursor, MySQLCursorDict
    _CURSOR_CLASSES: list[tuple[type, type, type]] = [(MySQLConnection, MySQLCursor, MySQLCursorDict)]
    try:
        from mysql.connector.connection_cext import CMySQLConnection
        from mysql.connector.cursor_cext import CMySQLCursor, CMySQLCursorDict
        _CURSOR_CLASSES.insert(0, (CMySQLConnection, CMySQLCursor, CMySQLCursorDict))
    except ImportError:                     # no C extension for this platform: the pure Python driver
        pass
except ImportError:                         # connect() says what is missing
    _CURSOR_CLASSES = []


def _cursor(conn: Any, dictionary: bool = False) -> Any:
    """
    The cursor conn.cursor() would give, without the ping conn.cursor() sends first: that ping was one more round
    trip on every query, after the one mysql-connector's pool sent when it handed the connection out (17/12/2026).
    """
    for connection_class, plain, as_dict in _CURSOR_CLASSES:
        if isinstance(conn, connection_class):
            conn.handle_unread_result()
            return (as_dict if dictionary else plain)(conn)
    return conn.cursor(dictionary=dictionary)


def _is_connected(conn: Any) -> bool:
    try:
        return bool(conn.is_connected())
    except Exception:                       # noqa: BLE001 - whatever it raises, the connection is not usable
        return False


class _Pool:
    """
    The connections, handed out as they are: connection() pings one only when it sat idle or failed last time.
    mysql-connector's own pool pinged every connection it handed out, whatever _PING_AFTER_IDLE said.
    """

    def __init__(self, size: int, settings: dict[str, Any]) -> None:
        import mysql.connector
        self._idle: queue.LifoQueue[Any] = queue.LifoQueue()   # the last one used first: it is the least likely to be stale
        for _ in range(size):
            try:
                self._idle.put(mysql.connector.connect(**settings))
            except Exception:
                self.close()
                raise

    def get_connection(self) -> Any:
        return self._idle.get_nowait()      # connection() holds a slot of its semaphore: there is one

    def put(self, conn: Any) -> None:
        self._idle.put(conn)

    def close(self) -> None:
        while True:
            try:
                conn = self._idle.get_nowait()
            except queue.Empty:
                return
            with contextlib.suppress(Exception):
                conn.close()


class DatabaseError(RuntimeError):
    pass


class DatabaseUnreachable(DatabaseError):
    """No connection could be made: the server is down, not ready yet, or refuses the login."""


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
        `pool_name`/`pool_size` let the web API open its own, smaller pool next to the daemon's, so the panel never
        waits for a connection the daemon holds.
        """
        self.logger = logging.getLogger(self.__class__.__name__)
        self.config = config
        self._pool: Any = None
        # The daemon's database work runs in worker threads (asyncio.to_thread), many more of them than the pool
        # has connections. mysql-connector's pool never waited (with every connection busy it raised "pool
        # exhausted"), and a load test with eight servers lost requests, session rows and the opening and closing
        # of map periods that way. This semaphore has one slot per connection: a worker waits for one (at most
        # _ACQUIRE_TIMEOUT seconds).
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
            import mysql.connector  # noqa: F401 - to make sure that the mysql connector module exists
        except ImportError as e:
            raise DatabaseError("mysql-connector-python is not installed (pip install -r requirements.txt)") from e

        settings = dict(self.config["Database"])
        pool_size = int(settings.pop("pool_size", 5))
        if self._pool_size is not None:
            pool_size = self._pool_size
        pool_size = max(1, min(pool_size, 32))
        try:
            # No session reset on every return: it is COM_RESET_CONNECTION and then the charset, the time zone and
            # autocommit sent again, ~60 ms of the ~110 every query cost against a database 15 ms away (10/12/2026,
            # MariaDB 10.11). connection() resets the session itself after an error or when asked.
            # autocommit: a read is over with its statement, where it used to open a transaction that had to be
            # rolled back before anyone else used the connection (one more round trip per read); a write opens
            # its own transaction (transaction()).
            self._pool = _Pool(pool_size, dict(charset="utf8mb4", time_zone="+00:00", autocommit=True, **settings))
        except Exception as e:
            raise DatabaseUnreachable(f"Could not connect to the database: {e}") from e
        self._slots = threading.BoundedSemaphore(pool_size)
        self.logger.info("Database pool '%s' ready (%s@%s/%s)", self._pool_name, settings.get("user"),
                         settings.get("host"), settings.get("database"))

    @contextmanager
    def connection(self, reset: bool = False) -> Generator[Any]:
        """
        A pooled connection, for the block. It is pinged first only when it sat unused for _PING_AFTER_IDLE or
        the last use failed; one that died in between is reconnected by the first statement (_first()). When it
        goes back: a transaction left open is rolled back, and after an error - or with `reset`, for statements
        that may change the session, the migrations' `SET @...` - the session is reset.
        """
        pool = self._pool
        if pool is None or self._slots is None:
            raise DatabaseError("Database is not connected")
        if not self._slots.acquire(timeout=_ACQUIRE_TIMEOUT):
            raise DatabaseError(f"No database connection became free within {_ACQUIRE_TIMEOUT:.0f} s "
                                f"(pool '{self._pool_name}')")
        try:
            conn = pool.get_connection()
            key = id(conn)
            failed = True
            try:
                if time.monotonic() - self._returned_at.get(key, 0.0) > _PING_AFTER_IDLE:
                    conn.ping(reconnect=True, attempts=3, delay=1)
                yield conn
                failed = False
            finally:
                self._put_back(pool, conn, key, reset or failed)
        finally:
            self._slots.release()

    def _first(self, conn: Any, statement: str, params: Sequence[Any] = (), dictionary: bool = True) -> Any:
        """
        A cursor that has run `statement`, the first one of a connection handed out without a ping. When the
        connection turns out to be gone (the database restarted, the connection was killed or timed out), it is
        reconnected and the statement sent once more - so only a statement that is safe to send twice comes here:
        a read, or START TRANSACTION. A failure on a connection that is still up (a bad query) is raised as it is.
        """
        cursor = _cursor(conn, dictionary)
        try:
            cursor.execute(statement, params)
            return cursor
        except Exception:
            with contextlib.suppress(Exception):
                cursor.close()
            if _is_connected(conn):
                raise
            self.logger.info("Database connection lost (pool '%s'), reconnecting", self._pool_name)
            conn.reconnect(attempts=3, delay=1)
        cursor = _cursor(conn, dictionary)
        cursor.execute(statement, params)
        return cursor

    def _put_back(self, pool: _Pool, conn: Any, key: int, reset: bool) -> None:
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
            pool.put(conn)

    @contextmanager
    def transaction(self) -> Generator[Any]:
        """A dictionary cursor in ONE transaction: committed at the end of the block, rolled back on an error."""
        with self.connection() as conn:
            cursor = self._first(conn, "START TRANSACTION")
            try:
                yield cursor
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                cursor.close()

    def close(self) -> None:
        """Called on shutdown: closes the connections nobody is using (one in use closes with the process)."""
        pool, self._pool = self._pool, None
        if pool is not None:
            pool.close()

    # ----------------------------------------------------------------------------------
    # Query helpers
    # ----------------------------------------------------------------------------------
    def fetch_all(self, query: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            cursor = self._first(conn, query, params or ())
            try:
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
        self._upgrade_one_line_formulas()

    def _upgrade_one_line_formulas(self) -> None:
        """
        A formula stored on one line, `a if c1 else b if c2 else d` (a pack applied before formulas had branches,
        or a value typed so), becomes the if / elif / else branches it is: the same value on every event, written
        the way the packs write their rules. Only formulas (a key with a `formula` on the game or the server), only
        a top-level conditional, and once: a value that is branches is never read as one again.
        """
        from pulsestats.resolvers.Evaluator import ternary_to_branches
        from pulsestats.utils.common import json_loads_maybe

        game_rows = self.fetch_all(
            "SELECT game_id, config_key, config_value, formula FROM pulsestats_servers_config_defaults "
            "WHERE formula IS NOT NULL"
        )
        server_rows = self.fetch_all(
            "SELECT c.server_id, c.config_key, c.config_value, COALESCE(c.formula, d.formula) AS formula "
            "FROM pulsestats_servers_config c "
            "JOIN pulsestats_servers s ON s.id = c.server_id "
            "LEFT JOIN pulsestats_servers_config_defaults d ON d.game_id = s.game_id AND d.config_key = c.config_key "
            "WHERE c.formula IS NOT NULL OR d.formula IS NOT NULL"
        )
        changed = 0
        for table, owner, rows in (("pulsestats_servers_config_defaults", "game_id", game_rows),
                                   ("pulsestats_servers_config", "server_id", server_rows)):
            for row in rows:
                if (json_loads_maybe(row.get("formula")) or {}).get("kind") == "notification":
                    continue                      # a message is text: "a if b else c" in it is words
                branches = ternary_to_branches(json_loads_maybe(row["config_value"]))
                if branches is None:
                    continue
                self.execute(f"UPDATE {table} SET config_value = %s WHERE {owner} = %s AND config_key = %s",
                             (json.dumps(branches), row[owner], row["config_key"]))
                changed += 1
        if changed:
            self.logger.info("%d one-line formula(s) are now if / elif / else branches", changed)

    def _run_statements(self, statements: list[str], version: str | None = None) -> None:
        """`version`: the migration these statements are, recorded in the transaction of its last writes."""
        with self.connection(reset=True) as conn:
            cursor = _cursor(conn)
            try:
                for statement in statements:
                    try:
                        # what autocommit off did: the writes since the last DDL statement (which commits by
                        # itself) are kept only if every statement goes through; the reset after a failure rolls
                        # them back
                        if not conn.in_transaction:
                            cursor.execute("START TRANSACTION")
                        cursor.execute(statement)
                    except Exception as e:
                        raise DatabaseError(f"SQL statement failed: {e}\n--> {statement[:200]}") from e
                if version is not None:
                    # in one transaction with what the migration wrote: recorded after it, a daemon stopped between
                    # the two ran the migration again, and an UPDATE like 042's is not the same done twice
                    if not conn.in_transaction:
                        cursor.execute("START TRANSACTION")
                    cursor.execute("INSERT INTO pulsestats_schema_migrations (version) VALUES (%s)", (version,))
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
            self._run_statements(split_sql_statements(file.read_text(encoding="utf-8")), version)
