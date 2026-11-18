"""
Steam avatars: the lookup itself (utils/steam.py) and what a connect does with it (PlayerManager).

Nothing here talks to Steam: `_fetch` is replaced, which is also the point of having it as one small method.
"""
import asyncio
import json
import unittest
import urllib.error
from unittest import mock

from pulsestats.utils.steam import SteamAvatars
from tests.test_integration import A, B, IntegrationBase


# the window exists so a burst of connects is one call; a test should not wait a whole second for it
FAST_BATCH = mock.patch("pulsestats.utils.steam.BATCH_WINDOW", 0.05)


class SteamAvatarLookupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FAST_BATCH.start()
        self.addCleanup(FAST_BATCH.stop)

    def avatars(self, answers=None, **kwargs) -> SteamAvatars:
        """A fetcher whose one HTTP method is a dict lookup, counting the calls it would have made."""
        service = SteamAvatars(api_key="key", **kwargs)
        service.calls = []

        def fetch(ids):
            service.calls.append(list(ids))
            return {steam_id: url for steam_id, url in (answers or {}).items() if steam_id in ids}

        service._fetch = fetch
        return service

    async def test_without_a_key_nothing_is_asked(self):
        service = SteamAvatars(api_key="")
        self.assertFalse(service.enabled)
        self.assertEqual(await service.urls([A]), {})

    async def test_an_id_that_is_not_a_steamid64_is_not_asked_about(self):
        service = self.avatars({A: "https://avatars/a.jpg"})
        self.assertEqual(await service.urls(["BOT", "", "STEAM_1:1:2"]), {})
        self.assertEqual(service.calls, [])

    async def test_one_call_answers_everybody_who_asked_at_once(self):
        service = self.avatars({A: "https://avatars/a.jpg", B: "https://avatars/b.jpg"})
        first, second = await asyncio.gather(service.url(A), service.url(B))
        self.assertEqual((first, second), ("https://avatars/a.jpg", "https://avatars/b.jpg"))
        self.assertEqual(service.calls, [[A, B]])              # both ids, one request

    async def test_the_answer_is_cached_and_forget_asks_again(self):
        service = self.avatars({A: "https://avatars/a.jpg"})
        self.assertEqual(await service.url(A), "https://avatars/a.jpg")
        self.assertEqual(await service.url(A), "https://avatars/a.jpg")
        self.assertEqual(len(service.calls), 1)                # the second answer came from the cache
        service.forget(A)
        self.assertEqual(await service.url(A), "https://avatars/a.jpg")
        self.assertEqual(len(service.calls), 2)

    async def test_an_account_steam_has_no_picture_for_is_not_asked_about_again(self):
        # the cache keeps "" as an answer: otherwise every connect of that player is another request
        service = self.avatars({})
        self.assertIsNone(await service.url(A))
        self.assertIsNone(await service.url(A))
        self.assertEqual(len(service.calls), 1)

    async def test_a_failure_is_not_fatal_and_is_complained_about_once(self):
        service = self.avatars({})

        def fail(ids):
            raise urllib.error.HTTPError("https://api.steampowered.com", 403, "Forbidden", {}, None)

        service._fetch = fail
        with mock.patch.object(service.logger, "warning") as warning:
            self.assertIsNone(await service.url(A))
            service.forget(A)
            self.assertIsNone(await service.url(A))
        self.assertEqual(warning.call_count, 1)

    def test_the_size_picks_the_field_steam_returns(self):
        """`_fetch` is the only method that talks to Steam: what it reads out of the answer, and what it drops."""
        answer = json.dumps({"response": {"players": [
            {"steamid": A, "avatar": "https://s/small.jpg", "avatarmedium": "https://s/medium.jpg",
             "avatarfull": "https://s/full.jpg"},
            {"steamid": B, "avatarfull": "not-a-url"},             # junk is left out rather than stored
        ]}}).encode()

        for size, expected in (("small", "small.jpg"), ("medium", "medium.jpg"),
                               ("full", "full.jpg"), ("nonsense", "full.jpg")):
            service = SteamAvatars(api_key="key", size=size)
            with self.subTest(size=size), mock.patch("urllib.request.urlopen") as urlopen:
                urlopen.return_value.__enter__.return_value.read.return_value = answer
                self.assertEqual(service._fetch([A, B]), {A: f"https://s/{expected}"})
                url = urlopen.call_args.args[0].full_url
                self.assertIn(f"steamids={A}%2C{B}", url)         # one call for both ids
                self.assertIn("key=key", url)


class ConnectAvatarTests(IntegrationBase):
    """What a player connecting does: the daemon fetches their picture once and remembers when it asked."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        FAST_BATCH.start()
        self.addCleanup(FAST_BATCH.stop)
        self.handler.steam_avatars.api_key = "key"
        self.fetched = []

        def fetch(ids):
            self.fetched.append(list(ids))
            return {steam_id: f"https://avatars/{steam_id}.jpg" for steam_id in ids}

        self.handler.steam_avatars._fetch = fetch
        self.client_ = await self.client()

    def player(self, unique_id=A):
        return self.server.entity_manager.player_entity_type.get_entity_by_targetname(unique_id)

    async def connect(self, unique_id=A, name="Alice", userid=1):
        await self.client_.connect_player(unique_id, name, userid)
        # the lookup is a task the connect does not wait for, and the fetcher holds its ids for a moment
        await asyncio.sleep(0.3)

    async def test_a_player_gets_their_steam_picture(self):
        await self.connect()
        data = self.player().data
        self.assertEqual(data["image"], f"https://avatars/{A}.jpg")
        self.assertEqual(data["image_source"], "steam")
        self.assertIn("image_checked_at", data)

    async def test_a_picture_set_by_hand_is_never_overwritten(self):
        await self.connect()
        player = self.player()
        player.data = {"image": "/images/players/alice.png", "image_source": "manual"}
        self.assertIsNone(await self.server.player_manager.apply_steam_avatar(player))
        self.assertEqual(player.data["image"], "/images/players/alice.png")
        # ...but the panel's refresh button may take it back
        self.assertEqual(await self.server.player_manager.apply_steam_avatar(player, force=True),
                         f"https://avatars/{A}.jpg")
        self.assertEqual(player.data["image_source"], "steam")

    async def test_a_fresh_picture_is_not_looked_up_again(self):
        await self.connect()
        calls = len(self.fetched)
        player = self.player()
        self.assertIsNone(await self.server.player_manager.apply_steam_avatar(player))
        self.assertEqual(len(self.fetched), calls)

    async def test_a_bot_is_never_looked_up(self):
        await self.client_.connect_player("BOT_01", "Bot Pete", 7, bot=True)
        await asyncio.sleep(0.3)
        self.assertEqual(self.fetched, [])

    async def test_nothing_happens_without_a_key(self):
        self.handler.steam_avatars.api_key = ""
        await self.connect()
        self.assertEqual(self.fetched, [])
        self.assertNotIn("image", self.player().data)


if __name__ == "__main__":
    unittest.main()
