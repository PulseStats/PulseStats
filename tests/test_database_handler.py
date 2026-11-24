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
