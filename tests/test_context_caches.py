"""
What a rule reads is cached across events (#263), and never stale.

* `ServerConfig.to_context()` is built once and dropped by every setter.
* `PlayerManager.counted_count` / `counted_players()` sort the sessions only when one connects or leaves, or when
  IncludeBotsPlayers flips.
* An entity's `stats` / `infos` context is rebuilt only when one of its values, or a definition of its type,
  changed. Each of those is checked here: a cache that hands out a value from before the change is worse than none.
"""
import unittest

from pulsestats.server.ServerConfig import ServerConfig
from pulsestats.utils.common import VersionedDict
from tests.test_integration import A, B, IntegrationBase, death


class VersionedDictTests(unittest.TestCase):
    def test_every_write_moves_the_version(self):
        d = VersionedDict(a=1)
        self.assertEqual(d, {"a": 1})
        seen = [d.version]
        for write in (lambda: d.__setitem__("b", 2), lambda: d.update(c=3), lambda: d.pop("c"),
                      lambda: d.setdefault("e", 5), lambda: d.__delitem__("b"), lambda: d.popitem(), d.clear):
            write()
            self.assertGreater(d.version, seen[-1])
            seen.append(d.version)
        version = d.version
        d.setdefault("x", 1)
        d.setdefault("x", 2)                     # already there: nothing changed
        self.assertEqual(d.version, version + 1)
        _ = d.get("x"), list(d), len(d)          # reads never move it
        self.assertEqual(d.version, version + 1)


class ConfigContextTests(unittest.TestCase):
    def test_built_once_and_dropped_by_every_setter(self):
        config = ServerConfig({"MinPlayers": 0})
        first = config.to_context()
        self.assertIs(config.to_context(), first)

        for change, key, expected in (
            (lambda: config.add_definition("css.points", 1), "css", {"points": 1}),
            (lambda: config.set_game_defaults({"css.points": 2}), "css", {"points": 2}),
            (lambda: config.set_game_default("css.bonus", 3), "css", {"points": 2, "bonus": 3}),
            (lambda: config.set_overrides({"css.points": 4}), "css", {"points": 4, "bonus": 3}),
            (lambda: config.set_override("MinPlayers", 5), "MinPlayers", 5),
            (lambda: config.clear_override("MinPlayers"), "MinPlayers", 0),
        ):
            before = config.to_context()
            change()
            after = config.to_context()
            self.assertIsNot(after, before)
            self.assertEqual(after[key], expected)


class CountedPlayersTests(IntegrationBase):
    async def test_the_count_follows_connections_and_the_bot_setting(self):
        c = await self.client()
        pm = self.server.player_manager
        self.assertEqual(pm.counted_count, 0)
        await c.connect_player(A, "Alice", 1)
        await c.connect_player(B, "Bob", 2)
        self.assertEqual(pm.counted_count, 2)
        self.assertEqual([s.unique_id for s in pm.counted_players()], [A, B])     # oldest connection first

        self.server.config.set_override("IncludeBotsPlayers", False)
        await c.connect_player("BOT_1", "Bot", 3, bot=True)      # a bot: counted only with IncludeBotsPlayers
        self.assertEqual(pm.counted_count, 2)
        self.server.config.set_override("IncludeBotsPlayers", True)
        self.assertEqual(pm.counted_count, 3)

        await pm.remove_player(A)
        self.assertEqual([s.unique_id for s in pm.counted_players()], [B, "BOT_1"])

    async def test_the_list_handed_out_is_a_copy(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        pm = self.server.player_manager
        pm.counted_players().clear()
        self.assertEqual(pm.counted_count, 1)


class EntityContextTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        await self.c.connect_player(A, "Alice", 1)
        await self.c.connect_player(B, "Bob", 2)
        self.alice = self.server.player_manager.get_player(A)

    async def test_a_value_change_is_seen_at_once(self):
        before = self.alice.to_context()["stats"]["kills"]
        await self.c.push_events(death(1, A, B))
        self.assertEqual(self.alice.to_context()["stats"]["kills"], before + 1)
        self.alice.set_stat_value("kills", 40, mark_dirty=False)
        self.assertEqual(self.alice.to_context()["stats"]["kills"], 40)

    async def test_an_info_change_is_seen_at_once(self):
        info_key = next(key for key, d in self.alice.type.infos.items() if d.value_type_str == "int")
        self.alice.set_info_value(info_key, 7)
        self.assertEqual(self.alice.to_context()["infos"][info_key], 7)
        self.alice.remove_info(info_key)
        self.assertEqual(self.alice.to_context()["infos"][info_key], self.alice.type.infos[info_key].default_value)

    async def test_what_a_caller_does_to_its_copy_stays_there(self):
        context = self.alice.to_context()
        context["stats"]["kills"] = 999
        context["infos"].clear()
        again = self.alice.to_context()
        self.assertNotEqual(again["stats"]["kills"], 999)
        self.assertTrue(again["infos"])

    async def test_a_changed_initial_value_is_seen(self):
        player_type = self.alice.type
        key = next(k for k, d in player_type.stats.items()
                   if not d.is_derived and k not in self.alice.stats and d.stat_type.value == "int")
        self.alice.to_context()                                       # cached
        definition = player_type.stats[key]
        definition.update(value_config={**definition.value_config, "initial": 123})
        self.assertEqual(self.alice.to_context()["stats"][key], 123)

    async def test_a_removed_or_added_definition_changes_the_keys(self):
        player_type = self.alice.type
        key = next(k for k, d in player_type.stats.items() if not d.is_derived)
        self.assertIn(key, self.alice.to_context()["stats"])
        definition = player_type.stats.pop(key)
        self.assertNotIn(key, self.alice.to_context()["stats"])
        player_type.stats[key] = definition
        self.assertIn(key, self.alice.to_context()["stats"])
