"""
A pack's stats rebuild the event index and the awards once, not once per stat (EntityStatManager.deferred): with
150 stats that was most of the time a pack took to apply. What a registration checks is unchanged.
"""
from __future__ import annotations

from unittest import mock

from tests.packs import load_pack
from tests.test_web_api import WebBase


class PackIndexOnceTests(WebBase):
    def bundle(self):
        pack = load_pack("css_default.json")
        return {key: pack[key] for key in ("entity_types", "infos", "stats", "events")}

    async def apply(self, bundle):
        manager = self.server.entity_manager.stat_manager
        with mock.patch.object(manager, "rebuild_index", wraps=manager.rebuild_index) as rebuilt, \
                mock.patch.object(self.server.period_manager, "refresh_awards",
                                  wraps=self.server.period_manager.refresh_awards) as refreshed:
            _counts, errors = await self.server.apply_schema_bundle(bundle)
        self.assertEqual(errors, [])
        return rebuilt.call_count, refreshed.call_count

    async def test_a_pack_of_stats_rebuilds_once(self):
        bundle = self.bundle()
        for stat in bundle["stats"]:                         # every stat changed: each one is stored again
            stat["description"] = f"{stat.get('description') or ''} (changed)"
        self.assertGreater(len(bundle["stats"]), 20)
        self.assertEqual(await self.apply(bundle), (1, 1))
        manager = self.server.entity_manager.stat_manager
        indexed = {definition.stat_key for rules in manager.event_index.values() for definition, _ in rules}
        for stat in bundle["stats"]:
            if (stat.get("value_config") or {}).get("events"):
                self.assertIn(stat["stat_key"], indexed)

    async def test_the_same_pack_again_rebuilds_nothing(self):
        await self.apply(self.bundle())
        self.assertEqual(await self.apply(self.bundle()), (0, 0))

    async def test_an_event_of_the_same_pack_is_still_checked_against_its_stats(self):
        bundle = {
            "stats": [{"entity_type": "server", "stat_key": "counted", "display_name": "Counted",
                       "value_config": {"type": "int", "initial": 0, "events": {"brand_new_round": {
                           "increment": {"for": "who in server.online_players", "do": 1}}}}}],
            "events": [{"event_name": "brand_new_round", "event_displayname": "Brand new", "roles": {"who": "player"}}],
        }
        _counts, errors = await self.server.apply_schema_bundle(bundle)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("would hide the loop variable", errors[0])
