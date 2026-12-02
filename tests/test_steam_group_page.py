import asyncio
import threading
import time
import unittest
from unittest import mock

from pulsestats.utils.steam import SteamGroups

PAGE = b"""<html><head><title>Steam Community :: Group :: Night &amp; Day</title>
<meta property="og:image" content="https://avatars.fastly.steamstatic.com/abc_full.jpg"></head>
<div class="grouppage_header_name">Night &amp; Day <span class="grouppage_header_abbrev" style="x">N&amp;D</span></div></html>"""


class _Response:
    def __init__(self, body, url):
        self.body, self.url = body, url

    def read(self, _size=-1):
        return self.body

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SteamGroupPageTests(unittest.TestCase):
    def test_the_page_names_a_group_when_the_members_list_fails(self):
        groups = SteamGroups()

        def urlopen(request, timeout):
            if "memberslistxml" in request.full_url:
                raise OSError("429 Too Many Requests")
            return _Response(PAGE, "https://steamcommunity.com/groups/nightday")

        with mock.patch("urllib.request.urlopen", urlopen):
            details = asyncio.run(groups.details("103582791429521412"))
        self.assertEqual(details["name"], "Night & Day")
        self.assertEqual(details["tag"], "N&D")
        self.assertEqual(details["url"], "https://steamcommunity.com/groups/nightday")
        self.assertTrue(details["avatar"].startswith("https://"))

    def test_an_error_page_is_no_group_and_is_retried_soon(self):
        groups = SteamGroups()
        error = b"<html><title>Steam Community :: Error</title></html>"
        with mock.patch("urllib.request.urlopen", lambda request, timeout: _Response(error, request.full_url)):
            self.assertIsNone(asyncio.run(groups.details("103582791429521412")))
        stamp, value = groups._cache["103582791429521412"]
        self.assertIsNone(value)
        groups._cache["103582791429521412"] = (stamp - groups.FAILURE_CACHE_SECONDS - 1, None)
        with mock.patch("urllib.request.urlopen", lambda request, timeout: _Response(PAGE, request.full_url)):
            self.assertEqual(asyncio.run(groups.details("103582791429521412"))["name"], "Night & Day")


class SteamGroupLimitsTests(unittest.TestCase):
    def test_lookups_run_a_few_at_a_time_in_their_own_threads(self):
        """Not on the default executor, which every database call of the daemon waits on."""
        groups = SteamGroups()
        lock, running, seen = threading.Lock(), [0], {"most": 0, "threads": set()}

        def fetch(gid):
            with lock:
                running[0] += 1
                seen["most"] = max(seen["most"], running[0])
                seen["threads"].add(threading.current_thread().name)
            time.sleep(0.05)
            with lock:
                running[0] -= 1
            return {"name": gid}

        async def many():
            return await asyncio.gather(*(groups.details(str(103582791429521412 + n)) for n in range(8)))

        with mock.patch.object(groups, "_fetch", fetch):
            found = asyncio.run(many())
        groups.close()
        self.assertEqual(len(found), 8)
        self.assertLessEqual(seen["most"], SteamGroups.MAX_LOOKUPS)
        self.assertTrue(all(name.startswith("steam-groups") for name in seen["threads"]), seen["threads"])

    def test_the_cache_forgets_the_oldest_groups(self):
        groups = SteamGroups()
        groups.MAX_CACHED = 3
        with mock.patch.object(groups, "_fetch", lambda gid: {"name": gid}):
            for n in range(5):
                asyncio.run(groups.details(str(103582791429521412 + n)))
        groups.close()
        self.assertEqual(list(groups._cache), [str(103582791429521412 + n) for n in (2, 3, 4)])


if __name__ == "__main__":
    unittest.main()
