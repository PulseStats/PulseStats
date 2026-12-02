"""How the values of a player or a stat are written in a notification."""
from tests.test_integration import A, B, IntegrationBase

HURT = {"name": "player_hurt", "seq": 1, "data": {"attacker": A, "victim": B, "hitgroup": "1", "damage": 1}}


class NotificationTextTests(IntegrationBase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()

    async def rendered(self, template):
        """The message of a stat rule that adds 1 to the attacker's `note` on player_hurt."""
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "note", "display_name": "Note", "value_config": {
                "type": "int", "initial": 0, "events": {"player_hurt": {
                    "role": "attacker", "increment": 1, "notification": {"attacker": template}}}}}}})
        self.assertTrue(registration["success"], registration)
        reply = await self.c.push_events(HURT)
        return reply["data"]["reports"][0]["notifications"][0]["message"]

    async def test_a_player_name_cannot_add_color_tags(self):
        await self.c.connect_player(A, "{red}Alice", userid=11)
        self.assertEqual(await self.rendered("{green}{attacker.current_name}"), "{green}(red)Alice")

    async def test_a_player_without_a_profile_is_shown_by_id(self):
        await self.c.connect_player(A, "Alice", userid=11)                        # B never connected
        self.assertEqual(await self.rendered("{victim.current_name}"), B)

    async def test_a_large_float_has_no_exponent(self):
        await self.c.connect_player(A, "Alice", userid=11)
        self.assertEqual(await self.rendered("{attacker.stats.note * 1234567.5}"), "1234567.5")

    async def test_an_event_field_cannot_add_color_tags_either(self):
        # used to pass as it was: `event.*` was trusted, and a payload carries what players type (a new name, a chat
        # line), so "{event.newname} ..." let a name color the line and pass for an admin message
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "renames", "display_name": "Renames", "value_config": {
                "type": "int", "initial": 0, "events": {"player_changename": {
                    "increment": 1, "notification": {"broadcast": "{olive}{event.oldname}{default} is now {event.newname}"}}}}}}})
        self.assertTrue(registration["success"], registration)
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.change_player_name(A, "{red}[ADMIN]{default} Alice")
        await self.c.request({"method": "ping"})                        # the queued notify frames have arrived
        messages = [message["message"] for notify in self.c.notified if notify["event"] == "player_changename"
                    for message in notify["notifications"]]
        self.assertEqual(messages, ["{olive}Alice{default} is now (red)[ADMIN](default) Alice"])

    async def test_a_float_has_at_most_two_decimals_and_no_trailing_zero(self):
        await self.c.connect_player(A, "Alice", userid=11)
        self.assertEqual(await self.rendered("{attacker.stats.note / 4} {attacker.stats.note / 3} {attacker.stats.note * 2.0}"),
                         "0.25 0.33 2")


class BotNotificationTests(IntegrationBase):
    """`<role>.is_bot`: what a pack uses to keep the bots out of a connect announcement (games/css_ze.json)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        self.server.config.add_definition("ConnectAnnounce", True, "Announce connections")
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "connections", "display_name": "Connections", "value_config": {
                "type": "int", "initial": 0, "events": {"player_connect": {
                    "increment": 1,
                    "notification": {
                        "enabled": "config.ConnectAnnounce and not player.is_bot",
                        "broadcast": "{player.current_name} connected",
                    }}}}}}})
        self.assertTrue(registration["success"], registration)

    def announced(self):
        """The broadcast messages the daemon sent on its own (a built-in event has no reply to carry them)."""
        return [message["message"] for notify in self.c.notified if notify["event"] == "player_connect"
                for message in notify["notifications"]]

    async def test_a_human_is_announced_and_a_counted_bot_is_not(self):
        self.server.config.set_override("IncludeBotsPlayers", True)     # the bot gets an entity, so it notifies
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player("BOT_Dave", "Dave", userid=12, bot=True)
        await self.c.request({"method": "ping"})                        # the queued notify frames have arrived
        self.assertEqual(self.announced(), ["Alice connected"])

    async def test_the_config_switch_turns_the_announcement_off(self):
        self.server.config.set_override("ConnectAnnounce", False)
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.request({"method": "ping"})
        self.assertEqual(self.announced(), [])

    async def resume(self, unique_id, name, userid):
        reply = await self.c.request({"method": "push", "push": {
            "type": "player", "action": "connect",
            "player": {"unique_id": unique_id, "name": name, "ip": "1.2.3.4:27005", "userid": userid, "resumed": True}}})
        self.assertTrue(reply["success"], reply)
        return reply

    async def test_a_resumed_session_is_not_a_new_connection(self):
        """
        Issue #134: after a daemon restart or a reconnection the plugin announces everybody who is still on the
        server again. Those pushes say `resumed`, and nobody joined: the session opens, but `player_connect`
        is not fired, so nothing counts a second connection or greets them a second time.
        """
        await self.c.connect_player(A, "Alice", userid=11)
        pm = self.server.player_manager
        player = pm.get_player(A)
        self.assertEqual(player.get_stat_value("connections"), 1)

        await pm.clear()                                                # the link to the game server went down
        self.assertFalse(pm.is_online(A))
        reply = await self.resume(A, "Alice", 11)
        await self.c.request({"method": "ping"})

        self.assertEqual(reply["data"]["accepted"], 1)
        self.assertTrue(pm.is_online(A))
        self.assertIsNotNone(pm.sessions[A].db_id)                      # a session row like any other
        self.assertEqual(len(self.repo.sessions), 2)
        self.assertEqual(pm.get_player(A).get_stat_value("connections"), 1)
        self.assertEqual(self.announced(), ["Alice connected"])         # the real join only

    async def test_a_player_who_really_joins_still_counts(self):
        """`resumed` is opt-in: a connect without it (or with anything but true) is a join, as before."""
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.request({"method": "push", "push": {"type": "player", "action": "disconnect",
                                                         "player": {"unique_id": A}}})
        await self.c.request({"method": "push", "push": {
            "type": "player", "action": "connect",
            "player": {"unique_id": A, "name": "Alice", "userid": 12, "resumed": "yes"}}})
        await self.c.request({"method": "ping"})
        self.assertEqual(self.server.player_manager.get_player(A).get_stat_value("connections"), 2)
        self.assertEqual(self.announced(), ["Alice connected", "Alice connected"])


class MissingRoleTests(IntegrationBase):
    """
    A role that did not resolve is null, not absent.

    IncludeBotsInvoled on with IncludeBotsPlayers off is the configuration that produces it: the event is
    processed, but the bot has no player entity, so `victim` names nothing. The template used to fail with
    "Undefined variable key: victim" and print `{victim.current_name}` into the chat line; a pack can now ask
    for a fallback instead, the way games/css_ze.json does.
    """

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.c = await self.client()
        self.server.config.set_overrides({"IncludeBotsInvoled": True, "IncludeBotsPlayers": False})
        await self.c.connect_player(A, "Alice", userid=11)
        await self.c.connect_player("BOT_Dave", "Dave", userid=12, bot=True)
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "note", "display_name": "Note", "value_config": {
                "type": "int", "initial": 0, "events": {"player_death": {
                    "role": "attacker", "increment": 1, "notification": {
                        "attacker": "killed {victim.current_name if victim else 'an enemy'}"
                                    "{concat(' (', victim.stats.note, ')') if victim else ''}",
                    }}}}}}})
        self.assertTrue(registration["success"], registration)

    async def killed(self, victim):
        reply = await self.c.push_events(
            {"name": "player_death", "data": {"attacker": A, "victim": victim, "weapon": "ak47"}})
        reports = reply["data"]["reports"]
        return [n["message"] for n in reports[0]["notifications"]] if reports else []

    async def test_an_untracked_bot_victim_falls_back_to_a_noun(self):
        # the pack's own death message goes to the victim, which a bot without an entity never is
        self.assertEqual(await self.killed(12), ["killed an enemy"])

    async def test_a_victim_that_did_resolve_is_still_named(self):
        await self.c.connect_player(B, "Bob", userid=13)
        self.assertIn("killed Bob (0)", await self.killed(13))

    async def test_a_missing_role_is_null_rather_than_undefined(self):
        """The failure this fixes: the name has to exist to be testable, and `.x` on it still says what broke."""
        registration = await self.c.request({"method": "register", "register": {"type": "stat", "stat": {
            "entity_type": "player", "stat_key": "note2", "display_name": "Note2", "value_config": {
                "type": "int", "initial": 0, "events": {"player_death": {
                    "role": "attacker", "increment": 1,
                    "notification": {"attacker": "[{victim.current_name}]"}}}}}}})
        self.assertTrue(registration["success"], registration)
        # a template that cannot be read is logged once, so it is the first death that has to be watched
        with self.assertLogs("EventManager", level="WARNING") as logs:
            messages = await self.killed(12)
        self.assertIn("[{victim.current_name}]", messages)      # still visible, but no longer "Undefined variable"
        self.assertIn("Cannot read '.current_name' of a NoneType", " ".join(logs.output))
        self.assertNotIn("Undefined variable key: victim", " ".join(logs.output))


    async def test_an_info_rule_sees_the_missing_role_as_null_too(self):
        # used to fail with "Undefined variable key: victim" and leave the info alone: the info rules only had the
        # roles that resolved, where the stat rules have every declared role (null when it did not resolve)
        await self.server.entity_manager.info_manager.manage_info_registry({
            "entity_type": "player", "info_key": "last_kill", "display_name": "Last kill", "value_config": {
                "type": "int", "initial": 0, "events": {"player_death": {
                    "role": "attacker", "absolute": "victim.stats.note + 10 if victim else 1"}}}})
        await self.killed(12)
        self.assertEqual(self.server.player_manager.get_player(A).get_info_value("last_kill"), 1)
        await self.c.connect_player(B, "Bob", userid=13)
        await self.killed(13)
        self.assertEqual(self.server.player_manager.get_player(A).get_info_value("last_kill"), 10)


class ReservedRoleTests(IntegrationBase):
    async def test_variables_cannot_be_a_role_or_a_payload_field(self):
        c = await self.client()
        for extra in ({"roles": {"variables": "player"}}, {"event_data": {"variables": {"type": "int"}}}):
            with self.subTest(extra=extra):
                reply = await c.request({"method": "register", "register": {"type": "event", "event": {
                    "event_name": "custom", "event_displayname": "Custom", **extra}}})
                self.assertFalse(reply["success"])
