"""
Issue #161: the CS:S plugins add hits and shots up before they send them, one player_hurt per attacker, victim,
(weapon) and hitgroup carrying `hits` and the summed `damage`, and one weapon_fire per shooter carrying `shots`.

What has to hold is that nothing a pack counts can tell the difference: the same game sent as one event per bullet
(the way a plugin that does not add them up still sends it, without `hits`) and sent added up, in windows the way
the plugin's timer cuts it, must end with the same value in every stat of every entity, the same counters in the
open periods and the same awards. Both packs, through the real daemon and its protocol.
"""
import json
import logging
import random
import unittest
from collections import Counter, defaultdict

from pulsestats.Constants import ValueType
from pulsestats.core.Config import Config
from pulsestats.core.PulseStatsHandler import PulseStatsHandler
from tests.MemoryRepository import MemoryRepository
from tests.test_integration import A, B, C, ROOT, ZE_CONFIG, FakeGameServer

D = "76561198000000004"
WINDOW = 7      # hits a flush of the plugin's timer happens to carry: small, so lines span several windows


def load_pack(name):
    return json.loads((ROOT / "games" / name).read_text(encoding="utf-8"))


def batched(events, keys, count_field, summed=()):
    """
    What the plugin sends for `events`: per window of WINDOW events, one event per value of `keys` (in the order the
    lines started), with `count_field` the number of events it stands for and every `summed` field added up.
    """
    out = []
    for start in range(0, len(events), WINDOW):
        lines = {}
        for data in events[start:start + WINDOW]:
            key = tuple(data.get(k) for k in keys)
            line = lines.get(key)
            if line is None:
                lines[key] = line = {**data, count_field: 0, **{field: 0 for field in summed}}
            line[count_field] += 1
            for field in summed:
                line[field] += data[field]
        out.extend(lines.values())
    return out


class BatchingBase(unittest.IsolatedAsyncioTestCase):
    PACK_FILE = None

    async def asyncSetUp(self):
        self.pack = load_pack(self.PACK_FILE)
        self.handlers = {}
        self.clients_by_mode = {}
        for mode in ("single", "batched"):
            repo = MemoryRepository()
            handler = await self.make_pack_handler(repo)
            client = await FakeGameServer.connect(handler.server.bound_port)
            self.addAsyncCleanup(client.close)
            self.handlers[mode], self.clients_by_mode[mode] = handler, client
            for userid, player in enumerate((A, B, C, D), start=11):
                await client.connect_player(player, f"p{userid}", userid=userid)

    async def make_pack_handler(self, repo):
        config = Config.from_dict({"PulseStats": {"port": 0, "FlushIntervalSeconds": 3600}})
        repo.server_config.setdefault(1, dict(ZE_CONFIG))
        # the pack's periods and awards, as the defaults import stores them: the totals of a map period and the
        # awards it would give are counted too, not only the all-time values
        for row in self.pack.get("period_types", []):
            repo.period_types.append({"server_id": 1, "open_event": None, "close_event": None, "scope_role": None,
                                      "interval_days": None, "is_active": True, "level": None, **row})
        for row in self.pack.get("awards", []):
            repo.award_defs.append({"server_id": 1, "description": None, "sort_order": "desc", "min_value": 0,
                                    "top_n": 1, "scope_target": "", "is_active": True, "image": None,
                                    "entity_type_code": row["entity_type"],
                                    **{k: v for k, v in row.items() if k != "entity_type"}})
        handler = PulseStatsHandler(config, repository=repo)
        await handler.start()
        for server in handler.server_manager.servers.values():
            await server.apply_schema_bundle(self.pack)
            # the hitgroups are not auto_create: the defaults import seeds them from the pack's `entities`
            entity_manager = server.entity_manager
            for item in self.pack.get("entities", []):
                await entity_manager.declare_entity(entity_manager.get_entity_type(code=item["entity_type"]),
                                                    item["target_name"])
        self.addAsyncCleanup(handler.shutdown)
        return handler

    async def both(self, *events):
        """Events every handler gets as they are (team changes, the map start)."""
        for client in self.clients_by_mode.values():
            reply = await client.push_events(*events)
            self.assertEqual(reply["data"]["errors"], [])

    async def push(self, mode, name, datas):
        client = self.clients_by_mode[mode]
        for start in range(0, len(datas), 100):
            reply = await client.push_events(*({"name": name, "data": d} for d in datas[start:start + 100]))
            self.assertEqual(reply["data"]["errors"], [])

    @staticmethod
    def server_of(handler):
        return handler.server_manager.get_server_by_id(1)

    def stats(self, mode):
        """
        Every stat of every entity in memory: {(type, target_name, stat_key): value}. Not the points in time
        (a map's `last_played` is the clock of the event, and the two games are not played in the same second).
        """
        server = self.server_of(self.handlers[mode])
        config = server.config.to_context()
        out = {}
        for entity_type in server.entity_manager.entity_types.values():
            for entity in list(entity_type.entities.values()):
                for stat_key, definition in entity_type.stats.items():
                    if definition.stat_type is ValueType.TIME:
                        continue
                    out[(entity_type.code, entity.target_name, stat_key)] = \
                        server.entity_manager.stat_manager.read_value(entity, stat_key, config)
        return out

    def periods(self, mode):
        """The counters of every open period, and the awards they would give now, by names rather than ids."""
        manager = self.server_of(self.handlers[mode]).period_manager
        entity_manager = self.server_of(self.handlers[mode]).entity_manager
        out = {}
        for kind, period in manager.open.items():
            counters = {}
            for (entity_id, stat_id), value in period.counters.items():
                type_code, target_name = period.meta[entity_id]
                stat = entity_manager.get_entity_type(code=type_code).get_stat_by_id(stat_id)
                counters[(type_code, target_name, stat.stat_key)] = value
            awards = [(key, period.meta[entity_id][1], rank, value)
                      for key, entity_id, rank, value in manager.compute_awards(period)]
            out[kind] = (counters, awards)
        return out

    def logged(self, mode, name):
        server = self.server_of(self.handlers[mode])
        type_id = server.event_manager.get_event_by_name(name).id
        return sum(1 for event in server.event_buffer if event.event_type_id == type_id)

    def assert_same_totals(self):
        single, batched_ = self.stats("single"), self.stats("batched")
        self.assertEqual(set(single), set(batched_))
        differences = {key: (single[key], batched_[key]) for key in single if single[key] != batched_[key]}
        self.assertEqual(differences, {})
        self.assertEqual(self.periods("single"), self.periods("batched"))


class CssDefaultBatchingTests(BatchingBase):
    PACK_FILE = "css_default.json"

    def game(self):
        """A seeded game: CT Alice against the Terrorists Bob, Carl and Dave, plus falls (no attacker)."""
        rng = random.Random(161)
        pairs = [(A, B), (A, C), (A, D), (B, A), (C, A), (D, A), (A, A), (None, B)]
        hurts, shots = [], []
        for _ in range(400):
            attacker, victim = rng.choice(pairs)
            data = {"victim": victim, "hitgroup": rng.randrange(8), "damage": rng.randrange(0, 120), "map": "de_dust2"}
            if attacker is not None:
                data["attacker"] = attacker
            hurts.append(data)
        for _ in range(900):
            shots.append({"attacker": rng.choice((A, B, C, D)), "map": "de_dust2"})
        return hurts, shots

    async def test_added_up_hits_and_shots_end_in_the_same_totals_as_one_event_each(self):
        await self.both(
            {"name": "map_start", "data": {"map": "de_dust2"}},
            {"name": "player_team", "data": {"player": A, "team": "ct", "oldteam": "none"}},
            *({"name": "player_team", "data": {"player": p, "team": "t", "oldteam": "none"}} for p in (B, C, D)),
        )
        hurts, shots = self.game()
        # one event per bullet, without `hits` / `shots`: what an older plugin sends, counted as 1 each
        await self.push("single", "player_hurt", hurts)
        await self.push("single", "weapon_fire", shots)
        sent_hurts = batched(hurts, ("attacker", "victim", "hitgroup"), "hits", summed=("damage",))
        sent_shots = batched(shots, ("attacker",), "shots")
        await self.push("batched", "player_hurt", sent_hurts)
        await self.push("batched", "weapon_fire", sent_shots)

        self.assertLess(len(sent_hurts), len(hurts))
        self.assertLess(len(sent_shots), len(shots))
        # The packs keep no row for a hit (`dont_save`, #253): what is read back are the counters, and neither
        # mode writes 385 rows or 1000 of them. The totals below are the whole of what a hit leaves behind.
        self.assertEqual(self.logged("batched", "player_hurt"), 0)
        self.assertEqual(self.logged("single", "player_hurt"), 0)
        self.assertEqual(self.logged("batched", "weapon_fire"), 0)
        self.assert_same_totals()

        # and the totals are the game's, not two equally wrong numbers
        stats = self.stats("batched")
        alice_hits = Counter(h["hitgroup"] for h in hurts if h.get("attacker") == A)
        self.assertEqual(stats[("player", A, "head_hits")], alice_hits[1])
        self.assertEqual(stats[("player", A, "right_leg_hits")], alice_hits[7])
        ct_hits = sum(alice_hits.values())
        t_hits = sum(1 for h in hurts if h.get("attacker") in (B, C, D))
        self.assertEqual(stats[("server", "test1", "ct_hits")], ct_hits)
        self.assertEqual(stats[("server", "test1", "ts_hits")], t_hits)
        self.assertEqual(stats[("map", "de_dust2", "ct_hits")], ct_hits)
        self.assertEqual(stats[("hitgroup", "0", "hits_count")], sum(1 for h in hurts if h["hitgroup"] == 0))
        self.assertEqual(stats[("server", "test1", "ct_shots")], sum(1 for s in shots if s["attacker"] == A))
        self.assertEqual(stats[("map", "de_dust2", "ts_shots")], sum(1 for s in shots if s["attacker"] != A))

    async def test_a_fall_is_no_teams_hit_and_warns_nothing(self):
        """A hit with no attacker (a fall, the world) skips the team hit rules instead of failing on `attacker.infos`."""
        await self.both(
            {"name": "map_start", "data": {"map": "de_dust2"}},
            {"name": "player_team", "data": {"player": B, "team": "t", "oldteam": "none"}},
        )
        client = self.clients_by_mode["single"]
        with self.assertNoLogs("EventManager", logging.WARNING):
            await client.push_events(
                {"name": "player_hurt", "data": {"victim": B, "hitgroup": 0, "damage": 12, "map": "de_dust2"}})
        stats = self.stats("single")
        self.assertEqual(stats.get(("server", "test1", "ts_hits"), 0), 0)
        self.assertEqual(stats.get(("server", "test1", "ct_hits"), 0), 0)
        self.assertEqual(stats[("hitgroup", "0", "hits_count")], 1)

    async def test_a_hit_without_hits_counts_one(self):
        client = self.clients_by_mode["single"]
        await client.push_events(
            {"name": "player_hurt", "data": {"attacker": A, "victim": B, "hitgroup": 1, "damage": 30}},
            {"name": "player_hurt", "data": {"attacker": A, "victim": B, "hitgroup": 1, "damage": 30, "hits": 4}},
        )
        stats = self.stats("single")
        self.assertEqual(stats[("player", A, "head_hits")], 5)
        self.assertEqual(stats[("hitgroup", "1", "hits_count")], 5)


class CssZeBatchingTests(BatchingBase):
    PACK_FILE = "css_ze.json"

    def game(self):
        """Humans Alice and Bob shooting zombies Carl and Dave: enough damage to cross the defending milestones."""
        rng = random.Random(1610)
        hurts = []
        for _ in range(600):
            hurts.append({"attacker": rng.choice((A, B)), "victim": rng.choice((C, D)),
                          "weapon": rng.choice(("p90", "m4a1", "deagle", "hegrenade")),
                          "hitgroup": rng.randrange(8), "damage": rng.randrange(1, 90)})
        return hurts

    async def test_added_up_hits_end_in_the_same_totals_as_one_event_each(self):
        await self.both({"name": "map_start", "data": {"map": "ze_test"}})
        hurts = self.game()
        await self.push("single", "player_hurt", hurts)
        sent = batched(hurts, ("attacker", "victim", "weapon", "hitgroup"), "hits", summed=("damage",))
        await self.push("batched", "player_hurt", sent)

        self.assertLess(len(sent), len(hurts))
        self.assert_same_totals()

        stats = self.stats("batched")
        damage = defaultdict(int)
        for h in hurts:
            damage[h["attacker"]] += h["damage"]
        required = ZE_CONFIG["css_zescape.human_damage_required"]
        # skill: one point per 1000 damage, worked out from damage_total before and after each event - which
        # telescopes, so a line of 40 hits crosses exactly the milestones its 40 hits would have
        self.assertGreater(damage[A] // required, 1)
        self.assertEqual(stats[("player", A, "damage_total")], damage[A])
        self.assertEqual(stats[("player", A, "skill")], 1000 + damage[A] // required)
        self.assertEqual(stats[("player", B, "skill")], 1000 + damage[B] // required)
        self.assertEqual(stats[("player", A, "damage_weapon_p90")],
                         sum(h["damage"] for h in hurts if h["attacker"] == A and h["weapon"] == "p90"))
        self.assertEqual(stats[("weapon", "m4a1", "damage")], sum(h["damage"] for h in hurts if h["weapon"] == "m4a1"))
        self.assertEqual(stats[("player", B, "chest_hits")],
                         sum(1 for h in hurts if h["attacker"] == B and h["hitgroup"] == 2))
        self.assertEqual(stats[("server", "test1", "damage_total")], sum(damage.values()))
        self.assertEqual(stats[("hitgroup", "3", "hits_count")], sum(1 for h in hurts if h["hitgroup"] == 3))
        # best_defender, the map award, is given from the same counters
        self.assertTrue(self.periods("batched")["map"][1])
