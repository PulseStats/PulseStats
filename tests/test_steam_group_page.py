import asyncio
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


if __name__ == "__main__":
    unittest.main()
