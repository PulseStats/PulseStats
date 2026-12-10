"""
DatabaseHandler under load, without MySQL:
- a worker thread waits for a free pooled connection instead of failing with mysql-connector's "pool exhausted";
- a transaction MySQL rolled back for a deadlock or a lock wait timeout is run again, anything else is not.
"""
import threading
import time
import unittest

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

    def close(self):
        FakePool.busy -= 1


class FakePool:
    """Like mysql-connector's pool: never waits, raises when every connection is taken."""
    busy = 0
    size = 2

    def get_connection(self):
        if FakePool.busy >= FakePool.size:
            raise RuntimeError("Failed getting connection; pool exhausted")
        FakePool.busy += 1
        return FakeConnection()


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
