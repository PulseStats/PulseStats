"""
Deaths in the zombie packs: a zombie killed by a human, and a human infected by a zombie (player_infect) - the
infection is the human's death. And the zombie packs keep css_default's kills per weapon (kills_<weapon>): a weapon's page ranks its players by the kills
made with it (its links take every player stat tagged as being about that weapon), beside the damage done with it.
"""
from tests.test_integration import A, B, death
from tests.test_round_wins import PackBase


class EscapeWeaponKillsTests(PackBase):
    PACK_FILE = "css_ze.json"

    async def test_a_human_killing_a_zombie_counts_the_kill_for_the_weapon(self):
        await self.join(A, "humans")
        await self.join(B, "zombies")
        await self.push("player_death", **death(self.seq + 1, A, B, weapon="ak47")["data"])
        self.assertEqual(self.stat("player", A, "kills_ak47"), 1)
        self.assertEqual(self.stat("player", A, "kills_p90"), 0)
        definition = self.server.entity_manager.player_entity_type.stats["kills_ak47"]
        # tagged as being about the AK-47: what its page's "every stat about it" ranking takes
        self.assertEqual((definition.category.entity_type, definition.category.target_name), ("weapon", "ak47"))


    async def test_an_infection_is_the_humans_death_a_mother_zombie_is_not(self):
        await self.join(A, "humans")
        await self.join(B, "zombies")
        await self.push("player_infect", victim=A, attacker=B)
        self.assertEqual(self.stat("player", A, "deaths"), 1)          # infected: their death as a human
        self.assertEqual(self.stat("player", B, "deaths"), 0)
        await self.push("player_death", **death(self.seq + 1, A, B, weapon="ak47")["data"])
        self.assertEqual(self.stat("player", B, "deaths"), 1)          # the zombie killed by a human
        await self.push("player_infect", victim=B, mother=True)
        self.assertEqual(self.stat("player", B, "deaths"), 1)          # turned by the game, killed by nobody


class ZombieWeaponKillsTests(EscapeWeaponKillsTests):
    PACK_FILE = "css_zombie.json"
