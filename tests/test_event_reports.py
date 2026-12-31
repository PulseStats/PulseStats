"""
What a plugin gets back about its events and entities:
- the reply's `reports` of a push gives, per seq, what happened to the event: every duplicate and refused event, and the
  processed events that have notifications, with their stat changes and rendered notifications (a push carries many
  events under one request_id, so the plugin matches them by seq). Since #83 a plugin no longer asks for a `report`;
- a trigger returns every stat change of its event;
- the main stat of a type (`main_player_stat` of the server for players), used by `get leaderboard` without stat_key;
- the display names next to the values of `get entity`.
"""
from pulsestats.Constants import format_duration
from tests.test_integration import A, B, ZE_RULES, IntegrationBase, death


def reported(reply):
    """seq -> report entry."""
    return {entry["seq"]: entry for entry in reply["data"]["reports"]}


def changed(entry):
    """(target_name, stat_key) -> (old, new)."""
    return {(c["target_name"], c["stat_key"]): (c["old"], c["new"]) for c in entry["changes"]}


class ReportBase(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player(B, "Bob", userid=12)
        self.server.config.set_override("SkillMode", 1)       # the victim loses 3/4 of what the attacker gains


class EventReportTests(ReportBase):
    async def test_notification_placeholder_evaluates_format_num(self):
        attacker = self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(A)
        victim = self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(B)
        attacker.set_stat_value("skill", 12345)
        victim.set_stat_value("skill", 12345)

        reply = await self.c.push_events(death(1, A, B))

        notification = next(
            notification for notification in reported(reply)[1]["notifications"]
            if notification["recipient"] == "attacker"
        )
        # the pack's message gives both skills after the kill: 12345 + 5, and 12345 - 3 (SkillMode 1)
        self.assertIn("Alice{default} (12,350) got {olive}5 points", notification["message"])
        self.assertIn("{lightgreen}Bob{default} (12,342).", notification["message"])

    async def test_stat_rule_notifications_render_post_event_values_and_stat_deltas(self):
        reply = await self.c.push_events(death(1, A, B))
        entry = reported(reply)[1]
        self.assertEqual(changed(entry)[(A, "skill")], (1000, 1005))
        self.assertEqual(changed(entry)[(B, "skill")], (1000, 997))
        # games/css_default.json tells the attacker what they gained and the victim what they lost (#383)
        # (Alice has no team yet, so her name gets the default color)
        attacker_message = ("{green}[PulseStats]{default} {default}Alice{default} (1,005) got {olive}5 points{default} "
                            "for killing {lightgreen}Bob{default} (997).")
        victim_message = ("{green}[PulseStats]{default} You lost {red}3 points{default} (997): "
                          "{default}Alice{default} (1,005) got {olive}5 points{default} for killing you.")
        self.assertEqual(
            entry["notifications"],
            [
                {"recipient": "attacker", "target_name": A, "message": attacker_message},
                {"recipient": "victim", "target_name": B, "message": victim_message},
            ],
        )

    async def test_every_skill_change_of_css_default_tells_the_player(self):
        """A headshot, a bomb plant, a kill streak...: "You got N points (their points now) for ...", 1 is a point."""
        reply = await self.c.push_events({"name": "headshot", "seq": 1, "data": {"attacker": A}})
        notifications = reported(reply)[1]["notifications"]
        self.assertEqual(notifications[0]["recipient"], "attacker")
        self.assertIn("You got {olive}1 point{default} (1,001) for a headshot.", notifications[0]["message"])

    async def test_broadcast_notification_renders_event_payload(self):
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "team",
            "stat_key": "test_round_points",
            "display_name": "Test round points",
            "value_config": {
                "type": "int",
                "initial": 0,
                "events": {
                    "round_end": {
                        "role": "team",
                        "increment": 1,
                        "notification": {
                            "broadcast": "{green}[PulseStats]{default} Round result: {event.winner} "
                            "({variables.team_test_round_points_change})."
                        },
                    }
                },
            },
        }}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events({
            "name": "round_end", "seq": 1, "data": {"winner": "ct", "team": "ct"},
        })
        notification = reported(reply)[1]["notifications"][0]
        self.assertEqual(notification["recipient"], "broadcast")
        self.assertEqual(notification["target_name"], "")
        self.assertEqual(notification["message"], "{green}[PulseStats]{default} Round result: ct (1).")

    async def test_notification_enabled_expression_can_suppress_a_message(self):
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "conditional_notice_stat", "display_name": "Conditional",
            "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                "role": "attacker", "increment": 1,
                "notification": {"attacker": {"message": "Headshot!", "enabled": "event.headshot"}},
            }}},
        }}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events(death(1, A, B, headshot=False))
        self.assertNotIn("Headshot!", str(reported(reply)[1].get("notifications", [])))
        reply = await self.c.push_events(death(2, A, B, headshot=True))
        self.assertIn("Headshot!", str(reported(reply)[2]["notifications"]))

    async def test_notification_enabled_reads_the_same_server_context_as_the_rules(self):
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "server_notice_stat", "display_name": "Server notice",
            "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                "role": "attacker", "increment": 1,
                "notification": {"attacker": {"message": "Enough players", "enabled": "server.players >= 2"}},
            }}},
        }}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events(death(1, A, B))
        self.assertIn("Enough players", str(reported(reply)[1]["notifications"]))

    async def test_notification_enabled_defaults_to_true(self):
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "default_enabled_notice", "display_name": "Default enabled",
            "value_config": {"type": "int", "initial": 0, "events": {"player_death": {
                "role": "attacker", "increment": 1, "notification": {"attacker": "Always"},
            }}},
        }}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events(death(1, A, B))
        self.assertIn("Always", str(reported(reply)[1]["notifications"]))

    async def test_a_processed_event_with_notifications_reports_every_change(self):
        r = await self.c.push_events(death(1, A, B))
        entry = reported(r)[1]
        self.assertEqual(entry["status"], "processed")
        self.assertEqual(changed(entry)[(A, "kills")], (0, 1))
        self.assertEqual(changed(entry)[(B, "deaths")], (0, 1))
        self.assertEqual(changed(entry)[("ak47", "kills")], (0, 1))
        self.assertEqual({c["display_name"] for c in entry["changes"] if c["stat_key"] == "skill"}, {"Skill"})

    async def test_changes_false_leaves_the_changes_out_and_keeps_the_messages(self):
        # #1047: the core asks for it when nobody reads them; per event, since one push mixes both kinds
        r = await self.c.push_events({**death(1, A, B), "changes": False}, death(2, A, B))
        short, full = reported(r)[1], reported(r)[2]
        self.assertEqual(set(short), {"seq", "status", "notifications"})
        self.assertEqual(short["status"], "processed")
        self.assertEqual([n["recipient"] for n in short["notifications"]], ["attacker", "victim"])
        self.assertIn("5 points", short["notifications"][0]["message"])
        self.assertEqual(changed(full)[(A, "kills")], (1, 2))
        self.assertEqual(self.stat("player", A, "kills"), 2)

    async def test_a_report_key_sent_by_an_old_plugin_is_ignored(self):
        r = await self.c.push_events({**death(1, A, B), "report": "not a list"})
        self.assertEqual((r["data"]["processed"], r["data"]["errors"]), (1, []))
        self.assertEqual(reported(r)[1]["status"], "processed")
        self.assertEqual(self.stat("player", A, "kills"), 1)

    async def test_events_without_notifications_keep_the_old_reply(self):
        r = await self.c.push_events({
            "name": "player_hurt", "seq": 1, "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 1},
        })
        self.assertEqual(r["data"], {"processed": 1, "duplicates": 0, "errors": [], "stored_seq": 0})

    async def test_only_the_events_with_notifications_are_reported_when_processed(self):
        hurt = lambda seq: {"name": "player_hurt", "seq": seq, "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 1}}
        r = await self.c.push_events(hurt(1), death(2, A, B), hurt(3))
        self.assertEqual([entry["seq"] for entry in r["data"]["reports"]], [2])

    async def test_a_duplicate_and_a_refused_event_are_reported(self):
        await self.c.push_events(death(1, A, B))
        r = await self.c.push_events(death(1, A, B), {"name": "nope", "seq": 2, "data": {}})
        entries = reported(r)
        self.assertEqual(entries[1], {"seq": 1, "status": "duplicate", "changes": []})
        self.assertEqual(entries[2]["status"], "error")
        self.assertIn("Unknown event", entries[2]["error"])
        self.assertEqual(r["data"]["errors"][0]["seq"], 2)

    async def test_unhashable_event_name_is_reported_as_invalid(self):
        reply = await self.c.push_events({"name": [], "seq": 1, "data": {}})
        self.assertEqual(reply["data"]["reports"][0]["status"], "error")
        self.assertEqual(reply["data"]["errors"][0]["error"], "every event needs a 'name'")

    async def test_a_refused_event_consumes_its_seq(self):
        r = await self.c.push_events({"name": "nope", "seq": 1, "data": {}})
        self.assertEqual(reported(r)[1]["status"], "error")
        again = await self.c.push_events({"name": "nope", "seq": 1, "data": {}})
        self.assertEqual(reported(again)[1]["status"], "duplicate")       # not resent forever


class TriggerReportTests(ReportBase):
    async def test_trigger_without_report_returns_every_change_with_its_display_name(self):
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B, "weapon": "m4a1"}}})
        names = {(c["entity_type"], c["stat_key"]): c["display_name"] for c in r["data"]["changes"]}
        self.assertEqual(names[("player", "kills")], "Kills")
        self.assertEqual(names[("weapon", "kills")], "Kills with this weapon")
        self.assertIn(("player", "skill"), names)

    async def test_trigger_ignores_a_report_and_returns_every_change(self):
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B, "weapon": "awp"}, "report": "skill"}})
        self.assertTrue(r["success"], r)
        keys = {(c["target_name"], c["stat_key"]) for c in r["data"]["changes"]}
        self.assertTrue({(A, "skill"), (B, "skill"), (A, "kills"), (B, "deaths"), ("awp", "kills")} <= keys, keys)


class MainStatTests(ReportBase):
    async def leaderboard(self, **get):
        return await self.c.request({"method": "get", "get": {"type": "leaderboard", **get}})

    async def test_without_stat_key_players_are_ranked_by_the_stat_the_pack_names(self):
        """css_default's `server_config.MainPlayerStat` is `skill`, so that is what !top opens on (#207)."""
        await self.c.push_events(death(1, A, B))
        r = await self.leaderboard()                        # entity_type defaults to player
        self.assertEqual((r["data"]["entity_type"], r["data"]["stat_key"], r["data"]["display_name"]),
                         ("player", "skill", "Skill"))
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [(A, 1005), (B, 997)])

    async def test_main_player_stat_of_the_server_wins(self):
        """The server's own column beats the pack's choice: an admin's per-server answer is the last word."""
        self.server.main_player_stat = "kills"
        await self.c.push_events(death(1, A, B))
        r = await self.leaderboard(entity_type="player")
        self.assertEqual(r["data"]["stat_key"], "kills")
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [(A, 1)])
        info = await self.c.request({"method": "get", "get": {"type": "server"}})
        self.assertEqual(info["data"]["main_player_stat"], "kills")

    async def test_a_main_player_stat_that_cannot_rank_falls_back(self):
        await self.server.apply_schema_bundle(ZE_RULES)                      # damage_points, a derived stat
        for key in ("nope", "headshots", "damage_points"):    # unknown, not a leaderboard stat, derived
            with self.subTest(key=key):
                self.server.main_player_stat = key
                with self.assertLogs("Server", "WARNING") if key == "nope" else self.assertNoLogs("Server", "WARNING"):
                    definition = self.server.main_stat(self.server.entity_manager.player_entity_type)
                self.assertEqual(definition.stat_key, "skill")       # the pack's choice, which is the next layer

    async def test_other_types_use_their_first_leaderboard_stat(self):
        await self.c.push_events({"name": "map_start", "seq": 1, "data": {"map": "ze_test"}},
                                 {"name": "map_start", "seq": 2, "data": {"map": "ze_test"}},
                                 {"name": "map_start", "seq": 3, "data": {"map": "de_dust2"}})
        r = await self.leaderboard(entity_type="map")
        self.assertEqual(r["data"]["stat_key"], "played")
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [("ze_test", 2), ("de_dust2", 1)])

    async def test_a_type_without_leaderboard_stat_is_an_error(self):
        r = await self.leaderboard(entity_type="server")       # the server's stats are not ranked
        self.assertFalse(r["success"])
        self.assertIn("no leaderboard stat", r["error"]["message"])
        r = await self.leaderboard(entity_type=["player"])
        self.assertFalse(r["success"])
        r = await self.leaderboard(stat_key={"x": 1})
        self.assertFalse(r["success"])
        self.assertIn("not a leaderboard stat", r["error"]["message"])

    async def test_main_player_stat_is_read_with_the_server(self):
        self.repo.servers[0]["main_player_stat"] = "skill"
        handler = await self.make_handler(self.repo)
        self.assertEqual(handler.server_manager.get_server_by_id(1).main_player_stat, "skill")


class EntityDisplayNameTests(ReportBase):
    async def test_get_entity_gives_the_display_names_of_what_it_shows(self):
        await self.c.push_events(death(1, A, B))
        r = await self.c.get_entity("player", A)
        names = r["data"]["display_names"]
        self.assertEqual(set(names["stats"]), set(r["data"]["stats"]))
        self.assertEqual(set(names["infos"]), set(r["data"]["infos"]))
        self.assertEqual(names["stats"]["skill"], "Skill")
        self.assertEqual(names["infos"]["current_team"], "Current team")

    async def test_durations_are_printed_for_the_plugin(self):
        """!stats showed "Play time | 7": the reply now carries how the website prints a duration."""
        await self.c.connect_player(A, "Alice", 1)
        await self.c.push_events(death(1, A, B))
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                         "player": {"unique_id": A}}})
        r = await self.c.get_entity("player", A)
        shown = r["data"]["display_values"]["stats"]
        self.assertEqual(shown["playtime"], format_duration(r["data"]["stats"]["playtime"]))
        self.assertNotIn("kills", shown)                 # an int reads right as it is
        # no duration is ranked in the pack: rank this one for the test
        self.server.entity_manager.player_entity_type.stats["playtime"].is_leaderboard = True
        board = await self.c.request({"method": "get", "get": {"type": "leaderboard", "entity_type": "player",
                                                               "stat_key": "playtime"}})
        rows = board["data"]["rows"]
        self.assertTrue(rows)
        self.assertTrue(all(row["display"] == format_duration(row["value"]) for row in rows))
