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
from pulsestats.event.builtin import BUILTIN_EVENT_NAMES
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
# a plugin split into modules it #includes by path: they are part of its source, not of SourceMod's
LOCAL_INCLUDE_RE = re.compile(r'^#include\s+"([^"]+\.sp)"', re.M)
# The packs of every game plugin: the plugins no longer register them, their defaults are imported into the
# database. A plugin can be run with more than one, and then every one of them has to declare what it sends:
# pulsestats_zombie is the zombie half of a ZE server (games/css_ze.json) as well as the whole of a plain
# zombie one (games/css_zombie.json), and the first of the list is the plugin's own pack (#225).
# Each pack says it (#146): `tests.plugins` are the plugins it is the schema of, `tests.shared_plugins` the ones
# it serves too - so a new pack brings its plugin into these tests without an edit here.
PACKS = plugin_packs()
# Every game plugin is a game's whole event stream - it announces the map, pushes the game's own scoreboard and
# adds up the hits - unless it is an ADD-ON next to another one (the way pulsestats_ze was the Zombie Escape half
# next to pulsestats_zombie), and none of that is true of an add-on. pulsestats_source and the plugins of the
# other Source games (pulsestats_tf2, pulsestats_l4d, ...) are whole streams: the tests below hold for them too.
ADDON_PLUGINS: tuple[str, ...] = ()
# an event is a PulseStatsEvent (pulsestats.inc): `PulseStatsEvent data = new PulseStatsEvent("player_death")`
EVENT_RE = re.compile(r'PulseStatsEvent\s+(\w+)\s*=\s*new PulseStatsEvent\((\w+|"\w+")\)')


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def code(path: Path) -> str:
    """The source without its block comments: a plugin commented out while it is rewritten has no code."""
    return BLOCK_COMMENT_RE.sub("", read(path))


def param_name(param: str) -> str:
    """`const char[] name = ""` -> `name`, `PulseStatsJson &data` -> `data`."""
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
        # the source as it is written, comments included: what a test looks for in the plugin's own text
        self.source = read(path)
        # ...and the modules it includes by path: the pushes of a plugin are what these tests read, wherever
        # in its source they are (pulsestats_source/stream.sp is most of every Source game's plugin)
        for included in LOCAL_INCLUDE_RE.findall(text):
            module = SCRIPTING / included
            if module.is_file():
                text += "\n" + code(module)
                self.source += "\n" + read(module)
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
            for data, name_arg in EVENT_RE.findall(body):
                keys = set(re.findall(rf'\b{data}\.Set\w+\("(\w+)"', body))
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
MAIN = [plugin for plugin in PLUGINS if plugin.name not in ADDON_PLUGINS]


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
        # the request buffer of SendQueuedEvents(): count * (PS_EVENT_NAME + PS_EVENT_DATA + 128) + 128
        item = core_int("PS_EVENT_NAME") + core_int("PS_EVENT_DATA") + 128
        largest = core_int("PS_EVENTS_PER_PUSH") * item + 128
        self.assertLessEqual(largest, MAX_PACKET_SIZE)

    def test_only_a_plugins_own_callback_asks_for_the_changes(self):
        # #1047: they are most of a reply, decoded on the game thread, and the display reads only the notifications
        self.assertIn("event.readsChanges = callback != INVALID_FUNCTION && !displayOnly;", CORE["QueueEvent"][1])
        send = CORE["SendQueuedEvents"][1]
        self.assertIn('event.readsChanges ? "" : "\\"changes\\":false,"', send)
        # the longest item fits its buffer, or its JSON would be cut and the daemon would refuse the whole push
        extra = int(re.search(r"itemSize = PS_EVENT_NAME \+ PS_EVENT_DATA \+ (\d+);", send).group(1))
        longest = '{"name":"","seq":-2147483648,"time":-2147483648,"paused":true,"warmup":true,"changes":false,"data":}'
        self.assertGreater(extra, len(longest))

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
        for caller in ("ForgetStoredEvents", "AcknowledgeEvents", "QueueEvent"):
            self.assertIn("DropFirstEvents(", CORE[caller][1], caller)

    def test_an_event_without_a_notification_gets_no_display_callback(self):
        # PulseStatsEvent.Send(true) asks for the report only when the event has a notification
        send = CORE["Native_EventBuilder_Send"][1]
        self.assertIn("EventHasNotifications(builder.name)", send)
        self.assertIn("QueueEvent(GetMyHandle(), builder.name, data, true, Core_ForwardEventNotifications, 0, false, true)", send)
        # a function in a ternary is null-checked on SourceMod 1.13, INVALID_FUNCTION too ("Null object reference")
        self.assertNotRegex(send, r"\?\s*\w+\s*:\s*INVALID_FUNCTION")
        _, shows = HELPERS["PulseStats_EventShowsSomething"]
        # an older core has no such native: every event keeps its callback, as before
        self.assertIn('GetFeatureStatus(FeatureType_Native, "PulseStats_EventHasNotifications")', shows)
        self.assertIn('MarkNativeAsOptional("PulseStats_EventHasNotifications")',
                      read(SCRIPTING / "include" / "pulsestats.inc"))
        # what the core reads it from: the daemon's counting state, in the handshake and after every change
        self.assertIn('"notify_events"', CORE["ReadCounting"][1])
        self.assertIn("EventHasNotifications(name)", CORE["Native_EventHasNotifications"][1])
        self.assertIn("return true;", CORE["EventHasNotifications"][1].split("bool listed")[0])

    def test_only_what_the_core_encoded_skips_its_json_parse(self):
        # PulseStatsEvent.Send encodes in the core: only what fits whole is queued, without a second parse
        send = CORE["Native_EventBuilder_Send"][1]
        self.assertIn("bool fits = size < sizeof(data);", send)
        self.assertIn("QueueEvent(GetMyHandle(), builder.name, data, true, INVALID_FUNCTION, 0)", send)
        self.assertIn("QueueEvent(plugin, name, data, false,", CORE["Native_PushEvent"][1])
        self.assertIn("!encoded && !IsJsonObject(event.data)", CORE["QueueEvent"][1])

    def test_one_event_the_daemon_cannot_read_never_blocks_the_queue(self):
        # the same push is refused after every reconnection: its events go one at a time, and the one refused alone is
        # dropped (what the daemon answers: tests/test_plugin_json.py)
        self.assertIn("NoteRefusedFrame();", CORE["HandleReply"][1])
        refused = CORE["NoteRefusedFrame"][1]
        self.assertIn("g_iOneByOne = g_iPushedEvents;", refused)
        self.assertIn("g_alEvents.Resize(g_alEvents.Length - 1);", refused)
        self.assertIn("if (g_iOneByOne > 0)", CORE["SendQueuedEvents"][1])
        self.assertIn("g_iLastAnswered = g_iLastRequestId;", CORE["HandleHandshake"][1])

    def test_a_plugin_without_sm_json_builds_its_events_in_the_core(self):
        """
        PulseStatsEvent (pulsestats.inc): a plugin that is not ours - BossHP sends its boss fights with it - needs
        <pulsestats> and nothing else. The core holds the JSON, encodes it once on Send() and queues it like any
        other event; the daemon's notifications for it go to PulseStats_OnNotify, which the game plugin shows.
        """
        inc = read(SCRIPTING / "include" / "pulsestats.inc")
        self.assertNotIn("#include <json>", inc)
        self.assertIn("methodmap PulseStatsEvent __nullable__", inc)
        source = read(SCRIPTING / "pulsestats_core.sp")
        for method in ("PulseStatsEvent", "SetString", "SetInt", "SetFloat", "SetBool", "SetClient", "Send",
                       "Cancel"):
            with self.subTest(method=method):
                self.assertIn(f'CreateNative("PulseStatsEvent.{method}"', source)
                self.assertIn(f'MarkNativeAsOptional("PulseStatsEvent.{method}")', inc)
        send = CORE["Native_EventBuilder_Send"][1]
        self.assertLess(send.index("FreeBuilder(builder, key)"), send.index("QueueEvent("))
        self.assertIn("Core_ForwardEventNotifications", send)
        self.assertIn("EventHasNotifications(builder.name)", send)
        self.assertIn("Call_StartForward(g_fwdOnNotify)", CORE["Core_ForwardEventNotifications"][1])
        # what a plugin is still building is freed with it
        self.assertIn("ForgetBuildersOf(plugin)", CORE["OnNotifyPluginUnloaded"][1])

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

    def test_pulsestats_event_encodes_into_the_cores_event_size(self):
        # a smaller buffer would cut the JSON, a larger one would be refused by the core
        body = CORE["Native_EventBuilder_Send"][1]
        self.assertEqual(re.findall(r"char data\[(\w+)\]", body), ["PS_EVENT_DATA"])

    def test_only_the_core_needs_sm_json(self):
        """
        The other plugins build their events with PulseStatsEvent, and their requests and replies with
        PulseStatsJson (pulsestats.inc): the core holds sm-json's values and lends their ids out.
        """
        for path in [*sorted(SCRIPTING.glob("*.sp")), *sorted((SCRIPTING / "include").glob("pulsestats*.inc"))]:
            if path.name == "pulsestats_core.sp":
                continue
            source = code(path)
            with self.subTest(file=path.name):
                self.assertNotIn("#include <json>", source)
                self.assertNotRegex(source, r"\bJSON_(Object|Array|Type_\w+)\b|\bjson_(decode|cleanup_and_delete)\(")
        inc = read(SCRIPTING / "include" / "pulsestats.inc")
        source = read(SCRIPTING / "pulsestats_core.sp")
        natives = re.findall(r'MarkNativeAsOptional\("(PulseStatsJson(?:Array)?\.[\w.]+)"\)', inc)
        self.assertGreater(len(natives), 30)
        for native in natives:
            with self.subTest(native=native):
                self.assertIn(f'CreateNative("{native}"', source)
        # a value outlives nothing it was part of: its tree's parts are forgotten with it, and so is all a
        # plugin still held when it is unloaded
        self.assertIn("ForgetJsonOf(plugin)", CORE["OnNotifyPluginUnloaded"][1])
        self.assertIn("g_smJsonLeases.Remove(part)", CORE["FreeJson"][1])
        self.assertIn("ThrowNativeError", CORE["LentJson"][1])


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

    def test_a_client_announced_again_is_announced_as_they_are_now(self):
        """After a reconnection: the name they have and not the one they joined with, and whether they are alive."""
        body = self.code["PushPlayerConnect"][1]
        self.assertIn(r"if (name[0] == '\0' || IsClientInGame(client))" + "\n\t\tGetClientName(client, name,", body)
        self.assertIn("IsPlayerAlive(client)", body)
        self.assertIn('player.SetBool("alive", g_Clients[client].alive)', body)

    def test_the_session_closes_on_player_disconnect(self):
        self.assertIn("CloseClientSession(client)", self.code["Event_PlayerDisconnect"][1])
        self.assertIn('PushPlayer("disconnect", player)', self.code["CloseClientSession"][1])

    def test_the_forwards_stay_as_nets_at_the_opening_end_and_announce_only_once(self):
        self.assertIn("AnnounceClient(client)", self.code["OnClientPostAdminCheck"][1])
        self.assertIn("AnnounceClient(client)", self.code["OnClientAuthorized"][1])
        self.assertIn("if (g_Clients[client].announced)", self.code["AnnounceClient"][1])

    def test_a_clan_is_pushed_once_it_stopped_changing(self):
        """A client can drop its clan and take it back while it loads a map; its tag and its id do not come together."""
        for handler in ("OnClientSettingsChanged", "OnClientCommandKeyValues_Post"):
            with self.subTest(handler=handler):
                self.assertNotIn("PushClan(", self.code[handler][1])
                self.assertIn("g_Clients[client].clanChanged = GetEngineTime();", self.code[handler][1])
        timer = self.code["Timer_PlayerStates"][1]
        self.assertLess(timer.index("!IsClientInGame(client)"), timer.index("CheckClan(client, now);"))
        check = self.code["CheckClan"][1]
        self.assertLess(check.index("StrEqual(clanId, g_Clients[client].clanId)"), check.index("PushClan(client);"))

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

    def test_a_player_death_the_player_survives_does_not_leave_them_dead(self):
        """Zombie:Reloaded fires player_death for an infection, and no player_spawn follows: dead zombies win nothing."""
        body = self.code["Event_PlayerDeathAlive"][1]
        self.assertIn("if (GetClientHealth(client) <= 0)\n\t\tSetClientAlive(client, false);", body)
        self.assertIn('RequestFrame(Frame_CheckAlive, event.GetInt("userid"));', body)

    def test_the_id_is_read_without_waiting_for_the_client_to_be_in_game(self):
        """PulseStats_GetClientId needs IsClientInGame, and at player_connect nobody is: the core has its own."""
        body = self.code["GetConnectedClientId"][1]
        self.assertIn("IsClientConnected(client)", body)
        self.assertIn("GetClientAuthId(client, AuthId_SteamID64, buffer, maxlen)", body)
        self.assertIn('FormatEx(buffer, maxlen, "BOT_%s", name)', body)
        self.assertIn("GetConnectedClientId(client, g_Clients[client].id, PS_ID_SIZE)",
                      self.code["AnnounceClient"][1])


class CoreUnvalidatedPlayersTests(unittest.TestCase):
    """
    #737: a human Steam has not validated is asked about (UnvalidatedPlayers), and the id the daemon answers with
    is the one every event names them by - in the core, and in the game plugins through the include's stock.
    """
    source = read(SCRIPTING / "pulsestats_core.sp")
    code = functions(source)
    inc = read(SCRIPTING / "include" / "pulsestats.inc")

    def test_the_daemon_answers_what_the_core_asks(self):
        from pulsestats.api.game.Request import PushRequest
        from pulsestats.player.PlayerManager import IDENTITY_ANONYMOUS, IDENTITY_IP_MATCH, IDENTITY_UNVALIDATED
        self.assertIn("unvalidated", PushRequest.PLAYER_PUSH_ACTIONS)
        self.assertIn("validated", PushRequest.PLAYER_PUSH_ACTIONS)
        self.assertIn('push.SetString("action", "unvalidated");', self.code["AskAboutUnvalidated"][1])
        self.assertIn('PushPlayer("validated", player);', self.code["ApplyValidation"][1])
        reply = self.code["Core_OnUnvalidatedReply"][1]
        for identity in (IDENTITY_IP_MATCH, IDENTITY_ANONYMOUS, IDENTITY_UNVALIDATED):
            with self.subTest(identity=identity):
                self.assertIn(f'StrEqual(identity, "{identity}")', reply)

    def test_an_older_daemon_is_never_asked(self):
        handshake = self.code["HandleHandshake"][1]
        self.assertLess(handshake.index("g_iUnvalidatedMode = -1;"), handshake.index('ReadCounting(reply.GetObject("counting"), false);'))
        self.assertIn('int unvalidated = counting.GetInt("unvalidated_players", -1);', self.code["ReadCounting"][1])
        self.assertIn("if (g_iUnvalidatedMode > 0 && ShouldAskAboutUnvalidated(client, now))", self.code["Timer_PlayerStates"][1])

    def test_only_a_human_in_game_without_an_id_after_the_wait(self):
        self.assertEqual(float(CORE_DEFINES["PS_UNVALIDATED_WAIT"]), 10.0)
        should = self.code["ShouldAskAboutUnvalidated"][1]
        for check in ("IsFakeClient(client)", "IsClientSourceTV(client)", "IsClientReplay(client)", "!IsClientInGame(client)",
                      "g_Clients[client].unvalidatedAsked", "now - g_Clients[client].connectedAt < PS_UNVALIDATED_WAIT"):
            with self.subTest(check=check):
                self.assertIn(check, should)
        self.assertIn("g_Clients[client].connectedAt = GetEngineTime();", self.code["Event_PlayerConnect"][1])

    def test_only_what_the_setting_needs_leaves_the_server(self):
        ask = self.code["AskAboutUnvalidated"][1]
        self.assertIn('if (g_iUnvalidatedMode == 1 && GetClientIP(client, value, sizeof(value)))', ask)
        # the announced id goes for 1 too: only a reason to refuse an IP match there (never for 2)
        self.assertIn('if ((g_iUnvalidatedMode == 1 || g_iUnvalidatedMode == 3) && GetClientAuthId(client, AuthId_SteamID64, value, sizeof(value), false))', ask)

    def test_an_offered_id_is_taken_with_a_connect_that_says_how(self):
        reply = self.code["Core_OnUnvalidatedReply"][1]
        self.assertIn("TakeOfferedId(client);", reply)
        # never opened by the reply itself: a client validated or gone meanwhile just does not take it
        self.assertNotIn('PushPlayer("disconnect"', reply)
        self.assertIn("FindClientWithDaemonId(id, client) > 0", reply)
        take = self.code["TakeOfferedId"][1]
        self.assertIn('push.SetString("action", "connect");', take)
        self.assertIn('player.SetString("identity", g_Clients[client].identity == view_as<int>(PulseStatsIdentity_IpMatch) ? "ip_match" : "unvalidated");', take)
        self.assertIn("SendRequest(\"push\", buffer, null, Core_OnTakeReply, g_Clients[client].userid);", take)
        # the offered id is not theirs for the events until the daemon opened it
        self.assertIn("g_Clients[client].taking = true;", take)
        identity = self.code["Core_GetClientIdentity"][1]
        self.assertIn("IsFallbackIdentity(client) && g_Clients[client].id[0] != '\\0' && !g_Clients[client].taking", identity)
        taken = self.code["Core_OnTakeReply"][1]
        self.assertLess(taken.index("g_Clients[client].taking = false;"), taken.index("if (opened)"))
        self.assertIn("g_Clients[client].counted = true;", taken)
        self.assertIn("AnnounceClient(client);", taken)        # refused while Steam validated them: announced now
        self.assertIn("RetryUnvalidated(userid);", taken)

    def test_a_question_the_daemon_could_not_answer_is_asked_again_a_few_times(self):
        self.assertEqual(float(CORE_DEFINES["PS_UNVALIDATED_RETRY"]), 30.0)
        self.assertEqual(int(CORE_DEFINES["PS_UNVALIDATED_TRIES"]), 3)
        reply = self.code["Core_OnUnvalidatedReply"][1]
        self.assertLess(reply.index("if (!success)"), reply.index("RetryUnvalidated(userid);"))
        self.assertIn('if (StrEqual(reason, "error"))', reply)
        retry = self.code["RetryUnvalidated"][1]
        self.assertIn("g_Clients[client].unvalidatedAsked = false;", retry)
        self.assertIn("g_Clients[client].nextAskAt = GetEngineTime() + PS_UNVALIDATED_RETRY;", retry)
        should = self.code["ShouldAskAboutUnvalidated"][1]
        self.assertIn("now < g_Clients[client].nextAskAt", should)
        self.assertIn("g_Clients[client].askTries >= PS_UNVALIDATED_TRIES", should)
        self.assertIn("g_Clients[client].askTries++;", self.code["AskAboutUnvalidated"][1])

    def test_a_validation_switches_and_a_real_player_takes_their_id_back(self):
        self.assertIn("ApplyValidation(client);", self.code["AnnounceClient"][1])
        self.assertIn("ReleaseFallbacksOf(client, g_Clients[client].id);", self.code["AnnounceClient"][1])
        validation = self.code["ApplyValidation"][1]
        self.assertLess(validation.index("EndFallback(client, false);"), validation.index("AnnounceClient(client);"))
        self.assertIn('PushPlayer("disconnect", player);', self.code["EndFallback"][1])
        # a new connection asks again: the id the last one chose is not pushed as theirs
        self.assertIn("!IsFallbackIdentity(client)", self.code["HandleHandshake"][1])

    def test_every_event_names_them_by_the_cores_id(self):
        self.assertIn('CreateNative("PulseStats_GetClientIdentity", Native_GetClientIdentity);', self.source)
        self.assertIn('MarkNativeAsOptional("PulseStats_GetClientIdentity");', self.inc)
        stock = self.inc[self.inc.index("stock bool PulseStats_GetClientId("):self.inc.index("stock bool PulseStats_GetClientSteamId(")]
        self.assertIn("#if defined PULSESTATS_CORE\n\treturn Core_GetClientIdentity(client, buffer, maxlen) != PulseStatsIdentity_None;", stock)
        # a game plugin with an older core keeps the validated id
        self.assertIn('GetFeatureStatus(FeatureType_Native, "PulseStats_GetClientIdentity") == FeatureStatus_Available', stock)
        self.assertIn("return PulseStats_GetClientSteamId(client, buffer, maxlen);", stock)
        # asked once per burst (same game tick AND same system millisecond), not at every hit or shot: the tick alone
        # restarts at every map
        self.assertIn("static int checkedTick = -1;", stock)
        self.assertIn("int ms = GetSysTickCount();", stock)
        self.assertLess(stock.index("if (tick != checkedTick || ms != checkedMs)"), stock.index("GetFeatureStatus("))


class CoreWarmupTests(unittest.TestCase):
    """sm_pulsestats_warmup_mode (#384): a warmup that starts must be one that ends."""
    source = read(SCRIPTING / "pulsestats_core.sp")
    code = functions(source)

    def hooked(self, handler):
        return set(re.findall(rf'HookEventEx\("(\w+)", {handler},', self.source))

    def test_a_first_round_ends_in_every_game_that_has_a_first_round_warmup(self):
        engines = re.search(r"case ([\w, ]+):\s*return true;", self.code["HasFirstRoundWarmup"][1]).group(1)
        rounds = {                  # engine -> the events its rounds end and start with
            "Engine_CSS": ({"round_end"}, "round_start"),
            "Engine_CSGO": ({"round_end"}, "round_start"),
            "Engine_TF2": ({"teamplay_round_win", "teamplay_restart_round"}, "teamplay_round_start"),
            "Engine_DODS": ({"dod_round_win", "dod_restart_round"}, "dod_round_start"),
        }
        self.assertEqual(set(engines.split(", ")), set(rounds))
        ends, starts = self.hooked("Event_RoundEndWarmup"), self.hooked("Event_RoundStartWarmup")
        for engine, (end, start) in rounds.items():
            with self.subTest(engine=engine):
                self.assertLessEqual(end, ends)
                self.assertIn(start, starts)
        # any other game (no rounds, one round a map) starts none: it would last until the map ends
        self.assertIn("mode == 0 && !HasFirstRoundWarmup()", self.code["StartWarmup"][1])

    def test_the_warmup_starts_once_the_cfg_was_read(self):
        # in OnMapStart the cvar still has its default after a server start: -1 or N started a first-round warmup
        self.assertNotIn("StartWarmup();", self.code["OnMapStart"][1])
        self.assertIn("g_bMapStarted = !g_bLateLoad;", self.code["OnMapStart"][1])
        configs = self.code["OnConfigsExecuted"][1]
        self.assertLess(configs.index("if (g_bMapStarted)"), configs.index("StartWarmup();"))

    def test_a_warmup_follows_a_change_of_its_mode(self):
        self.assertIn("g_cvWarmupMode.AddChangeHook(OnWarmupModeChanged);", self.source)
        self.assertIn("StartWarmup();", self.code["OnWarmupModeChanged"][1])


class CoreRankingPauseTests(unittest.TestCase):
    """The ranking pause of an event (#753): what the core and the game plugins must do for the daemon's half."""
    source = read(SCRIPTING / "pulsestats_core.sp")
    code = functions(source)
    inc = read(SCRIPTING / "include" / "pulsestats.inc")

    def test_the_pause_item_is_the_event_the_daemon_reads_as_the_pause(self):
        from pulsestats.event.builtin import RANKING_PAUSE_EVENT
        self.assertEqual(DEFINE_RE.findall(self.source).count(("PS_PAUSE_EVENT", f'"{RANKING_PAUSE_EVENT}"')), 1)
        # a game plugin cannot push it: only the core's own pause does (internal)
        self.assertIn("!internal && StrEqual(event.name, PS_PAUSE_EVENT)", self.code["QueueEvent"][1])

    def test_every_event_keeps_the_side_it_was_queued_on(self):
        self.assertIn("event.paused = g_bPaused;", self.code["QueueEvent"][1])
        send = self.code["SendQueuedEvents"][1]
        self.assertIn('\\"paused\\":true,', send)
        # an older daemon would count a paused event: it is not sent one
        self.assertIn("if (!g_bDaemonPauses && (event.paused || marker))", send)
        self.assertIn('g_bDaemonPauses = reply.GetBool("ranking_pause", false);', self.code["HandleHandshake"][1])

    def test_the_item_is_queued_before_the_state_moves_and_the_forward_comes_after(self):
        body = self.code["SetRankingPaused"][1]
        self.assertLess(body.index("QueueEvent("), body.index("g_bPaused = paused;"))
        self.assertLess(body.index("g_bPaused = paused;"), body.index("Call_StartForward(g_fwdOnRankingPause);"))
        # pausing twice is one pause: the second only renews it
        self.assertLess(body.index("g_iPauseRenewed = now;"), body.index("if (paused == g_bPaused)"))

    def test_a_new_connection_is_told_the_state_before_the_players(self):
        handshake = self.code["HandleHandshake"][1]
        self.assertLess(handshake.index("PushServerInfo(true);"), handshake.index("PushPlayerConnect(client);"))
        self.assertIn('server.SetBool("ranking_paused", paused);', self.code["PushServerInfo"][1])

    def test_sourcetv_is_no_slot_of_the_players(self):
        """A full server of 64 with SourceTV is 64 / 64: its client, or tv_enable before that client is there."""
        self.assertIn('server.SetInt("max_players", g_iSlotsSent);', self.code["PushServerInfo"][1])
        slots = self.code["GetPlayerSlots"][1]
        for part in ("IsClientSourceTV(client)", "IsClientReplay(client)", 'FindConVar("tv_enable")',
                     "return MaxClients - (tv ? 1 : 0) - (replay ? 1 : 0);"):
            self.assertIn(part, slots)
        self.assertIn("CheckServerInfo();", self.code["OnConfigsExecuted"][1])
        self.assertIn("CheckServerInfo();", self.code["OnClientPutInServer"][1])

    def test_the_hostname_is_told_with_the_slots_and_when_it_changes(self):
        self.assertIn('server.SetString("hostname", g_sHostnameSent);', self.code["PushServerInfo"][1])
        self.assertIn('FindConVar("hostname")', self.code["GetHostname"][1])
        self.assertIn("!StrEqual(hostname, g_sHostnameSent)", self.code["CheckServerInfo"][1])
        self.assertIn("CheckServerInfo();", self.code["Timer_PlayerStates"][1])

    def test_a_map_change_does_not_end_it(self):
        self.assertRegex(self.source, r'CreateConVar\("sm_pulsestats_paused", "0", "[^"]+", FCVAR_DONTRECORD')
        self.assertIn('RegAdminCmd("sm_pulsestats_pause", Command_Pause, ADMFLAG_CONVARS', self.source)

    def test_the_natives_are_optional_and_point_events_are_held(self):
        for native in ("PulseStats_IsRankingPaused", "PulseStats_SetRankingPaused", "PulseStats_GetRankingPausedSince"):
            with self.subTest(native=native):
                self.assertIn(f'CreateNative("{native}"', self.source)
                self.assertIn(f'MarkNativeAsOptional("{native}")', self.inc)
        self.assertIn('GlobalForward("PulseStats_OnRankingPauseChanged", ET_Ignore, Param_Cell)', self.source)
        self.assertIn("forward void PulseStats_OnRankingPauseChanged(bool paused);", self.inc)
        should = self.inc[self.inc.index("stock bool PulseStats_ShouldPushPoints"):]
        self.assertLess(should.index("PulseStats_IsPausedNow()"), should.index("PulseStats_AreStatsCounted()"))

    def test_the_handshake_names_the_start_of_the_pause_the_queue_begins_in(self):
        # resumed while the daemon was down: the current pause is over, the queue's first events are still in it
        body = self.code["PushServerInfo"][1]
        self.assertIn("int since = queued ? g_iHeadPauseSince : g_iPausedSince;", body)
        passed = self.code["PassHeadPauseItem"][1]
        self.assertIn("case PS_PAUSE_STARTS: g_iHeadPauseSince = time;", passed)
        self.assertIn("case PS_PAUSE_ENDS: g_iHeadPauseSince = 0;", passed)
        self.assertIn("PassHeadPauseItem(g_alEvents.Get(i, PS_EVENT_PAUSE_ITEM_BLOCK)", self.code["DropFirstEvents"][1])
        self.assertIn("? (g_bPaused ? PS_PAUSE_ENDS : PS_PAUSE_STARTS) : 0;", self.code["QueueEvent"][1])

    def test_the_head_of_the_queue_never_keeps_a_stale_pause(self):
        # an item the queue never kept (an older daemon) or refused alone: the head follows the current state again
        queue = self.code["QueueEvent"][1]
        resync = queue.index("if (g_alEvents.Length == 0)\n\t\tg_iHeadPauseSince = g_bPaused ? g_iPausedSince : 0;")
        self.assertLess(resync, queue.index("g_alEvents.PushArray(event);"))
        self.assertIn("if (index == 0)\n\t\tPassHeadPauseItem(event.pauseItem, event.time);",
                      self.code["NoteRefusedFrame"][1])

    def test_a_full_queue_does_not_lose_the_pause(self):
        self.assertIn('if (DropFirstEvents(g_alEvents.Length - limit + limit / 10, "dropped", "the event queue is full") '
                      '&& g_bReady)\n\t\t\tPushServerInfo(true);', self.code["QueueEvent"][1])

    def test_a_direct_request_says_which_side_of_the_pause_it_is_on(self):
        body = self.code["SendRequest"][1]
        self.assertIn('if (StrEqual(method, "push") || StrEqual(method, "trigger"))', body)
        self.assertIn('\\"paused_since\\":%d', body)

    def test_an_older_daemon_is_not_queued_what_it_cannot_be_sent(self):
        queue = self.code["QueueEvent"][1]
        self.assertIn("if (g_bReady && !g_bDaemonPauses && (event.paused || event.pauseItem != 0))", queue)
        # its callback runs a frame later, as a reply would: never inside PulseStats_PushEvent
        self.assertIn("RequestFrame(Frame_DropPausedEvent, AddEventCallback(plugin, callback, cbdata, event.name));",
                      queue)
        self.assertNotIn("FailEventCallback", queue)
        self.assertIn('FailEventCallback(callbackId, 0, "dropped"', self.code["Frame_DropPausedEvent"][1])
        self.assertIn("g_iLastRequestId = requestId > 1 ? requestId - 1 : 2000000000;", self.code["SendQueuedEvents"][1])

    def test_a_mother_zombie_left_by_themselves(self):
        zombie = functions(read(SCRIPTING / "pulsestats_zombie.sp"))
        for guard in ('"by user"', "!g_bRoundLive", 'PulseStats_ShouldPushPoints("mother_zombie_left")'):
            self.assertIn(guard, zombie["Event_PlayerDisconnect"][1])
        # the core may have closed their session by then: named by the id they turned with
        self.assertIn('data.SetString("player", g_sMotherId[client])', zombie["Event_PlayerDisconnect"][1])
        self.assertIn("g_bRoundLive = false;", zombie["OnMapEnd"][1])

    def test_a_round_that_ended_paused_sends_nothing_after_it(self):
        zombie = functions(read(SCRIPTING / "pulsestats_zombie.sp"))
        self.assertIn("g_bRoundEndPaused = PulseStats_IsPausedNow();", zombie["Event_RoundEnd"][1])
        self.assertTrue(zombie["Frame_PushPodiums"][1].lstrip().startswith("if (g_bRoundEndPaused)"))
        for name in ("pulsestats_css.sp", "pulsestats_zombie.sp", "pulsestats_source/stream.sp"):
            with self.subTest(plugin=name):
                timer = functions(read(SCRIPTING / name))["Timer_PushScores"]
                self.assertEqual(timer[0], ["timer", "roundEndPaused"])
                self.assertIn("if (!roundEndPaused || PulseStats_IsPausedNow())", timer[1])

    def test_the_game_plugins_drop_what_they_were_adding_up(self):
        for name in ("pulsestats_css.sp", "pulsestats_zombie.sp", "pulsestats_source/stream.sp"):
            with self.subTest(plugin=name):
                body = functions(read(SCRIPTING / name))["PulseStats_OnRankingPauseChanged"][1]
                self.assertIn("delete PulseStats_TakeHits();", body)
                if name != "pulsestats_zombie.sp":                     # it has no streaks and no shots
                    self.assertIn("g_iKillStreak[client] = 0;", body)
                    self.assertIn("g_iShots[client] = 0;", body)


class CoreStartHoldTests(unittest.TestCase):
    """
    The start hold (#736): a startup map the server leaves within sm_pulsestats_start_hold seconds records nothing.
    The core decides it alone, for every game plugin: none of them changed, no native was added.
    """
    source = read(SCRIPTING / "pulsestats_core.sp")
    code = functions(source)
    inc = read(SCRIPTING / "include" / "pulsestats.inc")

    def test_it_holds_only_at_a_server_start(self):
        # not a reload mid-map (late), not a new .smx SourceMod loads at a map change (late is false; the history says
        # it unless sm_maphistory_size is negative, the convar the core leaves registered says it always)
        start = self.code["OnPluginStart"][1]
        self.assertRegex(start, r'g_cvCoreRan = CreateConVar\("sm_pulsestats_core_ran", "0", "[^"]+", FCVAR_DONTRECORD\);')
        self.assertIn("g_bStartHold = !g_bLateLoad && !g_cvCoreRan.BoolValue && GetMapHistorySize() == 0;\n"
                      "\tg_cvCoreRan.SetBool(true);", start)
        self.assertEqual(len(re.findall(r"g_bStartHold = (?!false)", self.source)), 1)
        self.assertEqual(len(re.findall(r"g_cvCoreRan\.SetBool\(", self.source)), 1)     # nothing sets it back to 0

    def test_every_event_push_says_when_it_was_sent(self):
        # the daemon times a team change of a queued event from its `time` against this, on the same clock
        self.assertIn('\\"push\\":{\\"type\\":\\"event\\",\\"sent_at\\":%d,\\"events\\":[",\n\t\trequestId, GetTime());',
                      self.code["SendQueuedEvents"][1])

    def test_the_cvar_is_the_cores_and_zero_turns_it_off(self):
        start = self.code["OnPluginStart"][1]
        self.assertRegex(start, r'CreateConVar\("sm_pulsestats_start_hold", "10", "[^"]+0 = off[^"]*", _, true, 0\.0, true, 60\.0\);')
        self.assertLess(start.index('"sm_pulsestats_start_hold"'), start.index('AutoExecConfig(true, "pulsestats_core");'))
        self.assertIn("g_cvStartHold.AddChangeHook(OnStartHoldChanged);", start)
        self.assertIn("CheckStartHold();", self.code["OnStartHoldChanged"][1])
        docs = read(ROOT / "docs" / "game-servers" / "configuration.md")
        self.assertIn("| `sm_pulsestats_start_hold` | `10` |", docs)
        self.assertIn("## A server start", docs)

    def test_nothing_is_sent_during_the_hold_but_the_direct_pushes_are(self):
        send = self.code["SendQueuedEvents"][1]
        self.assertLess(send.index("if (!g_bReady || g_iPushInFlight != 0 || g_bStartHold)\n\t\treturn;"),
                        send.index("NextRequestId()"))
        # a join, a leave, a state, a plugin's request: never held, so a session joins at once
        self.assertNotIn("g_bStartHold", self.code["SendRequest"][1])
        self.assertNotIn("g_bStartHold", self.code["QueueEvent"][1])         # queued as always, with its own time

    def test_the_release_waits_for_the_cfg_and_then_for_the_time(self):
        check = self.code["CheckStartHold"][1]
        self.assertIn("if (!g_bStartHold || g_bStartHoldLeft || !g_bStartHoldTimed)\n\t\treturn;", check)
        self.assertIn("GetEngineTime() - g_fStartHoldSince >= g_cvStartHold.FloatValue", check)
        configs = self.code["OnConfigsExecuted"][1]
        self.assertLess(configs.index("g_bStartHoldTimed = true;"), configs.index("CheckStartHold();"))
        self.assertLess(configs.index("CheckStartHold();"), configs.index("Connect();"))      # 0: off before any send
        timer = self.code["Timer_SendEvents"][1]
        self.assertLess(timer.index("CheckStartHold();"), timer.index("SendQueuedEvents();"))
        self.assertIn("g_fStartHoldSince = GetEngineTime();", self.code["OnMapStart"][1])
        # released untouched: the queue is only sent, in its order, with its times
        release = self.code["ReleaseStartHold"][1]
        self.assertIn("SendQueuedEvents();", release)
        self.assertNotRegex(release, r"g_alEvents\.(Set|Erase|Swap|Resize)")

    def test_a_startup_map_left_within_the_hold_is_dropped_when_the_next_map_loads(self):
        end = self.code["OnMapEnd"][1]
        self.assertIn("if (hold > 0.0 && GetEngineTime() - g_fStartHoldSince < hold)\n\t\t\tg_bStartHoldLeft = true;", end)
        self.assertIn("ReleaseStartHold();", end)                          # the time was up: a late timer
        self.assertNotIn("DropStartHold", end)     # the other plugins' OnMapEnd (map_end) may come after the core's
        # SourceMod 1.12's OnMapInit: after every OnMapEnd, before any OnMapStart of the next map
        self.assertIn("public void OnMapInit(const char[] mapName)\n{\n\tif (g_bStartHoldLeft)\n\t\tDropStartHold();",
                      self.source)
        start = self.code["OnMapStart"][1]
        self.assertLess(start.index("DropStartHold();"), start.index("PushServerInfo();"))

    def test_everything_held_shares_the_fate_and_the_pause_is_not_lost(self):
        drop = self.code["DropStartHold"][1]
        self.assertLess(drop.index("g_bStartHold = false;"), drop.index("DropFirstEvents("))   # a callback's event is kept
        self.assertIn("int count = g_alEvents.Length;", drop)
        self.assertIn('if (DropFirstEvents(count, "dropped", "the server left its startup map within '
                      'sm_pulsestats_start_hold") && g_bReady)\n\t\tPushServerInfo(true);', drop)
        # the callback of a dropped event says so (PulseStats_EventCallback)
        callback = self.inc[self.inc.index("typedef PulseStats_EventCallback") - 2500:self.inc.index("typedef PulseStats_EventCallback")]
        self.assertIn("sm_pulsestats_start_hold", callback)

    def test_the_game_plugins_need_nothing_new(self):
        self.assertNotIn("StartHold", self.inc)
        for plugin in ("pulsestats_zombie.sp", "pulsestats_css.sp", "pulsestats_source/stream.sp"):
            with self.subTest(plugin=plugin):
                text = read(SCRIPTING / plugin)
                self.assertNotIn("start_hold", text)
                self.assertIn('data.SetBool("is_change", g_bHasStartedMap);', text)


class GamePluginTests(unittest.TestCase):
    def test_every_plugin_but_the_core_and_the_commands_is_read_as_a_game_plugin(self):
        others = sorted(p.name for p in SCRIPTING.glob("*.sp")
                        if p.name not in ("pulsestats_core.sp", "pulsestats_commands.sp", "pulsestats_mce.sp")
                        and code(p).strip())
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
            "pulsestats_css.sp": ("css_default.json",),
            "pulsestats_source.sp": ("source_default.json", "aoc.json", "bg2.json", "csp.json", "dystopia.json", "ff.json", "fof.json", "hidden.json", "hl2ctf.json", "hl2mp.json", "nts.json", "sgtls.json", "zps.json"),
            "pulsestats_csgo.sp": ("csgo.json",),
            "pulsestats_dinodday.sp": ("dinodday.json",),
            "pulsestats_dods.sp": ("dods.json",),
            "pulsestats_ges.sp": ("ges.json",),
            "pulsestats_insmod.sp": ("insmod.json",),
            "pulsestats_l4d.sp": ("l4d.json", "l4d2.json"),
            "pulsestats_nd.sp": ("nd.json",),
            "pulsestats_pvkii.sp": ("pvkii.json",),
            "pulsestats_tf2.sp": ("tf2.json",),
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

    def test_every_event_a_source_games_pack_adds_is_one_its_plugin_sends(self):
        """
        A game's pack built on games/source_default.json adds the game's own events (a flag captured, a building
        destroyed...): an event of the pack that its plugin never sends is a stat and an award that stay at zero.
        The names are read off the plugin's pushes: Stream_PushAction / Stream_PushPlayerAction /
        Stream_PushTeamReward and new PulseStatsEvent, with the event's name written out.
        """
        base = {d["event_name"] for d in json.loads((ROOT / "games" / "source_default.json").read_text(encoding="utf-8"))["events"]}
        checked = False
        for plugin in PLUGINS:
            raw = json.loads(plugin.pack_path.read_text(encoding="utf-8"))
            if raw.get("extends") != "source_default.json":
                continue
            # every name a push can take, the two of a `cond ? "a" : "b"` included
            sent = {name for call in re.findall(r"Stream_Push(?:Action|PlayerAction|TeamReward)\((.*?)\);", plugin.source)
                    for name in re.findall(r'"(\w+)"', call)}
            sent |= set(re.findall(r'new PulseStatsEvent\("(\w+)"\)', plugin.source))
            own = {d["event_name"] for d in raw.get("events") or []} - base
            with self.subTest(plugin=plugin.name, pack=plugin.pack_path.name):
                self.assertEqual(own - sent, set(), "events of the pack the plugin never sends")
            checked = True
        self.assertTrue(checked, "no Source game's pack is built on source_default.json any more")

    def test_the_spectators_are_the_team_the_game_calls_so(self):
        """
        The core says who is spectating: no team, or the team the game names "Spectator" - team 1 nearly everywhere,
        but Insurgency: Modern Infantry Combat plays 1 and watches from 3. It is looked up once per map.
        """
        self.assertIn('StrContains(name, "spectat", false)', CORE["IsSpectating"][1])
        self.assertIn("g_iSpectatorTeam = -1;", CORE["OnMapStart"][1])
        self.assertIn("IsSpectating(client)", "".join(body for _, body in CORE.values()))
        # and the stream's teams that play are the ones its names do not call spec or none, not the ones from 2
        stream = one("pulsestats_source.sp").code
        self.assertIn("Stream_IsPlayingTeam(team)", stream["PushScores"][1])
        self.assertIn("Stream_IsPlayingTeam(winner)", stream["Event_RoundEnd"][1])

    def test_a_team_a_plugin_names_is_a_team_of_its_pack(self):
        """Another name makes a second team: the round wins and the team's points would go to it, not to the pack's."""
        checked = set()
        for plugin in PLUGINS:
            if "Game_TeamName" not in plugin.code:
                continue
            named = set(re.findall(r'strcopy\(name, maxlen, "(\w+)"\)', plugin.code["Game_TeamName"][1])) - {"spec", "none"}
            for pack_name, bundle in plugin.packs:
                teams = {d["target_name"] for d in bundle["entities"] if d["entity_type"] == "team"} - {"spec", "none"}
                with self.subTest(plugin=plugin.name, pack=pack_name):
                    self.assertEqual(named, teams)
            checked.add(plugin.name)
        # Nuclear Dawn's GetTeamName() gives "#ND_Consortium" and "#ND_Empire", not the names of the pack
        self.assertIn("pulsestats_nd.sp", checked)

    def test_the_tf2_plugin_reads_its_game(self):
        """A Dead Ringer death is nobody's kill, a kill's weapon is the game's log name, its headshot the game's own."""
        plugin = one("pulsestats_tf2.sp")
        self.assertIn("TF_DEATH_DEAD_RINGER", plugin.code["Game_IgnoreDeath"][1])
        death = plugin.code["Event_PlayerDeath"][1]
        self.assertLess(death.index("Game_IgnoreDeath(event)"), death.index("GetClientOfUserId"))
        self.assertIn('"weapon_logclassname"', plugin.code["Game_DeathWeapon"][1])
        self.assertIn("TF_CUSTOM_HEADSHOT", plugin.code["Game_IsHeadshot"][1])
        # player_builtobject is fired for a building that was carried and put down again too
        self.assertIn("IsRedeployed(", plugin.code["Event_BuiltObject"][1])
        self.assertIn('"m_bCarryDeploy"', plugin.code["IsRedeployed"][1])
        # player_jarated is an event of the client, the server sends a message - for Mad Milk and the Gas Passer too
        self.assertNotIn('"player_jarated"', plugin.source)
        self.assertIn('GetUserMessageId("PlayerJarated")', plugin.code["Game_OnPluginStart"][1])
        self.assertIn("TFCond_Jarated", plugin.code["Msg_Jarated"][1])
        # a stalemate is the start of a sudden death: ending the round there left its teamplay_round_win uncounted
        self.assertNotIn("teamplay_round_stalemate", plugin.code["Stream_HookRounds"][1])
        self.assertIn('HookEventEx("teamplay_round_win", Event_RoundEnd)', plugin.code["Stream_HookRounds"][1])
        # TF2 has no weapon_fire: its attacks are its shots
        self.assertIn("Stream_AddShot(client)", plugin.code["TF2_CalcIsAttackCritical"][1])

    def test_a_kill_the_daemon_does_not_count_has_no_headshot_and_no_streak(self):
        """
        player_death names the victim, so the daemon drops a bot's; headshot and kill_streak_N name the killer alone
        and would count. Left 4 Dead's common infected die in player_death too, with no player as the victim.
        """
        counted = HELPERS["PulseStats_IsCountedVictim"][1]
        self.assertIn("victim > 0", counted)
        self.assertIn("!IsFakeClient(victim) || PulseStats_BotsCountWhenInvolved()", counted)
        for plugin in MAIN:
            death = plugin.code["Event_PlayerDeath"][1]
            if "g_iKillStreak[attacker]++" not in death:
                continue
            with self.subTest(plugin=plugin.name):
                guard = death.index("PulseStats_IsCountedVictim(victim)")
                self.assertLess(guard, death.index("g_iKillStreak[attacker]++"))
                self.assertLess(guard, death.index('"headshot", attacker'))
                # Left 4 Dead's killed_<class> credits the killer of a bot on purpose: the game's own part still runs
                if "Game_OnPlayerDeath" in death:
                    self.assertRegex(death, r"\n\t\}\n#if defined PS_GAME_DEATH\n\tGame_OnPlayerDeath\(")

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
        notify_body = plugin.code["PulseStats_OnNotify"][1]
        infection_sender = plugin.code["SendInfection"][1]
        self.assertIn("#include <multicolors>", source)
        self.assertIn("ZR_IsClientZombie(attacker)", death_body)
        # ZR answers only for a living client (#359): the attacker is asked once it is known to be alive and not
        # the victim (a slay), and the victim - dead, at player_death - by its team
        self.assertIn("IsPlayerAlive(attacker)", death_body)
        self.assertIn("GetClientTeam(victim)", death_body)
        self.assertNotIn("ZR_IsClientZombie(victim)", death_body)
        # an event's notifications come back through PulseStats_OnNotify (PulseStatsEvent.Send(true))
        self.assertIn("PulseStats_ShowConfiguredEvent", notify_body)
        self.assertIn("data.Send()", infection_sender)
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
            source = plugin.source
            with self.subTest(plugin=plugin.name):
                self.assertNotIn("PulseStats_AddReportStat", source)
                self.assertNotIn("You %s", source)
                # a game plugin has no use for the server's main player stat: it shows the templates the daemon
                # rendered, so it never has to know which stat the notification is about. Both plugins used to
                # cache it in a g_sMainPlayerStat nothing ever read.
                self.assertNotIn("PulseStats_GetServerMainPlayerStat", source)
        for plugin in MAIN:
            with self.subTest(plugin=plugin.name):
                self.assertIn("PulseStats_ShowConfiguredEvent", plugin.code["PulseStats_OnNotify"][1])
                self.assertNotIn("data.Send(false)", "".join(plugin.bodies()))
        css = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        self.assertIn("PulseStats_AddHit(", css.code["Event_PlayerHurt"][1])
        self.assertIn("data.Send()", css.code["PulseStats_PushCssHurt"][1])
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
                # its data: whether the round ended during a ranking pause (#753)
                self.assertRegex(plugin.code["Event_RoundEnd"][1],
                                 r"CreateTimer\(1\.0, Timer_PushScores, \w+(\(\))?, TIMER_FLAG_NO_MAPCHANGE\)")
                pushed = plugin.pushed_events()
                self.assertEqual(pushed["team_score"], {"team", "score"})
                self.assertEqual(pushed["player_score"], {"player", "score", "deaths"})

    def test_a_throttle_goes_on_across_maps(self):
        """GetGameTime() starts again with every map: "now - last" was negative, so below the limit, for minutes."""
        for name, function in (("pulsestats_ges.sp", "Event_GesRoundEnd"), ("pulsestats_l4d.sp", "Event_FriendlyFire")):
            body = plugin_code(name)[function][1]
            with self.subTest(plugin=name):
                self.assertIn("float now = GetEngineTime();", body)
                self.assertNotIn("GetGameTime()", body)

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
                self.assertLess(body.index("if (g_bLateLoad)"), body.index("new PulseStatsEvent("))

    def test_a_blocked_capture_counts_without_a_victim(self):
        """Day of Defeat: Source never says whose capture was blocked, TF2 only when the blocker killed a capper."""
        for name in ("pulsestats_dods.sp", "pulsestats_tf2.sp"):
            body = plugin_code(name)["Event_CaptureBlocked"][1]
            with self.subTest(plugin=name):
                self.assertIn('Stream_PushAction("capture_blocked", blocker);', body)
                self.assertNotIn("IsPlayer(blocker) && IsPlayer(victim)", body)

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_the_zombie_plugin_sends_the_games_headshot_with_a_human_kill(self):
        """A pack rule like {"if": "event.headshot", "then": 1} needs the field sent and declared, false by default."""
        plugin = one("pulsestats_zombie.sp")
        death = plugin.code["Event_PlayerDeath"][1]
        self.assertIn('data.SetBool("headshot", event.GetBool("headshot"))', death)
        # only with an attacker: the zombie's infection kill returned before, a death to the world has no headshot
        self.assertLess(death.index("ZR_IsClientZombie(attacker)"), death.index('"headshot"'))
        self.assertRegex(death, r'if \(attacker > 0\)\n\t\tdata\.SetBool\("headshot"')
        for pack_name, bundle in plugin.packs:
            with self.subTest(pack=pack_name):
                fields = by_key(bundle, "events")["player_death"]["event_data"]
                self.assertEqual(fields, {"headshot": {"type": "bool", "default": False}})

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_a_hit_that_kills_a_zombie_counts_the_health_it_took(self):
        """
        player_hurt's dmg_health is the damage a hit carried, not what it took: a map's point_hurt of 50,000,000
        credited to the human who pressed its button put 1e8 in one player's damage on one map. A hit the zombie
        survived took all of it (its thousands of health and a boss's are untouched); the one that killed it, the
        health it had left, read before the hit.
        """
        plugin = one("pulsestats_zombie.sp")
        hurt = plugin.code["Event_PlayerHurt"][1]
        self.assertIn('PulseStats_AddHit(attacker, victim, weapon, event.GetInt("hitgroup"), DamageTaken(event, victim))',
                      hurt)
        self.assertNotIn('"dmg_health"', hurt)
        taken = plugin.code["DamageTaken"][1]
        self.assertIn('int damage = event.GetInt("dmg_health");', taken)
        self.assertIn('if (event.GetInt("health") <= 0 && before > 0 && damage > before)\n\t\treturn before;', taken)
        self.assertIn("#include <sdkhooks>", plugin.source)
        self.assertIn("SDKHook(client, SDKHook_OnTakeDamageAlive, OnTakeDamageAlive);",
                      plugin.code["OnClientPutInServer"][1])
        self.assertIn("g_iHealthBeforeHit[victim] = GetClientHealth(victim);", plugin.code["OnTakeDamageAlive"][1])
        self.assertIn("OnClientPutInServer(client);", plugin.code["OnPluginStart"][1])     # a late load hooks them too

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_a_bot_the_daemon_drops_is_never_the_super_infector(self):
        """
        `super` is credit on top of the infection, and the daemon drops the WHOLE event that names a bot unless the
        server counts them (IncludeBotsInvoled): a human infected by a bot who infected another human within the
        window lost that infection, and the victim their death. On a server with bots it was most of the infections
        the logs had and PulseStats did not.
        """
        infect = one("pulsestats_zombie.sp").code["SendInfection"][1]
        self.assertRegex(infect, r"if \(!killed && infectedBy > 0 && PulseStats_IsCountedVictim\(infectedBy\)\n"
                                 r"\t+&& \(GetGameTime\(\) - g_fInfectedAt\[attacker\]\)")
        self.assertLess(infect.index("superClient = infectedBy"), infect.index('data.SetClient("super", superClient)'))
        self.assertEqual(infect.count('SetClient("super"'), 1)

    def test_a_zombie_that_kills_a_human_without_infecting_them_is_counted(self):
        """
        #791. zombiereloaded (srcdslab, zr/infect.inc InfectHumanToZombie) fires its OWN player_death for an
        infection - the victim still alive, already a zombie - and only then ZR_OnClientInfected, which reports it.
        Immunity mode "kill" (Nemesis) blocks the infection and really kills the human: no forward comes. So a
        living zombie's victim that is still alive is the infection (nothing pushed here), and one that is dead is
        a kill, pushed as player_infect with killed - the event the pack declares it on.
        """
        plugin = one("pulsestats_zombie.sp")
        death = plugin.code["Event_PlayerDeath"][1]
        zombie_branch = death[death.index("ZR_IsClientZombie(attacker)"):death.index("PulseStats_MarkPlaying(attacker)")]
        self.assertIn("!IsPlayerAlive(victim)", zombie_branch)
        self.assertIn("GetClientTeam(victim) == TEAM_HUMANS", zombie_branch)
        self.assertIn("SendInfection(victim, attacker, false, true)", zombie_branch)
        self.assertIn('PulseStats_ShouldPushPoints("player_infect")', zombie_branch)
        self.assertNotIn("ZR_IsClientZombie(victim)", death)               # ZR throws for a dead client
        self.assertIn("SendInfection(client, attacker, motherInfect, false)", plugin.code["ZR_OnClientInfected"][1])
        self.assertIn('data.SetBool("killed", true)', plugin.code["SendInfection"][1])
        self.assertIn("killed", plugin.pushed_events()["player_infect"])
        for pack in ("css_zombie.json", "css_ze.json"):
            event = next(e for e in imp.load_pack(ROOT / "games" / pack)["events"] if e["event_name"] == "player_infect")
            self.assertEqual(event["event_data"]["killed"], {"type": "bool", "default": False}, pack)

    @unittest.skipUnless(ZOMBIE_ENABLED, "pulsestats_zombie.sp is commented out while it is rewritten")
    def test_the_zombie_plugin_asks_zr_about_a_living_attacker_only(self):
        body = one("pulsestats_zombie.sp").code["Event_PlayerHurt"][1]
        self.assertLess(body.index("IsPlayerAlive(attacker)"), body.index("ZR_IsClientHuman(attacker)"))
        self.assertLess(body.index("IsPlayerAlive(victim)"), body.index("ZR_IsClientZombie(victim)"))

    def test_both_css_plugins_push_player_name_changes(self):
        for plugin in MAIN:
            source = plugin.source
            with self.subTest(plugin=plugin.name):
                self.assertIn('HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post)', source)
                self.assertIn('event.GetString("newname", newName, sizeof(newName))', source)
                self.assertIn("PulseStats_PushClientName(client, newName)", source)
        helper = read(SCRIPTING / "include" / "pulsestats_game.inc")
        self.assertIn('push.SetString("action", "name")', helper)
        self.assertIn('PulseStats_SendJson("push", push)', helper)

    def test_a_chat_line_is_named_by_who_typed_it_and_belongs_to_its_map(self):
        """
        The lines wait up to sm_pulsestats_chat_batch_interval seconds: whoever left meanwhile - everybody, at a map
        change - had no client to look up any more, and their last lines were thrown away.
        """
        source = code(SCRIPTING / "include" / "pulsestats_game.inc")
        self.assertRegex(source, r"enum struct PulseStatsChatMessage\n\{\n\tchar playerId\[32\];")
        self.assertIn("PulseStats_GetClientId(client, message.playerId", HELPERS["PulseStats_Event_PlayerSay"][1])
        flush = HELPERS["PulseStats_FlushChatBuffer"][1]
        self.assertNotIn("GetClientOfUserId", flush)
        self.assertIn("PulseStats_PushChatMessage(message.playerId, message.text)", flush)
        self.assertIn('event.SetString("player", playerId);', HELPERS["PulseStats_PushChatMessage"][1])
        # before map_end, which closes the map's period
        push = HELPERS["PulseStats_PushMapEvent"][1]
        self.assertIn('StrEqual(name, "map_end")', push)
        self.assertLess(push.index("PulseStats_FlushChatBuffer();"), push.index("new PulseStatsEvent(name)"))

    def test_hits_and_shots_are_added_up_and_sent_before_what_should_see_them(self):
        # issue #161: one player_hurt per line of added-up hits, one weapon_fire per shooter, never one per bullet
        helper = HELPERS["PulseStats_AddHit"][1]
        self.assertIn("hit.hits++;", helper)
        self.assertIn("hit.damage += damage;", helper)
        for plugin in MAIN:
            with self.subTest(plugin=plugin.name):
                self.assertIn("PulseStats_AddHit(", plugin.code["Event_PlayerHurt"][1])
                self.assertNotIn("PulseStatsEvent", plugin.code["Event_PlayerHurt"][1])
                self.assertIn("hits", plugin.pushed_events()["player_hurt"])
                self.assertIn("PulseStats_HitsInterval()", plugin.code["Timer_FlushHits"][1])
                # the rules of a death, a round and a map that end, and a session that closes, see the damage first
                for function in ("Event_PlayerDeath", "Event_RoundEnd", "Event_RoundStart", "OnMapEnd",
                                 "OnClientDisconnect"):
                    body = plugin.code[function][1]
                    self.assertRegex(body, r"\bFlush(Hits|Pending)\(", function)
                death = plugin.code["Event_PlayerDeath"][1]
                self.assertLess(death.index("FlushHits(victim)"),
                                re.search(r"PulseStats_Push|Stream_Push|new PulseStatsEvent\(", death).start())
                # and the pack counts a hit with event.hits, which a plugin that does not send it defaults to 1
                hurt = by_key(plugin.pack, "events")["player_hurt"]
                self.assertEqual(hurt["event_data"]["hits"], {"type": "int", "default": 1})
        css = next(plugin for plugin in PLUGINS if plugin.name == "pulsestats_css.sp")
        self.assertNotIn("PulseStatsEvent", css.code["Event_WeaponFire"][1])
        self.assertIn("shots", css.pushed_events()["weapon_fire"])
        self.assertIn("FlushShots(", css.code["Event_PlayerTeam"][1])
        self.assertEqual(by_key(css.pack, "events")["weapon_fire"]["event_data"]["shots"], {"type": "int", "default": 1})

    def test_the_horde_counts_for_the_survivors_only(self):
        """infected_death names a special infected that hit the horde as the killer: it got the common_kills."""
        body = plugin_code("pulsestats_l4d.sp")["Event_InfectedDeath"][1]
        guard = "if (!IsClientInGame(attacker) || GetClientTeam(attacker) == TEAM_INFECTED)\n\t\treturn;"
        self.assertIn(guard, body)
        self.assertLess(body.index(guard), body.index("g_iCommonKills[attacker]++"))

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
        self.assertIn("data.Send()", team_reward)
        action_events = {
            event["event_name"]
            for event in plugin.pack["events"]
            if event["event_name"] not in {
                "player_death", "player_hurt", "round_start", "round_end", "map_start", "map_end", "weapon_fire",
                "player_team", "chat_message",     # its own buffered path (PulseStats_HookChat), not an action
                "team_score", "player_score",      # the game's scoreboard, pushed by PushScores(), not an action
                "team_kill",                       # a teammate killed, sent instead of player_death (below)
            } and event["event_name"] not in BUILTIN_EVENT_NAMES      # the daemon's own: the pack sets listeners
        }
        self.assertIn("PulseStats_PushTeamKill(attacker, victim, weapon, g_sMap)", source)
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

    def test_the_bomb_given_at_the_spawn_is_not_a_bomb_picked_up(self):
        """A new round spawns everybody, then gives the bomb: bomb_pickup on the tick of the carrier's player_spawn."""
        for name, spawn in (("pulsestats_css.sp", "Event_PlayerSpawn"), ("pulsestats_csgo.sp", "Game_OnPlayerSpawn")):
            code_of = plugin_code(name)
            with self.subTest(plugin=name):
                # nobody has the bomb yet when they spawn
                self.assertNotIn("spawned_with_the_bomb", code_of[spawn][1])
                self.assertIn("g_iSpawnTick[client] = GetGameTickCount();", code_of[spawn][1])
                self.assertRegex(code_of["Event_BombPickup"][1],
                                 r'if \(g_iSpawnTick\[client\] == GetGameTickCount\(\)\)\s+\w+\("spawned_with_the_bomb", client\);'
                                 r'\s+else\s+\w+\("got_the_bomb", client\);')

    def test_a_csgo_bomb_carrier_who_is_killed_did_not_drop_the_bomb(self):
        """bomb_dropped comes before the game marks the carrier dead: IsPlayerAlive() is still true, the health is gone."""
        self.assertIn("GetClientHealth(client) > 0", plugin_code("pulsestats_csgo.sp")["Event_BombDropped"][1])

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
        self.assertIn("new PulseStatsEvent(action)", helper)
        self.assertNotIn("PulseStats_PushTeamRewardToPlayers", source)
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
                # each player of the team gets the points (a config key, so a server tunes them), and a message
                # saying so; the message never changes the count of players rewarded (a bot gets no message: `or 1`
                # keeps them counted)
                key = f"skill.{event_name}"
                self.assertEqual(plugin.pack["server_config"][key], points)
                self.assertTrue(step["then"].startswith(
                    f"entity_manager.set_entity_stat('player', player, 'skill', 'increment', config.{key}) and "
                    f"(player_manager.send_notification(player, "), step["then"])
                # "You got 2 points (1,234) for winning the round": what it gave, and their points after it
                self.assertIn(f"str(config.{key}), ' point' if config.{key} == 1 else ' points'", step["then"])
                self.assertIn("entity_manager.get_entity_stat('player', player, 'skill')", step["then"])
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
        self.assertIn('new PulseStatsEvent("weapon_fire")', source)
        self.assertIn("PulseStats_PushCssRoundEnd", source)
        self.assertIn('data.SetBool("attacker_present", attackerPresent)', source)

    def test_a_death_whose_attacker_cannot_be_resolved_is_not_pushed(self):
        # since #83: a player attacker that is not authorized drops the death instead of sending it without attacker
        css = plugin_code("pulsestats_css.sp")["PulseStats_PushCssDeath"][1]
        self.assertIn('if (attacker > 0 && !data.SetClient("attacker", attacker))', css)
        self.assertIn("bool attackerPresent = attacker > 0;", css)
        self.assertIn('data.SetBool("attacker_present", attackerPresent)', css)

    def test_the_insurgency_plugin_reads_its_game(self):
        """The mod's player_death has no weapon, its player_hurt's attacker is a client index, and team 1 plays."""
        plugin = one("pulsestats_insmod.sp")
        hurt = plugin.code["Game_HurtAttacker"][1]
        self.assertIn('int attacker = event.GetInt("attacker");', hurt)
        self.assertIn("strcopy(g_sLastWeapon[attacker]", hurt)
        self.assertIn("int attacker = Game_HurtAttacker(event);", plugin.code["Event_PlayerHurt"][1])
        weapon = plugin.code["Game_DeathWeapon"][1]
        self.assertNotIn('event.GetString("weapon"', weapon)
        self.assertIn("g_sLastWeapon[attacker]", weapon)
        # a weapon is not the next player's who gets the slot
        self.assertIn("g_sLastWeapon[client][0] = '\\0';", plugin.code["Game_OnClientDisconnect"][1])
        # a Marine killing a Marine is a team kill
        self.assertRegex(plugin.source, r"#define PS_GAME_FIRST_TEAM 1\b")
        self.assertIn("PulseStats_IsTeamKill(attacker, victim, PS_GAME_FIRST_TEAM)", plugin.code["Event_PlayerDeath"][1])
        self.assertIn("team >= firstTeam && team == GetClientTeam(victim)", HELPERS["PulseStats_IsTeamKill"][1])
        for hook in ("START", "TEAM_NAME", "DEATH_WEAPON", "HURT_ATTACKER", "DISCONNECT", "FIRST_TEAM"):
            self.assertLess(plugin.source.index(f"#define PS_GAME_{hook}"), plugin.source.index('#include "pulsestats_source'))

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
        self.assertIn('if (!data.SetClient("player", client))', push)
        self.assertIn('new PulseStatsEvent("player_team")', push)
        self.assertIn('PushClientTeam(client, event.GetInt("team"), oldteam)', plugin.code["Event_PlayerTeam"][1])


# the escape pack's defending damage leaves knife damage out, and gives no points for it (#804): its player_hurt
# rules of these differ from the zombie pack's on that, and only on that
KNIFE_FREE = {("player", "damage_total"), ("server", "damage_total"), ("player", "skill")}


class ZombieEscapeTests(unittest.TestCase):
    """
    #225: the zombie half and the Zombie Escape half.

    `pulsestats_css_ze` was both at once - the infections of every zombie mod and the boss fights of Zombie
    Escape - so a Zombie Riot server ran a plugin named after a mode it does not have, against a pack that
    declared boss events nothing would ever push. It is `pulsestats_zombie` with games/css_zombie.json now, and
    the boss fights come from srcdslab's BossHP itself (2.1.0 or newer, srcdslab/sm-plugin-BossHP#70), against
    games/css_ze.json - the zombie pack plus that half. The round's podiums are srcdslab's TopDefenders and
    TopInfectors, which pulsestats_zombie reads through their natives on any zombie server that runs them.
    """

    BOSS_EVENTS = {"boss_start", "boss_damage", "boss_kill", "boss_dead", "boss_fight_end",
                   "boss_win"}
    PODIUM_EVENTS = {"round_top_defender", "round_top_infector"}
    PENALTY_EVENTS = {"mother_zombie_left"}

    def setUp(self):
        self.zombie = one("pulsestats_zombie.sp")

    # ---- the two halves ------------------------------------------------------------------------------
    def test_the_zombie_plugin_has_no_escape_code_left(self):
        source = code(SCRIPTING / self.zombie.name)      # its header may say where the boss fights went
        for gone in ("BossHP", "BossHUD", "CBoss", "GetBossName"):
            self.assertNotIn(gone, source, f"{gone} belongs to BossHP")
        self.assertEqual(set(self.zombie.pushed_events()) & self.BOSS_EVENTS, set())

    def test_no_copy_of_srcdslabs_plugins_is_left(self):
        """BossHP sends its own fights now, and the podiums are read from TopDefenders and TopInfectors."""
        for gone in ("BossHP.sp", "BossHP", "TopDefenders.sp", "TopInfectors.sp", "FORKS.md", "LICENSE.GPL-3.0"):
            with self.subTest(path=gone):
                self.assertFalse((SCRIPTING / gone).exists())

    def test_the_zombie_plugin_still_pushes_everything_it_always_did(self):
        """
        What the zombie half does is untouched: only the boss code came out of it. `player_hurt` above all -
        the pack's defending points are a milestone of event.damage, so a human is told what their damage
        earned them within sm_pulsestats_hits_interval of dealing it, not at the end of the round.
        """
        pushed = set(self.zombie.pushed_events())
        self.assertEqual(pushed, {"chat_message", "player_infect", "player_hurt", "player_death",
                                  "player_team", "round_start", "round_end", "team_score", "player_score",
                                  "map_start", "map_end"} | self.PODIUM_EVENTS | self.PENALTY_EVENTS)
        self.assertNotIn("boss_damage", pushed)
        self.assertIn("PulseStats_AddHit(", self.zombie.code["Event_PlayerHurt"][1])
        skill = next(stat for stat in imp.load_pack(ROOT / "games" / "css_ze.json")["stats"]
                     if (stat["entity_type"], stat["stat_key"]) == ("player", "skill"))
        self.assertIn("player_hurt", skill["value_config"]["events"])

    def test_the_zombie_pack_declares_nothing_only_escape_pushes(self):
        pack = imp.load_pack(ROOT / "games" / "css_zombie.json")
        names = {event["event_name"] for event in pack["events"]}
        self.assertEqual(names & self.BOSS_EVENTS, set())
        self.assertEqual(names & self.PODIUM_EVENTS, self.PODIUM_EVENTS)    # any zombie server can run them
        self.assertNotIn("boss", {entry["code"] for entry in pack["entity_types"]})

    # ---- the round's winners -------------------------------------------------------------------------
    def test_a_round_is_won_by_the_side_each_player_was_on_when_it_ended(self):
        """
        The pack gives a round's wins to the players alive on the winning side (round_winners, small_team_winners),
        and a player's side is their last player_team. Zombie:Reloaded balances the teams in its own round_end hook
        (zr_roundend_balance_teams, on by default): everybody to the zombies' team, then every other player back to
        the humans', each move a player_team. Sent from a post hook that ran after ZR's, round_end reached the daemon
        after those moves: a zombie the balance put on the humans' team got the humans' win, and a human it put on
        the other team got nothing - about half of every round's winners on a Zombie:Reloaded server. A pre hook runs
        before every plugin's post hook, ZR's included, whatever order the plugins were loaded in.
        """
        source = code(SCRIPTING / self.zombie.name)
        hooks = re.findall(r'HookEvent\("round_end",[^)]*\)', source)
        self.assertEqual(hooks, ['HookEvent("round_end", Event_RoundEnd, EventHookMode_Pre)'])

    def test_a_round_says_who_was_alive_when_it_was_won(self):
        """A spawn is told at once and round_end waits in the queue: the living are read in the hook, not on arrival."""
        codes = self.zombie.code
        self.assertIn("HoldWonRound(winner, duration);", codes["Event_RoundEnd"][1])
        self.assertIn("IsPlayerAlive(client)", codes["HoldWonRound"][1])
        # the nuke that wins the round goes on killing: who dies within the second is no winner, whatever killed them
        death = codes["Event_PlayerDeath"][1]
        self.assertLess(death.index("g_iWinner[victim] = 0;"), death.index("attacker == victim"))
        self.assertIn("SetAlivePlayers(data);", codes["PushRoundEnd"][1])
        # told before what comes after it: the next round, the map's end, and the teams zombiereloaded balances
        for name, after in (("Event_RoundStart", 'PulseStatsEvent("round_start")'), ("OnMapEnd", '"map_end"')):
            self.assertLess(codes[name][1].index("SendWonRound();"), codes[name][1].index(after), name)
        self.assertLess(codes["SendWonRound"][1].index("PushRoundEnd(team"), codes["SendWonRound"][1].index("PushHeldTeams()"))
        team = codes["Event_PlayerTeam"][1]
        self.assertLess(team.index("if (g_iWonTeam != 0)"), team.index("PushClientTeam("))
        self.assertIn("DropWonRound();", codes["PulseStats_OnRankingPauseChanged"][1])
        body = self.zombie.code["SetAlivePlayers"][1]
        self.assertIn("!IsPlayerAlive(client)", body)
        self.assertIn('data.SetString("alive", alive[0])', body)
        # a full server of the longest userids: two fields hold them, within what a text and an event may be
        size = int(dict(DEFINE_RE.findall(read(SCRIPTING / self.zombie.name)))["PS_ALIVE_SIZE"])
        self.assertLessEqual(size, 255)
        self.assertGreaterEqual(2 * ((size - 2) // len("65535,")), 64)
        for name in ("css_ze.json", "css_zombie.json"):
            pack = imp.load_pack(ROOT / "games" / name)
            fields = next(event for event in pack["events"] if event["event_name"] == "round_end")["event_data"]
            self.assertLessEqual({"winner", "duration", "alive", "alive_more"}, set(fields))
            self.assertNotIn("player.is_alive", json.dumps(pack["stats"]))

    # ---- the podiums ---------------------------------------------------------------------------------
    def test_the_podium_that_is_rewarded_is_the_one_the_plugin_crowned(self):
        """
        TopDefenders and TopInfectors each have their own idea of what a defender is (damage or kills, by
        cvar) and announce it on everybody's screen. Rewarding a different player from the one the server
        just crowned is worse than rewarding nobody, so the place is THEIR rank, read through their natives -
        nothing is counted a second time here - and only once they have ranked the round: a frame after
        round_end, since nothing says their round_end handler runs before ours.
        """
        source = code(SCRIPTING / self.zombie.name)
        for native in ("TopDefenders_GetClientRank", "TopInfectors_GetClientRank"):
            with self.subTest(native=native):
                # declared here and optional: the plugin builds and runs without either of them
                self.assertIn(f"native int {native}(int client);", source)
                self.assertIn(f'MarkNativeAsOptional("{native}")', self.zombie.code["AskPluginLoad2"][1])
                self.assertIn(f'GetFeatureStatus(FeatureType_Native, "{native}")',
                              self.zombie.code["Frame_PushPodiums"][1])
                self.assertIn(f"{native}(client)", self.zombie.code["Frame_PushPodiums"][1])
        self.assertNotIn("#include <TopDefenders>", source)
        self.assertNotIn("#include <TopInfectors>", source)
        round_end = self.zombie.code["Event_RoundEnd"][1]
        self.assertIn("RequestFrame(Frame_PushPodiums, winner)", round_end)
        self.assertIn("!g_bPodiumsSent", round_end)          # ZR's draw after the win is not a second podium
        self.assertIn("g_bPodiumsSent = false;", self.zombie.code["Event_RoundStart"][1])
        podiums = self.zombie.code["Frame_PushPodiums"][1]
        # as deep as theirs: three defenders (four from sm_topdefenders_minimal_4 players on), and
        # sm_topinfectors_players infectors
        self.assertIn('ConVarInt("sm_topdefenders_minimal_4", 60) ? 4 : 3', podiums)
        self.assertIn('ConVarInt("sm_topinfectors_players", 3)', podiums)
        for event in self.PODIUM_EVENTS:
            with self.subTest(event=event):
                self.assertIn(f'PulseStats_ShouldPushPoints("{event}")', podiums)
                self.assertEqual(self.zombie.pushed_events()[event],
                                 {"player", "team", "map", "rank", "winner", "humans_count", "zombies_count", "duration"})

    # ---- the two packs -------------------------------------------------------------------------------
    def test_the_escape_pack_is_the_zombie_pack_plus_the_escape_half(self):
        """
        The zombie plugin is run with both packs, so what it pushes has to mean the same thing in both: the
        two were one file and the shared half must not drift. Every definition of games/css_zombie.json is in
        games/css_ze.json, unchanged apart from the name of the config group it reads
        (`css_zombie.*` / `css_zescape.*`) - except that a stat of the shared half may react to MORE events
        there, which is exactly what `skill` does with the boss fights, and that the pages of its types lead with
        other tiles (`overview_tiles`, #548) and their rankings draw other bars (`ranking_bars`, #688): the bosses
        are only there. For the same reason a type's rankings (`links`) may go on after the zombie pack's: a map
        lists its bosses (#777), and so may the listeners of a shared event: what a map's win pays, on round_start.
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
                    if kind == "entity_types":
                        # the zombie pack's rankings first, unchanged; the escape pack may add its own after them
                        ours, extra = (mine.get("data") or {}).get("links") or [], (other.get("data") or {}).get("links") or []
                        self.assertEqual(normalized(extra[:len(ours)]), normalized(ours))
                        # ...and its categories (sections) are the zombie pack's and the escape half's own (bosses)
                        ours_sections = (mine.get("data") or {}).get("sections") or {}
                        their_sections = (other.get("data") or {}).get("sections") or {}
                        self.assertEqual({k: their_sections.get(k) for k in ours_sections}, ours_sections)
                        for one in (mine, other):
                            one["data"] = {k: v for k, v in (one.get("data") or {}).items()
                                           if k not in ("overview_tiles", "ranking_columns", "ranking_bars", "_comment_ranking_bars",
                                                        "links", "_comment_links", "sections", "_comment_breakdown")}
                        # the escape pack's favourite map counts the nominations too, which the zombie pack has none of
                        if key(definition) == "player":
                            self.assertEqual(other["data"]["favourites"]["map"].pop("multiply"), {"nominations": 1})
                            other.pop("_comment", None)
                            mine.pop("_comment", None)
                        # the escape pack ranks the teams by their rounds, without its bosses (#871)
                        if key(definition) == "team":
                            for field in ("ranking_columns", "_comment_ranking_columns"):
                                other["data"].pop(field, None)
                        # the maps' breakdown is the same, and counts the nominations too on the escape pack
                        if isinstance(other["data"].get("breakdown"), dict):
                            other["data"]["breakdown"] = {k: v for k, v in other["data"]["breakdown"].items() if k != "events"
                                                          or v is True}
                    if kind == "events" and other.get("listeners"):
                        ours = mine.get("listeners") or []
                        other["listeners"] = other["listeners"][:len(ours)]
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
                    if event_name == "player_hurt" and name in KNIFE_FREE:
                        # the escape pack gives no defense points for knife damage (#804): its rule says so
                        self.assertIn("'knife'", json.dumps(events[1][event_name]))
                        continue
                    theirs_rule = events[1][event_name]
                    if event_name == "player_infect" and name == ("player", "skill"):
                        # the escape pack pays an infection by the map: more on a Knife one
                        theirs_rule = json.loads(json.dumps(theirs_rule).replace("infect_payout", "infect_skill_points"))
                    self.assertEqual(normalized(rule), normalized(theirs_rule))

        # the escape pack has an amount for each place of a podium, not one for all the others
        other_places = {"css_zombie.top_defender_podium_points", "css_zombie.top_infector_podium_points"}
        self.assertIn("css_zescape.top_defender_place_points", escape["server_config"])
        for key in zombie["server_config"].keys() - other_places:
            with self.subTest(config=key):
                self.assertIn(key.replace("css_zombie.", "css_zescape."), escape["server_config"])

    def test_the_escape_pack_can_reward_the_whole_team_for_a_boss_kill_with_one_loop(self):
        """
        The issue's own shape (#225): boss_dead is pushed ONCE and the humans team's loop over the players who
        are on the server gives each of them the points - and tells each of them, because a stat changed
        through entity_manager is not one of the event's changes and so has no notification of its own.
        Its whole points with css_zescape.boss_reward_who at team; the default gives every human a point there.
        """
        escape = imp.load_pack(ROOT / "games" / "css_ze.json")
        stats = {(s["entity_type"], s["stat_key"]): s for s in escape["stats"]}
        rewarded = stats[("team", "rewarded_players")]["value_config"]["events"]["boss_dead"]
        self.assertEqual(rewarded["role"], "team")
        loop = rewarded["increment"]
        self.assertEqual(loop["for"], "player in server.online_players")
        branch = loop["do"][0]
        self.assertEqual(escape["server_config"]["css_zescape.boss_reward_who"], "helpers")
        self.assertIn("config.css_zescape.boss_reward_who == 'team'", branch["if"])
        self.assertIn("player.infos.current_team.target_name == team.target_name", branch["if"])
        self.assertIn("config.css_zescape.boss_team_payout", rewarded["variables"]["boss_team_points"])
        self.assertIn("entity_manager.set_entity_stat('player', player, 'skill', 'increment', "
                      "variables.boss_team_points)", branch["then"])
        self.assertIn("player_manager.send_notification(player,", branch["then"])
        # ...and the boss takes points of its own for every human it kills and for a wipe
        points = stats[("boss", "points")]["value_config"]["events"]
        self.assertEqual(points["boss_kill"]["increment"]["value"],
                         "config.css_zescape.boss_human_kill_points")
        self.assertEqual(points["boss_win"]["increment"]["value"], "config.css_zescape.boss_wipe_payout")
        self.assertIn("broadcast", points["boss_win"]["notification"])


class MapchooserPluginTests(unittest.TestCase):
    """pulsestats_mce: the infos of the maps as `push entity`, and what happens to them as events. Only css_ze has both."""

    def test_every_info_it_sends_is_one_of_the_packs_maps(self):
        source = code(SCRIPTING / "pulsestats_mce.sp")
        sent = set(re.findall(r'infos\.Set\w+\("(\w+)"', source))
        self.assertIn("tier", sent)
        pack = imp.load_pack(ROOT / "games" / "css_ze.json")
        declared = {info["info_key"] for info in pack["infos"] if info["entity_type"] == "map"}
        self.assertEqual(sent - declared, set())
        self.assertIn("map_tier", {one["code"] for one in pack["entity_types"]})

    def test_every_event_it_sends_is_one_of_the_pack(self):
        source = code(SCRIPTING / "pulsestats_mce.sp")
        sent = set(re.findall(r'(?:SendMapEvent|new PulseStatsEvent)\("(\w+)"', source))
        self.assertEqual(sent, {"next_map", "map_nominated", "map_unnominated", "map_vote_won", "map_extended"})
        pack = imp.load_pack(ROOT / "games" / "css_ze.json")
        declared = {event["event_name"]: event for event in pack["events"]}
        self.assertEqual(sent - set(declared), set())
        self.assertEqual({key for key in re.findall(r'event\.Set(?:Bool|String|Client)\("(\w+)"', source)}
                         - set(declared["map_nominated"]["roles"]) - set(declared["map_nominated"]["event_data"]), set())

    def test_it_does_nothing_without_mapchooser_extended(self):
        source = code(SCRIPTING / "pulsestats_mce.sp")
        listed = set(re.findall(r'"(\w+)"', source.split("char g_sNatives[][] =")[1].split("};")[0]))
        self.assertEqual(listed, set(re.findall(r"^native \w+ (\w+)\(", source, re.M)))
        self.assertNotIn("#include <mapchooser", source)


class CommandPluginTests(unittest.TestCase):
    def test_command_lookups_use_menus_and_gate_admin_infos(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        for command in ("sm_stats", "sm_rank", "sm_top", "sm_getstats", "sm_getserver", "sm_awards",
                        "sm_session", "sm_periods", "sm_ps_settings", "sm_clan", "sm_clans", "sm_country",
                        "sm_countries", "sm_badge", "sm_psbadge", "sm_badges", "sm_psbadges", "sm_compare", "sm_pscompare"):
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
        self.assertIn("view_as<PulseStatsJsonArray>(result.GetObject(\"stat_order\"))", source)
        self.assertIn("PushPlayerSettings(client, values[0], values[1])", source)

    def test_a_menu_draws_every_line_it_is_given(self):
        """
        SourceMod's RenderMenu draws only slot items: a raw line (ITEMDRAW_RAWLINE) added to a Menu is skipped
        without a word, which left !session - every line of it a raw line - showing its title and nothing else.
        A line to read is a disabled item, in every plugin.
        """
        for path in sorted(SCRIPTING.rglob("*.sp")):
            with self.subTest(plugin=path.name):
                self.assertNotRegex(code(path), r"AddItem\([^;\n]*ITEMDRAW_RAWLINE")
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn("ITEMDRAW_DISABLED", commands["MenuLine"][1])
        self.assertIn("ITEMDRAW_DISABLED", commands["MenuSection"][1])
        # what !session is about heads the menu: the time and the rank are in its title, on every page
        self.assertIn('MenuTitle(menu, "This visit", head)', commands["ShowSessionMenu"][1])

    def test_every_menu_page_fits_what_a_radio_menu_holds(self):
        """
        A radio menu page is at most 511 bytes (SourceMod's display_pkt[512]) and the end is cut: seven long stat
        lines under a clan's name lost the page's Exit, Next and Previous. Every menu is shown through FitPages,
        which puts fewer on a page, and a name or a line is cut between two characters so that two always fit.
        """
        source = code(SCRIPTING / "pulsestats_commands.sp")
        commands = functions(source)
        defines = dict(DEFINE_RE.findall(source))
        self.assertEqual(defines["PS_MENU_PAGE_BYTES"], "511")
        self.assertIn("FitPages(menu);", commands["DisplayPulseMenu"][1])
        self.assertIn("menu.Pagination = perPage", commands["FitPages"][1])
        self.assertIn("FitText(line, sizeof(line), PS_MENU_LINE_BYTES)", commands["MenuLine"][1])
        self.assertIn("0xC0) == 0x80", commands["FitText"][1])
        self.assertEqual(source.count(".Display(client"), 1)          # only DisplayPulseMenu shows a menu
        # the longest title (a 64-byte name, a player, a place, the rule) and two of the longest lines still fit
        title = len("PulseStats » ") + 64 + 3 + 32 + 1 + 1 + 48 + 1 + len("—".encode()) * 15
        self.assertLessEqual(title + 1 + 2 * (int(defines["PS_MENU_LINE_BYTES"]) + 6) + 2 * 5
                             + int(defines["PS_MENU_CONTROLS"]), 511)

    def test_an_open_menu_is_closed_before_the_plugin_is_unloaded(self):
        """
        SourceMod frees a menu left open while it destroys the plugin, which crashes the game server: OnPluginEnd
        closes the ones this plugin has open, and only those (a CancelClientMenu would close another plugin's).
        """
        source = code(SCRIPTING / "pulsestats_commands.sp")
        commands = functions(source)
        self.assertIn("if (menu.Display(client, MENU_TIME_FOREVER))\n\t\tg_hOpenMenu[client] = menu;",
                      commands["DisplayPulseMenu"][1])
        self.assertIn("g_hOpenMenu[client].Cancel();", commands["OnPluginEnd"][1])
        self.assertNotIn("CancelClientMenu", source)
        # every handler frees its menu in the one place that forgets it: a handle kept after it is an error in OnPluginEnd
        self.assertEqual(source.count("delete menu;"), 1)
        free = commands["FreePulseMenu"][1]
        self.assertLess(free.index("g_hOpenMenu[client] = null;"), free.index("delete menu;"))
        for name, (params, body) in commands.items():
            if params == ["menu", "action", "client", "item"]:
                with self.subTest(handler=name):
                    self.assertRegex(body, r"action == MenuAction_End\)\s*\{?\s*FreePulseMenu\(menu\);")

    def test_ps_help_lists_every_command_once(self):
        """Every command but the other names of one (the callback it shares with a command that is listed)."""
        source = read(SCRIPTING / "pulsestats_commands.sp")
        listed = [f"sm_{name}" for name in re.findall(r'^	\{ "(\w+)", "', source, re.M)]
        self.assertEqual(len(listed), len(set(listed)))
        registered = dict(re.findall(r'RegConsoleCmd\("(\w+)", (\w+)', source))
        registered |= dict(re.findall(r'RegAdminCmd\("(\w+)", (\w+)', read(SCRIPTING / "pulsestats_core.sp")))
        self.assertEqual(set(listed) - set(registered), set())
        self.assertEqual(set(registered.values()) - {registered[name] for name in listed}, {"Command_Help"})

    def test_a_command_says_whether_the_stats_are_paused(self):
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn('get.SetString("type", "counting")', commands["Command_Counting"][1])
        self.assertIn("PulseStats_IsWarmup()", commands["Command_Counting"][1])
        for reason in ("event", "stat_pause", "warmup"):
            self.assertIn(f'StrEqual(reason, "{reason}")', commands["OnCounting"][1])

    def test_ps_session_is_session(self):
        """!ps_settings is written with an underscore, so a player tries !ps_session: it is !session too."""
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('RegConsoleCmd("sm_ps_session", Command_Session', source)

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

    def test_a_stat_of_a_group_opens_the_best_of_its_members(self):
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn('get.SetObject("group", group)', commands["RequestGroupTop"][1])
        self.assertIn("AddViewer(get, client)", commands["RequestGroupTop"][1])
        self.assertIn('"rankable"', commands["ShowGroup"][1])
        self.assertIn("RequestGroupTop(client, parts[1], parts[2], pieces[2], section)", commands["MenuHandler_Group"][1])

    def test_badges_opens_a_ladder_then_who_wears_one(self):
        """!badges: the ladders, the badges of one, the best players who wear it; Back goes the same way."""
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn('get.SetString("type", "badges")', commands["RequestBadges"][1])
        self.assertIn("RequestGroupTop(client, parts[0], parts[1], parts[2], PS_MENU_BADGES)",
                      commands["MenuHandler_Badges"][1])
        self.assertIn("RequestBadges(client, parts[2], false)", commands["MenuHandler_Group"][1])

    def test_stats_has_the_players_favourites(self):
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn("AddFavourites(menu, 0, result)", commands["ShowSectionedMenu"][1])
        self.assertIn("AddFavourites(null, client, result, true)", commands["OnEntity"][1])
        self.assertIn("PS_MENU_ENTITY", commands["MenuHandler_Stats"][1])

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
        for request, get_type in (("RequestAwards", "awards"),
                                  ("RequestPeriod", "period"), ("RequestSession", "session")):
            with self.subTest(request=request):
                self.assertIn(f'get.SetString("type", "{get_type}")', commands[request][1])
                self.assertIn("AddViewer(get, client)", commands[request][1])
        # !session is the visit and !periods is the period: two questions, two requests (#209). !session used
        # to be !periods with a player in it, which answered with the map and its awards on top.
        self.assertIn('RequestSession(client, id, name, true, section)', commands["Command_Session"][1])
        self.assertNotIn("period", commands["RequestSession"][1])
        self.assertIn('RequestPeriod(client, "", "", "")', commands["Command_Periods"][1])
        # every command that takes an optional player resolves it the same way
        self.assertIn("TargetId(client, args, id, sizeof(id), name, sizeof(name)", commands["Command_Awards"][1])
        # !stats, !rank, !points and !session take a player, a category, or both
        for command in ("Command_Stats", "Command_Session"):
            with self.subTest(command=command):
                self.assertIn("PlayerAndSection(client, args, target, section, sizeof(section)",
                              commands[command][1])

    def test_rank_and_points_are_stats_and_getsession_reads_somebody_elses_visit(self):
        """
        !rank and !points open the !stats menu, whose "Player info" category says their rank and their badge;
        !session is in the same categories, and !getsession reads another player's visit (their privacy is the
        daemon's: a hidden profile is refused, a hidden rank has no place).
        """
        source = read(SCRIPTING / "pulsestats_commands.sp")
        commands = functions(source)
        for command in ("sm_rank", "sm_psrank", "sm_points", "sm_pspoints"):
            with self.subTest(command=command):
                self.assertIn(f'RegConsoleCmd("{command}", Command_Stats', source)
        self.assertIn('RegConsoleCmd("sm_getsession", Command_GetSession', source)
        self.assertIn("RequestSession(client, id, name, true, section)", commands["Command_GetSession"][1])
        self.assertNotIn("RequestRank", source)
        self.assertIn("AddPlayerInfoLines(menu, result)", commands["ShowSectionedMenu"][1])
        self.assertIn("PS_INFO_SECTION", commands["ShowSectionedMenu"][1])
        session = commands["ShowSessionMenu"][1]
        self.assertIn('result.GetObject("sections")', session)
        self.assertIn("AddSessionChanges(menu, changes, keys)", session)
        self.assertIn("RequestSession(client, parts[1], \"\", false, parts[2])", commands["MenuHandler_Session"][1])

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

    def test_another_open_period_is_about_the_same_player(self):
        """It was always about the one reading: "today" of somebody else's period menu showed your own gains."""
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        menu = commands["ShowPeriodMenu"][1]
        self.assertIn('result.GetString("target_name", target, sizeof(target))', menu)
        self.assertIn(r'FormatEx(item, sizeof(item), "%s\t%s", other, target)', menu)
        handler = commands["MenuHandler_Period"][1]
        self.assertIn('RequestPeriod(client, parts[0], parts[1], "", false)', handler)
        self.assertNotIn("PulseStats_GetClientId", handler)

    def test_a_menu_step_has_a_cooldown_of_its_own(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('"sm_pulsestats_commands_menu_cooldown"', source)
        _, can_run = functions(source)["CanRun"]
        self.assertIn("g_fNextMenuStep[client] = now + g_cvMenuCooldown.FloatValue;", can_run)
        # nothing skips it: the only way past is not being a player (the console)
        self.assertNotIn("&& enforceCooldown", can_run)

    def test_a_privacy_choice_waits_like_every_other_menu_step(self):
        """Each choice is a request and a write in the daemon; one refused shows the menu again as it was."""
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        handler = commands["MenuHandler_Privacy"][1]
        refused = handler.index("if (!CanRun(client, false))")
        self.assertLess(refused, handler.index("ShowPrivacyMenu("))
        self.assertLess(handler.index("ShowPrivacyMenu("), handler.index("PushPlayerSettings("))
        # the first line of the menu holds the rank turned over and the profile as it is: read back the same way
        self.assertIn(r'FormatEx(info, sizeof(info), "%d\t%d", !hideRank, hideProfile);', commands["ShowPrivacyMenu"][1])
        self.assertIn("ShowPrivacyMenu(client, StringToInt(values[0]) == 0, StringToInt(values[1]) != 0);", handler)

    def test_a_quoted_name_can_be_followed_by_a_category(self):
        """!stats "Bob Smith" weapons: the closing quote of the name was left in front of the category."""
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        for name in ("PlayerAndSection", "Command_GetSession"):
            with self.subTest(function=name):
                self.assertIn("SplitFirstArg(", commands[name][1])
                self.assertNotIn("StrContains(", commands[name][1])
        split = commands["SplitFirstArg"][1]
        # the line is cut as it was typed: without its quotes, "Bob Smith" is two arguments
        self.assertLess(split.index("BreakString(line, first, firstLength)"), split.index("StripQuotes(rest)"))
        self.assertNotIn("StripQuotes(line)", split)

    def test_a_reply_goes_to_a_player_in_game_only(self):
        """PrintToChat throws for a client who is loading: the rest of the callback, its JSON to free included, did not run."""
        commands = functions(read(SCRIPTING / "pulsestats_commands.sp"))
        self.assertIn("client > 0 && IsClientInGame(client) ? client : -1", commands["ReadReplyTarget"][1])

    def test_default_top_omits_stat_key_so_server_main_player_stat_is_used(self):
        source = read(SCRIPTING / "pulsestats_commands.sp")
        self.assertIn('if (stat[0] != \'\\0\')\n\t\tget.SetString("stat_key", stat);', source)
        self.assertIn('RequestLeaderboard(client, "player", stat)', source)


if __name__ == "__main__":
    unittest.main()
