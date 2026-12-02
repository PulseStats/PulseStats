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

from pulsestats.Constants import HANDSHAKE_TIMEOUT_SECONDS, MAX_EVENTS_PER_PUSH, MAX_PACKET_SIZE, PROTOCOL_VERSION
from pulsestats.event.EventManager import MAX_RULE_NOTIFICATION_BYTES
from pulsestats.utils.common import is_identifier
from tests.packs import plugin_packs

ROOT = Path(__file__).resolve().parent.parent
SCRIPTING = ROOT / "sourcemod" / "scripting"

spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)

FUNCTION_RE = re.compile(r"^(?:(?:public|stock|static)\s+)*\w+\s+(\w+)\(([^)]*)\)\s*\n\{\n(.*?)^\}", re.M | re.S)
DEFINE_RE = re.compile(r"^#define\s+(\w+)\s+(\S+)", re.M)
FALLBACK_RE = re.compile(r'^#define\s+FALLBACK_SCHEMA\s+"((?:[^"\\]|\\.)*)"', re.M)
BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
# a plugin split into modules it #includes by path (BossHP): they are part of its source, not of SourceMod's
LOCAL_INCLUDE_RE = re.compile(r'^#include\s+"([^"]+\.sp)"', re.M)
# The packs of every game plugin: the plugins no longer register them, their defaults are imported into the
# database. A plugin can be run with more than one, and then every one of them has to declare what it sends:
# pulsestats_zombie is the zombie half of a ZE server (games/css_ze.json) as well as the whole of a plain
# zombie one (games/css_zombie.json), and the first of the list is the plugin's own pack (#225).
# Each pack says it (#146): `tests.plugins` are the plugins it is the schema of, `tests.shared_plugins` the ones
# it serves too - so a new pack brings its plugin into these tests without an edit here.
PACKS = plugin_packs()
# The plugins that are a game's whole event stream: they announce the map, push the game's own scoreboard and
# add up the hits. pulsestats_ze is an ADD-ON next to pulsestats_zombie - the Zombie Escape half and nothing
# else - so none of that is true of it, and the tests below that are about a whole stream say so.
MAIN_PLUGINS = ("pulsestats_css.sp", "pulsestats_zombie.sp")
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
CORE = functions(read(SCRIPTING / "pulsestats_core.sp"))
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
        # ...and the modules it includes by path: BossHP keeps its boss lifecycle, its hits table and its
        # PulseStats pushes in BossHP/*.sp, and the pushes of a plugin are what these tests read
        for included in LOCAL_INCLUDE_RE.findall(text):
            module = SCRIPTING / included
            if module.is_file():
                text += "\n" + code(module)
        fallback = FALLBACK_RE.search(text)
        if self.name not in PACKS:
            raise AssertionError(f"{self.name}: add its pack to PACKS")
        self.fallback = json.loads(re.sub(r"\\(.)", r"\1", fallback.group(1))) if fallback else None
        self.pack_paths = [ROOT / "games" / name for name in PACKS[self.name]]
        self.pack_path = self.pack_paths[0]

        # its own functions, then every helper of pulsestats_game.inc they use (and the helpers those use):
        # named without a `(` as well, because a helper is also reached by being handed over as a callback
        # (`CreateTimer(..., PulseStats_Timer_FlushChat)`), and the chat buffer's push hangs off one of those
        self.code = functions(text)
        todo = list(self.code.values())
        while todo:
            _, body = todo.pop()
            for called in re.findall(r"\b(PulseStats_\w+)", body):
                if called in HELPERS and called not in self.code:
                    self.code[called] = HELPERS[called]
                    todo.append(HELPERS[called])

    @property
    def pack(self) -> dict:
        """The plugin's own pack: the first of its PACKS entry."""
        return imp.load_pack(self.pack_path)

    @property
    def packs(self) -> list[tuple[str, dict]]:
        """Every pack it may be run with, named, so a subTest can say which one failed."""
        return [(path.name, imp.load_pack(path)) for path in self.pack_paths]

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
MAIN = [plugin for plugin in PLUGINS if plugin.name in MAIN_PLUGINS]


def plugin_code(name: str) -> dict[str, tuple[list[str], str]]:
    return next(plugin for plugin in PLUGINS if plugin.name == name).code


def one(name: str) -> GamePlugin:
    return next(plugin for plugin in PLUGINS if plugin.name == name)


ZOMBIE_ENABLED = any(plugin.name == "pulsestats_zombie.sp" for plugin in PLUGINS)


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

    def test_the_core_reads_every_frame_the_daemon_would_read(self):
        # a reply over its buffer is a protocol error to the core: it drops the connection. 256 KiB was reached by
        # a 500-event push of css_ze player_hurt lines, each with its report in the reply.
        self.assertGreaterEqual(core_int("PS_RECEIVE_BUFFER") - 1, MAX_PACKET_SIZE)
        self.assertLessEqual(core_int("PS_EVENTS_PER_PUSH"), 100)

    def test_the_core_sends_one_event_push_at_a_time(self):
        _, send = CORE["SendQueuedEvents"]
        self.assertIn("g_iPushInFlight != 0", send.splitlines()[0], "the push must wait before building anything")
        self.assertIn("g_iPushInFlight = requestId;", send)
        _, reply = CORE["HandleReply"]
        self.assertIn("g_iPushInFlight = 0;", reply)
        # ...and a connection that is gone has no push waiting, or the next one would never send anything
        self.assertIn("g_iPushInFlight = 0;", CORE["CloseConnection"][1])

    def test_the_core_drops_a_daemon_that_stops_answering(self):
        self.assertIn("CheckTimeouts();", CORE["Timer_SendEvents"][1])
        # the daemon gives the token HANDSHAKE_TIMEOUT_SECONDS to arrive: the plugin waits longer than that
        self.assertGreater(float(CORE_DEFINES["PS_HANDSHAKE_TIMEOUT"]), HANDSHAKE_TIMEOUT_SECONDS)
        self.assertGreater(float(CORE_DEFINES["PS_REPLY_TIMEOUT"]), float(CORE_DEFINES["PS_HANDSHAKE_TIMEOUT"]))
        _, check = CORE["CheckTimeouts"]
        self.assertEqual(check.count("DropConnection();"), 2)
        # every request is counted, the event pushes too, and every reply settles one
        self.assertIn("NoteRequestSent();", CORE["SendRequest"][1])
        self.assertIn("NoteRequestSent();", CORE["SendQueuedEvents"][1])
        self.assertIn("NoteReplyReceived();", CORE["HandleReply"][1])

    def test_the_queue_is_never_erased_one_entry_at_a_time(self):
        # Erase moves the whole tail: erasing the front entry by entry was quadratic, on the game thread
        source = read(SCRIPTING / "pulsestats_core.sp")
        self.assertNotIn("g_alEvents.Erase(", source)
        _, drop = CORE["DropFirstEvents"]
        self.assertIn("SwapAt(", drop)
        self.assertIn("Resize(", drop)
        for caller in ("ForgetStoredEvents", "AcknowledgeEvents", "Native_PushEvent"):
            self.assertIn("DropFirstEvents(", CORE[caller][1], caller)

    def test_an_event_without_a_notification_gets_no_display_callback(self):
        _, push = HELPERS["PulseStats_PushJsonEvent"]
        self.assertIn("PulseStats_EventShowsSomething(name)", push)
        self.assertIn("callback == PulseStats_ShowConfiguredEvent", push)
        _, shows = HELPERS["PulseStats_EventShowsSomething"]
        # an older core has no such native: every event keeps its callback, as before
        self.assertIn('GetFeatureStatus(FeatureType_Native, "PulseStats_EventHasNotifications")', shows)
        self.assertIn('MarkNativeAsOptional("PulseStats_EventHasNotifications")',
                      read(SCRIPTING / "include" / "pulsestats.inc"))
        # what the core reads it from: the daemon's counting state, in the handshake and after every change
        self.assertIn('"notify_events"', CORE["ReadCounting"][1])
        self.assertIn("return true;", CORE["Native_EventHasNotifications"][1].split("char name")[0])

    def test_only_what_sm_json_encoded_skips_the_cores_json_parse(self):
        _, push = HELPERS["PulseStats_PushJsonEvent"]
        # a buffer filled to its last byte may be JSON cut short: that one is parsed by the core
        self.assertIn("strlen(encoded) < sizeof(encoded) - 1", push)
        self.assertRegex(push, r"PulseStats_PushEvent\(name, encoded, callback, cbdata, whole\)")
        _, native = CORE["Native_PushEvent"]
        self.assertIn("numParams >= 5", native)
        self.assertIn("IsJsonObject(event.data)", native)

    def test_what_the_core_hands_over_fits_the_heap_of_the_plugin_it_goes_to(self):
        # Call_PushString copies a frame onto the receiving plugin's heap (#pragma dynamic, in cells of 4 bytes),
        # which then decodes it: half of the heap for the copy, half for the work
        forward = core_int("PS_FORWARD_MAX")
        self.assertLess(forward, core_int("PS_RECEIVE_BUFFER"))
        for path in (SCRIPTING / "include" / "pulsestats_game.inc", SCRIPTING / "pulsestats_commands.sp"):
            with self.subTest(path=path.name):
                cells = re.findall(r"^#pragma dynamic (\d+)", read(path), re.M)
                self.assertEqual(len(cells), 1)
                self.assertGreaterEqual(int(cells[0]) * 4, 2 * forward)
        for function in ("RunCallback", "HandleNotify", "ReportEvents"):
            self.assertIn("PS_FORWARD_MAX", CORE[function][1], function)
        # ...and the notifications of one event are well below it
        self.assertLess(MAX_RULE_NOTIFICATION_BYTES, forward)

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
        self.assertEqual(sorted(closers), ["CloseStaleSession", "Event_PlayerDisconnect"])

    def test_a_disconnect_during_the_map_load_still_closes_the_session(self):
        """
        SourceMod cannot place a player who leaves while the next map loads (GetClientOfUserId answers 0):
        the slot is found by the userid the session was announced with.
        """
        body = self.code["Event_PlayerDisconnect"][1]
        self.assertIn("FindAnnouncedClient(userid)", body)
        self.assertIn("g_Clients[client].userid == userid", self.code["FindAnnouncedClient"][1])
        self.assertIn("g_Clients[client].userid = GetClientUserId(client)", self.code["PushPlayerConnect"][1])

    def test_a_new_client_closes_only_a_session_left_open_by_somebody_else(self):
        """The net at the next connection in that slot: a different userid, never the same client again."""
        self.assertIn("g_Clients[client].userid != userid", self.code["CloseStaleSession"][1])
        for opener in ("Event_PlayerConnect", "OnClientConnected"):
            with self.subTest(opener=opener):
                body = self.code[opener][1]
                self.assertLess(body.index("CloseStaleSession(client"), body.index("ForgetClient(client)"))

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

    def test_every_game_plugin_has_its_packs(self):
        for plugin in PLUGINS:
            self.assertTrue(plugin.pack_paths, f"{plugin.name}: no pack names it in tests.plugins")
            for path in plugin.pack_paths:
                with self.subTest(plugin=plugin.name, pack=path.name):
                    self.assertTrue(path.is_file(), path)

    def test_the_plugins_a_pack_names_exist(self):
        """A pack's tests.plugins is read to find the plugins: one that names a file nobody has is a typo (#146)."""
        for plugin, packs in PACKS.items():
            with self.subTest(plugin=plugin, packs=packs):
                self.assertTrue((SCRIPTING / plugin).is_file(), f"{packs} name {plugin}, which is not a plugin")

    def test_the_packs_say_which_plugins_are_theirs(self):
        """What PACKS was by hand before #146, read from the packs now: each plugin's own pack comes first."""
        self.assertEqual(PACKS, {
            "BossHP.sp": ("css_ze.json",),
            "TopDefenders.sp": ("css_ze.json",),
            "TopInfectors.sp": ("css_ze.json",),
            "pulsestats_css.sp": ("css_default.json",),
            "pulsestats_zombie.sp": ("css_zombie.json", "css_ze.json"),
        })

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
            self.assertTrue(pushed, plugin.name)                   # the source reader still finds the events
            bundles = list(plugin.packs)
            if plugin.fallback is not None:
                bundles.append(("fallback", plugin.fallback))
            for kind, bundle in bundles:
                with self.subTest(plugin=plugin.name, schema=kind):
                    self.assertEqual(set(pushed) - set(by_key(bundle, "events")), set())

    def test_every_point_event_a_plugin_holds_back_is_one_the_daemon_would_drop(self):
        """
        #254: a plugin asks `PulseStats_ShouldPushPoints("<event>")` before sending an event whose only
        purpose is points. The name it asks with must be an event of its pack - a typo would hold back
        nothing and never be noticed - and must not be one of the events that carry STATE, because the
        daemon's info rules and its periods run below MinPlayers and would then never see them.
        """
        state_events = {"map_start", "map_end", "round_start", "round_end", "round_over", "player_team",
                        "team_score", "player_score", "chat_message", "boss_start", "boss_dead", "boss_win"}
        asked = False
        for plugin in PLUGINS:
            names = {name for _, body in plugin.code.values()
                     for name in re.findall(r'PulseStats_ShouldPushPoints\("(\w+)"\)', body)}
            for pack_name, bundle in plugin.packs:
                events = by_key(bundle, "events")
                for name in names:
                    with self.subTest(plugin=plugin.name, pack=pack_name, event=name):
                        self.assertIn(name, events, "not an event of this pack")
                        self.assertNotIn(name, state_events, "this event carries state: it must always be sent")
            asked = asked or bool(names)
        self.assertTrue(asked, "no plugin holds any event back any more: has the native been renamed?")

    def test_the_events_a_plugin_must_keep_sending_are_exempt_in_the_pack(self):
        """
        The other half of #254: `boss_start` and `boss_dead` are sent whatever the player count is, so the
        pack has to tell the daemon to count them (`ignore_min_players`) or they would be sent and dropped.
        """
        for plugin in PLUGINS:
            for pack_name, bundle in plugin.packs:
                events = by_key(bundle, "events")
                for name in ("boss_start", "boss_dead"):
                    if name not in events:
                        continue
                    with self.subTest(pack=pack_name, event=name):
                        self.assertTrue(events[name].get("ignore_min_players"), name)

    def test_a_plugin_of_a_whole_game_pushes_its_deaths(self):
        """The reader is regular expressions over the source: this is what says it still reads a push."""
        for plugin in MAIN:
            with self.subTest(plugin=plugin.name):
                self.assertIn("player_death", plugin.pushed_events())

    def test_the_event_data_has_the_keys_of_the_event(self):
        for plugin in PLUGINS:
            for pack_name, bundle in plugin.packs:
                events = by_key(bundle, "events")
                for name, keys in plugin.pushed_events().items():
                    with self.subTest(plugin=plugin.name, pack=pack_name, event=name):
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
            for pack_name, bundle in plugin.packs:
                with self.subTest(plugin=plugin.name, schema=pack_name):
                    self.assertEqual(infos - set(by_key(bundle, "infos")), set())
            if plugin.fallback is not None:
                with self.subTest(plugin=plugin.name, schema="fallback and team schema"):
                    self.assertEqual(infos - plugin.infos_registered_without_pack(), set())

    def test_a_plugin_of_a_whole_game_announces_the_map(self):
        """`server.current_map` is what every pack's map rules read: the stream that opens a map sets it."""
        for plugin in MAIN:
            with self.subTest(plugin=plugin.name):
                self.assertIn(("server", "current_map"), plugin.infos_set())

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_the_zombie_plugin_does_not_register_a_fallback_schema(self):
        plugin = one("pulsestats_zombie.sp")
        self.assertIsNone(plugin.fallback)

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_the_zombie_plugin_suppresses_infection_deaths_and_uses_configured_notifications(self):
        plugin = one("pulsestats_zombie.sp")
        source = read(SCRIPTING / plugin.name)
        death_body = plugin.code["Event_PlayerDeath"][1]
        report_body = plugin.code["PulseStats_ShowEventChanges"][1]
        infection_body = plugin.code["PulseStats_ShowInfectionChanges"][1]
        infection_sender = plugin.code["ZR_OnClientInfected"][1]
        self.assertIn("#include <multicolors>", source)
        self.assertIn("ZR_IsClientZombie(attacker)", death_body)
        # ZR answers only for a living client (#359): the attacker is asked once it is known to be alive and not
        # the victim (a slay), and the victim - dead, at player_death - by its team
        self.assertIn("IsPlayerAlive(attacker)", death_body)
        self.assertIn("GetClientTeam(victim)", death_body)
        self.assertNotIn("ZR_IsClientZombie(victim)", death_body)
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
        if ZOMBIE_ENABLED:
            zombie = one("pulsestats_zombie.sp")
            self.assertIn("PulseStats_ShowEventChanges", read(SCRIPTING / zombie.name))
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
        for plugin in MAIN:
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
        for plugin in MAIN:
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

    def test_a_plugin_loaded_mid_map_does_not_start_the_map(self):
        # SourceMod calls OnMapStart for a late load too: map_start there split the running map period in two
        for plugin in MAIN:
            with self.subTest(plugin=plugin.name):
                self.assertIn("g_bLateLoad = late;", plugin.code["AskPluginLoad2"][1])
                body = plugin.code["OnMapStart"][1]
                self.assertIn("if (g_bLateLoad)", body)
                self.assertLess(body.index("if (g_bLateLoad)"), body.index("PulseStats_PushJsonEvent"))

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_the_zombie_plugin_asks_zr_about_a_living_attacker_only(self):
        body = one("pulsestats_zombie.sp").code["Event_PlayerHurt"][1]
        self.assertLess(body.index("IsPlayerAlive(attacker)"), body.index("ZR_IsClientHuman(attacker)"))

    def test_both_css_plugins_push_player_name_changes(self):
        for plugin in MAIN:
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
        for plugin in MAIN:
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
                rule = rewarded[event_name]
                self.assertEqual(rule["role"], "team")
                self.assertEqual(rule["increment"]["for"], "player in server.online_players")
                step = rule["increment"]["do"][0]
                self.assertEqual(step["if"], "player.infos.current_team.target_name == team.target_name")
                # each player of the team gets the points, and a message saying so; the message never changes the
                # count of players rewarded (a bot gets no message: `or 1` keeps them counted)
                self.assertTrue(step["then"].startswith(
                    f"entity_manager.set_entity_stat('player', player, 'skill', 'increment', {points}) and "
                    f"(player_manager.send_notification(player, "), step["then"])
                self.assertIn(f"{points} point(s)", step["then"])
                self.assertTrue(step["then"].endswith(" or 1)"), step["then"])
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


class ZombieEscapeTests(unittest.TestCase):
    """
    #225: the zombie half and the Zombie Escape half.

    `pulsestats_css_ze` was both at once - the infections of every zombie mod and the boss fights of Zombie
    Escape - so a Zombie Riot server ran a plugin named after a mode it does not have, against a pack that
    declared boss events nothing would ever push. It is `pulsestats_zombie` with games/css_zombie.json now,
    and the Zombie Escape half comes from the three plugins that already own it: a copy of BossHP,
    TopDefenders and TopInfectors with the pushes added (sourcemod/scripting/FORKS.md), against
    games/css_ze.json - the zombie pack plus that half.
    """

    BOSS_EVENTS = {"boss_start", "boss_damage", "boss_kill", "boss_dead", "boss_fight_end",
                   "boss_win"}

    def setUp(self):
        self.zombie = one("pulsestats_zombie.sp")
        self.boss = one("BossHP.sp")
        self.defenders = one("TopDefenders.sp")
        self.infectors = one("TopInfectors.sp")

    # ---- the two halves ------------------------------------------------------------------------------
    def test_the_zombie_plugin_has_no_escape_code_left(self):
        source = read(SCRIPTING / self.zombie.name)
        for gone in ("BossHP", "BossHUD", "CBoss", "GetBossName", "TopDefenders", "TopInfectors"):
            self.assertNotIn(gone, source, f"{gone} belongs to the forked plugins now")
        self.assertEqual(set(self.zombie.pushed_events()) & self.BOSS_EVENTS, set())

    def test_the_zombie_plugin_still_pushes_everything_it_always_did(self):
        """
        What the zombie half does is untouched: only the boss code came out of it. `player_hurt` above all -
        the pack's defending points are a milestone of event.damage, so a human is told what their damage
        earned them within sm_pulsestats_hits_interval of dealing it, not at the end of the round.
        """
        pushed = set(self.zombie.pushed_events())
        self.assertEqual(pushed, {"chat_message", "player_infect", "player_hurt", "player_death",
                                  "player_team", "round_start", "round_end", "team_score", "player_score",
                                  "map_start", "map_end"})
        self.assertNotIn("boss_damage", pushed)
        self.assertIn("PulseStats_AddHit(", self.zombie.code["Event_PlayerHurt"][1])
        skill = next(stat for stat in imp.load_pack(ROOT / "games" / "css_ze.json")["stats"]
                     if (stat["entity_type"], stat["stat_key"]) == ("player", "skill"))
        self.assertIn("player_hurt", skill["value_config"]["events"])

    def test_the_zombie_pack_declares_nothing_only_escape_pushes(self):
        pack = imp.load_pack(ROOT / "games" / "css_zombie.json")
        names = {event["event_name"] for event in pack["events"]}
        self.assertEqual(names & (self.BOSS_EVENTS | {"round_top_defender", "round_top_infector"}), set())
        self.assertNotIn("boss", {entry["code"] for entry in pack["entity_types"]})

    def test_each_fork_pushes_exactly_its_own_half(self):
        self.assertEqual(set(self.boss.pushed_events()), self.BOSS_EVENTS)
        self.assertEqual(set(self.defenders.pushed_events()), {"round_top_defender"})
        self.assertEqual(set(self.infectors.pushed_events()), {"round_top_infector"})

    def test_a_fork_without_the_core_is_upstreams_plugin_and_nothing_else(self):
        """
        They are BossHP, TopDefenders and TopInfectors first: a server that runs them without PulseStats
        must not even notice. `<pulsestats>` is included with REQUIRE_PLUGIN undefined (which marks its
        natives optional) and every push is behind PS_Ready(), which asks whether the core is there at all -
        or behind PS_Points() (#254), which asks that first and then whether anything is counted.
        """
        for plugin in (self.boss, self.defenders, self.infectors):
            source = read(SCRIPTING / plugin.name)
            with self.subTest(plugin=plugin.name):
                self.assertRegex(source, r"#undef REQUIRE_PLUGIN(?:.|\n)*?#include <pulsestats>(?:.|\n)*?"
                                         r"#define REQUIRE_PLUGIN")
                self.assertIn('GetFeatureStatus(FeatureType_Native, "PulseStats_PushEvent")',
                              plugin.code["PS_Ready"][1])
            # PS_Points() is a guard too: it returns false when PS_Ready() does, then asks MinPlayers (#254)
            guarded = {name for name, (_, body) in plugin.code.items()
                       if "PS_Ready()" in body or "PS_Points(" in body}
            if "PS_Points" in plugin.code:
                self.assertIn("PS_Ready()", plugin.code["PS_Points"][1])
            # ...and a function every one of whose callers is guarded is guarded too
            for _ in range(4):
                guarded |= {name for name, (_, body) in plugin.code.items()
                            if name.startswith("PS_")
                            and (callers := [other for other, (_, text) in plugin.code.items()
                                             if other != name and f"{name}(" in text])
                            and all(caller in guarded for caller in callers)}
            for function, (_, body) in plugin.code.items():
                if "PulseStats_PushJsonEvent" not in body or function.startswith("PulseStats_"):
                    continue
                with self.subTest(plugin=plugin.name, function=function):
                    self.assertIn(function, guarded, "a push that nothing puts behind PS_Ready()")

    def test_a_fork_is_not_a_second_plugin_to_show_the_notifications(self):
        """
        The core fires PulseStats_OnNotify in EVERY plugin that has it, and all four run at once on a ZE
        server: a second one would print the daemon's every message twice. The same goes for the chat
        buffer, which would send every line twice.
        """
        for plugin in (self.boss, self.defenders, self.infectors):
            source = code(SCRIPTING / plugin.name)       # without the comments: its header explains this
            with self.subTest(plugin=plugin.name):
                self.assertNotIn("PulseStats_OnNotify", source)
                self.assertNotIn("PulseStats_HookChat", source)
        zombie = code(SCRIPTING / self.zombie.name)
        self.assertIn("PulseStats_OnNotify", zombie)
        self.assertIn("PulseStats_HookChat()", zombie)

    def test_every_fork_is_a_replacement_and_says_so(self):
        """A fork that did not keep the library, the natives and the .smx name would be a second plugin."""
        for plugin, library in ((self.boss, "BossHP"), (self.defenders, "TopDefenders"),
                                (self.infectors, "TopInfectors")):
            header = read(SCRIPTING / plugin.name)
            whole = "\n".join([header] + [read(module) for module in sorted(SCRIPTING.glob(f"{library}/*.sp"))])
            with self.subTest(plugin=plugin.name):
                self.assertEqual(plugin.name, f"{library}.sp")       # ...so it compiles to <library>.smx
                self.assertIn(f'RegPluginLibrary("{library}")', whole)
                self.assertIn("forked for PulseStats", header)
                self.assertIn("FORKS.md", header)
        forks = (ROOT / "sourcemod" / "scripting" / "FORKS.md").read_text(encoding="utf-8")
        self.assertIn("GPL-3.0", forks)
        self.assertTrue((ROOT / "sourcemod" / "scripting" / "LICENSE.GPL-3.0").is_file())

    def test_the_only_edits_to_the_forks_are_marked(self):
        """
        Every line of them but the pushes is upstream's, and a merge from upstream has to be able to find
        the ones that are not: each edit carries a `// PulseStats` comment, and BossHP's own module is the
        one file of the fork that is ours.
        """
        for path in sorted((SCRIPTING / "BossHP").glob("*.sp")) + [SCRIPTING / "BossHP.sp",
                                                                   SCRIPTING / "TopDefenders.sp",
                                                                   SCRIPTING / "TopInfectors.sp"]:
            text = read(path)
            if "PulseStats" not in text:
                continue                                  # an upstream module this fork does not touch
            with self.subTest(file=path.name):
                if path.name == "pulsestats.sp":
                    self.assertIn("The only file of this fork that is not upstream's", text)
                    continue
                self.assertIn("// PulseStats", text)

    # ---- the boss fight -----------------------------------------------------------------------------
    def test_the_boss_damage_hangs_off_the_one_place_every_hit_goes_through(self):
        """
        Inside BossHP, "a player hit the boss" is Hits_Add(): an entity output, a hurttrigger and the health
        of a breakable boss all end there, with the right number for the kind of boss it is. That is the
        reason to push from the plugin instead of from outside it - and the push is added up per boss and
        per player, because a human emptying a P90 into a boss is sixty health changes a second.
        """
        self.assertIn("PS_OnBossHit(Boss, client, iAmount)", self.boss.code["Hits_Add"][1])
        hit = self.boss.code["PS_OnBossHit"][1]
        self.assertIn("iDamage[client] += iAmount;", hit)
        self.assertIn("iHits[client]++;", hit)
        self.assertNotIn("PulseStats_PushJsonEvent", hit)
        self.assertIn("hits", self.boss.pushed_events()["boss_damage"])

    def test_the_fights_damage_is_sent_before_what_should_see_it(self):
        for function in ("PS_OnBossDead", "PS_OnRoundEnd", "PS_OnRoundStart", "PS_OnMapEnd",
                         "PS_OnClientDisconnect"):
            with self.subTest(function=function):
                self.assertRegex(self.boss.code[function][1], r"\bPS_Flush(Boss|Taken)?\(", function)
        dead = self.boss.code["PS_OnBossDead"][1]
        self.assertLess(dead.index("PS_FlushBoss(Boss, sName)"), dead.index("PulseStats_PushJsonEvent"))
        # and the map's damage goes before the bosses are freed with the map
        on_map_end = self.boss.code["OnMapEnd"][1]
        self.assertLess(on_map_end.index("PS_OnMapEnd()"), on_map_end.index("Bosses_Cleanup()"))

    def test_the_damage_of_two_bosses_at_once_is_not_mixed_up(self):
        """A map can run two: the pending damage is kept ON the boss, beside the hits table it mirrors."""
        self.assertIn('Boss.SetArray("aPsDamage"', self.boss.code["PS_SetPending"][1])
        self.assertIn('Boss.GetArray("aPsDamage"', self.boss.code["PS_GetPending"][1])
        self.assertIn("g_aBoss.Get(i)", self.boss.code["PS_Flush"][1])

    def test_a_human_dying_to_no_player_during_a_fight_is_the_bosss_kill(self):
        """
        A boss kills through its map's triggers, which nothing ties to it, so the damage it deals is not
        followed at all: what is read is the death. Its attacker is no player (a slay is attacker == victim,
        a zombie is a player), the victim is a dead human, and a fight is on - a boss of g_aBoss whose fight
        began, not a global that the next boss to initialize would reset.
        """
        death = self.boss.code["PS_Event_PlayerDeath"][1]
        self.assertIn('GetClientOfUserId(event.GetInt("attacker")) != 0', death)
        self.assertIn("GetClientTeam(victim) != PS_TEAM_HUMANS", death)
        self.assertIn("PS_FightingBoss(", death)
        self.assertIn('PulseStats_PushJsonEvent("boss_kill", kill)', death)
        self.assertNotIn("SDKHook_OnTakeDamage", read(SCRIPTING / "BossHP" / "pulsestats.sp"))
        fighting = self.boss.code["PS_FightingBoss"][1]
        self.assertIn('Boss.GetBool("bPsStarted", false)', fighting)

    def test_the_humans_losing_the_round_mid_fight_is_the_bosss_win(self):
        round_end = self.boss.code["PS_OnRoundEnd"][1]
        self.assertIn('event.GetInt("winner") != PS_TEAM_ZOMBIES', round_end)
        self.assertIn('win.SetString("team", "zombies")', round_end)
        # one per boss still standing whose fight began, read off the bosses rather than a "current fight"
        self.assertIn("g_aBoss.Get(i)", round_end)
        self.assertIn('Boss.GetBool("bPsStarted", false)', round_end)
        # ...and it is called from the plugin's own handler, which resets the bosses right after: a hook of
        # our own would run second and find the round's last seconds of damage already freed
        own = self.boss.code["OnRoundEnd"][1]
        self.assertLess(own.index("PS_OnRoundEnd(event)"), own.index("Bosses_Reset()"))
        self.assertIn('HookEvent("round_end", OnRoundEnd, EventHookMode_Post)',
                      read(SCRIPTING / "BossHP.sp"))

    def test_the_ranked_hitters_are_the_plugins_own_ranking(self):
        """`rank` is BossHP's own order of its hitters, not a second opinion worked out from the events."""
        top = self.boss.code["PS_PushFightEnd"][1]
        self.assertIn("Hits_Get(Boss, iHits)", top)
        self.assertIn("Hits_GetRanking(iHits, aClients)", top)
        self.assertIn("rank", self.boss.pushed_events()["boss_fight_end"])

    # ---- the podiums ---------------------------------------------------------------------------------
    def test_the_podium_that_is_rewarded_is_the_one_the_plugin_crowned(self):
        """
        TopDefenders and TopInfectors each have their own idea of what a defender is (damage or kills, by
        cvar) and announce it on everybody's screen. Rewarding a different player from the one the server
        just crowned is worse than rewarding nobody, so the push is in the loop that crowns them.
        """
        defenders = self.defenders.code["OnRoundEnding"][1]
        self.assertIn("PS_PushTopDefender(i + 1, g_iSortedList[i][0])", defenders)
        self.assertIn("g_iPlayerWinner[i] = GetSteamAccountID(g_iSortedList[i][0]);", defenders)
        infectors = self.infectors.code["Event_OnRoundEnd"][1]
        self.assertIn("PS_PushTopInfector(i + 1, g_iSortedList[i][0], g_iSortedList[i][1])", infectors)
        self.assertIn("g_iTopInfector[g_iSortedList[i][0]] = i;", infectors)
        for plugin, event, keys in (
            (self.defenders, "round_top_defender", {"player", "team", "map", "rank", "damage", "kills"}),
            (self.infectors, "round_top_infector", {"player", "team", "map", "rank", "infections"}),
        ):
            with self.subTest(event=event):
                self.assertEqual(plugin.pushed_events()[event], keys)

    # ---- the two packs -------------------------------------------------------------------------------
    def test_the_escape_pack_is_the_zombie_pack_plus_the_escape_half(self):
        """
        The zombie plugin is run with both packs, so what it pushes has to mean the same thing in both: the
        two were one file and the shared half must not drift. Every definition of games/css_zombie.json is in
        games/css_ze.json, unchanged apart from the name of the config group it reads
        (`css_zombie.*` / `css_zescape.*`) - except that a stat of the shared half may react to MORE events
        there, which is exactly what `skill` does with the boss fights and the podiums.
        """
        zombie = imp.load_pack(ROOT / "games" / "css_zombie.json")
        escape = imp.load_pack(ROOT / "games" / "css_ze.json")

        def normalized(value):
            text = json.dumps(value, sort_keys=True)
            for name in ("css_zombie.", "css_zescape."):
                text = text.replace(name, "<config>.")
            for name in ("games/css_zombie.json", "games/css_ze.json"):
                text = text.replace(name, "<pack>")
            return text

        for kind, key in (("entity_types", lambda d: d["code"]),
                          ("infos", lambda d: (d["entity_type"], d["info_key"])),
                          ("events", lambda d: d["event_name"]),
                          ("period_types", lambda d: d["kind"]),
                          ("awards", lambda d: (d["period_kind"], d["award_key"])),
                          ("entities", lambda d: (d["entity_type"], d["target_name"]))):
            theirs = {key(d): d for d in escape.get(kind) or []}
            for definition in zombie.get(kind) or []:
                with self.subTest(kind=kind, key=key(definition)):
                    self.assertIn(key(definition), theirs)
                    mine, other = dict(definition), dict(theirs[key(definition)])
                    # a description may name the plugin that pushes it, which is not the same on both sides
                    mine.pop("description", None)
                    other.pop("description", None)
                    self.assertEqual(normalized(mine), normalized(other))

        theirs = {(s["entity_type"], s["stat_key"]): s for s in escape["stats"]}
        for stat in zombie["stats"]:
            name = (stat["entity_type"], stat["stat_key"])
            with self.subTest(stat=name):
                self.assertIn(name, theirs)
                mine, other = dict(stat), dict(theirs[name])
                rules = (mine.pop("value_config"), other.pop("value_config"))
                mine.pop("description", None)
                other.pop("description", None)
                self.assertEqual(normalized(mine), normalized(other))
                events = [dict(config).pop("events", {}) or {} for config in rules]
                for config in rules:
                    config.pop("events", None)
                self.assertEqual(normalized(rules[0]), normalized(rules[1]))
                # the shared half's rule for a shared event is the same rule; the escape half may add events
                for event_name, rule in events[0].items():
                    self.assertIn(event_name, events[1])
                    self.assertEqual(normalized(rule), normalized(events[1][event_name]))

        for key in zombie["server_config"]:
            with self.subTest(config=key):
                self.assertIn(key.replace("css_zombie.", "css_zescape."), escape["server_config"])

    def test_the_escape_pack_rewards_every_human_for_a_boss_kill_with_one_loop(self):
        """
        The issue's own shape (#225): boss_dead is pushed ONCE and the humans team's loop over the players who
        are on the server gives each of them the points - and tells each of them, because a stat changed
        through entity_manager is not one of the event's changes and so has no notification of its own.
        """
        escape = imp.load_pack(ROOT / "games" / "css_ze.json")
        stats = {(s["entity_type"], s["stat_key"]): s for s in escape["stats"]}
        rewarded = stats[("team", "rewarded_players")]["value_config"]["events"]["boss_dead"]
        self.assertEqual(rewarded["role"], "team")
        loop = rewarded["increment"]
        self.assertEqual(loop["for"], "player in server.online_players")
        branch = loop["do"][0]
        self.assertEqual(branch["if"], "player.infos.current_team.target_name == team.target_name")
        self.assertIn("entity_manager.set_entity_stat('player', player, 'skill', 'increment', "
                      "config.css_zescape.boss_kill_skill_points)", branch["then"])
        self.assertIn("player_manager.send_notification(player,", branch["then"])
        # ...and the boss takes points of its own for every human it kills and for a wipe
        points = stats[("boss", "points")]["value_config"]["events"]
        self.assertEqual(points["boss_kill"]["increment"]["value"],
                         "config.css_zescape.boss_human_kill_points")
        self.assertEqual(points["boss_win"]["increment"]["value"], "config.css_zescape.boss_wipe_points")
        self.assertIn("broadcast", points["boss_win"]["notification"])


class CommandPluginTests(unittest.TestCase):
    def test_command_lookups_use_menus_and_gate_admin_infos(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        for command in ("sm_stats", "sm_rank", "sm_top", "sm_getstats", "sm_getserver", "sm_awards",
                        "sm_session", "sm_periods", "sm_ps_settings", "sm_clan", "sm_clans", "sm_country",
                        "sm_countries"):
            with self.subTest(command=command):
                self.assertIn(f'RegConsoleCmd("{command}"', source)
        self.assertIn("ShowEntityMenu(client, title", source)
        self.assertIn("result.GetObject(\"stats\")", source)
        self.assertIn("showInfos ? result.GetObject(\"infos\") : null", source)
        self.assertIn('CheckCommandAccess(client, "sm_pulsestats_admin", ADMFLAG_GENERIC, true)', source)
        self.assertNotIn("GetUserFlagBits", source)     # it has only the root bit for a root-only admin
        self.assertIn("ShowLeaderboardMenu(client, type, typeName, stat, rows, IsGroup(result))", source)
        self.assertIn("menu.AddItem(identity, label)", source)
        self.assertIn("RequestEntity(client, type, target, title, false)", source)
        self.assertIn("ShowServerMenu(client, result, IsStatsAdmin(client))", source)
        self.assertIn("view_as<JSON_Array>(result.GetObject(\"stat_order\"))", source)
        self.assertIn("PushPlayerSettings(client, values[0], values[1])", source)

    def test_clans_and_countries_open_their_members_stats(self):
        """
        #381: a group opens as its members' stats together and per member, from a leaderboard too - as a menu of
        sections (its members, their stats by category, their favourites, about it), the console printing them all.
        """
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('RequestGroup(client, "country", id, "", name)', source)
        self.assertIn('RequestGroups(client, "country")', source)
        self.assertIn('RequestGroup(client, type[1], "", target, "", false)', source)
        self.assertIn('ShowGroup(client, result, "", "")', source)
        self.assertIn('PrintGroup(client, result, "")', source)
        self.assertIn("public int MenuHandler_Group(", source)
        self.assertIn('"members_list"', source)
        self.assertIn('"average_text"', source)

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

    def test_a_menu_step_has_a_cooldown_of_its_own(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('"sm_pulsestats_commands_menu_cooldown"', source)
        _, can_run = functions(source)["CanRun"]
        self.assertIn("g_fNextMenuStep[client] = now + g_cvMenuCooldown.FloatValue;", can_run)
        # nothing skips it: the only way past is not being a player (the console)
        self.assertNotIn("&& enforceCooldown", can_run)

    def test_default_top_omits_stat_key_so_server_main_player_stat_is_used(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('if (stat[0] != \'\\0\')\n\t\tget.SetString("stat_key", stat);', source)
        self.assertIn('RequestLeaderboard(client, "player", stat)', source)


if __name__ == "__main__":
    unittest.main()
