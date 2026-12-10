"""
WebContext.refreshed_async / refreshed: a slow payload (a ranking by a formula, the "best of" card, a COUNT(*) over the
events) is waited for once. Past its age the value kept is answered and ONE task makes the next one.
"""
from __future__ import annotations

import asyncio

# the module, not the class: a TestCase imported by name is collected (and run) a second time in this file
from tests import test_web_api


class RefreshedCacheTests(test_web_api.WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.made = 0
        self.gate = asyncio.Event()
        self.gate.set()

    async def make(self):
        self.made += 1
        await self.gate.wait()
        return self.made

    def age(self, key, seconds):
        made_at, value = self.context._cache[key]
        self.context._cache[key] = (made_at - seconds, value)

    async def wait_refreshed(self):
        for _ in range(200):
            if not self.context._refreshing:
                return
            await asyncio.sleep(0.01)
        self.fail("the refresh never finished")

    async def test_waited_for_once_then_answered_from_the_cache(self):
        self.gate.clear()
        first = [asyncio.create_task(self.context.refreshed_async("k", 60, self.make)) for _ in range(3)]
        await asyncio.sleep(0.05)
        self.gate.set()
        self.assertEqual(await asyncio.gather(*first), [1, 1, 1])        # three readers, one computation
        self.assertEqual(await self.context.refreshed_async("k", 60, self.make), 1)
        self.assertEqual(self.made, 1)

    async def test_past_its_age_the_old_value_answers_while_the_next_is_made(self):
        await self.context.refreshed_async("k", 60, self.make)
        self.age("k", 61)
        self.gate.clear()
        answers = [await asyncio.wait_for(self.context.refreshed_async("k", 60, self.make), 1) for _ in range(3)]
        self.assertEqual(answers, [1, 1, 1])
        await asyncio.sleep(0.01)                                         # the refresh starts on the next turn
        self.assertEqual((self.made, len(self.context._refreshing)), (2, 1))   # one for the three of them
        self.gate.set()
        await self.wait_refreshed()
        self.assertEqual(await self.context.refreshed_async("k", 60, self.make), 2)

    async def test_a_failure_keeps_nothing_and_the_next_reader_tries_again(self):
        async def broken():
            raise RuntimeError("gone away")
        with self.assertRaises(RuntimeError):
            await self.context.refreshed_async("k", 60, broken)
        self.assertNotIn("k", self.context._cache)
        self.assertEqual(await self.context.refreshed_async("k", 60, self.make), 1)

    async def test_a_failed_refresh_keeps_the_old_value(self):
        await self.context.refreshed_async("k", 60, self.make)
        self.age("k", 61)

        async def broken():
            raise RuntimeError("gone away")
        self.assertEqual(await self.context.refreshed_async("k", 60, broken), 1)
        await self.wait_refreshed()
        self.assertEqual(await self.context.refreshed_async("k", 60, self.make), 1)   # old, and refreshed again
        await self.wait_refreshed()
        self.assertEqual(await self.context.refreshed_async("k", 60, self.make), 2)

    async def test_refreshed_runs_a_query(self):
        self.assertEqual(await self.context.refreshed("q", 60, lambda a, b: a + b, 2, 3), 5)
