"""
Webhook announcements (pulsestats_webhooks, utils/webhooks.py): a closed period's awards in a community's Discord.

Three halves, tested as three, and none of them reaches the network - the post itself (`webhooks.send`, or the
opener under it) is mocked everywhere:

  * the words and the rules (WebhookUnitTests) - what a URL may be, what the panel is shown of one, what a Discord
    message and a JSON one look like;
  * the daemon (WebhookDaemonTests) - one post per closed period that gave awards, to the webhooks that announce
    its kind, and a webhook that fails is a warning, never a period that fails to close;
  * the API (WebhookApiTests) - the CRUD, the URL never answered whole, the guard on what may be saved, and the
    "Send a test message" button.
"""
import asyncio
import http.client
import io
import json
import logging
import threading
import time
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from unittest import mock

from pulsestats.utils import webhooks
from tests.test_integration import A, B
from tests.test_periods_awards import PERIOD_EVENTS, PeriodBase, award, period_type
from tests.test_web_api import WebBase

SECRET = "https://discord.com/api/webhooks/123456789/THE-SECRET-TOKEN-abcd"


def announcement(**overrides):
    base = {
        "server": {"id": 1, "name": "My ZE server", "short_name": "ze1"},
        "period": {"id": 7, "kind": "map", "name": "Map", "scope": "ze_a", "scope_name": "ze_a",
                   "started_at": datetime(2026, 12, 1, 20, 0), "ended_at": datetime(2026, 12, 1, 20, 25),
                   "duration": 1500, "players": 12},
        "awards": [
            {"award_key": "best_killer", "award_name": "Best killer", "rank": 1, "winner": "Alice",
             "target_name": A, "entity_type": "player", "value": 2.0},
            {"award_key": "best_killer", "award_name": "Best killer", "rank": 2, "winner": "*Bob*",
             "target_name": B, "entity_type": "player", "value": 1.0},
            {"award_key": "kd", "award_name": "Best K/D", "rank": 1, "winner": "@everyone",
             "target_name": B, "entity_type": "player", "value": 1.23456},
        ],
    }
    base.update(overrides)
    return base


def row(**fields):
    return {"id": 1, "server_id": 1, "name": "discord", "url": SECRET, "format": "discord", "period_kinds": None,
            "is_active": 1, "last_sent_at": None, "last_ok": None, "last_error": None, **fields}


class FakeResponse:
    def __init__(self, status=204):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *_args):
        return b""


class WebhookUnitTests(unittest.TestCase):
    # ---------------------------------------------------------------- what may be saved
    def test_a_public_https_url_is_kept(self):
        self.assertEqual(webhooks.check_webhook_url(f"  {SECRET} "), SECRET)
        self.assertEqual(webhooks.check_webhook_url("https://8.8.8.8/hook"), "https://8.8.8.8/hook")

    def test_internal_and_plain_http_urls_are_refused(self):
        """#418: a URL is a field somebody types, and the daemon must not POST into its own network."""
        for url in ("http://discord.com/api/webhooks/1/x", "ftp://example.com/x", "https://localhost/x",
                    "https://127.0.0.1/x", "https://10.0.0.5/x", "https://192.168.1.2:8080/x",
                    "https://169.254.169.254/latest/meta-data", "https://[::1]/x", "https://100.64.0.1/x",
                    "https://intranet/x", "https://db.internal/x", "https://nas.local/x",
                    "https://user:pass@discord.com/x", "https://", "", "https://disc ord.com/x",
                    "https://example.com/a\x7fb",
                    "https://example.com:notaport/x", "https://example.com/" + "a" * 600):
            with self.subTest(url=url), self.assertRaises(ValueError):
                webhooks.check_webhook_url(url)

    def test_the_url_is_never_shown_whole(self):
        masked = webhooks.mask_url(SECRET)
        self.assertEqual(masked, "https://discord.com/…abcd")
        self.assertNotIn("SECRET", masked)
        self.assertNotIn("123456789", masked)
        self.assertEqual(webhooks.mask_url("https://example.com/x"), "https://example.com/…")
        self.assertEqual(webhooks.mask_url("nonsense"), "…")

    # ---------------------------------------------------------------- which periods
    def test_a_webhook_announces_the_kinds_it_lists_or_every_kind(self):
        self.assertTrue(webhooks.wants(row(), "map"))
        self.assertTrue(webhooks.wants(row(period_kinds="day,week"), "week"))
        self.assertFalse(webhooks.wants(row(period_kinds="day,week"), "map"))
        self.assertFalse(webhooks.wants(row(is_active=0), "map"))
        self.assertEqual(webhooks.stored_kinds(["day", " week", "day"]), "day,week")
        self.assertIsNone(webhooks.stored_kinds([]))

    # ---------------------------------------------------------------- the message
    def test_a_discord_message_is_one_embed_with_a_field_per_award(self):
        body = webhooks.discord_payload(announcement())
        self.assertEqual(body["allowed_mentions"], {"parse": []})      # "@everyone" the player pings nobody
        self.assertEqual(body["content"], "**Map ze\\_a is over on My ZE server**")      # escaped: not italics
        (embed,) = body["embeds"]
        self.assertEqual([field["name"] for field in embed["fields"]], ["Best killer", "Best K/D"])
        self.assertEqual(embed["fields"][0]["value"], "1. **Alice** — 2\n2. **\\*Bob\\*** — 1")
        self.assertIn("1.23", embed["fields"][1]["value"])
        self.assertEqual(embed["timestamp"], "2026-12-01T20:25:00Z")
        self.assertIn("12 players", embed["description"])

    def test_a_discord_message_fits_discord_limits(self):
        many = [{"award_key": f"a{i}", "award_name": f"Award {i}" * 30, "rank": 1, "winner": "x" * 300,
                 "value": i} for i in range(40)]
        body = webhooks.discord_payload(announcement(awards=many))
        (embed,) = body["embeds"]
        self.assertLessEqual(len(embed["fields"]), 25)
        self.assertLessEqual(sum(len(f["name"]) + len(f["value"]) for f in embed["fields"]) + len(embed["title"]), 6000)
        self.assertTrue(all(len(f["name"]) <= 256 and len(f["value"]) <= 1024 for f in embed["fields"]))
        self.assertIn("more award(s)", embed["description"])

    def test_the_json_format_is_the_announcement_as_data(self):
        body = webhooks.payload("json", announcement())
        self.assertEqual(body["event"], "period_closed")
        self.assertEqual(body["period"]["ended_at"], "2026-12-01T20:25:00Z")
        self.assertEqual([(a["award_key"], a["rank"], a["winner"]) for a in body["awards"]],
                         [("best_killer", 1, "Alice"), ("best_killer", 2, "*Bob*"), ("kd", 1, "@everyone")])
        json.dumps(body)                                                    # it can be sent

    def test_the_test_message_says_it_is_one(self):
        sample = webhooks.sample_announcement("My ZE server")
        self.assertIn("test", webhooks.discord_payload(sample)["content"].lower())
        self.assertEqual(webhooks.json_payload(sample)["event"], "test")

    # ---------------------------------------------------------------- the post
    def test_a_2xx_is_a_success(self):
        with mock.patch.object(webhooks, "_open", return_value=FakeResponse(204)) as opened:
            self.assertEqual(webhooks.send(SECRET, {"content": "hi"}), (True, None))
        request = opened.call_args[0][0]
        self.assertEqual((request.get_method(), request.full_url), ("POST", SECRET))
        self.assertEqual(json.loads(request.data), {"content": "hi"})
        self.assertEqual(request.get_header("Content-type"), "application/json")

    def test_an_error_says_why_without_the_url(self):
        error = urllib.error.HTTPError(SECRET, 404, "Not Found", {}, io.BytesIO(b'{"message": "Unknown Webhook"}'))
        with mock.patch.object(webhooks, "_open", side_effect=error):
            ok, why = webhooks.send(SECRET, {})
        self.assertEqual((ok, why), (False, "HTTP 404: Unknown Webhook"))
        with mock.patch.object(webhooks, "_open", side_effect=urllib.error.URLError("no route")):
            ok, why = webhooks.send(SECRET, {})
        self.assertFalse(ok)
        self.assertNotIn("SECRET", why)

    def test_an_answer_that_is_not_http_says_so_without_the_url(self):
        for error in (http.client.BadStatusLine("garbage"), http.client.IncompleteRead(b""),
                      http.client.InvalidURL(f"URL can't contain control characters. {SECRET}")):
            with self.subTest(error=error), mock.patch.object(webhooks, "_open", side_effect=error):
                self.assertEqual(webhooks.send(SECRET, {}),
                                 (False, f"not a valid HTTP answer ({type(error).__name__})"))

    def test_an_internal_url_is_refused_before_anything_connects(self):
        with mock.patch.object(webhooks, "_open") as opened:
            ok, why = webhooks.send("https://127.0.0.1/hook", {})
        self.assertFalse(ok)
        self.assertIn("not a public address", why)
        opened.assert_not_called()

    def test_a_redirect_is_not_followed(self):
        self.assertIsNone(webhooks._NoRedirects().redirect_request(None, None, 307, "", {}, "https://example.com/"))


class WebhookDaemonTests(PeriodBase):
    PERIOD_TYPES = [period_type("map", "map_start", "map_end", "map", level=10),
                    period_type("day", interval_days=1, level=30)]
    AWARDS = [award("best_killer", "kills", top=2)]

    def add(self, **fields):
        webhook = row(id=len(self.repo.webhooks) + 1, **fields)
        self.repo.webhooks[webhook["id"]] = webhook
        return webhook

    async def close_a_map(self, result=(True, None)):
        with mock.patch.object(webhooks, "send", return_value=result) as sent:
            pid = await self.play_a_map()                    # Alice kills Carl twice, Bob kills Carl once
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            await self.pm.wait_for_webhooks()
        return pid, sent

    async def test_a_closed_period_is_one_post_with_its_awards(self):
        self.add()
        pid, sent = await self.close_a_map()
        sent.assert_called_once()
        url, body = sent.call_args[0]
        self.assertEqual(url, SECRET)
        (embed,) = body["embeds"]
        self.assertIn("map ze_a is over on Test server", embed["title"])
        self.assertEqual(embed["fields"], [{"name": "best\\_killer", "value": "1. **Alice** — 2\n2. **Bob** — 1",
                                            "inline": False}])
        self.assertEqual(self.repo.webhooks[1]["last_ok"], 1)
        self.assertIsNotNone(self.repo.webhooks[1]["last_sent_at"])
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])

    async def test_the_json_format_carries_names_and_ids(self):
        self.add(format="json")
        pid, sent = await self.close_a_map()
        body = sent.call_args[0][1]
        self.assertEqual((body["event"], body["period"]["id"], body["period"]["kind"], body["period"]["scope"]),
                         ("period_closed", pid, "map", "ze_a"))
        self.assertEqual([(a["winner"], a["target_name"], a["rank"], a["value"]) for a in body["awards"]],
                         [("Alice", A, 1, 2.0), ("Bob", B, 2, 1.0)])

    async def test_a_player_who_hid_their_profile_is_not_named(self):
        alice = self.server.entity_manager.player_entity_type.get_entity_by_targetname(A)
        for flags in ((True, False), (False, True)):
            for fmt in ("json", "discord"):
                with self.subTest(hide_rank=flags[0], hide_profile=flags[1], format=fmt):
                    self.repo.webhooks.clear()
                    self.add(format=fmt)
                    self.repo.update_player_privacy(alice.id, *flags)
                    _pid, sent = await self.close_a_map()
                    body = sent.call_args[0][1]
                    text = json.dumps(body)
                    self.assertNotIn("Alice", text)
                    self.assertNotIn(A, text)
                    if fmt == "json":
                        self.assertEqual([(a["winner"], a["target_name"], a["rank"], a["value"]) for a in body["awards"]],
                                         [("Hidden player", None, 1, 2.0), ("Bob", B, 2, 1.0)])
                    else:
                        self.assertEqual(body["embeds"][0]["fields"][0]["value"],
                                         "1. **Hidden player** — 2\n2. **Bob** — 1")

    async def test_nobody_is_named_when_the_database_cannot_say_who_hid(self):
        self.add()
        with (mock.patch.object(self.repo, "hidden_players", side_effect=RuntimeError("database down")),
              self.assertLogs("PeriodManager", logging.WARNING)):
            pid, sent = await self.close_a_map()
        self.assertEqual(sent.call_args[0][1]["embeds"][0]["fields"][0]["value"],
                         "1. **Hidden player** — 2\n2. **Hidden player** — 1")
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])

    async def test_only_the_webhooks_that_announce_the_kind_and_are_on(self):
        self.add(name="days only", period_kinds="day")
        self.add(name="off", is_active=0)
        self.add(name="maps", period_kinds="map,day", url="https://example.com/maps-hook")
        _pid, sent = await self.close_a_map()
        self.assertEqual([call.args[0] for call in sent.call_args_list], ["https://example.com/maps-hook"])

    async def test_a_period_without_awards_is_not_announced(self):
        self.add()
        with mock.patch.object(webhooks, "send", return_value=(True, None)) as sent:
            await self.c.push_events({"name": "map_start", "data": {"map": "ze_a"}},
                                     {"name": "map_end", "data": {"map": "ze_a"}})
            await self.pm.wait_for_webhooks()
        sent.assert_not_called()

    async def test_a_failing_webhook_is_a_warning_with_the_url_masked(self):
        self.add()
        with self.assertLogs("PeriodManager", logging.WARNING) as logs:
            pid, _sent = await self.close_a_map(result=(False, "HTTP 404: Unknown Webhook"))
        text = "\n".join(logs.output)
        self.assertIn("Unknown Webhook", text)
        self.assertIn("https://discord.com/…abcd", text)
        self.assertNotIn("SECRET-TOKEN", text)
        self.assertEqual((self.repo.webhooks[1]["last_ok"], self.repo.webhooks[1]["last_error"]),
                         (0, "HTTP 404: Unknown Webhook"))
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])         # the close itself never noticed
        self.assertNotIn("map", self.pm.open)

    async def test_a_webhook_that_blows_up_does_not_break_the_close(self):
        self.add()
        with mock.patch.object(webhooks, "send", side_effect=RuntimeError("boom")):
            pid = await self.play_a_map()
            with self.assertLogs("PeriodManager", logging.WARNING):
                await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
                await self.pm.wait_for_webhooks()
        self.assertIsNotNone(self.repo.periods[pid]["ended_at"])
        self.assertEqual(self.repo.webhooks[1]["last_ok"], 0)

    async def test_a_winner_who_left_long_ago_is_called_by_name(self):
        """Out of the cache, and nothing loads them back when award_given is switched off."""
        self.add(format="json")
        self.server.event_manager.get_event_by_name("award_given").is_active = False
        with mock.patch.object(webhooks, "send", return_value=(True, None)) as sent:
            await self.play_a_map()
            await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                             "player": {"unique_id": A}}})
            players = self.server.entity_manager.player_entity_type
            players.entities[A].last_used -= 3600
            await self.server.flush()
            self.assertIsNone(players.get_entity_by_targetname(A))
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            await self.pm.wait_for_webhooks()
        self.assertEqual([(a["winner"], a["target_name"]) for a in sent.call_args[0][1]["awards"]],
                         [("Alice", A), ("Bob", B)])

    async def blocked_post(self):
        """Close a map whose post gets no answer; the event that lets it end."""
        self.add()
        started, answer = threading.Event(), threading.Event()
        self.addCleanup(answer.set)

        def no_answer(_url, _body):
            started.set()
            answer.wait(30)
            return False, "timed out"

        patched = mock.patch.object(webhooks, "send", side_effect=no_answer)
        patched.start()
        self.addCleanup(patched.stop)
        await self.play_a_map()
        await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
        for _ in range(500):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        self.assertTrue(started.is_set())
        return answer

    async def test_a_post_without_an_answer_does_not_hold_the_database_calls(self):
        """They run on asyncio's default executor: with one thread, a post there would hold every one of them."""
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
        answer = await self.blocked_post()
        try:
            await asyncio.wait_for(asyncio.to_thread(self.repo.load_webhooks, 1), 5)
        finally:
            answer.set()
        await self.pm.wait_for_webhooks()

    async def test_a_shutdown_finishes_the_posts(self):
        for name in ("a", "b", "c"):
            self.add(name=name)
        sent = []

        def slow(url, _body):
            time.sleep(0.1)
            sent.append(url)
            return True, None

        with mock.patch.object(webhooks, "send", side_effect=slow):
            await self.play_a_map()
            await self.c.push_events({"name": "map_end", "data": {"map": "ze_a"}})
            await self.handler.shutdown()
        self.assertEqual(len(sent), 3)
        self.assertEqual([webhook["last_ok"] for webhook in self.repo.webhooks.values()], [1, 1, 1])

    async def test_a_shutdown_does_not_wait_for_a_post_without_an_answer(self):
        await self.blocked_post()
        with (mock.patch("pulsestats.core.PulseStatsHandler.WEBHOOK_SHUTDOWN_SECONDS", 0.1),
              self.assertLogs("PeriodManager", logging.WARNING) as logs):
            await asyncio.wait_for(self.handler.shutdown(), 10)
        self.assertIn("1 webhook announcement(s) not finished", "\n".join(logs.output))


class WebhookApiTests(WebBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.repo.period_types.extend([period_type("map", "map_start", "map_end", "map", level=10),
                                       period_type("day", interval_days=1, level=30)])
        await self.server.apply_schema_bundle(PERIOD_EVENTS)
        self.server.period_manager.load()
        self.admin = await self.as_admin()

    async def make(self, **fields):
        body = {"name": "community", "url": SECRET, "period_kinds": ["day"], **fields}
        response = await self.admin.post("/api/servers/test1/webhooks", body)
        self.assertEqual(response.status, 201, response.text)
        return response.json()

    async def test_a_webhook_is_created_listed_edited_and_deleted_without_its_url(self):
        created = await self.make()
        self.assertEqual((created["name"], created["format"], created["period_kinds"], created["is_active"]),
                         ("community", "discord", ["day"], True))
        self.assertEqual(created["url_masked"], "https://discord.com/…abcd")
        self.assertNotIn("url", created)
        self.assertEqual(self.repo.webhooks[created["id"]]["url"], SECRET)      # stored whole: the daemon posts to it

        listing = await self.admin.get("/api/servers/test1/webhooks")
        self.assertEqual(listing.status, 200, listing.text)
        self.assertNotIn("SECRET-TOKEN", listing.text)
        self.assertEqual([item["name"] for item in listing.json()["items"]], ["community"])

        # a PATCH without a url keeps the stored one; [] is every kind
        patched = await self.admin.patch(f"/api/servers/test1/webhooks/{created['id']}",
                                         {"period_kinds": [], "format": "json", "is_active": False})
        self.assertEqual(patched.status, 200, patched.text)
        self.assertEqual((patched.json()["period_kinds"], patched.json()["format"], patched.json()["is_active"]),
                         ([], "json", False))
        self.assertEqual(self.repo.webhooks[created["id"]]["url"], SECRET)
        self.assertIsNone(self.repo.webhooks[created["id"]]["period_kinds"])

        replaced = await self.admin.patch(f"/api/servers/test1/webhooks/{created['id']}",
                                          {"url": "https://example.com/new-hook-wxyz"})
        self.assertEqual(replaced.json()["url_masked"], "https://example.com/…wxyz")

        deleted = await self.admin.delete(f"/api/servers/test1/webhooks/{created['id']}")
        self.assertEqual(deleted.status, 200, deleted.text)
        self.assertEqual(self.repo.webhooks, {})

    async def test_a_webhook_of_a_deleted_period_type_can_still_be_edited(self):
        created = await self.make(period_kinds=["map", "day"])
        deleted = await self.admin.delete("/api/servers/test1/period-types/day")
        self.assertEqual(deleted.status, 200, deleted.text)
        path = f"/api/servers/test1/webhooks/{created['id']}"
        renamed = await self.admin.patch(path, {"name": "renamed", "period_kinds": ["map", "day"]})
        self.assertEqual(renamed.status, 200, renamed.text)
        self.assertEqual((renamed.json()["name"], renamed.json()["period_kinds"]), ("renamed", ["map", "day"]))
        unknown = await self.admin.patch(path, {"period_kinds": ["map", "fortnight"]})
        self.assertEqual(unknown.status, 400, unknown.text)
        # once dropped it is a kind like any other the server does not have
        self.assertEqual((await self.admin.patch(path, {"period_kinds": ["map"]})).status, 200)
        self.assertEqual((await self.admin.patch(path, {"period_kinds": ["map", "day"]})).status, 400)

    async def test_the_audit_log_never_holds_the_url(self):
        created = await self.make()
        await self.admin.patch(f"/api/servers/test1/webhooks/{created['id']}", {"url": SECRET + "x"})
        await self.admin.delete(f"/api/servers/test1/webhooks/{created['id']}")
        self.assertTrue(self.web_repo.audit)
        self.assertNotIn("SECRET-TOKEN", json.dumps(self.web_repo.audit, default=str))

    async def test_what_cannot_be_saved(self):
        for body in ({"url": "http://discord.com/api/webhooks/1/x"}, {"url": "https://127.0.0.1/hook"},
                     {"url": "https://169.254.169.254/latest"}, {"format": "xml"}):
            with self.subTest(body=body):
                response = await self.admin.post("/api/servers/test1/webhooks",
                                                 {"name": "x", "url": SECRET, **body})
                self.assertEqual(response.status, 422, response.text)
        unknown = await self.admin.post("/api/servers/test1/webhooks",
                                        {"name": "x", "url": SECRET, "period_kinds": ["fortnight"]})
        self.assertEqual(unknown.status, 400, unknown.text)
        await self.make()
        twice = await self.admin.post("/api/servers/test1/webhooks", {"name": "community", "url": SECRET})
        self.assertEqual(twice.status, 409, twice.text)
        self.assertEqual(len(self.repo.webhooks), 1)

    async def test_only_a_server_manager_sees_them(self):
        await self.make()
        anonymous = await self.web.__class__(self.app).get("/api/servers/test1/webhooks")
        self.assertIn(anonymous.status, (401, 403))
        moderator = await self.as_role("Moderator")
        self.assertEqual((await moderator.get("/api/servers/test1/webhooks")).status, 403)

    async def test_send_a_test_message(self):
        created = await self.make(format="discord")
        with mock.patch.object(webhooks, "send", return_value=(True, None)) as sent:
            response = await self.admin.post(f"/api/servers/test1/webhooks/{created['id']}/test")
        self.assertEqual(response.status, 200, response.text)
        self.assertEqual((response.json()["ok"], response.json()["error"]), (True, None))
        self.assertTrue(response.json()["webhook"]["last_ok"])
        url, body = sent.call_args[0]
        self.assertEqual(url, SECRET)
        self.assertIn("test message", body["content"])

        with mock.patch.object(webhooks, "send", return_value=(False, "HTTP 404: Unknown Webhook")):
            failed = await self.admin.post(f"/api/servers/test1/webhooks/{created['id']}/test")
        self.assertEqual(failed.status, 200, failed.text)
        self.assertEqual((failed.json()["ok"], failed.json()["error"]), (False, "HTTP 404: Unknown Webhook"))
        self.assertEqual(failed.json()["webhook"]["last_error"], "HTTP 404: Unknown Webhook")

        with mock.patch.object(webhooks, "_open", side_effect=http.client.BadStatusLine("garbage")):
            garbage = await self.admin.post(f"/api/servers/test1/webhooks/{created['id']}/test")
        self.assertEqual(garbage.status, 200, garbage.text)
        self.assertEqual((garbage.json()["ok"], garbage.json()["webhook"]["last_error"]),
                         (False, "not a valid HTTP answer (BadStatusLine)"))
