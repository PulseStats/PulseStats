"""The `edit` request: change or extend part of a stat, info or event definition, or set values of one entity."""
import unittest

from pulsestats.entity.info.info import EntityInfoDefinition
from pulsestats.utils.common import merge_patch
from tests.test_integration import IntegrationBase, death, A, B, ZE_RULES


class MergePatchTests(unittest.TestCase):
    def test_rfc_7386(self):
        target = {"a": 1, "b": {"c": 2, "d": 3}, "e": [1, 2]}
        self.assertEqual(merge_patch(target, {"a": 5, "b": {"c": None, "x": 9}, "e": [3]}),
                         {"a": 5, "b": {"d": 3, "x": 9}, "e": [3]})
        self.assertEqual(target, {"a": 1, "b": {"c": 2, "d": 3}, "e": [1, 2]})          # not modified
        self.assertEqual(merge_patch({"a": {"b": 1}}, {"a": 7}), {"a": 7})
        self.assertEqual(merge_patch({"a": 1}, {"a": {"b": 1}}), {"a": {"b": 1}})


class EditBase(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", 1)
        await self.c.connect_player(B, "Bob", 2)

    async def edit(self, **body):
        return await self.c.request({"method": "edit", "edit": body})

    def stat_def(self, key, entity_type="player"):
        return self.server.entity_manager.get_entity_type(code=entity_type).stats[key]


class EditStatTests(EditBase):
    async def test_modify_one_field(self):
        before = self.stat_def("kills").persisted_fields()
        reply = await self.edit(type="stat", entity_type="player", stat_key="kills", fields={"display_name": "Frags"})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["fields"], {**before, "display_name": "Frags"})
        self.assertEqual(self.stat_def("kills").display_name, "Frags")
        stored = self.repo.stat_defs[(self.server.entity_manager.player_entity_type.id, "kills")]
        self.assertEqual((stored["display_name"], stored["value_config"]), ("Frags", before["value_config"]))

    async def test_extend_a_stat_with_a_rule_for_another_event(self):
        reply = await self.edit(type="stat", entity_type="player", stat_key="deaths",
                                fields={"value_config": {"events": {"player_hurt": {"role": "victim", "increment": 1}}}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(sorted(reply["data"]["fields"]["value_config"]["events"]),
                         ["player_death", "player_hurt", "team_kill"])
        await self.c.push_events(death(1, A, B), {"name": "player_hurt", "seq": 2, "data": {
            "attacker": A, "victim": B, "hitgroup": "1", "damage": 10}})
        self.assertEqual(self.stat("player", B, "deaths"), 2)            # the old rule and the new one

    async def test_null_removes_a_rule(self):
        reply = await self.edit(type="stat", entity_type="player", stat_key="deaths",
                                fields={"value_config": {"events": {"player_death": None}}})
        self.assertTrue(reply["success"], reply)
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.stat("player", B, "deaths"), 0)

    async def test_an_invalid_result_changes_nothing(self):
        before = self.stat_def("kills").persisted_fields()
        for fields, message in (({"value_config": {"type": "nope"}}, "Invalid stat type"),
                                ({"value_config": {"events": {"player_death": {"increment": "1 +"}}}}, "Syntax error"),
                                ({"display_name": None}, "display_name"),
                                ({"stat_key": "frags"}, "cannot edit stat_key"),
                                ({}, "non-empty")):
            with self.subTest(fields=fields):
                reply = await self.edit(type="stat", entity_type="player", stat_key="kills", fields=fields)
                self.assertFalse(reply["success"])
                self.assertIn(message, reply["error"]["message"])
        self.assertEqual(self.stat_def("kills").persisted_fields(), before)

    async def test_editing_what_does_not_exist(self):
        reply = await self.edit(type="stat", entity_type="player", stat_key="nope", fields={"display_name": "x"})
        self.assertIn("use register", reply["error"]["message"])
        reply = await self.edit(type="stat", entity_type="nope", stat_key="kills", fields={"display_name": "x"})
        self.assertIn("Unknown entity type", reply["error"]["message"])
        reply = await self.edit(type="nope")
        self.assertIn("'type' must be one of", reply["error"]["message"])


class EditInfoTests(EditBase):
    async def test_info_value_config_updates_info_on_events(self):
        registration = await self.c.request({"method": "register", "register": {"type": "info", "info": {
            "entity_type": "player", "info_key": "event_count", "display_name": "Event count",
            "value_config": {
                "type": "int", "initial": 0,
                "events": {"player_death": {"role": "attacker", "increment": 1}},
            },
        }}})
        self.assertTrue(registration["success"], registration)
        await self.c.push_events(death(1, A, B))
        attacker = self.server.entity_manager.get_entity_type(code="player").get_entity_by_targetname(A)
        self.assertEqual(attacker.get_info_value("event_count"), 1)
        self.assertEqual(
            self.repo.info_defs[(self.server.entity_manager.player_entity_type.id, "event_count")]["value_config"]["events"],
            {"player_death": {"role": "attacker", "increment": 1}},
        )

    async def register_info(self, **fields):
        reply = await self.c.request({"method": "register", "register": {"type": "info", "info": {
            "entity_type": "player", "display_name": "Test info", **fields,
        }}})
        self.assertTrue(reply["success"], reply)

    @property
    def player_type(self):
        return self.server.entity_manager.get_entity_type(code="player")

    def player_info(self, target, info_key):
        return self.player_type.get_entity_by_targetname(target).get_info_value(info_key)

    async def test_a_coerced_initial_value_survives_a_reload(self):
        await self.register_info(info_key="rounded", value_config={"type": "int", "initial": 1.5})
        await self.register_info(info_key="text", value_type="string", default_value=5)
        for info_key, expected in (("rounded", 1), ("text", "5")):
            with self.subTest(info_key):
                self.player_type.infos.pop(info_key)
                self.server.entity_manager.info_manager.fetch_definitions()
                definition = self.player_type.infos[info_key]
                self.assertEqual((definition.default_value, definition.value_config["initial"]), (expected, expected))

    async def test_a_legacy_registration_keeps_the_stored_rules(self):
        rules = {"player_death": {"role": "attacker", "increment": 1}}
        await self.register_info(info_key="counted", value_config={"type": "int", "initial": 0, "events": rules})
        await self.register_info(info_key="counted", value_type="int", default_value=0)
        self.assertEqual(self.player_type.infos["counted"].value_config["events"], rules)
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.player_info(A, "counted"), 1)

    async def test_info_rules_share_variables_and_read_the_values_from_before_the_event(self):
        await self.register_info(info_key="streak", value_config={"type": "int", "initial": 0, "events": {
            "player_death": {"role": "attacker", "increment": 1},
        }})
        await self.register_info(info_key="seen_streak", value_config={"type": "int", "initial": 0, "events": {"player_death": [
            {"role": "attacker", "variables": {"bonus": "attacker.infos.streak + 10"}, "absolute": "variables.bonus"},
            {"role": "victim", "absolute": "variables.bonus"},
        ]}})
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.player_info(A, "streak"), 1)
        self.assertEqual(self.player_info(A, "seen_streak"), 10)            # streak was still 0 for every rule
        self.assertEqual(self.player_info(B, "seen_streak"), 10)            # the variable of the first block

    async def test_info_rules_still_run_below_min_players(self):
        await self.register_info(info_key="streak", value_config={"type": "int", "initial": 0, "events": {
            "player_death": {"role": "attacker", "increment": 1},
        }})
        self.server.config.set_overrides({"MinPlayers": 5})              # only 2 humans online
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.stat("player", A, "kills"), 0)              # no stats...
        self.assertEqual(self.player_info(A, "streak"), 1)                # ...but the infos follow the game

    async def test_a_misspelled_role_is_reported(self):
        await self.register_info(info_key="typo", value_config={"type": "int", "initial": 0, "events": {
            "player_death": {"role": "atacker", "increment": 1},
        }})
        with self.assertLogs("EntityInfoManager", level="WARNING") as logs:
            await self.c.push_events(death(1, A, B))
        self.assertIn("invalid role 'atacker'", str(logs.output))

    async def test_an_entity_info_can_only_be_set(self):
        definition = EntityInfoDefinition(0, "owner", "Owner", None, "entity_player", "")
        self.assertEqual(definition.handle_operation("absolute", "", A), A)
        for operation in ("increment", "decrement"):
            with self.subTest(operation), self.assertRaises(ValueError):
                definition.handle_operation(operation, "", A)

    async def test_removing_a_required_field_is_a_clear_error(self):
        await self.register_info(info_key="editable", value_config={"type": "int", "initial": 0})
        for fields in ({"default_value": None}, {"value_type": None}, {"value_config": None},
                       {"value_config": {"type": None}}, {"value_config": 5}):
            with self.subTest(fields=fields):
                reply = await self.edit(type="info", entity_type="player", info_key="editable", fields=fields)
                self.assertFalse(reply["success"])
                self.assertNotIn("Internal server error", reply["error"]["message"])

    async def test_change_a_default_and_refuse_a_wrong_type(self):
        reply = await self.edit(type="info", entity_type="weapon", info_key="slot", fields={"default_value": "primary"})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(self.server.entity_manager.get_entity_type(code="weapon").infos["slot"].default_value, "primary")
        reply = await self.edit(type="info", entity_type="weapon", info_key="multiplier", fields={"value_type": "int", "default_value": "x"})
        self.assertFalse(reply["success"])
        self.assertEqual(self.server.entity_manager.get_entity_type(code="weapon").infos["multiplier"].value_type.value, "float")

    async def test_entity_info_type_requires_and_binds_an_existing_type(self):
        info_manager = self.server.entity_manager.info_manager
        fields = {
            "entity_type": "weapon",
            "info_key": "owner",
            "display_name": "Owner",
            "value_type": "entity_player",
            "default_value": A,
        }
        with self.assertRaisesRegex(ValueError, "Unknown entity type 'missing'"):
            await info_manager.manage_info_registry({**fields, "value_type": "entity_missing"})

        await info_manager.manage_info_registry(fields)
        em = self.server.entity_manager
        weapon_type = em.get_entity_type(code="weapon")
        definition = weapon_type.infos["owner"]
        self.assertEqual(definition.persisted_fields()["value_type"], "entity_player")
        self.assertIs(definition.value_entity_type, em.player_entity_type)

        weapon = weapon_type.create_entity(999, "test-weapon")
        # a target that is not in memory yet still expands to an object, not a plain string
        no_one = "76561198099999999"
        self.assertTrue(weapon.set_info_value("owner", no_one))
        self.assertEqual(weapon.to_context()["infos"]["owner"], {"target_name": no_one, "type": "player"})
        self.assertTrue(weapon.set_info_value("owner", A))
        self.assertEqual(weapon.get_info_value("owner"), A)
        player = em.player_entity_type.create_entity(1000, A)
        self.assertFalse(weapon.set_info_value("owner", player))

        await info_manager.manage_info_registry({
            "entity_type": "player",
            "info_key": "favorite_weapon",
            "display_name": "Favorite weapon",
            "value_type": "entity_weapon",
            "default_value": "test-weapon",
        })
        self.assertTrue(player.set_info_value("favorite_weapon", "test-weapon"))
        context = weapon.to_context()
        self.assertEqual(context["infos"]["owner"]["type"], "player")
        self.assertEqual(context["infos"]["owner"]["unique_id"], A)
        self.assertEqual(context["infos"]["owner"]["infos"]["favorite_weapon"], "test-weapon")

        weapon_type.infos.pop("owner")
        info_manager.fetch_definitions()
        reloaded_definition = em.get_entity_type(code="weapon").infos["owner"]
        self.assertEqual(reloaded_definition.value_type_str, "entity_player")
        self.assertIs(reloaded_definition.value_entity_type, em.player_entity_type)


class EditEventTests(EditBase):
    async def test_add_a_payload_field(self):
        reply = await self.edit(type="event", event_name="player_death",
                                fields={"event_data": {"noscope": {"type": "bool", "default": False}}})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(sorted(reply["data"]["fields"]["event_data"]), ["attacker_present", "headshot", "noscope"])
        event = self.server.event_manager.get_event_by_name("player_death")
        self.assertEqual(event.validate_payload({"attacker": A, "noscope": 1})["noscope"], True)

    async def test_add_and_remove_a_role(self):
        roles = sorted(self.server.event_manager.get_event_by_name("player_hurt").roles)
        self.assertNotIn("weapon", roles)                   # the pack's player_hurt has no weapon role to start with
        reply = await self.edit(type="event", event_name="player_hurt", fields={"roles": {"weapon": "weapon"}})
        self.assertEqual(sorted(reply["data"]["fields"]["roles"]), sorted([*roles, "weapon"]))
        reply = await self.edit(type="event", event_name="player_hurt", fields={"roles": {"weapon": None}})
        self.assertEqual(sorted(reply["data"]["fields"]["roles"]), roles)

    async def test_deactivate_an_event(self):
        await self.edit(type="event", event_name="player_death", fields={"is_active": False})
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.stat("player", A, "kills"), 0)

    async def test_builtin_events_cannot_be_edited(self):
        reply = await self.edit(type="event", event_name="player_connect", fields={"description": "x"})
        self.assertIn("built-in", reply["error"]["message"])


class EditEntityTests(EditBase):
    async def test_set_infos_and_stats_of_one_entity(self):
        reply = await self.edit(type="entity", entity_type="weapon", target_name="ak47", infos={"slot": "primary"}, stats={"kills": 10})
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"], {"entity_type": "weapon", "target_name": "ak47", "stats": {"kills": 10}, "infos": {"slot": "primary"}})
        await self.server.flush()
        weapon = self.server.entity_manager.get_entity_type(code="weapon").get_entity_by_targetname("ak47")
        self.assertEqual(self.repo.info_values[(weapon.id, weapon.type.infos["slot"].id)], "primary")
        self.assertEqual(self.repo.stat_values[(weapon.id, weapon.type.stats["kills"].id)]["value_int"], 10)

    async def test_one_bad_value_and_nothing_is_applied(self):
        reply = await self.edit(type="entity", entity_type="player", target_name=A, stats={"kills": 5, "deaths": "lots"})
        self.assertFalse(reply["success"])
        self.assertEqual(self.stat("player", A, "kills"), 0)
        await self.server.apply_schema_bundle(ZE_RULES)                      # damage_points, a derived stat
        reply = await self.edit(type="entity", entity_type="player", target_name=A, stats={"damage_points": 3})
        self.assertIn("derived", reply["error"]["message"])

    async def test_limits_still_apply(self):
        reply = await self.edit(type="entity", entity_type="player", target_name=A, stats={"skill": -50})
        self.assertEqual(reply["data"]["stats"]["skill"], 0)                 # the skill stat has min 0


if __name__ == "__main__":
    unittest.main()
