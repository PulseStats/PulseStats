"""
DatabaseHandler under load, without MySQL:
- a worker thread waits for a free pooled connection instead of failing with mysql-connector's "pool exhausted";
- a transaction MySQL rolled back for a deadlock or a lock wait timeout is run again, anything else is not;
- a connection handed out without a ping that turns out dead is reconnected by its first statement, when that
  statement is safe to send twice (a read, START TRANSACTION). tools/ci_db_smoke.py checks the same on MySQL.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from pulsestats.core import DatabaseHandler as database_module
from pulsestats.core.DatabaseHandler import DatabaseError, DatabaseHandler, retry_on_lock_conflict


class LockError(Exception):
    def __init__(self, errno):
        super().__init__(f"error {errno}")
        self.errno = errno


class FakeConnection:
    def ping(self, **kwargs):
        pass

    def reset_session(self):
        pass


class FakePool:
    """Like mysql-connector's pool: never waits, raises when every connection is taken."""
    busy = 0
    size = 2

    def get_connection(self):
        if FakePool.busy >= FakePool.size:
            raise RuntimeError("Failed getting connection; pool exhausted")
        FakePool.busy += 1
        return FakeConnection()

    def put(self, conn):
        FakePool.busy -= 1


def handler_with_fake_pool(size=2):
    handler = DatabaseHandler.__new__(DatabaseHandler)
    handler._pool = FakePool()
    handler._pool_name = "test"
    handler._slots = threading.BoundedSemaphore(size)
    handler._returned_at = {}
    handler.logger = database_module.logging.getLogger("test")
    FakePool.busy, FakePool.size = 0, size
    return handler


class PoolWaitTests(unittest.TestCase):
    def test_more_workers_than_connections_wait_their_turn(self):
        handler = handler_with_fake_pool(2)
        errors, done = [], []

        def work():
            try:
                with handler.connection():
                    time.sleep(0.05)
                done.append(1)
            except Exception as e:                    # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=work) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(done), 8)

    def test_a_worker_gives_up_after_the_timeout(self):
        handler = handler_with_fake_pool(1)
        original = database_module._ACQUIRE_TIMEOUT
        database_module._ACQUIRE_TIMEOUT = 0.05
        try:
            with handler.connection():
                with self.assertRaises(DatabaseError):
                    with handler.connection():
                        pass
        finally:
            database_module._ACQUIRE_TIMEOUT = original


class LockConflictRetryTests(unittest.TestCase):
    def test_a_deadlock_and_a_lock_timeout_are_run_again(self):
        def failing_twice(errno, calls):
            @retry_on_lock_conflict
            def write():
                calls.append(1)
                if len(calls) < 3:
                    raise LockError(errno)
                return "written"
            return write

        for errno in (1213, 1205):
            calls = []
            with self.subTest(errno=errno):
                self.assertEqual(failing_twice(errno, calls)(), "written")
                self.assertEqual(len(calls), 3)

    def test_it_gives_up_after_three_retries(self):
        calls = []

        @retry_on_lock_conflict
        def write():
            calls.append(1)
            raise LockError(1213)

        with self.assertRaises(LockError):
            write()
        self.assertEqual(len(calls), 4)

    def test_any_other_error_is_not_retried(self):
        calls = []

        @retry_on_lock_conflict
        def write():
            calls.append(1)
            raise LockError(1062)                    # duplicate key: running it again would not help

        with self.assertRaises(LockError):
            write()
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()


class CountingConnection:
    """One pooled connection that counts what connection() sends it."""
    def __init__(self):
        self.pings = self.rollbacks = self.resets = 0
        self.in_transaction = False
        self.broken = False

    def ping(self, **kwargs):
        self.pings += 1
        self.broken = False

    def rollback(self):
        self.rollbacks += 1
        self.in_transaction = False

    def reset_session(self):
        if self.broken:
            raise RuntimeError("Lost connection to MySQL server")
        self.resets += 1

    def close(self):
        pass


class OneConnectionPool:
    def __init__(self):
        self.conn = CountingConnection()

    def get_connection(self):
        return self.conn

    def put(self, conn):
        pass


class ConnectionReuseTests(unittest.TestCase):
    """A connection goes back to the pool clean, without a reset and a ping on every query (10/12/2026)."""

    def setUp(self):
        self.handler = DatabaseHandler.__new__(DatabaseHandler)
        self.handler._pool = OneConnectionPool()
        self.handler._pool_name = "test"
        self.handler._slots = threading.BoundedSemaphore(1)
        self.handler._returned_at = {}
        self.handler.logger = database_module.logging.getLogger("test")
        self.conn = self.handler._pool.conn

    def use(self, read=True, reset=False):
        with self.handler.connection(reset=reset):
            self.conn.in_transaction = read          # a SELECT with autocommit off opens a transaction

    def test_pinged_first_then_not_while_in_use(self):
        for _ in range(5):
            self.use()
        self.assertEqual((self.conn.pings, self.conn.resets), (1, 0))

    def test_pinged_again_after_sitting_idle(self):
        self.use()
        key = id(self.conn)
        self.handler._returned_at[key] -= database_module._PING_AFTER_IDLE + 1
        self.use()
        self.assertEqual(self.conn.pings, 2)

    def test_a_read_does_not_leave_its_snapshot_to_the_next_user(self):
        self.use(read=True)
        self.assertEqual(self.conn.rollbacks, 1)
        self.assertFalse(self.conn.in_transaction)
        self.use(read=False)                         # committed already: nothing to roll back
        self.assertEqual(self.conn.rollbacks, 1)

    def test_an_error_resets_the_session(self):
        with self.assertRaises(ValueError), self.handler.connection():
            raise ValueError("bad query")
        self.assertEqual(self.conn.resets, 1)
        self.use(reset=True)
        self.assertEqual(self.conn.resets, 2)

    def test_a_connection_that_broke_is_pinged_before_its_next_use(self):
        self.use()
        self.conn.broken = True
        with self.assertRaises(ValueError), self.handler.connection():
            raise ValueError("Lost connection")
        self.use()
        self.assertEqual(self.conn.pings, 2)
        self.assertFalse(self.conn.broken)


class FakeCursor:
    rowcount = 1

    def __init__(self, conn):
        self.conn = conn

    def execute(self, statement, params=()):
        self.conn.sent.append(statement)
        if self.conn.dead:
            raise RuntimeError("Lost connection to MySQL server during query")
        if statement == "BAD":
            raise ValueError("You have an error in your SQL syntax")
        if statement == "START TRANSACTION":
            self.conn.in_transaction = True

    def fetchall(self):
        return [{"x": 1}]

    def close(self):
        pass


class StatementConnection(CountingConnection):
    """A connection that runs statements, and can die (a restart, a KILL) while it sits in the pool."""
    def __init__(self):
        super().__init__()
        self.dead = False
        self.sent = []
        self.reconnects = self.commits = 0

    def cursor(self, dictionary=False):
        return FakeCursor(self)

    def is_connected(self):
        return not self.dead

    def reconnect(self, **kwargs):
        self.reconnects += 1
        self.dead = False

    def commit(self):
        self.commits += 1
        self.in_transaction = False


class DeadConnectionTests(unittest.TestCase):
    """A connection used less than _PING_AFTER_IDLE ago is handed out without a ping (17/12/2026)."""

    def setUp(self):
        self.handler = DatabaseHandler.__new__(DatabaseHandler)
        self.handler._pool = OneConnectionPool()
        self.handler._pool.conn = self.conn = StatementConnection()
        self.handler._pool_name = "test"
        self.handler._slots = threading.BoundedSemaphore(1)
        self.handler._returned_at = {}
        self.handler.logger = database_module.logging.getLogger("test")
        self.handler.fetch_all("SELECT 1")             # pinged once, now in use: the next ones are not pinged
        self.conn.sent.clear()

    def test_a_read_on_a_dead_connection_reconnects_and_reads_again(self):
        self.conn.dead = True
        self.assertEqual(self.handler.fetch_all("SELECT 1"), [{"x": 1}])
        self.assertEqual((self.conn.reconnects, self.conn.sent), (1, ["SELECT 1", "SELECT 1"]))

    def test_a_transaction_on_a_dead_connection_reconnects_before_it_writes(self):
        self.conn.dead = True
        self.handler.execute("UPDATE t SET x = x + 1")
        self.assertEqual(self.conn.reconnects, 1)
        self.assertEqual(self.conn.sent, ["START TRANSACTION", "START TRANSACTION", "UPDATE t SET x = x + 1"])
        self.assertEqual(self.conn.commits, 1)

    def test_a_bad_query_on_a_live_connection_is_not_sent_again(self):
        with self.assertRaises(ValueError):
            self.handler.fetch_all("BAD")
        self.assertEqual((self.conn.reconnects, self.conn.sent), (0, ["BAD"]))

    def test_a_write_that_fails_is_rolled_back_and_not_sent_again(self):
        with self.assertRaises(ValueError):
            with self.handler.transaction() as cursor:
                cursor.execute("INSERT INTO t VALUES (1)")
                cursor.execute("BAD")
        self.assertEqual(self.conn.sent, ["START TRANSACTION", "INSERT INTO t VALUES (1)", "BAD"])
        self.assertEqual((self.conn.commits, self.conn.rollbacks), (0, 1))

    def test_a_read_sends_one_statement_and_nothing_else(self):
        self.handler.fetch_all("SELECT 1")
        self.assertEqual((self.conn.sent, self.conn.pings, self.conn.rollbacks), (["SELECT 1"], 1, 0))


class MigrationTests(unittest.TestCase):
    setUp = DeadConnectionTests.setUp

    def test_a_migration_is_recorded_in_the_transaction_of_its_writes(self):
        """Recorded in a transaction of its own, a daemon stopped between the two ran the migration a second time."""
        self.handler.fetch_one = lambda query, params: None                # none applied yet
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "042_halve.sql").write_text("UPDATE t SET x = x / 2;", encoding="utf-8")
            self.handler.config = SimpleNamespace(path=lambda key: Path(folder))
            self.handler._apply_migrations()
        self.assertEqual(self.conn.sent, ["START TRANSACTION", "UPDATE t SET x = x / 2",
                                          "INSERT INTO pulsestats_schema_migrations (version) VALUES (%s)"])
        self.assertEqual(self.conn.commits, 1)
