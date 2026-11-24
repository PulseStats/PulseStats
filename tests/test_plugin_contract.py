"""
The SourceMod plugins and the daemon must agree: protocol version, limits, and the events and infos the plugins send.

The plugins only run on a game server, so these tests read their source instead: the #define values of
pulsestats_core.sp, and for every game plugin (a .sp that includes <pulsestats_game>):
- optional FALLBACK_SCHEMA, what it registers when the server has no pack file,
- its pack in games/ (PACKS below): the daemon gets the schema from the defaults imported from it,
- the events, event keys and infos it sends, its own code and the pulsestats_game.inc helpers it calls.

A plugin whose code is commented out (`/* ... */`, while it is being rewritten) is not a game plugin until it is
enabled again. The source is read with regular expressions: a function is `<return type> Name(<params>)` followed by a body between a
`{` and a `}` at the start of a line, the way the plugins are written today.
"""
import importlib.util
import json
import re
import unittest
from pathlib import Path

from pulsestats.Constants import MAX_EVENTS_PER_PUSH, MAX_PACKET_SIZE, PROTOCOL_VERSION
from pulsestats.utils.common import is_identifier

ROOT = Path(__file__).resolve().parent.parent
SCRIPTING = ROOT / "sourcemod" / "scripting"

spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)

FUNCTION_RE = re.compile(r"^(?:(?:public|stock|static)\s+)*\w+\s+(\w+)\(([^)]*)\)\s*\n\{\n(.*?)^\}", re.M | re.S)
DEFINE_RE = re.compile(r"^#define\s+(\w+)\s+(\S+)", re.M)
FALLBACK_RE = re.compile(r'^#define\s+FALLBACK_SCHEMA\s+"((?:[^"\\]|\\.)*)"', re.M)
BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
# the pack of every game plugin: the plugins no longer register it, its defaults are imported into the database
PACKS = {"pulsestats_css.sp": "css_default.json", "pulsestats_css_ze.sp": "css_ze.json"}
PUSH_RE = re.compile(r'PulseStats_PushJsonEvent(?:Shown)?\((\w+|"\w+"),\s*(\w+)[,)]')


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def code(path: Path) -> str:
    """The source without its block comments: a plugin commented out while it is rewritten has no code."""
    return BLOCK_COMMENT_RE.sub("", read(path))


def param_name(param: str) -> str:
    """`const char[] name = ""` -> `name`, `JSON_Object &data` -> `data`."""
    return param.split("=")[0].split()[-1].lstrip("&").split("[")[0]


def functions(text: str) -> dict[str, tuple[list[str], str]]:
    """name -> (parameter names, body)."""
    found = {}
    for m in FUNCTION_RE.finditer(text):
        params = [param_name(p) for p in m.group(2).split(",") if p.strip()]
        found[m.group(1)] = (params, m.group(3))
    return found


CORE_DEFINES = dict(DEFINE_RE.findall(read(SCRIPTING / "pulsestats_core.sp")))
HELPERS = functions(read(SCRIPTING / "include" / "pulsestats_game.inc"))
DEFINITION_KEYS = {
    "entity_types": lambda d: d["code"],
    "infos": lambda d: (d["entity_type"], d["info_key"]),
    "events": lambda d: d["event_name"],
}


def core_int(name: str) -> int:
    return int(CORE_DEFINES[name])


class GamePlugin:
    def __init__(self, path: Path):
        self.name = path.name
        text = code(path)
        fallback = FALLBACK_RE.search(text)
        if self.name not in PACKS:
            raise AssertionError(f"{self.name}: add its pack to PACKS")
        self.fallback = json.loads(re.sub(r"\\(.)", r"\1", fallback.group(1))) if fallback else None
        self.pack_path = ROOT / "games" / PACKS[self.name]

        # its own functions, then every helper of pulsestats_game.inc they call (and the helpers those call)
        self.code = functions(text)
        todo = list(self.code.values())
        while todo:
            _, body = todo.pop()
            for called in re.findall(r"\b(PulseStats_\w+)\(", body):
                if called in HELPERS and called not in self.code:
                    self.code[called] = HELPERS[called]
                    todo.append(HELPERS[called])

    @property
    def pack(self) -> dict:
        return imp.load_pack(self.pack_path)

    def bodies(self):
        return (body for _, body in self.code.values())

    def pushed_events(self) -> dict[str, set[str]]:
        """event name -> the keys the plugin puts in its data."""
        events: dict[str, set[str]] = {}
        for function, (params, body) in self.code.items():
            for name_arg, data in PUSH_RE.findall(body):
                keys = set(re.findall(rf'PulseStats_SetClient\({data},\s*"(\w+)"', body))
                keys |= set(re.findall(rf'\b{data}\.Set\w+\("(\w+)"', body))
                if name_arg.startswith('"'):
                    names = {name_arg.strip('"')}
                elif params[:1] == [name_arg]:
                    # the event name is the helper's first parameter (PulseStats_PushMapEvent): the callers name it
                    names = {n for b in self.bodies() for n in re.findall(rf'\b{function}\("(\w+)"', b)}
                else:
                    raise AssertionError(f"{self.name}: cannot tell which event {function}() pushes")
                for name in names:
                    events.setdefault(name, set()).update(keys)
        return events

    def infos_set(self) -> set[tuple[str, str]]:
        infos = set()
        for body in self.bodies():
            infos |= {("player", key) for key in re.findall(r'PulseStats_SetClientInfo\(\w+,\s*"(\w+)"', body)}
            infos |= {("server", key) for key in re.findall(r'PulseStats_SetServerInfo\("(\w+)"', body)}
            infos |= set(re.findall(r'PulseStats_SetEntityInfo\("(\w+)",\s*"[^"]*",\s*"(\w+)"', body))
        return infos

    def infos_registered_without_pack(self) -> set[tuple[str, str]]:
        infos = {DEFINITION_KEYS["infos"](d) for d in (self.fallback or {}).get("infos", [])}
        if "PulseStats_RegisterTeamSchema" in self.code:
            _, body = self.code["PulseStats_RegisterTeamSchema"]
            infos |= set(re.findall(r'SetString\("entity_type",\s*"(\w+)"\);\s*\w+\.SetString\("info_key",\s*"(\w+)"\)', body))
        return infos


PLUGINS = [GamePlugin(path) for path in sorted(SCRIPTING.glob("*.sp")) if "#include <pulsestats_game>" in code(path)]
def plugin_code(name: str) -> dict[str, tuple[list[str], str]]:
    return next(plugin for plugin in PLUGINS if plugin.name == name).code


CSS_ZE_ENABLED = any(plugin.name == "pulsestats_css_ze.sp" for plugin in PLUGINS)


def by_key(bundle: dict, kind: str) -> dict:
    return {DEFINITION_KEYS[kind](d): d for d in bundle.get(kind) or []}


class CoreLimitsTests(unittest.TestCase):
    def test_the_core_speaks_the_daemons_protocol_version(self):
        self.assertEqual(core_int("PS_PROTOCOL_VERSION"), PROTOCOL_VERSION)

    def test_a_full_push_is_accepted(self):
        self.assertLessEqual(core_int("PS_EVENTS_PER_PUSH"), MAX_EVENTS_PER_PUSH)
        # the request buffer of SendQueuedEvents(): count * (PS_EVENT_NAME + PS_EVENT_DATA + 64) + 128
        item = core_int("PS_EVENT_NAME") + core_int("PS_EVENT_DATA") + 64
        largest = core_int("PS_EVENTS_PER_PUSH") * item + 128
        self.assertLessEqual(largest, MAX_PACKET_SIZE)

    def test_the_longest_event_name_the_core_keeps_is_valid(self):
        self.assertTrue(is_identifier("a" * (core_int("PS_EVENT_NAME") - 1)))

    def test_pulsestats_push_json_event_encodes_into_the_cores_event_size(self):
        # a smaller buffer would cut the JSON, a larger one would be refused by the core
        _, body = HELPERS["PulseStats_PushJsonEvent"]
        self.assertEqual(re.findall(r"char encoded\[(\w+)\]", body), [str(core_int("PS_EVENT_DATA"))])


class CoreSessionTests(unittest.TestCase):
    """
    A session is the whole time somebody was on the server, so the core opens it at the game's own
    `player_connect` and closes it at `player_disconnect` - not at the SourceMod forwards around being fully
    joined, which start counting after the download and the load and never count a player who gave up during
    them. OnClientPostAdminCheck stays as a net at the opening end only; at the closing end there is no net,
    because OnClientDisconnect also runs when the map ends and those players have not left.
    """
    source = read(SCRIPTING / "pulsestats_core.sp")
    code = functions(source)

    def test_the_core_hooks_the_games_own_connect_and_disconnect(self):
        self.assertIn('HookEvent("player_connect", Event_PlayerConnect, EventHookMode_Post)', self.source)
        # Pre: the client still has an index to look their stored id up by
        self.assertIn('HookEvent("player_disconnect", Event_PlayerDisconnect, EventHookMode_Pre)', self.source)

    def test_the_session_opens_on_player_connect(self):
        body = self.code["Event_PlayerConnect"][1]
        self.assertIn('GetClientOfUserId(event.GetInt("userid"))', body)
        # the name has to come off the event: a client who is still connecting has no GetClientName yet
        self.assertIn('event.GetString("name", g_Clients[client].name, MAX_NAME_LENGTH)', body)
        self.assertIn("AnnounceClient(client)", body)

    def test_the_session_closes_on_player_disconnect(self):
        self.assertIn("CloseClientSession(client)", self.code["Event_PlayerDisconnect"][1])
        self.assertIn('PushPlayer("disconnect", player)', self.code["CloseClientSession"][1])

    def test_the_forwards_stay_as_nets_at_the_opening_end_and_announce_only_once(self):
        self.assertIn("AnnounceClient(client)", self.code["OnClientPostAdminCheck"][1])
        self.assertIn("AnnounceClient(client)", self.code["OnClientAuthorized"][1])
        self.assertIn("if (g_Clients[client].announced)", self.code["AnnounceClient"][1])

    def test_nothing_but_player_disconnect_closes_a_session(self):
        """OnClientDisconnect runs at the map end too, and a player carried to the next map has not left."""
        self.assertNotIn("OnClientDisconnect", self.code)
        closers = [name for name, (_, body) in self.code.items() if "CloseClientSession(client)" in body]
        self.assertEqual(closers, ["Event_PlayerDisconnect"])

    def test_the_id_is_read_without_waiting_for_the_client_to_be_in_game(self):
        """PulseStats_GetClientId needs IsClientInGame, and at player_connect nobody is: the core has its own."""
        body = self.code["GetConnectedClientId"][1]
        self.assertIn("IsClientConnected(client)", body)
        self.assertIn("GetClientAuthId(client, AuthId_SteamID64, buffer, maxlen)", body)
        self.assertIn('FormatEx(buffer, maxlen, "BOT_%s", name)', body)
        self.assertIn("GetConnectedClientId(client, g_Clients[client].id, PS_ID_SIZE)",
                      self.code["AnnounceClient"][1])


class GamePluginTests(unittest.TestCase):
    def test_every_plugin_but_the_core_and_the_commands_is_read_as_a_game_plugin(self):
        others = sorted(p.name for p in SCRIPTING.glob("*.sp")
                        if p.name not in ("pulsestats_core.sp", "pulsestats_commands.sp") and code(p).strip())
        self.assertTrue(others)
        self.assertEqual(sorted(p.name for p in PLUGINS), others)

    def test_every_game_plugin_has_its_pack(self):
        for plugin in PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertTrue(plugin.pack_path.is_file(), plugin.pack_path)

    def test_the_fallback_schema_is_valid(self):
        for plugin in PLUGINS:
            if plugin.fallback is None:
                continue
            with self.subTest(plugin=plugin.name):
                self.assertEqual(imp.validate_pack(plugin.fallback), [])

    def test_the_fallback_schema_is_the_pack_definitions(self):
        # the pack may describe its definitions, everything else must be the same
        def strip(d):
            return {k: v for k, v in d.items() if k != "description"}

        for plugin in PLUGINS:
            if plugin.fallback is None:
                continue
            pack = plugin.pack
            for kind in DEFINITION_KEYS:
                in_pack = by_key(pack, kind)
                for key, definition in by_key(plugin.fallback, kind).items():
                    with self.subTest(plugin=plugin.name, kind=kind, key=key):
                        self.assertIn(key, in_pack)
                        self.assertEqual(strip(definition), strip(in_pack[key]))

    def test_every_pushed_event_is_registered_with_or_without_the_pack(self):
        for plugin in PLUGINS:
            pushed = plugin.pushed_events()
            self.assertIn("player_death", pushed, plugin.name)     # the source reader still finds the events
            bundles = [("pack", plugin.pack)]
            if plugin.fallback is not None:
                bundles.append(("fallback", plugin.fallback))
            for kind, bundle in bundles:
                with self.subTest(plugin=plugin.name, schema=kind):
                    self.assertEqual(set(pushed) - set(by_key(bundle, "events")), set())

    def test_the_event_data_has_the_keys_of_the_event(self):
        for plugin in PLUGINS:
            events = by_key(plugin.pack, "events")
            for name, keys in plugin.pushed_events().items():
                with self.subTest(plugin=plugin.name, event=name):
                    self.assertTrue(keys)
                    self.assertIn(name, events, "the pack does not have this event")
                    if plugin.name == "pulsestats_css.sp" and name not in {
                        "player_death", "player_hurt", "round_end", "map_start", "map_end", "weapon_fire",
                    }:
                        continue
                    event = events[name]
                    declared = set(event.get("roles") or {}) | set(event.get("event_data") or {})
                    self.assertEqual(keys - declared, set(), "keys the event does not declare")
                    required = {k for k, d in (event.get("event_data") or {}).items() if d.get("required")}
                    self.assertEqual(required - keys, set(), "required keys the plugin never sends")

    def test_every_info_set_is_registered_with_or_without_the_pack(self):
        for plugin in PLUGINS:
            infos = plugin.infos_set()
            self.assertIn(("server", "current_map"), infos, plugin.name)
            with self.subTest(plugin=plugin.name, schema="pack"):
                self.assertEqual(infos - set(by_key(plugin.pack, "infos")), set())
            if plugin.fallback is not None:
                with self.subTest(plugin=plugin.name, schema="fallback and team schema"):
                    self.assertEqual(infos - plugin.infos_registered_without_pack(), set())

    @unittest.skipUnless(CSS_ZE_ENABLED, "pulsestats_css_ze.sp is commented out while it is rewritten")
    def test_css_ze_does_not_register_a_fallback_schema(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css_ze.sp")
        self.assertIsNone(plugin.fallback)

    @unittest.skipUnless(CSS_ZE_ENABLED, "pulsestats_css_ze.sp is commented out while it is rewritten")
    def test_css_ze_suppresses_infection_deaths_and_uses_configured_notifications(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css_ze.sp")
        source = read(SCRIPTING / plugin.name)
        death_body = plugin.code["Event_PlayerDeath"][1]
        report_body = plugin.code["PulseStats_ShowEventChanges"][1]
        infection_body = plugin.code["PulseStats_ShowInfectionChanges"][1]
        infection_sender = plugin.code["ZR_OnClientInfected"][1]
        self.assertIn("#include <multicolors>", source)
        self.assertIn("ZR_IsClientZombie(attacker)", death_body)
        self.assertIn("ZR_IsClientZombie(victim)", death_body)
        self.assertIn("PulseStats_ShowConfiguredEvent", report_body)
        self.assertIn("PulseStats_ShowConfiguredEvent", infection_body)
        self.assertIn("PulseStats_ShowInfectionChanges", infection_sender)
        helper = functions(read(SCRIPTING / "include" / "pulsestats_game.inc"))
        configured = helper["PulseStats_ShowConfiguredEvent"][1]
        self.assertIn("notifications", configured)
        self.assertIn("CPrintToChat(client", configured)
        self.assertNotIn("PulseStats_ShowChanges", configured)
        self.assertNotRegex(configured, r"(?m)^\s*PrintToChat\(")
        self.assertIn(
            "notification",
            json.dumps(next(stat for stat in plugin.pack["stats"] if stat["stat_key"] == "skill")),
        )
        self.assertNotIn("RequestManager.Get", source)
        self.assertNotIn("JSON_Type_Null", source)

    def test_player_events_display_the_notifications_rendered_by_the_daemon_in_both_css_plugins(self):
        # since #83 the plugins no longer ask for a `report`: the daemon renders the pack's notifications
        helper = functions(read(SCRIPTING / "include" / "pulsestats_game.inc"))
        self.assertNotIn("PulseStats_ShowChanges", helper["PulseStats_ShowConfiguredEvent"][1])
        for plugin in PLUGINS:
            source = read(SCRIPTING / plugin.name)
            with self.subTest(plugin=plugin.name):
                self.assertNotIn("PulseStats_AddReportStat", source)
                self.assertNotIn("You %s", source)
                # a game plugin has no use for the server's main player stat: it shows the templates the daemon
                # rendered, so it never has to know which stat the notification is about. Both plugins used to
                # cache it in a g_sMainPlayerStat nothing ever read.
                self.assertNotIn("PulseStats_GetServerMainPlayerStat", source)
        if CSS_ZE_ENABLED:
            ze = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css_ze.sp")
            self.assertIn("PulseStats_ShowEventChanges", read(SCRIPTING / ze.name))
        css = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        self.assertIn("PulseStats_AddHit(", css.code["Event_PlayerHurt"][1])
        self.assertIn("PulseStats_ShowConfiguredEvent", css.code["Event_PlayerDeath"][1])
        self.assertIn("PulseStats_ShowConfiguredEvent", css.code["PulseStats_PushCssHurt"][1])
        self.assertIn(
            "notification",
            json.dumps(next(stat for stat in css.pack["stats"] if stat["stat_key"] == "skill")),
        )

    def test_both_css_plugins_push_the_games_own_scoreboard(self):
        """
        The score a player sees in game is the game's own, and nothing but the plugin can read it: the website's
        online list shows it beside each team and each player, so both plugins have to send it.

        A player's line carries their deaths too, in the same push: a score with no deaths beside it is not a
        scoreboard, it is half of one.

        Not from inside round_end: the game increments the team score once the round has been counted, so the
        value read there is always one round behind.
        """
        for plugin in PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertIn("PushTeamScore(", plugin.code["PushScores"][1])
                self.assertIn("PushPlayerScore(", plugin.code["PushScores"][1])
                self.assertIn("GetTeamScore(team)", plugin.code["PushTeamScore"][1])
                self.assertIn("GetClientFrags(client)", plugin.code["PushPlayerScore"][1])
                self.assertIn("GetClientDeaths(client)", plugin.code["PushPlayerScore"][1])
                self.assertIn("PushScores();", plugin.code["Event_RoundStart"][1])
                self.assertIn("PushScores();", plugin.code["PulseStats_OnStart"][1])
                self.assertIn("CreateTimer(1.0, Timer_PushScores, 0, TIMER_FLAG_NO_MAPCHANGE)",
                              plugin.code["Event_RoundEnd"][1])
                pushed = plugin.pushed_events()
                self.assertEqual(pushed["team_score"], {"team", "score"})
                self.assertEqual(pushed["player_score"], {"player", "score", "deaths"})

    def test_the_packs_store_the_scoreboard_as_the_current_score_infos(self):
        """
        What the plugin pushes has to land somewhere: the `current_score` info of the team and of the player,
        and `current_deaths` for the player's other number. Each one reads its own key of the same event.
        """
        for plugin in PLUGINS:
            infos = by_key(plugin.pack, "infos")
            for entity_type, info_key, event_name, role, source in (
                ("team", "current_score", "team_score", "team", "event.score"),
                ("player", "current_score", "player_score", "player", "event.score"),
                ("player", "current_deaths", "player_score", "player", "event.deaths"),
            ):
                with self.subTest(plugin=plugin.name, info=f"{entity_type}.{info_key}"):
                    definition = infos[(entity_type, info_key)]
                    config = definition["value_config"]
                    self.assertEqual(config["type"], "int")
                    self.assertEqual(config["events"][event_name], {"role": role, "absolute": source})

    def test_both_css_plugins_push_player_name_changes(self):
        for plugin in PLUGINS:
            source = read(SCRIPTING / plugin.name)
            with self.subTest(plugin=plugin.name):
                self.assertIn('HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post)', source)
                self.assertIn('event.GetString("newname", newName, sizeof(newName))', source)
                self.assertIn("PulseStats_PushClientName(client, newName)", source)
        helper = read(SCRIPTING / "include" / "pulsestats_game.inc")
        self.assertIn('push.SetString("action", "name")', helper)
        self.assertIn("RequestManager.Push(request)", helper)

    def test_hits_and_shots_are_added_up_and_sent_before_what_should_see_them(self):
        # issue #161: one player_hurt per line of added-up hits, one weapon_fire per shooter, never one per bullet
        helper = HELPERS["PulseStats_AddHit"][1]
        self.assertIn("hit.hits++;", helper)
        self.assertIn("hit.damage += damage;", helper)
        for plugin in PLUGINS:
            with self.subTest(plugin=plugin.name):
                self.assertIn("PulseStats_AddHit(", plugin.code["Event_PlayerHurt"][1])
                self.assertNotIn("PulseStats_PushJsonEvent", plugin.code["Event_PlayerHurt"][1])
                self.assertIn("hits", plugin.pushed_events()["player_hurt"])
                self.assertIn("PulseStats_HitsInterval()", plugin.code["Timer_FlushHits"][1])
                # the rules of a death, a round and a map that end, and a session that closes, see the damage first
                for function in ("Event_PlayerDeath", "Event_RoundEnd", "Event_RoundStart", "OnMapEnd",
                                 "OnClientDisconnect"):
                    body = plugin.code[function][1]
                    self.assertRegex(body, r"\bFlush(Hits|Pending)\(", function)
                death = plugin.code["Event_PlayerDeath"][1]
                self.assertLess(death.index("FlushHits(victim)"), death.index("PulseStats_Push"))
                # and the pack counts a hit with event.hits, which a plugin that does not send it defaults to 1
                hurt = by_key(plugin.pack, "events")["player_hurt"]
                self.assertEqual(hurt["event_data"]["hits"], {"type": "int", "default": 1})
        css = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        self.assertNotIn("PulseStats_PushJsonEvent", css.code["Event_WeaponFire"][1])
        self.assertIn("shots", css.pushed_events()["weapon_fire"])
        self.assertIn("FlushShots(", css.code["Event_PlayerTeam"][1])
        self.assertEqual(by_key(css.pack, "events")["weapon_fire"]["event_data"]["shots"], {"type": "int", "default": 1})

    def test_a_hit_or_shot_counter_counts_the_hits_an_event_stands_for(self):
        # a rule that adds 1 per player_hurt / weapon_fire counts one per LINE once the plugins add them up
        for plugin in PLUGINS:
            for stat in plugin.pack["stats"]:
                for event_name, field in (("player_hurt", "event.hits"), ("weapon_fire", "event.shots")):
                    rules = stat["value_config"].get("events", {}).get(event_name)
                    if rules is None:
                        continue
                    with self.subTest(plugin=plugin.name, stat=(stat["entity_type"], stat["stat_key"]), event=event_name):
                        for rule in rules if isinstance(rules, list) else [rules]:
                            increment = rule.get("increment")
                            branches = increment if isinstance(increment, list) else [{"then": increment}]
                            for branch in branches:
                                value = branch.get("then", branch.get("else"))
                                self.assertNotEqual(value, 1, f"a constant 1 counts lines, not hits: use {field}")

    def test_css_plugin_emits_each_configured_action_event(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        source = read(SCRIPTING / plugin.name)
        team_reward = plugin.code["PulseStats_PushTeamReward"][1]
        self.assertIn("PulseStats_ShowTeamReward", team_reward)
        self.assertIn("PulseStats_ShowConfiguredEvent", plugin.code["PulseStats_ShowTeamReward"][1])
        action_events = {
            event["event_name"]
            for event in plugin.pack["events"]
            if event["event_name"] not in {
                "player_death", "player_hurt", "round_start", "round_end", "map_start", "map_end", "weapon_fire",
                "player_team", "chat_message",     # its own buffered path (PulseStats_HookChat), not an action
                "team_score", "player_score",      # the game's scoreboard, pushed by PushScores(), not an action
            }
        }
        emitted = set(re.findall(r'PulseStats_PushCssAction\("([a-z0-9_]+)"', source))
        generated_streaks = {f"kill_streak_{count}" for count in range(2, 13)}
        team_reward_events = {
            "cts_win", "terrorists_win", "all_hostages_rescued", "target_bombed",
            "bomb_defused", "escaped_as_vip", "assassinated_the_vip",
        }
        self.assertEqual(
            action_events - emitted - generated_streaks - team_reward_events
            - {"begin_bomb_defuse_with_kit", "begin_bomb_defuse_without_kit"},
            set(),
        )
        self.assertIn('PulseStats_PushCssAction(event.GetBool("haskit") ?', source)
        self.assertIn('"kill_streak_%d"', source)
        for event_name in (
            "player_spawn", "bomb_begindefuse", "bomb_planted", "bomb_defused",
            "bomb_dropped", "bomb_pickup", "hostage_follows", "hostage_rescued",
            "hostage_killed", "hostage_rescued_all", "vip_escaped", "vip_killed", "round_mvp",
        ):
            self.assertIn(f'HookEvent("{event_name}"', source)
        self.assertNotIn("FALLBACK_SCHEMA", source)

    def test_css_default_pack_seeds_weapon_infos_without_hardcoded_multipliers(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        pack = plugin.pack
        self.assertEqual(imp.validate_pack(pack), [])
        self.assertEqual(
            {entity["target_name"] for entity in pack["entities"] if entity["entity_type"] == "team"},
            {"ct", "t", "spec", "none"},
        )
        weapons = [entity for entity in pack["entities"] if entity["entity_type"] == "weapon"]
        self.assertTrue(weapons)
        self.assertTrue(all(isinstance(entity["infos"]["multiplier"], (int, float)) for entity in weapons))
        self.assertFalse(any(key.startswith("css.weapon_multipliers.") for key in pack["server_config"]))
        self.assertNotIn("hlstats", json.dumps(pack).lower())

    def test_a_team_reward_is_one_event_and_the_pack_rewards_each_player_of_the_team(self):
        """
        #215: a round win (or the bomb, the hostages, the VIP) is pushed ONCE, naming the team, and the pack's
        `rewarded_players` team stat loops over the team's online players to give each one the skill. It used to
        be that event plus one more copy per player of the team, 30 requests at the end of a round.
        """
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        source = read(SCRIPTING / plugin.name)
        functions_by_name = plugin.code
        helper = functions_by_name["PulseStats_PushTeamReward"][1]
        self.assertNotIn("MaxClients", helper)                       # no loop over the clients any more
        self.assertNotIn("PulseStats_PushCssAction", helper)
        self.assertIn("PulseStats_ShowTeamReward", helper)
        self.assertNotIn("PulseStats_PushTeamRewardToPlayers", source)
        callback = functions_by_name["PulseStats_ShowTeamReward"][1]
        self.assertIn("PulseStats_ShowConfiguredEvent", callback)
        round_end = functions_by_name["Event_RoundEnd"][1]
        self.assertIn('PulseStats_PushTeamReward("terrorists_win", TEAM_T)', round_end)
        self.assertIn('PulseStats_PushTeamReward("cts_win", TEAM_CT)', round_end)
        self.assertNotIn("if (reason == 9)", round_end)
        self.assertNotIn("if (reason == 8)", round_end)
        self.assertIn('PulseStats_PushTeamReward("target_bombed", TEAM_T)', round_end)
        self.assertIn("!g_bTargetBombedRewardSent", round_end)
        bomb_exploded = functions_by_name["Event_BombExploded"][1]
        self.assertIn('PulseStats_PushTeamReward("target_bombed", TEAM_T)', bomb_exploded)
        self.assertIn("HookEvent(\"bomb_exploded\", Event_BombExploded)", source)
        self.assertIn("HookEvent(\"round_start\", Event_RoundStart)", source)

        stats = {(stat["entity_type"], stat["stat_key"]): stat for stat in plugin.pack["stats"]}
        skill_rules = stats[("player", "skill")]["value_config"]["events"]
        rewarded = stats[("team", "rewarded_players")]["value_config"]["events"]
        player_rewards = {
            "cts_win": 2,
            "terrorists_win": 2,
            "all_hostages_rescued": 10,
            "target_bombed": 5,
            "bomb_defused": 5,
            "escaped_as_vip": 10,
            "assassinated_the_vip": 6,
        }
        self.assertEqual(set(rewarded), set(player_rewards))
        for event_name, points in player_rewards.items():
            with self.subTest(event=event_name):
                # an older plugin's per-player copy must not give the skill a second time
                self.assertNotIn(event_name, skill_rules)
                self.assertEqual(rewarded[event_name], {"role": "team", "increment": {
                    "for": "player in server.online_players", "do": [{
                        "if": "player.infos.current_team.target_name == team.target_name",
                        "then": f"entity_manager.set_entity_stat('player', player, 'skill', 'increment', {points})"}]}})
                self.assertIn(f'PulseStats_PushTeamReward("{event_name}"', source)

    def test_css_pack_defines_requested_server_and_map_counters(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        pack = plugin.pack
        server_stats = {
            stat["stat_key"] for stat in pack["stats"] if stat["entity_type"] == "server"
        }
        requested = {
            "kills", "rounds", "suicides", "headshots", "bombs_planted", "bombs_defused",
            "ct_wins", "ts_wins", "map_rounds", "map_ct_wins", "map_ts_wins",
            "map_started", "map_changes", "ct_shots", "ct_hits", "ts_shots", "ts_hits",
            "map_ct_shots", "map_ct_hits", "map_ts_shots", "map_ts_hits",
        }
        self.assertTrue(requested <= server_stats)

        map_stats = {
            stat["stat_key"] for stat in pack["stats"] if stat["entity_type"] == "map"
        }
        self.assertTrue(
            {
                "rounds", "ct_wins", "ts_wins", "kills", "suicides", "headshots",
                "bombs_planted", "bombs_defused", "ct_shots", "ct_hits", "ts_shots", "ts_hits",
            }
            <= map_stats
        )
        source = read(SCRIPTING / plugin.name)
        self.assertIn('HookEvent("weapon_fire", Event_WeaponFire)', source)
        self.assertIn('PulseStats_PushJsonEvent("weapon_fire", data)', source)
        self.assertIn("PulseStats_PushCssRoundEnd", source)
        self.assertIn('data.SetBool("attacker_present", attackerPresent)', source)

    def test_a_death_whose_attacker_cannot_be_resolved_is_not_pushed(self):
        # since #83: a player attacker that is not authorized drops the death instead of sending it without attacker
        css = plugin_code("pulsestats_css.sp")["PulseStats_PushCssDeath"][1]
        self.assertIn('if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))', css)
        self.assertIn("bool attackerPresent = attacker > 0;", css)
        self.assertIn('data.SetBool("attacker_present", attackerPresent)', css)

    def test_css_team_and_map_infos_follow_their_events(self):
        plugin = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        infos = {(info["entity_type"], info["info_key"]): info for info in plugin.pack["infos"]}
        self.assertEqual(
            infos[("player", "current_team")]["value_config"]["events"],
            {"player_team": {"role": "player", "absolute": "team.target_name"}},
        )
        self.assertEqual(
            infos[("server", "current_map")]["value_config"]["events"],
            {"map_start": {"role": "srv", "absolute": "map.target_name"}},
        )
        push = plugin.code["PushClientTeam"][1]
        self.assertIn('if (!PulseStats_SetClient(data, "player", client))', push)
        self.assertIn('PulseStats_PushJsonEvent("player_team", data)', push)
        self.assertIn('PushClientTeam(client, event.GetInt("team"), oldteam)', plugin.code["Event_PlayerTeam"][1])


class CommandPluginTests(unittest.TestCase):
    def test_command_lookups_use_menus_and_gate_admin_infos(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        for command in ("sm_stats", "sm_rank", "sm_top", "sm_getstats", "sm_getserver", "sm_awards",
                        "sm_session", "sm_periods", "sm_ps_settings"):
            with self.subTest(command=command):
                self.assertIn(f'RegConsoleCmd("{command}"', source)
        self.assertIn("ShowEntityMenu(client, title", source)
        self.assertIn("result.GetObject(\"stats\")", source)
        self.assertIn("showInfos ? result.GetObject(\"infos\") : null", source)
        self.assertIn('CheckCommandAccess(client, "sm_pulsestats_admin", ADMFLAG_GENERIC, true)', source)
        self.assertNotIn("GetUserFlagBits", source)     # it has only the root bit for a root-only admin
        self.assertIn("ShowLeaderboardMenu(client, type, stat, rows)", source)
        self.assertIn("menu.AddItem(identity, label)", source)
        self.assertIn("RequestEntity(client, type, target, title, false)", source)
        self.assertIn("ShowServerMenu(client, result, IsStatsAdmin(client))", source)
        self.assertIn("view_as<JSON_Array>(result.GetObject(\"stat_order\"))", source)
        self.assertIn("PushPlayerSettings(client, values[0], values[1])", source)

    def test_the_console_is_an_admin_and_entity_infos_show_their_target(self):
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn('get.SetBool("admin", IsStatsAdmin(client));', commands["AddViewer"][1])
        self.assertLess(commands["AddViewer"][1].index("SetBool"), commands["AddViewer"][1].index("client < 1"))
        self.assertIn("client == 0 ||", commands["IsStatsAdmin"][1])
        self.assertIn('GetString("target_name", buffer, maxlen)', commands["FormatValue"][1])

    def test_the_three_live_lookups_ask_the_daemon_for_what_only_it_knows(self):
        """
        Issue #114: a rank, an award and the period being played are three things the daemon knew and never
        told anybody in game. Each is its own `get` type, and the period one is answered from memory.
        """
        source = read(SCRIPTING / "pulsestats_commands.sp")
        commands = functions(source)
        for request, get_type in (("RequestRank", "rank"), ("RequestAwards", "awards"),
                                  ("RequestPeriod", "period"), ("RequestSession", "session")):
            with self.subTest(request=request):
                self.assertIn(f'get.SetString("type", "{get_type}")', commands[request][1])
                self.assertIn("AddViewer(get, client)", commands[request][1])
        # !session is the visit and !periods is the period: two questions, two requests (#209). !session used
        # to be !periods with a player in it, which answered with the map and its awards on top.
        self.assertIn('RequestSession(client, id, name)', commands["Command_Session"][1])
        self.assertNotIn("period", commands["RequestSession"][1])
        self.assertIn('RequestPeriod(client, "", "", "")', commands["Command_Periods"][1])
        # every command that takes an optional player resolves it the same way
        for command in ("Command_Rank", "Command_Awards", "Command_Session"):
            with self.subTest(command=command):
                self.assertIn("TargetId(client, args, id, sizeof(id), name, sizeof(name)",
                              commands[command][1])

    def test_the_stats_menu_offers_the_awards_and_the_period_of_the_player_it_is_about(self):
        """
        The three live lookups are no use to somebody who does not know the commands exist, so `!stats` ends
        in them - for a player only, and for the player the menu is about rather than the one reading it.
        """
        source = read(SCRIPTING / "pulsestats_commands.sp")
        commands = functions(source)
        self.assertIn('#define PS_MENU_AWARDS "#awards"', source)       # a '#' starts no entity type code
        self.assertIn('#define PS_MENU_PERIOD "#period"', source)
        self.assertIn('#define PS_MENU_SESSION "#session"', source)
        menu = commands["ShowEntityMenu"][1]
        self.assertIn(r"if (isPlayer && target[0] != '\0')", menu)
        self.assertIn(r'FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_AWARDS, target)', menu)
        self.assertIn(r'FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_PERIOD, target)', menu)
        self.assertIn(r'FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_SESSION, target)', menu)
        # the entity's own target name goes in, so reading somebody else's stats shows THEIR awards
        self.assertIn('result.GetString("target_name", entityTarget, sizeof(entityTarget))',
                      commands["OnEntity"][1])
        self.assertIn("ShowEntityMenu(client, title, entityType, entityTarget,", commands["OnEntity"][1])
        self.assertIn('StrEqual(entityType, "player")', commands["OnEntity"][1])
        # selecting one is a step inside an answer, so it does not charge the cooldown again
        handler = commands["MenuHandler_Stats"][1]
        self.assertIn('RequestAwards(client, parts[1], "", false)', handler)
        self.assertIn('RequestPeriod(client, "", parts[1], "", false)', handler)
        self.assertIn('RequestSession(client, parts[1], "", false)', handler)

    def test_default_top_omits_stat_key_so_server_main_player_stat_is_used(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('if (stat[0] != \'\\0\')\n\t\tget.SetString("stat_key", stat);', source)
        self.assertIn('RequestLeaderboard(client, "player", stat)', source)


if __name__ == "__main__":
    unittest.main()
