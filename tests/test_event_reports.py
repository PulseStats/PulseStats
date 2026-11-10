"""
What a plugin gets back about its events and entities:
- `report` on an event of a push: the reply's `reports` gives, per seq, what happened to the event and the stat changes
  it asked for (a push carries many events under one request_id, so the plugin matches them by seq);
- `report` on a trigger filters its changes the same way;
- the main stat of a type (`main_player_stat` of the server for players), used by `get leaderboard` without stat_key;
- the display names next to the values of `get entity`.
"""
from tests.test_integration import A, B, IntegrationBase, death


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
        self.assertIn("Your skill: {olive}12,350 (5).", notification["message"])

    async def test_stat_rule_notifications_render_post_event_values_and_stat_deltas(self):
        reply = await self.c.push_events(death(1, A, B))
        entry = reported(reply)[1]
        self.assertEqual(entry["changes"], [])
        self.assertEqual(
            entry["notifications"],
            [
                {
                    "recipient": "attacker",
                    "target_name": A,
                    "message": (
                        "{green}[PulseStats]{default} You gained {olive}5 skill point(s){default} "
                        "for killing {lightgreen}Bob{default}. Your skill: {olive}1,005 (5)."
                    ),
                },
                {
                    "recipient": "victim",
                    "target_name": B,
                    "message": "{green}[PulseStats]{default} You died. Your skill is now {olive}997 (-3).",
                },
            ],
        )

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

    async def test_a_report_lists_only_the_stats_asked_for_of_every_participant(self):
        r = await self.c.push_events({**death(1, A, B), "report": ["skill"]})
        entry = reported(r)[1]
        self.assertEqual(entry["status"], "processed")
        self.assertEqual(changed(entry), {(A, "skill"): (1000, 1005), (B, "skill"): (1000, 997)})
        self.assertEqual({c["display_name"] for c in entry["changes"]}, {"Skill"})
        self.assertEqual({c["entity_type"] for c in entry["changes"]}, {"player"})

    async def test_report_true_is_every_leaderboard_stat(self):
        r = await self.c.push_events({**death(1, A, B), "report": True})
        keys = {(c["entity_type"], c["stat_key"]) for c in reported(r)[1]["changes"]}
        # headshots and damage_total are not leaderboard stats; the weapon's kills is one
        self.assertEqual(keys, {("player", "kills"), ("player", "deaths"), ("player", "skill"), ("weapon", "kills")})

    async def test_a_key_with_its_type_matches_only_that_type(self):
        r = await self.c.push_events({**death(1, A, B), "report": ["player.kills"]})
        self.assertEqual(changed(reported(r)[1]), {(A, "kills"): (0, 1)})
        r = await self.c.push_events({**death(2, A, B), "report": ["kills"]})
        self.assertEqual({(c["entity_type"], c["stat_key"]) for c in reported(r)[2]["changes"]},
                         {("player", "kills"), ("weapon", "kills")})

    async def test_events_without_report_or_notifications_keep_the_old_reply(self):
        r = await self.c.push_events({
            "name": "player_hurt", "seq": 1, "data": {"attacker": A, "victim": B, "damage": 1},
        })
        self.assertEqual(r["data"], {"processed": 1, "duplicates": 0, "errors": [], "stored_seq": 0})

    async def test_only_the_events_with_a_report_are_reported(self):
        hurt = lambda seq: {"name": "player_hurt", "seq": seq, "data": {"attacker": A, "victim": B, "damage": 1}}
        r = await self.c.push_events(hurt(1), {**hurt(2), "report": []}, hurt(3))
        self.assertEqual(r["data"]["reports"], [{"seq": 2, "status": "processed", "changes": []}])

    async def test_a_duplicate_and_a_refused_event_are_reported(self):
        await self.c.push_events(death(1, A, B))
        r = await self.c.push_events({**death(1, A, B), "report": ["skill"]},
                                     {"name": "nope", "seq": 2, "data": {}, "report": ["skill"]})
        entries = reported(r)
        self.assertEqual(entries[1], {"seq": 1, "status": "duplicate", "changes": []})
        self.assertEqual(entries[2]["status"], "error")
        self.assertIn("Unknown event", entries[2]["error"])
        self.assertEqual(r["data"]["errors"][0]["seq"], 2)

    async def test_unhashable_event_name_is_reported_as_invalid(self):
        reply = await self.c.push_events({"name": [], "seq": 1, "data": {}, "report": []})
        self.assertEqual(reply["data"]["reports"][0]["status"], "error")
        self.assertEqual(reply["data"]["errors"][0]["error"], "every event needs a 'name'")

    async def test_an_invalid_report_refuses_the_event_and_consumes_its_seq(self):
        for report in ("skill", [1], {"skill": True}, ["x"] * 65):
            with self.subTest(report=report):
                seq = self.server.last_seq + 1
                r = await self.c.push_events({**death(seq, A, B), "report": report})
                self.assertEqual(reported(r)[seq]["status"], "error")
                self.assertEqual(r["data"]["processed"], 0)
                again = await self.c.push_events({**death(seq, A, B), "report": ["skill"]})
                self.assertEqual(reported(again)[seq]["status"], "duplicate")   # not resent forever
        self.assertEqual(self.stat("player", A, "kills"), 0)

    async def test_a_value_that_does_not_move_is_not_reported(self):
        # a suicide: the player's kills and skill get their first value (+0), deaths moves (and the weapon's kills)
        r = await self.c.push_events({**death(1, A, A), "report": ["player.kills", "skill", "deaths"]})
        self.assertEqual(changed(reported(r)[1]), {(A, "deaths"): (0, 1)})
        r = await self.c.push_events({**death(2, A, A), "report": True})
        self.assertEqual(changed(reported(r)[2]), {(A, "deaths"): (1, 2), ("ak47", "kills"): (1, 2)})


class TriggerReportTests(ReportBase):
    async def test_trigger_without_report_returns_every_change_with_its_display_name(self):
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B, "weapon": "m4a1"}}})
        names = {(c["entity_type"], c["stat_key"]): c["display_name"] for c in r["data"]["changes"]}
        self.assertEqual(names[("player", "kills")], "Kills")
        self.assertEqual(names[("weapon", "kills")], "Kills with this weapon")
        self.assertIn(("player", "skill"), names)

    async def test_trigger_report_filters_the_changes(self):
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B, "weapon": "awp"}, "report": ["skill"]}})
        self.assertEqual({(c["target_name"], c["stat_key"]) for c in r["data"]["changes"]}, {(A, "skill"), (B, "skill")})
        r = await self.c.request({"method": "trigger", "trigger": {"event": "player_death",
                                  "data": {"attacker": A, "victim": B}, "report": "skill"}})
        self.assertFalse(r["success"])


class MainStatTests(ReportBase):
    async def leaderboard(self, **get):
        return await self.c.request({"method": "get", "get": {"type": "leaderboard", **get}})

    async def test_without_stat_key_players_are_ranked_by_the_is_main_stat(self):
        await self.c.push_events(death(1, A, B))
        r = await self.leaderboard()                        # entity_type defaults to player
        self.assertEqual((r["data"]["entity_type"], r["data"]["stat_key"], r["data"]["display_name"]),
                         ("player", "kills", "Kills"))
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [(A, 1)])

    async def test_main_player_stat_of_the_server_wins(self):
        self.server.main_player_stat = "skill"
        await self.c.push_events(death(1, A, B))
        r = await self.leaderboard(entity_type="player")
        self.assertEqual(r["data"]["stat_key"], "skill")
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [(A, 1005), (B, 997)])
        info = await self.c.request({"method": "get", "get": {"type": "server"}})
        self.assertEqual(info["data"]["main_player_stat"], "skill")

    async def test_a_main_player_stat_that_cannot_rank_falls_back(self):
        for key in ("nope", "headshots", "damage_points"):    # unknown, not a leaderboard stat, derived
            with self.subTest(key=key):
                self.server.main_player_stat = key
                with self.assertLogs("Server", "WARNING") if key == "nope" else self.assertNoLogs("Server", "WARNING"):
                    definition = self.server.main_stat(self.server.entity_manager.player_entity_type)
                self.assertEqual(definition.stat_key, "kills")

    async def test_other_types_use_their_first_leaderboard_stat(self):
        await self.c.push_events({"name": "map_start", "seq": 1, "data": {"map": "ze_test"}},
                                 {"name": "map_start", "seq": 2, "data": {"map": "ze_test"}},
                                 {"name": "map_start", "seq": 3, "data": {"map": "de_dust2"}})
        r = await self.leaderboard(entity_type="map")
        self.assertEqual(r["data"]["stat_key"], "played")
        self.assertEqual([(row["target_name"], row["value"]) for row in r["data"]["rows"]], [("ze_test", 2), ("de_dust2", 1)])

    async def test_a_type_without_leaderboard_stat_is_an_error(self):
        r = await self.leaderboard(entity_type="team")         # round_wins is not a leaderboard stat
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
