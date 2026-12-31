/**
 * PulseStats (Core)
 *
 * Connects the game server to the PulseStats daemon and gives game plugins a small API (include/pulsestats.inc).
 *
 * Wire format (both directions): 4 bytes big-endian length + a UTF-8 JSON object.
 *   1. handshake: {"token": "...", "version": 1}  ->  {"success": true, "id": 1, "last_seq": 41, "heartbeat": 40.0, ...}
 *   2. requests:  {"request_id": 7, "method": "push", "push": {...}}  ->  {"request_id": 7, "success": true, "data": {...}}
 *   3. from the daemon on its own: {"method": "notify", "success": true, "notify": {"event": "award_given", "notifications": [...]}}
 *      the notifications of an event the daemon fired itself (period_end, award_given, player_connect...), given to
 *      the game plugins through PulseStats_OnNotify.
 *   4. also from the daemon on its own: {"method": "counting", "success": true, "counting": {...}} - MinPlayers and
 *      whether the stats are being counted right now (#254). It comes in the handshake and again whenever it
 *      changes; PulseStats_AreStatsCounted() is what a game plugin reads it with, so it can stop building and
 *      sending the events the daemon would drop while the server is (nearly) empty.
 *
 * What the core does for every game:
 *   - authenticates, sends a ping every `heartbeat` seconds, reconnects after sm_pulsestats_reconnect_delay seconds;
 *   - pushes player connect / disconnect / state (active, afk, spec), their clan (cl_clanid), max_players and the server's hostname (the map is a game plugin's
 *     "current_map" info, see PulseStats_PushCurrentMap in pulsestats_game.inc). A session begins at the game's
 *     own `player_connect` and ends at its `player_disconnect`, so it covers the whole time somebody was on the
 *     server, the map download and the load included;
 *   - numbers events (seq), sends them in batches - one at a time: the next push waits for the reply to the last
 *     one - and after a reconnection sends again the ones above the daemon's last_seq. The queue keeps the most
 *     recent events while the daemon is unreachable;
 *   - drops the connection and reconnects when the daemon stops answering: no handshake reply within
 *     PS_HANDSHAKE_TIMEOUT, or a request left unanswered for PS_REPLY_TIMEOUT;
 *   - calls the callback of an event (PulseStats_PushEvent) with its result: a push carries many events under one
 *     request id, so the core keeps the seq and callback of each event of a push, and the daemon's reply has one
 *     report per event that asked for one (`reports`, matched by seq);
 *   - names every client by the id the daemon knows them by (PulseStats_GetClientIdentity): a human Steam has not
 *     validated PS_UNVALIDATED_WAIT seconds after joining is asked about (`unvalidated` push, #737), and the
 *     daemon's UnvalidatedPlayers answers with the id their events go by, or none.
 *   - holds the queue for sm_pulsestats_start_hold seconds at a server start, and drops what it holds if the startup
 *     map ends within them (#736, see "The start hold").
 *
 * Needs the socket extension (https://github.com/srcdslab/sm-ext-socket) and sm-json to compile
 * (https://github.com/clugg/sm-json).
 */

#pragma semicolon 1
#pragma newdecls required
#pragma dynamic 1048576     // cells (4 MB): event batches and the pack bundle are built on the heap

#include <sourcemod>
#include <sdktools>
#include <socket>
#include <json>

#define PULSESTATS_CORE             // pulsestats.inc: the core provides the library, it does not depend on it
#include <pulsestats>

#define PS_PROTOCOL_VERSION   1
#define PS_HEADER_SIZE        4
#define PS_RECEIVE_BUFFER     1000001     // the daemon's MAX_PACKET_SIZE (1,000,000 bytes), + 1 for the NUL
// The largest frame the core hands to another plugin (a reply, a notify, an event's report). Call_PushString copies
// it onto THAT plugin's heap, which then decodes it: pulsestats_game.inc and pulsestats_commands.sp give theirs
// 131072 cells (512 KB), half of it for the copy. A larger one is refused here with an error, not on that heap.
#define PS_FORWARD_MAX        262144
#define PS_EVENT_NAME         64
#define PS_HOSTNAME_SIZE      256
#define PS_EVENT_DATA         768
#define PS_STAT_KEY_SIZE      130         // "entity_type.stat_key"
// the daemon accepts up to 1000 events in one push. 100 keeps a reply small: on css_ze every player_hurt line has a
// notification, so its report (about 600 bytes with its changes) is in the reply, and 500 of them came to 300 KB
#define PS_EVENTS_PER_PUSH    100
#define PS_ID_SIZE            32
#define PS_STATE_SIZE         8
#define PS_CLAN_SETTLE        3.0         // seconds without a change before a client's clan is pushed (CheckClan)
#define PS_CLAN_SIZE          16          // cl_clanid: a Steam group's 32-bit account id, as text
#define PS_CLAN_TAG_SIZE      48          // the tag the game says the group has (ClanTagChanged), UTF-8
#define PS_CLAN_NAME_SIZE     192         // ...and the group's name
#define PS_AUTH_RETRY_DELAY   60.0        // a refused token: retry slowly (the daemon blocks an IP after 5 failures/minute)
// A daemon that keeps the TCP connection but stops answering (its event loop blocked, a firewall that drops the
// flow without a reset) is noticed by nothing else: keepalive does not fire while data is sent, and TCP gives up
// after about 15 minutes. These are generous on purpose: a reconnection replays the queue and resumes every session.
#define PS_HANDSHAKE_TIMEOUT  30.0        // seconds from Connect() to the handshake's reply (the daemon waits 10 s for the token)
#define PS_REPLY_TIMEOUT      60.0        // seconds the daemon may take to answer the oldest request it was sent
// The ranking pause of an event (#753): the item the core queues when it starts or ends, among the events it splits.
// Reserved: a game plugin cannot push an event of that name.
#define PS_PAUSE_EVENT        "ranking_pause"
#define PS_PAUSE_CHECK        15.0        // seconds between two looks at the pause's reminder, time limit and map grace
// #737: how long a human may wait for Steam before the daemon is asked about them (Timer_PlayerStates, every 5 s,
// once they are in game). Measured on a busy server over a week: half of the validations come within 1 s of the
// `connected` line and 99% within 2 s; the few late ones 13 to 87 s after the player entered the game, which the
// switch below handles (ApplyValidation).
#define PS_UNVALIDATED_WAIT   10.0
// #737: a question the daemon could not answer (refused past its rate limit, or a database error) is asked again
// this many seconds later, at most PS_UNVALIDATED_TRIES times per client and connection
#define PS_UNVALIDATED_RETRY  30.0
#define PS_UNVALIDATED_TRIES  3

enum struct QueuedEvent
{
	int seq;                              // 0 until the event is sent for the first time
	int time;                             // unix seconds
	int callback;                         // 0, or its key in g_smEventCallbacks (gone once the callback was called)
	bool paused;                          // queued while the ranking was paused (#753): the daemon counts nothing of it
	int pauseItem;                        // the pause's own item: PS_PAUSE_STARTS or PS_PAUSE_ENDS, 0 for any event
	bool warmup;                          // queued during the warmup (#384), which only the plugin knows: so a pack can say it
	bool readsChanges;                    // a plugin's own callback gets its report: only then are `changes` asked for (#1047)
	char name[PS_EVENT_NAME];
	char data[PS_EVENT_DATA];
}

enum struct ClientInfo
{
	bool announced;                       // the daemon has a session for this client (push player connect was sent)
	bool counted;                         // the daemon was told about this visit once: announcing it again resumes it
	bool connected;                       // player_connect fired for them and player_disconnect has not
	char id[PS_ID_SIZE];                  // SteamID64 or BOT_<name>
	int userid;                           // the userid the session was announced with: player_disconnect's key
	char name[MAX_NAME_LENGTH];           // the name player_connect carried: a client who is still loading has none
	char state[PS_STATE_SIZE];            // the last state pushed: active / afk / spec
	int identity;                         // #737: how the daemon knows them, a PulseStatsIdentity (None: no id yet)
	bool unvalidatedAsked;                // #737: the daemon was asked about them on this connection (asked once)
	float connectedAt;                    // GetEngineTime() of their player_connect (PS_UNVALIDATED_WAIT)
	float nextAskAt;                      // #737: GetEngineTime() before which they are not asked about again
	int askTries;                         // #737: questions about them on this connection (PS_UNVALIDATED_TRIES)
	bool taking;                          // #737: the offered id is sent to be taken, the daemon has not said yes yet
	char clanId[PS_CLAN_SIZE];            // the last cl_clanid pushed (#304): the Steam group they wear the tag of
	char clanTag[PS_CLAN_TAG_SIZE];       // what the game says that group is called: the clan's name while Steam
	char clanName[PS_CLAN_NAME_SIZE];     // does not answer (ClanTagChanged)
	char sentClanTag[PS_CLAN_TAG_SIZE];   // and the two as they were pushed
	char sentClanName[PS_CLAN_NAME_SIZE];
	float clanChanged;                    // GetEngineTime() of the last change of these not pushed yet, 0 = none
	bool alive;                           // the last alive flag pushed (#181): IsPlayerAlive a frame after a spawn
	// GetEngineTime() of the last input. ENGINE time, not game time: GetGameTime() restarts at 0 on every map
	// change, so for everybody carried over to the next map `now - lastActive` was hugely negative and nobody
	// could ever be AFK again until their next button press.
	float lastActive;
	int lastButtons;
	float lastYaw;
	float lastPitch;
}

public Plugin myinfo =
{
	name        = "PulseStats (Core)",
	author      = "Dolly",
	description = "Connects the server to the PulseStats daemon",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

ConVar g_cvHost;
ConVar g_cvPort;
ConVar g_cvToken;
ConVar g_cvReconnectDelay;
ConVar g_cvQueueSize;
ConVar g_cvAfkTime;
ConVar g_cvWarmupMode;
ConVar g_cvPaused;
ConVar g_cvPauseMapGrace;
ConVar g_cvPauseTimeout;
ConVar g_cvPauseReminder;
ConVar g_cvStartHold;
ConVar g_cvCoreRan;

GlobalForward g_fwdOnStart;
GlobalForward g_fwdOnStop;
GlobalForward g_fwdOnNotify;
GlobalForward g_fwdOnClientState;
GlobalForward g_fwdOnClientAlive;
GlobalForward g_fwdOnCounting;
GlobalForward g_fwdOnWarmup;
GlobalForward g_fwdOnRankingPause;

Socket g_Socket = null;
bool g_bConnected;                        // TCP connected
bool g_bReady;                            // the daemon accepted the token
bool g_bAuthRefused;
int g_iServerId = -1;
float g_fHeartbeat = 40.0;
char g_szServerMainPlayerStat[64];

// ---- MinPlayers, as the daemon reports it (#254) -------------------------------------------------
// The daemon's answer and not a count of our own: what counts as a player there is IncludeBotsPlayers and the
// sessions it actually has, so GetClientCount() and this disagree on a server full of bots - and our guess is
// the one that would silently drop real events. True until it says otherwise: a daemon that never mentions it
// (an older one) counts everything, which is what every server did before this.
bool g_bStatsCounted = true;
int g_iMinPlayers;
int g_iCountedPlayers;
bool g_bBotsAsPlayers;
bool g_bBotsWhenInvolved;
// who MinPlayers counts: only those playing (not AFK, not spectating), and the bots or not
bool g_bMinPlayersActive = true;
bool g_bMinPlayersBots;
// the events the daemon counts however empty the server is (`ignore_min_players`: boss_start, boss_dead): a
// plugin holding back its point events keeps sending these, and asks here instead of hard-coding the list
StringMap g_smCountsWhenEmpty;
int g_iHeldEvents;                        // what PulseStats_ShouldPushPoints held back, for the status command
// the events a rule of which has a notification (`notify_events` of the counting state): the only ones whose push
// reply has a report to show. null while the daemon has not said, and with an older daemon, which never does:
// then every event may have one, as before.
StringMap g_smNotifyEvents;

// ---- Warmup (#384) ------------------------------------------------------------------------------
// sm_pulsestats_warmup_mode: -1 none, 0 the first round of a map, N > 0 the first N seconds of a map. While it
// lasts PulseStats_ShouldPushPoints holds the point events back, exactly as below MinPlayers.
bool g_bMapStarted;                       // a map started and its configs have not been executed yet
bool g_bWarmup;
bool g_bWarmupRoundEnded;                 // mode 0: the first round ended, the warmup ends at the next round_start
bool g_bLateLoad;                         // OnMapStart of a late load is not the start of a map
int g_iSlotsSent;                         // the max_players the daemon was last told (CheckServerInfo)
char g_sHostnameSent[PS_HOSTNAME_SIZE];   // ...and the hostname
int g_iSpectatorTeam = -1;                // the game's spectator team, found once per map (IsSpectating)
Handle g_hWarmupTimer = null;

// ---- The ranking pause of an event (#753) -------------------------------------------------------
// sm_pulsestats_paused, the command and the natives all set this one state (the last writer wins). Every event
// queued while it is on is flagged `paused`, and its start and end are items of the queue: the daemon counts what
// was queued before the pause and nothing queued during it, however late or often the queue is sent.
bool g_bPaused;
int g_iPausedSince;                       // GetTime() the pause began, 0 when there is none
int g_iPauseRenewed;                      // GetTime() of the last pause or renewal (sm_pulsestats_pause_map_grace)
int g_iMapStartedAt;                      // GetTime() the current map started
int g_iLastPauseReminder;                 // GetTime() of the last reminder to the admins
bool g_bDaemonPauses;                     // the daemon's handshake said it knows the pause: an older one would count it
// #737: the daemon's UnvalidatedPlayers (its `counting`), -1 when it does not say: an older daemon, which would take
// an unvalidated id for a player, so nobody is asked about
int g_iUnvalidatedMode = -1;

// ---- The start hold (#736) ----------------------------------------------------------------------
// A server starts on its startup map, and a plugin often changes the map a second later: sent, that map made a map
// period of 0 s with nobody in it, one more `played` and a round under it. At a server start nothing of the queue
// is sent for sm_pulsestats_start_hold seconds. If the startup map ends within them, everything queued until the next
// map loads is dropped, never sent; otherwise it all goes as it was queued, with its own times and order.
bool g_bStartHold;                        // a server start, and the hold is not over: SendQueuedEvents sends nothing
bool g_bStartHoldLeft;                    // ...and the startup map ended within it: dropped when the next map loads
bool g_bStartHoldTimed;                   // the cfg was read: sm_pulsestats_start_hold is the owner's, not its default
float g_fStartHoldSince;                  // GetEngineTime() the startup map started
Handle g_hReconnectTimer = null;
Handle g_hPingTimer = null;

char g_sReceive[PS_RECEIVE_BUFFER];       // the payload of the frame being received
int g_iReceived;                          // its bytes so far
int g_iHeaderBytes;                       // bytes of its 4-byte header read so far
int g_iFrameLength;                       // its length, once the header is complete

float g_fConnectStarted;                  // GetEngineTime() of Connect(): the handshake timeout counts from it
int g_iAwaitedReplies;                    // requests sent on this connection whose reply has not come back
float g_fWaitingSince;                    // GetEngineTime() since which the daemon owes a reply (see NoteRequestSent)
int g_iPushInFlight;                      // request id of the event push waiting for its reply, 0 = none
int g_iPushedEvents;                      // how many events that push carries
int g_iLastAnswered;                      // request id of the last reply: the daemon answers in order (NoteRefusedFrame)
int g_iOneByOne;                          // events to send one per push, after a push the daemon could not read

int g_iLastRequestId;
StringMap g_smCallbacks;                  // request id -> DataPack (plugin, function, data)

StringMap g_smEventCallbacks;             // event callback id -> DataPack (plugin, function, data, name)
StringMap g_smEventPushes;                // request id of an event push -> ArrayList of {seq, callback id}
int g_iLastEventCallback;

ArrayList g_alEvents;                     // QueuedEvent, oldest first
// the blocks of a QueuedEvent read one cell at a time (ArrayList.Get), without copying the whole entry
#define PS_EVENT_SEQ_BLOCK       0
#define PS_EVENT_CALLBACK_BLOCK  2
#define PS_EVENT_TIME_BLOCK      1
#define PS_EVENT_PAUSED_BLOCK    3
#define PS_EVENT_PAUSE_ITEM_BLOCK 4
#define PS_PAUSE_STARTS          1
#define PS_PAUSE_ENDS            2
// the pause the first event of the queue is in (#753): the time of the last pause item that left the front of the
// queue - sent and stored, or dropped - when it started one, 0 when it ended one. paused_since of the handshake.
int g_iHeadPauseSince;
int g_iSentEvents;                        // the first g_iSentEvents entries were sent on this connection
int g_iNextSeq = 1;
bool g_bQueueFullWarned;

ClientInfo g_Clients[MAXPLAYERS + 1];

// ==================================================================================================
// Plugin
// ==================================================================================================
public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	g_bLateLoad = late;
	CreateNative("RequestManager.Register", Native_Register);
	CreateNative("RequestManager.Push", Native_Push);
	CreateNative("RequestManager.Get", Native_Get);
	CreateNative("RequestManager.Trigger", Native_Trigger);
	CreateNative("RequestManager.Edit", Native_Edit);
	CreateNative("RequestManager.Ping", Native_Ping);
	CreateNative("PulseStats_PushEvent", Native_PushEvent);
	CreateNative("PulseStats_IsReady", Native_IsReady);
	CreateNative("PulseStats_GetServerId", Native_GetServerId);
	CreateNative("PulseStats_GetServerMainPlayerStat", Native_GetMainPlayerStat);
	CreateNative("PulseStats_AreStatsCounted", Native_AreStatsCounted);
	CreateNative("PulseStats_GetMinPlayers", Native_GetMinPlayers);
	CreateNative("PulseStats_GetCountedPlayers", Native_GetCountedPlayers);
	CreateNative("PulseStats_BotsCountAsPlayers", Native_BotsCountAsPlayers);
	CreateNative("PulseStats_BotsCountWhenInvolved", Native_BotsCountWhenInvolved);
	CreateNative("PulseStats_EventCountsWhenEmpty", Native_EventCountsWhenEmpty);
	CreateNative("PulseStats_EventHasNotifications", Native_EventHasNotifications);
	CreateNative("PulseStats_NoteHeldEvent", Native_NoteHeldEvent);
	CreateNative("PulseStats_IsWarmup", Native_IsWarmup);
	CreateNative("PulseStats_IsRankingPaused", Native_IsRankingPaused);
	CreateNative("PulseStats_SetRankingPaused", Native_SetRankingPaused);
	CreateNative("PulseStats_GetRankingPausedSince", Native_GetRankingPausedSince);
	CreateNative("PulseStats_GetClientState", Native_GetClientState);
	CreateNative("PulseStats_IsClientAfk", Native_IsClientAfk);
	CreateNative("PulseStats_GetClientIdleTime", Native_GetClientIdleTime);
	CreateNative("PulseStats_MarkClientActive", Native_MarkClientActive);
	CreateNative("PulseStats_GetClientIdentity", Native_GetClientIdentity);
	CreateNative("PulseStatsEvent.PulseStatsEvent", Native_EventBuilder_New);
	CreateNative("PulseStatsEvent.SetString", Native_EventBuilder_SetString);
	CreateNative("PulseStatsEvent.SetInt", Native_EventBuilder_SetInt);
	CreateNative("PulseStatsEvent.SetFloat", Native_EventBuilder_SetFloat);
	CreateNative("PulseStatsEvent.SetBool", Native_EventBuilder_SetBool);
	CreateNative("PulseStatsEvent.SetClient", Native_EventBuilder_SetClient);
	CreateNative("PulseStatsEvent.Send", Native_EventBuilder_Send);
	CreateNative("PulseStatsEvent.Cancel", Native_EventBuilder_Cancel);
	CreateNative("PulseStatsJson.PulseStatsJson", Native_Json_New);
	CreateNative("PulseStatsJson.Parse", Native_Json_Parse);
	CreateNative("PulseStatsJson.Close", Native_Json_Close);
	CreateNative("PulseStatsJson.Length.get", Native_Json_Length);
	CreateNative("PulseStatsJson.IsArray.get", Native_Json_IsArray);
	CreateNative("PulseStatsJson.GetKey", Native_Json_GetKey);
	CreateNative("PulseStatsJson.HasKey", Native_Json_HasKey);
	CreateNative("PulseStatsJson.GetType", Native_Json_GetType);
	CreateNative("PulseStatsJson.GetString", Native_Json_GetString);
	CreateNative("PulseStatsJson.GetInt", Native_Json_GetInt);
	CreateNative("PulseStatsJson.GetInt64", Native_Json_GetInt64);
	CreateNative("PulseStatsJson.GetFloat", Native_Json_GetFloat);
	CreateNative("PulseStatsJson.GetBool", Native_Json_GetBool);
	CreateNative("PulseStatsJson.GetObject", Native_Json_GetObject);
	CreateNative("PulseStatsJson.SetString", Native_Json_SetString);
	CreateNative("PulseStatsJson.SetInt", Native_Json_SetInt);
	CreateNative("PulseStatsJson.SetFloat", Native_Json_SetFloat);
	CreateNative("PulseStatsJson.SetBool", Native_Json_SetBool);
	CreateNative("PulseStatsJson.SetClient", Native_Json_SetClient);
	CreateNative("PulseStatsJson.SetObject", Native_Json_SetObject);
	CreateNative("PulseStatsJson.EncodeSize", Native_Json_EncodeSize);
	CreateNative("PulseStatsJson.Encode", Native_Json_Encode);
	CreateNative("PulseStatsJsonArray.PulseStatsJsonArray", Native_JsonArray_New);
	CreateNative("PulseStatsJsonArray.GetType", Native_JsonArray_GetType);
	CreateNative("PulseStatsJsonArray.GetString", Native_JsonArray_GetString);
	CreateNative("PulseStatsJsonArray.GetInt", Native_JsonArray_GetInt);
	CreateNative("PulseStatsJsonArray.GetInt64", Native_JsonArray_GetInt64);
	CreateNative("PulseStatsJsonArray.GetFloat", Native_JsonArray_GetFloat);
	CreateNative("PulseStatsJsonArray.GetBool", Native_JsonArray_GetBool);
	CreateNative("PulseStatsJsonArray.GetObject", Native_JsonArray_GetObject);
	CreateNative("PulseStatsJsonArray.PushString", Native_JsonArray_PushString);
	CreateNative("PulseStatsJsonArray.PushInt", Native_JsonArray_PushInt);
	CreateNative("PulseStatsJsonArray.PushFloat", Native_JsonArray_PushFloat);
	CreateNative("PulseStatsJsonArray.PushBool", Native_JsonArray_PushBool);
	CreateNative("PulseStatsJsonArray.PushObject", Native_JsonArray_PushObject);

	g_fwdOnStart = new GlobalForward("PulseStats_OnStart", ET_Ignore, Param_Cell);
	g_fwdOnStop = new GlobalForward("PulseStats_OnStop", ET_Ignore);
	g_fwdOnNotify = new GlobalForward("PulseStats_OnNotify", ET_Ignore, Param_String, Param_String);
	g_fwdOnClientState = new GlobalForward("PulseStats_OnClientStateChanged", ET_Ignore,
	                                       Param_Cell, Param_String, Param_String);
	g_fwdOnClientAlive = new GlobalForward("PulseStats_OnClientAliveChanged", ET_Ignore,
	                                       Param_Cell, Param_Cell);
	g_fwdOnCounting = new GlobalForward("PulseStats_OnCountingChanged", ET_Ignore,
	                                    Param_Cell, Param_Cell, Param_Cell);
	g_fwdOnWarmup = new GlobalForward("PulseStats_OnWarmupChanged", ET_Ignore, Param_Cell);
	g_fwdOnRankingPause = new GlobalForward("PulseStats_OnRankingPauseChanged", ET_Ignore, Param_Cell);

	RegPluginLibrary("pulsestats");
	return APLRes_Success;
}

public void OnPluginStart()
{
	g_cvHost = CreateConVar("sm_pulsestats_host", "127.0.0.1", "Address of the PulseStats daemon.", FCVAR_PROTECTED);
	g_cvPort = CreateConVar("sm_pulsestats_port", "27132", "TCP port of the PulseStats daemon.", FCVAR_PROTECTED, true, 1.0, true, 65535.0);
	g_cvToken = CreateConVar("sm_pulsestats_token", "", "This server's secret token (its SHA-256 is pulsestats_servers.token_hash).", FCVAR_PROTECTED);
	g_cvReconnectDelay = CreateConVar("sm_pulsestats_reconnect_delay", "10", "Seconds before connecting again after the connection was lost.", _, true, 1.0);
	g_cvQueueSize = CreateConVar("sm_pulsestats_queue_size", "5000", "Events kept to be sent again after a reconnection.", _, true, 100.0, true, 100000.0);
	g_cvAfkTime = CreateConVar("sm_pulsestats_afk_time", "120", "Seconds without input before a player counts as AFK (0 = never).", _, true, 0.0);
	// read by the game plugins (PulseStats_IsTeamKill, pulsestats_game.inc): one setting for all of them
	CreateConVar("sm_pulsestats_teamkills", "1", "A kill of a teammate is a team kill (team_kill: a penalty, no kill rewards). 0 = every kill is a kill, for a mode that puts everybody on one team.", _, true, 0.0, true, 1.0);
	g_cvWarmupMode = CreateConVar("sm_pulsestats_warmup_mode", "0", "Warmup at the start of a map, when no points are counted: -1 = none, 0 = the first round (CS:S, CS:GO, TF2 and DoD:S, none in the other games), N = the first N seconds.", _, true, -1.0);
	g_cvWarmupMode.AddChangeHook(OnWarmupModeChanged);
	// The ranking pause of an event (#753). FCVAR_DONTRECORD: never written to the auto-generated cfg, so the cfg
	// run at every map start cannot end a pause that spans several maps. A server restart does.
	g_cvPaused = CreateConVar("sm_pulsestats_paused", "0", "1 = the ranking is paused (an event): nothing played counts for points, ranks, playtime or awards. Survives a map change, not a server restart.", FCVAR_DONTRECORD, true, 0.0, true, 1.0);
	g_cvPaused.AddChangeHook(OnPausedChanged);
	g_cvPauseMapGrace = CreateConVar("sm_pulsestats_pause_map_grace", "0", "Minutes. N > 0: a pause carried into a new map ends N minutes after that map started, unless it was renewed on it (sm_pulsestats_pause 1, PulseStats_SetRankingPaused). 0 = a pause lasts across maps until it is resumed.", _, true, 0.0);
	g_cvPauseTimeout = CreateConVar("sm_pulsestats_pause_timeout", "0", "Minutes. N > 0: any pause ends by itself N minutes after it began, renewed or not. 0 = never.", _, true, 0.0);
	g_cvPauseReminder = CreateConVar("sm_pulsestats_pause_reminder", "10", "Minutes between two chat reminders to the admins who may use sm_pulsestats_pause, while the ranking is paused. 0 = none.", _, true, 0.0);
	g_cvStartHold = CreateConVar("sm_pulsestats_start_hold", "10", "Seconds. At a server start the events of the startup map are held that long: if the map changes within them (a plugin that changes it at once), nothing of that map is recorded. 0 = off, everything is sent at once.", _, true, 0.0, true, 60.0);
	g_cvStartHold.AddChangeHook(OnStartHoldChanged);
	// #736: "this server process has run the core already". SourceMod keeps a plugin's convar registered after the
	// plugin is unloaded, until the process ends, so a reload - or a new .smx loaded at a map change - finds it at 1,
	// and a restart at 0. FCVAR_DONTRECORD: never written to the auto-generated cfg.
	g_cvCoreRan = CreateConVar("sm_pulsestats_core_ran", "0", "Set to 1 by pulsestats_core once it has run in this server process: a reload or a map change then never starts the start hold. Not a setting.", FCVAR_DONTRECORD);
	AutoExecConfig(true, "pulsestats_core");

	RegAdminCmd("sm_pulsestats_status", Command_Status, ADMFLAG_RCON, "Show the connection to the PulseStats daemon.");
	RegAdminCmd("sm_pulsestats_reconnect", Command_Reconnect, ADMFLAG_RCON, "Connect to the PulseStats daemon again (after changing a cvar).");
	RegAdminCmd("sm_pulsestats_pause", Command_Pause, ADMFLAG_CONVARS, "sm_pulsestats_pause [1|0] - pause (or renew the pause of) the ranking for an event, or resume it. No argument: show it.");

	g_smCallbacks = new StringMap();
	g_smEventCallbacks = new StringMap();
	g_smEventPushes = new StringMap();
	g_smCountsWhenEmpty = new StringMap();
	g_alEvents = new ArrayList(sizeof(QueuedEvent));

	// the two ends of a session, the game's own events rather than a SourceMod forward (see Event_PlayerConnect).
	// player_disconnect is hooked Pre so the client still has an index to look their id up by.
	HookEvent("player_connect", Event_PlayerConnect, EventHookMode_Post);
	HookEvent("player_disconnect", Event_PlayerDisconnect, EventHookMode_Pre);
	// alive or not (#181). A spawn is read a frame later, because IsPlayerAlive is still false while the
	// event runs; a death is pushed as it fires, then checked a frame later.
	HookEvent("player_spawn", Event_PlayerSpawn, EventHookMode_Post);
	HookEvent("player_death", Event_PlayerDeathAlive, EventHookMode_Post);
	// the end of a first-round warmup (#384), in the games that have one (HasFirstRoundWarmup)
	HookEventEx("round_end", Event_RoundEndWarmup, EventHookMode_PostNoCopy);
	HookEventEx("round_start", Event_RoundStartWarmup, EventHookMode_PostNoCopy);
	// Team Fortress 2 and Day of Defeat: Source have their own. The restart is the end of "waiting for players",
	// a round nobody wins: it is the warmup of these games, whose first real round can last the whole map
	HookEventEx("teamplay_round_win", Event_RoundEndWarmup, EventHookMode_PostNoCopy);
	HookEventEx("teamplay_restart_round", Event_RoundEndWarmup, EventHookMode_PostNoCopy);
	HookEventEx("teamplay_round_start", Event_RoundStartWarmup, EventHookMode_PostNoCopy);
	HookEventEx("dod_round_win", Event_RoundEndWarmup, EventHookMode_PostNoCopy);
	HookEventEx("dod_restart_round", Event_RoundEndWarmup, EventHookMode_PostNoCopy);
	HookEventEx("dod_round_start", Event_RoundStartWarmup, EventHookMode_PostNoCopy);

	CreateTimer(0.25, Timer_SendEvents, _, TIMER_REPEAT);
	CreateTimer(5.0, Timer_PlayerStates, _, TIMER_REPEAT);
	CreateTimer(PS_PAUSE_CHECK, Timer_RankingPause, _, TIMER_REPEAT);

	// a reload of the core in the middle of a pause: the cvar kept it, and the daemon heard of it (no new marker).
	// Its start is lost with the old instance, so the time limit and the reminders count from here.
	g_iMapStartedAt = GetTime();
	if (g_cvPaused.BoolValue)
	{
		g_bPaused = true;
		g_iPausedSince = g_iPauseRenewed = g_iLastPauseReminder = g_iHeadPauseSince = GetTime();
	}

	// #736: a server start, and only that: not a late load (a reload in the middle of a map), and the first time the
	// core runs in this process. SourceMod also loads a new or updated .smx at a map change with late = false; its map
	// history has the map that ended then, but a negative sm_maphistory_size keeps the history empty for good, so the
	// convar is what says it. Except a first install picked up at a map change with such a history: nothing in this
	// process says that map is not the first, and it is held once. (GetEngineTime() counts from the process start,
	// but how long a server takes to reach its first map - plugins, map size, disk - has no bound to pick.)
	g_bStartHold = !g_bLateLoad && !g_cvCoreRan.BoolValue && GetMapHistorySize() == 0;
	g_cvCoreRan.SetBool(true);
	g_fStartHoldSince = GetEngineTime();

	for (int client = 1; client <= MaxClients; client++)     // late load: their player_connect is long gone
	{
		if (IsClientInGame(client) && IsClientAuthorized(client))
		{
			g_Clients[client].connected = true;
			// they joined before this plugin was (re)loaded, so the previous instance already counted the visit:
			// the push of the next handshake resumes it instead of counting a connection they never made
			g_Clients[client].counted = true;
			g_Clients[client].lastActive = GetEngineTime();
			AnnounceClient(client);
		}
		else if (IsClientInGame(client) && !IsFakeClient(client))
		{
			// #737: a human Steam has still not validated; they waited long enough already, asked at the next check
			g_Clients[client].connected = true;
			g_Clients[client].counted = true;
			g_Clients[client].lastActive = GetEngineTime();
			g_Clients[client].connectedAt = GetEngineTime() - PS_UNVALIDATED_WAIT;
		}
	}
}

public void OnPluginEnd()
{
	CloseConnection();
}

/**
 * #736: the map after a startup map left within the hold starts loading. Every plugin's OnMapEnd has run by now -
 * the map_end of the game plugin among them, whichever was called first - and no OnMapStart yet: the next map's
 * map_start is queued after the drop, whatever the order of the plugins.
 */
public void OnMapInit(const char[] mapName)
{
	if (g_bStartHoldLeft)
		DropStartHold();
}

public void OnMapStart()
{
	g_iSpectatorTeam = -1;
	g_iMapStartedAt = GetTime();                // sm_pulsestats_pause_map_grace counts from here
	if (g_bStartHoldLeft)                       // OnMapInit always comes first (SourceMod 1.12): a net, never used
		DropStartHold();
	else if (g_bStartHold)
		g_fStartHoldSince = GetEngineTime();    // the hold counts from the start of the startup map
	if (g_bReady)
		PushServerInfo();
	// the warmup starts in OnConfigsExecuted: after a server start the cfg has not been read yet here, and the
	// cvar still has its default. A late load, mid-map, starts none.
	g_bMapStarted = !g_bLateLoad;
	g_bLateLoad = false;
}

public void OnMapEnd()
{
	g_hWarmupTimer = null;                     // TIMER_FLAG_NO_MAPCHANGE: it is already gone
	SetWarmup(false);
	// #736: the startup map ends within the hold. What it queued, and what the other plugins queue as it ends, is
	// dropped once the next map starts loading (OnMapInit). A hold already over, whose timer has not run yet, is not.
	if (g_bStartHold && !g_bStartHoldLeft)
	{
		float hold = g_cvStartHold.FloatValue;
		if (hold > 0.0 && GetEngineTime() - g_fStartHoldSince < hold)
			g_bStartHoldLeft = true;
		else
			ReleaseStartHold();
	}
}

// ==================================================================================================
// Warmup (#384)
// ==================================================================================================
/**
 * Whether the first round of a map can be a warmup in this game: only where a round is known to end and another to
 * start after it. Everywhere else - no rounds (Half-Life 2: Deathmatch), one round for the whole map (a Left 4 Dead
 * chapter, a Nuclear Dawn match), a mod with round events of its own - it would hold the points back all map long.
 */
bool HasFirstRoundWarmup()
{
	switch (GetEngineVersion())
	{
		case Engine_CSS, Engine_CSGO, Engine_TF2, Engine_DODS:
			return true;
	}
	return false;
}

/** Begin the warmup sm_pulsestats_warmup_mode asks for: the start of a map, or the cvar changed during a warmup. */
void StartWarmup()
{
	delete g_hWarmupTimer;
	g_bWarmupRoundEnded = false;
	int mode = g_cvWarmupMode.IntValue;
	if (mode < 0 || (mode == 0 && !HasFirstRoundWarmup()))
	{
		SetWarmup(false);
		return;
	}
	if (mode > 0)
		g_hWarmupTimer = CreateTimer(float(mode), Timer_WarmupEnd, _, TIMER_FLAG_NO_MAPCHANGE);
	SetWarmup(true);
}

/** A warmup follows the mode it is under: one started as a first round would never end under another mode. */
public void OnWarmupModeChanged(ConVar convar, const char[] oldValue, const char[] newValue)
{
	if (g_bWarmup)
		StartWarmup();
}

public Action Timer_WarmupEnd(Handle timer)
{
	g_hWarmupTimer = null;
	SetWarmup(false);
	return Plugin_Stop;
}

/**
 * Mode 0: the warmup is the first round, so it ends at the round_start AFTER the first round_end - not at the
 * round_end itself, whose own point events (the round's winners) still belong to the warmup round.
 */
public void Event_RoundEndWarmup(Event event, const char[] name, bool dontBroadcast)
{
	if (g_bWarmup && g_hWarmupTimer == null)
		g_bWarmupRoundEnded = true;
}

public void Event_RoundStartWarmup(Event event, const char[] name, bool dontBroadcast)
{
	if (g_bWarmupRoundEnded)
	{
		g_bWarmupRoundEnded = false;
		SetWarmup(false);
	}
}

void SetWarmup(bool warmup)
{
	if (g_bWarmup == warmup)
		return;
	g_bWarmup = warmup;
	LogMessage("PulseStats warmup %s: point events are %s", warmup ? "started" : "over", warmup ? "held back" : "counted again");
	Call_StartForward(g_fwdOnWarmup);
	Call_PushCell(warmup);
	Call_Finish();
}

public void OnConfigsExecuted()
{
	if (g_bMapStarted)
	{
		g_bMapStarted = false;
		StartWarmup();
	}
	// #736: the hold's length is the cfg's from now on (0 ends it here, before anything could be sent)
	g_bStartHoldTimed = true;
	CheckStartHold();
	CheckServerInfo();                         // the cfg may have turned SourceTV on or off, or named the server
	if (g_Socket == null && g_hReconnectTimer == null)
		Connect();
}

public void OnNotifyPluginUnloaded(Handle plugin)
{
	// never call back into a plugin that is gone
	ForgetCallbacksOf(g_smCallbacks, plugin);
	ForgetCallbacksOf(g_smEventCallbacks, plugin);
	ForgetBuildersOf(plugin);
	ForgetJsonOf(plugin);
}

/** Delete the callbacks of `plugin` in `callbacks` (key -> DataPack whose first cell is the plugin). */
void ForgetCallbacksOf(StringMap callbacks, Handle plugin)
{
	StringMapSnapshot snapshot = callbacks.Snapshot();
	char key[16];
	for (int i = 0; i < snapshot.Length; i++)
	{
		snapshot.GetKey(i, key, sizeof(key));
		DataPack pack;
		if (!callbacks.GetValue(key, pack))
			continue;
		pack.Reset();
		if (view_as<Handle>(pack.ReadCell()) == plugin)
		{
			delete pack;
			callbacks.Remove(key);
		}
	}
	delete snapshot;
}

// ==================================================================================================
// Commands
// ==================================================================================================
public Action Command_Status(int client, int args)
{
	char host[128];
	g_cvHost.GetString(host, sizeof(host));
	ReplyToCommand(client, "[PulseStats] %s:%d - %s, server id %d, %d queued event(s), %d sent on this connection%s, %d pending request(s), %d event callback(s), %d reply(ies) awaited",
		host, g_cvPort.IntValue, g_bReady ? "ready" : (g_bConnected ? "authenticating" : "disconnected"),
		g_iServerId, g_alEvents.Length, g_iSentEvents, g_iPushInFlight != 0 ? " (a push waits for its reply)" : "",
		g_smCallbacks.Size, g_smEventCallbacks.Size, g_iAwaitedReplies);
	// MinPlayers (#254): why the point events are or are not going out right now
	ReplyToCommand(client, "[PulseStats] stats %s - %d/%d %s player(s)%s for MinPlayers, bots %s as players / %s when involved, %d event(s) held back",
		g_bStatsCounted ? "counting" : "NOT counting", g_iCountedPlayers, g_iMinPlayers,
		g_bMinPlayersActive ? "active" : "connected", g_bMinPlayersBots ? " (bots included)" : " (no bots)",
		g_bBotsAsPlayers ? "count" : "do not count", g_bBotsWhenInvolved ? "count" : "do not count", g_iHeldEvents);
	ReplyToCommand(client, "[PulseStats] warmup %s (sm_pulsestats_warmup_mode %d)", g_bWarmup ? "ON: point events held back" : "off",
		g_cvWarmupMode.IntValue);
	ReplyRankingPause(client);
	ReplyToCommand(client, "[PulseStats] unvalidated players: %s", g_iUnvalidatedMode < 0 ? "not asked about (the daemon does not say what to do with them)"
		: g_iUnvalidatedMode == 1 ? "1 (IP match)" : g_iUnvalidatedMode == 2 ? "2 (counted around)" : g_iUnvalidatedMode == 3 ? "3 (unvalidated id)" : "0 (ignored)");
	if (g_bStartHold)
		ReplyToCommand(client, "[PulseStats] start hold ON: %d event(s) of the startup map held, %.0f of %.0f s (sm_pulsestats_start_hold)%s",
			g_alEvents.Length, GetEngineTime() - g_fStartHoldSince, g_cvStartHold.FloatValue,
			g_bStartHoldLeft ? ", the map ended: dropped when the next one loads" : "");
	// and what every player is doing, which is the only way to see the AFK tracking from the server console
	float now = GetEngineTime();
	for (int target = 1; target <= MaxClients; target++)
	{
		if (!HasDaemonId(target) || !IsClientInGame(target))
			continue;
		float idle = IsFakeClient(target) ? 0.0 : now - g_Clients[target].lastActive;
		ReplyToCommand(client, "[PulseStats]   %N: %s (idle %.0fs)%s", target, g_Clients[target].state, idle,
			g_Clients[target].identity == view_as<int>(PulseStatsIdentity_IpMatch) ? " - Steam has not validated them: attached by IP"
			: g_Clients[target].identity == view_as<int>(PulseStatsIdentity_Anonymous) ? " - Steam has not validated them: counted around"
			: g_Clients[target].identity == view_as<int>(PulseStatsIdentity_Unvalidated) ? " - Steam has not validated them: unvalidated id" : "");
	}
	return Plugin_Handled;
}

/** sm_pulsestats_pause [1|0] (#753): ADMFLAG_CONVARS, overridable by its own name in admin_overrides.cfg. */
public Action Command_Pause(int client, int args)
{
	if (args < 1)
	{
		ReplyRankingPause(client);
		return Plugin_Handled;
	}
	char arg[8];
	GetCmdArg(1, arg, sizeof(arg));
	bool paused = StringToInt(arg) != 0;
	bool changed = SetRankingPaused(paused);
	if (paused)
		LogAction(client, -1, "\"%L\" %s the PulseStats ranking", client, changed ? "paused" : "renewed the pause of");
	else if (changed)
		LogAction(client, -1, "\"%L\" resumed the PulseStats ranking", client);
	if (paused)
		ReplyToCommand(client, "[PulseStats] The ranking is paused%s: nothing played counts until sm_pulsestats_pause 0.", changed ? "" : " (renewed)");
	else
		ReplyToCommand(client, "[PulseStats] The ranking %s.", changed ? "is resumed" : "was not paused");
	return Plugin_Handled;
}

void ReplyRankingPause(int client)
{
	if (!g_bPaused)
	{
		ReplyToCommand(client, "[PulseStats] ranking counting (sm_pulsestats_paused 0)");
		return;
	}
	int now = GetTime();
	ReplyToCommand(client, "[PulseStats] ranking PAUSED for %d min (sm_pulsestats_paused 1)%s, time limit %d min, map grace %d min, renewed %d min ago",
		(now - g_iPausedSince) / 60, g_bDaemonPauses || !g_bReady ? "" : " - the daemon is too old for it: paused events are dropped",
		g_cvPauseTimeout.IntValue, g_cvPauseMapGrace.IntValue, (now - g_iPauseRenewed) / 60);
}

public Action Command_Reconnect(int client, int args)
{
	g_bAuthRefused = false;
	DropConnection(false);
	delete g_hReconnectTimer;
	Connect();
	ReplyToCommand(client, "[PulseStats] Connecting...");
	return Plugin_Handled;
}

// ==================================================================================================
// Connection
// ==================================================================================================
void Connect()
{
	char token[256];
	g_cvToken.GetString(token, sizeof(token));
	if (token[0] == '\0')
	{
		LogError("sm_pulsestats_token is empty: set it in cfg/sourcemod/pulsestats_core.cfg, then sm_pulsestats_reconnect");
		return;
	}
	char host[128];
	g_cvHost.GetString(host, sizeof(host));

	ResetReceive();
	g_fConnectStarted = GetEngineTime();
	g_Socket = new Socket(SOCKET_TCP, OnSocketError);
	g_Socket.SetOption(SocketKeepAlive, 1);
	g_Socket.Connect(OnSocketConnected, OnSocketReceive, OnSocketDisconnected, host, g_cvPort.IntValue);
}

void ScheduleReconnect()
{
	if (g_hReconnectTimer != null)
		return;
	float delay = g_bAuthRefused ? PS_AUTH_RETRY_DELAY : g_cvReconnectDelay.FloatValue;
	g_hReconnectTimer = CreateTimer(delay, Timer_Reconnect);
}

public Action Timer_Reconnect(Handle timer)
{
	g_hReconnectTimer = null;
	if (g_Socket == null)
		Connect();
	return Plugin_Stop;
}

/** Close the socket and forget the session. Pending requests get their callback with success = false. */
void CloseConnection()
{
	bool wasReady = g_bReady;
	if (g_Socket != null)
		delete g_Socket;
	g_bConnected = false;
	g_bReady = false;
	g_iServerId = -1;
	ResetReceive();
	g_iSentEvents = 0;          // everything still queued is sent again on the next connection
	g_iAwaitedReplies = 0;
	g_iPushInFlight = 0;
	delete g_hPingTimer;

	for (int client = 1; client <= MaxClients; client++)
	{
		g_Clients[client].announced = false;          // the daemon closed their sessions
		// #737: an id the daemon chose for somebody Steam has not validated lasts as long as the connection that gave
		// it: the next one asks again (still `counted`, so a session it opens resumes the visit)
		if (IsFallbackIdentity(client))
		{
			g_Clients[client].identity = view_as<int>(PulseStatsIdentity_None);
			g_Clients[client].id[0] = '\0';
		}
		g_Clients[client].unvalidatedAsked = false;
		g_Clients[client].askTries = 0;
		g_Clients[client].nextAskAt = 0.0;
		g_Clients[client].taking = false;
	}

	FailPendingRequests();
	if (wasReady)
	{
		Call_StartForward(g_fwdOnStop);
		Call_Finish();
	}
}

void DropConnection(bool reconnect = true)
{
	CloseConnection();
	if (reconnect)
		ScheduleReconnect();
}

public void OnSocketConnected(Socket socket, any arg)
{
	g_bConnected = true;
	char token[256];
	g_cvToken.GetString(token, sizeof(token));

	JSON_Object hello = new JSON_Object();
	hello.SetString("token", token);
	hello.SetInt("version", PS_PROTOCOL_VERSION);
	char buffer[512];
	EncodeJson(hello, buffer, sizeof(buffer));
	json_cleanup_and_delete(hello);
	SendFrame(buffer, strlen(buffer));
}

public void OnSocketDisconnected(Socket socket, any arg)
{
	if (g_bReady)
		LogMessage("The PulseStats daemon closed the connection, reconnecting in %.0f s", g_cvReconnectDelay.FloatValue);
	DropConnection();
}

public void OnSocketError(Socket socket, const int errorType, const int errorNum, any arg)
{
	LogError("Connection to the PulseStats daemon failed (socket error %d, errno %d)", errorType, errorNum);
	DropConnection();
}

public Action Timer_Ping(Handle timer)
{
	SendRequest("ping", "");
	return Plugin_Continue;
}

/** A request went out: the daemon owes one more reply. The wait starts now unless it already owed one. */
void NoteRequestSent()
{
	if (g_iAwaitedReplies++ == 0)
		g_fWaitingSince = GetEngineTime();
}

/** A reply came back. The daemon answers in order, so what it still owes is waited for from this moment. */
void NoteReplyReceived()
{
	if (g_iAwaitedReplies > 0)
		g_iAwaitedReplies--;
	g_fWaitingSince = GetEngineTime();
}

/** Drop a connection that is not going anywhere: no handshake reply, or no reply to a request for too long. */
void CheckTimeouts()
{
	if (g_Socket == null)
		return;
	float now = GetEngineTime();
	if (!g_bReady)
	{
		if (now - g_fConnectStarted >= PS_HANDSHAKE_TIMEOUT)
		{
			LogError("The PulseStats daemon did not answer the handshake within %.0f s, reconnecting", PS_HANDSHAKE_TIMEOUT);
			DropConnection();
		}
		return;
	}
	if (g_iAwaitedReplies > 0 && now - g_fWaitingSince >= PS_REPLY_TIMEOUT)
	{
		LogError("The PulseStats daemon answered none of %d request(s) for %.0f s, reconnecting", g_iAwaitedReplies, PS_REPLY_TIMEOUT);
		DropConnection();
	}
}

// ==================================================================================================
// Framing
// ==================================================================================================
void SendFrame(const char[] payload, int length)
{
	if (!g_bConnected || g_Socket == null)
		return;
	// the header and the payload as two sends of one TCP stream: copying a 100 KB event push into a frame one
	// byte at a time, in a SourcePawn loop on the game thread, was most of what sending it cost
	char header[PS_HEADER_SIZE];
	header[0] = (length >>> 24) & 0xFF;
	header[1] = (length >>> 16) & 0xFF;
	header[2] = (length >>> 8) & 0xFF;
	header[3] = length & 0xFF;
	g_Socket.Send(header, PS_HEADER_SIZE);
	g_Socket.Send(payload, length);
}

/** Forget a frame that was being received (a new connection starts with a header). */
void ResetReceive()
{
	g_iHeaderBytes = 0;
	g_iFrameLength = 0;
	g_iReceived = 0;
}

/**
 * Frames arrive in pieces of any size: a piece can end inside a header, inside a payload, or hold several frames.
 *
 * The header is read byte by byte (four of them), but the payload is copied with strcopy, which is native code:
 * the daemon's JSON is pure ASCII (json.dumps escapes everything else) and never holds a NUL, so strcopy copies
 * exactly the bytes asked for. The old loops copied every byte of a reply up to three times in SourcePawn - into
 * the buffer, out to the message, then the rest of the buffer back to its start for every frame - and a reply
 * with the reports of a busy second took 2.35 ms of one 10 ms frame on a 100-tick server with 30 bots.
 */
public void OnSocketReceive(Socket socket, const char[] data, const int size, any arg)
{
	int pos = 0;
	while (pos < size)
	{
		if (g_iHeaderBytes < PS_HEADER_SIZE)
		{
			g_iFrameLength = (g_iFrameLength << 8) | (data[pos++] & 0xFF);
			if (++g_iHeaderBytes < PS_HEADER_SIZE)
				continue;
			if (g_iFrameLength <= 0 || g_iFrameLength >= PS_RECEIVE_BUFFER)
			{
				LogError("Invalid frame from the PulseStats daemon (length %d, max %d), reconnecting", g_iFrameLength, PS_RECEIVE_BUFFER - 1);
				DropConnection();
				return;
			}
			g_iReceived = 0;
			continue;
		}

		int take = g_iFrameLength - g_iReceived;
		if (take > size - pos)
			take = size - pos;
		int copied = strcopy(g_sReceive[g_iReceived], take + 1, data[pos]);
		if (copied != take)
		{
			LogError("A frame of the PulseStats daemon holds a NUL byte, reconnecting");
			DropConnection();
			return;
		}
		g_iReceived += take;
		pos += take;
		if (g_iReceived < g_iFrameLength)
			continue;

		g_sReceive[g_iReceived] = '\0';
		ResetReceive();
		HandleMessage(g_sReceive);
		if (!g_bConnected)
			return;           // the message closed the connection (refused token...)
	}
}

void HandleMessage(const char[] message)
{
	JSON_Object reply = json_decode(message);
	if (reply == null)
	{
		LogError("The PulseStats daemon sent invalid JSON: %s", message);
		return;
	}
	if (g_bReady)
		HandleReply(reply, message);
	else
		HandleHandshake(reply);
	json_cleanup_and_delete(reply);
}

void HandleHandshake(JSON_Object reply)
{
	if (!reply.GetBool("success", false))
	{
		char error[256];
		GetReplyError(reply, error, sizeof(error));
		LogError("The PulseStats daemon refused this server: %s (check sm_pulsestats_token and the daemon's WhitelistedIPs)", error);
		g_bAuthRefused = true;
		DropConnection();
		return;
	}

	g_bAuthRefused = false;
	g_bReady = true;
	g_iLastAnswered = g_iLastRequestId;
	g_iServerId = reply.GetInt("id", -1);
	g_fHeartbeat = GetJsonFloat(reply, "heartbeat", 40.0);
	if (g_fHeartbeat < 1.0)
		g_fHeartbeat = 1.0;
	AcknowledgeEvents(reply.GetInt("last_seq", 0));
	g_hPingTimer = CreateTimer(g_fHeartbeat, Timer_Ping, _, TIMER_REPEAT);
	LogMessage("Connected to PulseStats as server #%d (%d event(s) to send)", g_iServerId, g_alEvents.Length);

	// Get the main player stat of the server
	reply.GetString("main_player_stat", g_szServerMainPlayerStat, sizeof(g_szServerMainPlayerStat));
	// MinPlayers and whether anything is being counted (#254). Absent from an older daemon, which leaves the
	// defaults: everything counts, exactly as before. So do the events with a notification: forgotten first, so
	// that a daemon that does not send them (an older one, after a downgrade) gets callbacks on every event.
	delete g_smNotifyEvents;
	g_iUnvalidatedMode = -1;                  // #737: an older daemon does not say, and nobody is asked about
	ReadCounting(reply.GetObject("counting"), false);
	// #753: whether it knows the ranking pause. An older one never says: it is not sent a paused event.
	g_bDaemonPauses = reply.GetBool("ranking_pause", false);
	if (g_bPaused && !g_bDaemonPauses)
		LogError("The PulseStats daemon does not know the ranking pause (update it): the events played while it is paused are not sent");

	// the daemon forgot this server's sessions when the last connection dropped: tell it who is here. Somebody
	// it already heard about is pushed as `resumed` (see PushPlayerConnect), so the link going down and coming
	// back - a daemon restart, a reconnection - is not a new connection for every player on the server.
	// The server info goes first: it says whether the events it has not sent yet start paused (#753), and the
	// sessions opened next start that way.
	PushServerInfo(true);
	for (int client = 1; client <= MaxClients; client++)
	{
		// (an id the last connection's UnvalidatedPlayers chose is not theirs: they are asked about again, #737)
		if (g_Clients[client].id[0] != '\0' && IsClientConnected(client) && !IsFallbackIdentity(client))
			PushPlayerConnect(client);
	}

	Call_StartForward(g_fwdOnStart);
	Call_PushCell(g_iServerId);
	Call_Finish();

	SendQueuedEvents();
}

void HandleReply(JSON_Object reply, const char[] message)
{
	char method[16];
	if (reply.GetString("method", method, sizeof(method)))
	{
		if (StrEqual(method, "notify"))
			HandleNotify(reply.GetObject("notify"));
		else if (StrEqual(method, "counting"))
			ReadCounting(reply.GetObject("counting"), true);
		return;                                          // a message of the daemon, not a reply
	}

	int requestId = reply.GetInt("request_id", -1);
	bool success = reply.GetBool("success", false);
	NoteReplyReceived();
	if (requestId > 0)
		g_iLastAnswered = requestId;
	else if (!success)
		NoteRefusedFrame();
	// the event push that was waiting: the next one may go (SendQueuedEvents sends one at a time)
	bool pushAnswered = g_iPushInFlight != 0 && requestId == g_iPushInFlight;
	if (pushAnswered)
		g_iPushInFlight = 0;

	char key[16];
	IntToString(requestId, key, sizeof(key));
	ArrayList pushed;
	if (g_smEventPushes.GetValue(key, pushed))           // an event push with callbacks
	{
		g_smEventPushes.Remove(key);
		ReportEvents(pushed, reply, success);
		delete pushed;
	}

	DataPack pack;
	if (g_smCallbacks.GetValue(key, pack))
	{
		g_smCallbacks.Remove(key);
		RunCallback(pack, requestId, success, message);
		return;
	}

	if (!success)
	{
		char error[256];
		GetReplyError(reply, error, sizeof(error));
		LogError("PulseStats request %d failed: %s", requestId, error);
		return;
	}

	// an event push answers {"processed": n, "duplicates": n, "errors": [{"seq": n, "error": "..."}], "stored_seq": n}
	JSON_Object data = reply.GetObject("data");
	JSON_Array errors = data != null ? view_as<JSON_Array>(data.GetObject("errors")) : null;
	if (errors != null && errors.Length > 0)
	{
		JSON_Object first = errors.GetObject(0);
		char error[256];
		if (first != null)
			first.GetString("error", error, sizeof(error));
		LogError("PulseStats refused %d event(s), the first one: %s", errors.Length, error);
	}
	if (data != null && data.HasKey("stored_seq"))
		ForgetStoredEvents(data.GetInt("stored_seq", 0));
	// a backlog (after a reconnection) goes out at the pace the daemon answers, not one batch per timer tick
	if (pushAnswered && (g_iOneByOne > 0 || g_alEvents.Length - g_iSentEvents >= PS_EVENTS_PER_PUSH))
		SendQueuedEvents();
}

/**
 * The daemon could not read a frame: its answer has no request id, and it closes the connection. It answers in
 * order, so the frame is the one after the last it answered.
 *
 * When that is an event push, the same push would be refused after every reconnection and no event of this server
 * would ever be counted again. So its events are sent one at a time, and one that is refused alone is dropped. The
 * events the core encodes are always valid (EncodeJson): this is for whatever else can go wrong with one, and for
 * the JSON another plugin wrote by hand.
 */
void NoteRefusedFrame()
{
	if (g_iPushInFlight == 0 || g_iPushInFlight != (g_iLastAnswered % 2000000000) + 1)
		return;
	if (g_iPushedEvents > 1)
	{
		LogError("The PulseStats daemon could not read a push of %d events: they are sent again one at a time", g_iPushedEvents);
		g_iOneByOne = g_iPushedEvents;
		return;
	}
	int index = g_iSentEvents - 1;
	if (index < 0)
		return;                                          // the queue was full and dropped it already
	QueuedEvent event;
	g_alEvents.GetArray(index, event);
	LogError("The PulseStats daemon cannot read the event '%s', it is dropped: %s", event.name, event.data);
	if (index == 0)
		PassHeadPauseItem(event.pauseItem, event.time);
	for (int i = index + 1; i < g_alEvents.Length; i++)
		g_alEvents.SwapAt(i - 1, i);
	g_alEvents.Resize(g_alEvents.Length - 1);
	g_iSentEvents--;
	FailEventCallback(event.callback, event.seq, "error", "the daemon cannot read its data");
}

/** {"event": "award_given", "notifications": [{"recipient", "target_name", "message"}, ...]} -> PulseStats_OnNotify */
void HandleNotify(JSON_Object notify)
{
	if (notify == null)
		return;
	char eventName[PS_EVENT_NAME];
	notify.GetString("event", eventName, sizeof(eventName));
	int size = JsonSize(notify) + 1;
	if (size > PS_FORWARD_MAX)
	{
		LogError("The notifications of '%s' are too large to hand to the game plugins (%d bytes, max %d): not shown", eventName, size - 1, PS_FORWARD_MAX - 1);
		return;
	}
	char[] encoded = new char[size];
	EncodeJson(notify, encoded, size);
	Call_StartForward(g_fwdOnNotify);
	Call_PushString(eventName);
	Call_PushString(encoded);
	Call_Finish();
}

/**
 * The daemon's counting state (#254): MinPlayers, who counts as a player, whether it is counting right now,
 * and the events it counts anyway. In the handshake and again in a {"method": "counting"} frame whenever it
 * changes, so a plugin reads it with a native instead of asking the daemon.
 *
 * `announce` fires PulseStats_OnCountingChanged, but only when the answer really moved: the frame arrives on
 * any change (one more player below the minimum is a change), and a plugin that prints "stats are counting
 * again" does not want it on every join.
 */
void ReadCounting(JSON_Object counting, bool announce)
{
	if (counting == null)
		return;

	bool wasCounted = g_bStatsCounted;
	g_bStatsCounted = counting.GetBool("counted", true);
	g_iCountedPlayers = counting.GetInt("players", 0);
	g_iMinPlayers = counting.GetInt("min_players", 0);
	g_bBotsAsPlayers = counting.GetBool("include_bots_players", false);
	g_bBotsWhenInvolved = counting.GetBool("include_bots_involed", false);
	g_bMinPlayersActive = counting.GetBool("min_players_active", true);
	g_bMinPlayersBots = counting.GetBool("min_players_bot", false);
	// #737: UnvalidatedPlayers changed - whoever was counted some other way is asked about again, under the new value
	int unvalidated = counting.GetInt("unvalidated_players", -1);
	if (unvalidated != g_iUnvalidatedMode)
	{
		g_iUnvalidatedMode = unvalidated;
		for (int client = 1; client <= MaxClients; client++)
		{
			EndFallback(client, true);
			g_Clients[client].unvalidatedAsked = false;
			g_Clients[client].askTries = 0;
			g_Clients[client].nextAskAt = 0.0;
		}
	}

	g_smCountsWhenEmpty.Clear();
	JSON_Array exempt = view_as<JSON_Array>(counting.GetObject("ignore_min_players"));
	if (exempt != null)
	{
		char name[PS_EVENT_NAME];
		for (int i = 0; i < exempt.Length; i++)
		{
			if (exempt.GetString(i, name, sizeof(name)) && name[0] != '\0')
				g_smCountsWhenEmpty.SetValue(name, true);
		}
	}

	JSON_Array notify = view_as<JSON_Array>(counting.GetObject("notify_events"));
	if (notify != null)
	{
		if (g_smNotifyEvents == null)
			g_smNotifyEvents = new StringMap();
		else
			g_smNotifyEvents.Clear();
		char name[PS_EVENT_NAME];
		for (int i = 0; i < notify.Length; i++)
		{
			if (notify.GetString(i, name, sizeof(name)) && name[0] != '\0')
				g_smNotifyEvents.SetValue(name, true);
		}
	}

	if (!announce || wasCounted == g_bStatsCounted)
		return;
	Call_StartForward(g_fwdOnCounting);
	Call_PushCell(g_bStatsCounted);
	Call_PushCell(g_iCountedPlayers);
	Call_PushCell(g_iMinPlayers);
	Call_Finish();
}

// ==================================================================================================
// Requests
// ==================================================================================================
int NextRequestId()
{
	g_iLastRequestId = (g_iLastRequestId % 2000000000) + 1;
	return g_iLastRequestId;
}

/**
 * {"request_id": id, "method": method, "<method>": section}. `section` is a JSON object or "" (ping).
 * Returns the request id, or 0 when nothing was sent.
 */
int SendRequest(const char[] method, const char[] section, Handle plugin = null, Function callback = INVALID_FUNCTION, any data = 0)
{
	if (!g_bReady)
		return 0;
	if (section[0] != '\0' && !IsJsonObject(section))
	{
		LogError("The data of a PulseStats '%s' request is not a JSON object: %s", method, section);
		return 0;
	}

	int id = NextRequestId();
	int size = strlen(section) + 2 * strlen(method) + 96;
	char[] request = new char[size];
	// #753: a push or a trigger goes at once, ahead of a pause item still in the event queue: it says which side of
	// the pause it is on itself (the start of the pause, 0 when the ranking counts)
	char pause[40];
	if (StrEqual(method, "push") || StrEqual(method, "trigger"))
		FormatEx(pause, sizeof(pause), ",\"paused_since\":%d", g_bPaused ? (g_iPausedSince > 0 ? g_iPausedSince : 1) : 0);
	if (section[0] == '\0')
		FormatEx(request, size, "{\"request_id\":%d,\"method\":\"%s\"%s}", id, method, pause);
	else
		FormatEx(request, size, "{\"request_id\":%d,\"method\":\"%s\",\"%s\":%s%s}", id, method, method, section, pause);

	if (callback != INVALID_FUNCTION)
	{
		DataPack pack = new DataPack();
		pack.WriteCell(plugin);
		pack.WriteFunction(callback);
		pack.WriteCell(data);
		char key[16];
		IntToString(id, key, sizeof(key));
		g_smCallbacks.SetValue(key, pack);
	}
	SendFrame(request, strlen(request));
	NoteRequestSent();
	return id;
}

void RunCallback(DataPack pack, int requestId, bool success, const char[] message)
{
	pack.Reset();
	Handle plugin = view_as<Handle>(pack.ReadCell());
	Function callback = pack.ReadFunction();
	any data = pack.ReadCell();
	delete pack;

	// too large for the caller's heap: it gets a failure it can answer (and free its data with) instead
	int length = strlen(message);
	char tooLarge[128];
	if (length >= PS_FORWARD_MAX)
	{
		LogError("The reply to PulseStats request %d is too large to hand over (%d bytes, max %d)", requestId, length, PS_FORWARD_MAX - 1);
		FormatEx(tooLarge, sizeof(tooLarge), "{\"request_id\":%d,\"success\":false,\"error\":{\"message\":\"the reply is too large\"}}", requestId);
	}

	Call_StartFunction(plugin, callback);
	Call_PushCell(requestId);
	Call_PushCell(success && length < PS_FORWARD_MAX);
	Call_PushString(length < PS_FORWARD_MAX ? message : tooLarge);
	Call_PushCell(data);
	Call_Finish();
}

void FailPendingRequests()
{
	StringMapSnapshot snapshot = g_smCallbacks.Snapshot();
	char key[16];
	char message[128];
	for (int i = 0; i < snapshot.Length; i++)
	{
		snapshot.GetKey(i, key, sizeof(key));
		DataPack pack;
		if (!g_smCallbacks.GetValue(key, pack))
			continue;
		g_smCallbacks.Remove(key);
		int requestId = StringToInt(key);
		FormatEx(message, sizeof(message), "{\"request_id\":%d,\"success\":false,\"error\":{\"message\":\"connection lost\"}}", requestId);
		RunCallback(pack, requestId, false, message);
	}
	delete snapshot;

	// the events of these pushes are sent again on the next connection, without their callback
	snapshot = g_smEventPushes.Snapshot();
	for (int i = 0; i < snapshot.Length; i++)
	{
		snapshot.GetKey(i, key, sizeof(key));
		ArrayList pushed;
		if (!g_smEventPushes.GetValue(key, pushed))
			continue;
		g_smEventPushes.Remove(key);
		for (int j = 0; j < pushed.Length; j++)
			FailEventCallback(pushed.Get(j, 1), pushed.Get(j, 0), "failed", "connection lost");
		delete pushed;
	}
	delete snapshot;
}

int RequestFromNative(Handle plugin, const char[] method)
{
	int length;
	GetNativeStringLength(1, length);
	char[] section = new char[length + 1];
	GetNativeString(1, section, length + 1);
	return SendRequest(method, section, plugin, GetNativeFunction(2), GetNativeCell(3));
}

public any Native_Register(Handle plugin, int numParams) { return RequestFromNative(plugin, "register"); }
public any Native_Push(Handle plugin, int numParams)     { return RequestFromNative(plugin, "push"); }
public any Native_Get(Handle plugin, int numParams)      { return RequestFromNative(plugin, "get"); }
public any Native_Trigger(Handle plugin, int numParams)  { return RequestFromNative(plugin, "trigger"); }
public any Native_Edit(Handle plugin, int numParams)     { return RequestFromNative(plugin, "edit"); }

public any Native_Ping(Handle plugin, int numParams)
{
	return SendRequest("ping", "", plugin, GetNativeFunction(1), GetNativeCell(2));
}

public any Native_IsReady(Handle plugin, int numParams)
{
	return g_bReady;
}

public any Native_GetServerId(Handle plugin, int numParams)
{
	return g_iServerId;
}

public any Native_GetMainPlayerStat(Handle plugin, int numParams)
{
	int len = GetNativeCell(2);
	if (len <= 0)
		return 0;

	char[] buff = new char[len];
	strcopy(buff, len, g_szServerMainPlayerStat);
	SetNativeString(1, buff, len);
	return 1;
}

/**
 * ------------------------------------------------------------------------------------------------
 * MinPlayers (#254)
 * ------------------------------------------------------------------------------------------------
 * The daemon drops the stats of every event while fewer than `MinPlayers` are on the server (its infos still
 * run, and so do the events whose type says otherwise). A game plugin that knows this stops building the JSON
 * and sending the request for what would be dropped - a death, an infection, a batch of hits - instead of
 * paying a frame and a round trip for nothing.
 */

/** True while the daemon is counting stats: at least `MinPlayers` are on the server. */
public any Native_AreStatsCounted(Handle plugin, int numParams)
{
	return g_bStatsCounted;
}

/** `ServerConfig_Default.MinPlayers` of this server, 0 when nothing is held back. */
public any Native_GetMinPlayers(Handle plugin, int numParams)
{
	return g_iMinPlayers;
}

/** How many players MinPlayers is compared with (MinPlayersActive, MinPlayersBot). */
public any Native_GetCountedPlayers(Handle plugin, int numParams)
{
	return g_iCountedPlayers;
}

/** IncludeBotsPlayers: whether a bot is a player with stats of its own. */
public any Native_BotsCountAsPlayers(Handle plugin, int numParams)
{
	return g_bBotsAsPlayers;
}

/** IncludeBotsInvoled: whether an event with a bot in it is processed at all. */
public any Native_BotsCountWhenInvolved(Handle plugin, int numParams)
{
	return g_bBotsWhenInvolved;
}

/** True when the daemon counts this event however empty the server is (`ignore_min_players`). */
public any Native_EventCountsWhenEmpty(Handle plugin, int numParams)
{
	char name[PS_EVENT_NAME];
	if (GetNativeString(1, name, sizeof(name)) != SP_ERROR_NONE || name[0] == '\0')
		return false;

	bool exempt;
	return g_smCountsWhenEmpty.GetValue(name, exempt) && exempt;
}

/**
 * False when the daemon said no rule of this event has a notification: its push reply has no report, so a
 * callback that only shows notifications has nothing to show. True until the daemon says (an older one never does).
 */
public any Native_EventHasNotifications(Handle plugin, int numParams)
{
	char name[PS_EVENT_NAME];
	if (GetNativeString(1, name, sizeof(name)) != SP_ERROR_NONE)
		return true;
	return EventHasNotifications(name);
}

bool EventHasNotifications(const char[] name)
{
	if (g_smNotifyEvents == null || name[0] == '\0')
		return true;
	bool listed;
	return g_smNotifyEvents.GetValue(name, listed) && listed;
}

/** True during the warmup of a map (sm_pulsestats_warmup_mode, #384): no point event is counted. */
public any Native_IsWarmup(Handle plugin, int numParams)
{
	return g_bWarmup;
}

public any Native_IsRankingPaused(Handle plugin, int numParams)
{
	return g_bPaused;
}

public any Native_SetRankingPaused(Handle plugin, int numParams)
{
	return SetRankingPaused(GetNativeCell(1));
}

public any Native_GetRankingPausedSince(Handle plugin, int numParams)
{
	return g_bPaused ? g_iPausedSince : 0;
}

/** Count one event a game plugin did not send because nothing was being counted (sm_pulsestats_status). */
public any Native_NoteHeldEvent(Handle plugin, int numParams)
{
	g_iHeldEvents++;
	return g_iHeldEvents;
}

/**
 * What a client is doing right now, as the daemon knows it: "active", "afk" or "spec" (PS_STATE_SIZE).
 *
 * The core is already the one place that decides this - it is what it pushes, and what a session's seconds are
 * added up from - so a game plugin asks instead of timing input a second time with its own cvar and its own
 * answer. Empty and false for a client with no session yet (still loading, not authorized).
 */
public any Native_GetClientState(Handle plugin, int numParams)
{
	int client = GetNativeCell(1);
	int len = GetNativeCell(3);
	if (client < 1 || client > MaxClients || len <= 0)
		return 0;

	char[] buff = new char[len];
	if (g_Clients[client].announced)
		strcopy(buff, len, g_Clients[client].state);
	else
		buff[0] = '\0';
	SetNativeString(2, buff, len);
	return g_Clients[client].announced;
}

/** True while the client counts as AFK: no input for sm_pulsestats_afk_time. Never true for a bot. */
public any Native_IsClientAfk(Handle plugin, int numParams)
{
	int client = GetNativeCell(1);
	if (client < 1 || client > MaxClients)
		return false;

	return StrEqual(g_Clients[client].state, "afk");
}

/**
 * Seconds since this client last did anything (moved, pressed a button, typed, used a menu).
 *
 * This is the raw number behind the state, for a plugin that wants its own threshold - "warn at 60 seconds"
 * when the server counts AFK at 120. 0.0 for a bot and for a client with no session yet.
 */
public any Native_GetClientIdleTime(Handle plugin, int numParams)
{
	int client = GetNativeCell(1);
	if (client < 1 || client > MaxClients || !g_Clients[client].announced || IsFakeClient(client))
		return view_as<any>(0.0);

	float idle = GetEngineTime() - g_Clients[client].lastActive;
	if (idle < 0.0)
		idle = 0.0;
	return view_as<any>(idle);
}

/**
 * Count this moment as activity: the client is not AFK, whatever their mouse has been doing.
 *
 * Input alone is not the whole of "being there". Somebody reading the `!top` menu, typing in chat or voting is
 * doing something the engine's buttons and view angles never see, and marking them AFK at that moment is
 * simply wrong - their session would stop counting as active while they use the server. The core calls this
 * for chat and menus it knows about; a game plugin calls it for whatever else its own players do.
 */
public any Native_MarkClientActive(Handle plugin, int numParams)
{
	int client = GetNativeCell(1);
	if (client < 1 || client > MaxClients || !IsClientConnected(client))
		return false;

	MarkClientActive(client);
	return true;
}

// ==================================================================================================
// Events
// ==================================================================================================
public any Native_PushEvent(Handle plugin, int numParams)
{
	char name[PS_EVENT_NAME];
	GetNativeString(1, name, sizeof(name));
	int length;
	GetNativeStringLength(2, length);
	if (length >= PS_EVENT_DATA)
	{
		LogError("The data of PulseStats event '%s' is too long (%d bytes, max %d)", name, length, PS_EVENT_DATA - 1);
		return false;
	}
	char data[PS_EVENT_DATA];
	GetNativeString(2, data, sizeof(data));
	// parsed whatever the caller says of it (`encoded`, the fifth parameter, is not read any more): one invalid event
	// makes the whole push invalid JSON, and sm-json's own encoder writes invalid JSON for some player names. Only
	// what the core encoded itself skips this (PulseStatsEvent.Send), which is every event of PulseStats' plugins.
	// (name, data_json, callback, data): a plugin compiled before the callback passes only the first two
	Function callback = numParams >= 3 ? GetNativeFunction(3) : INVALID_FUNCTION;
	return QueueEvent(plugin, name, data, false, callback, numParams >= 4 ? GetNativeCell(4) : 0);
}

/**
 * Queue one event (PulseStats_PushEvent, PulseStatsEvent.Send). `callback` is a function of `plugin`.
 * `encoded`: the data is EncodeJson's, whole. It is valid JSON, and parsing it again was one more full pass per
 * event on the game thread.
 * `displayOnly`: the callback reads nothing but the notifications of the report (Core_ForwardEventNotifications).
 */
bool QueueEvent(Handle plugin, const char[] name, const char[] data, bool encoded, Function callback, any cbdata, bool internal = false, bool displayOnly = false)
{
	QueuedEvent event;
	strcopy(event.name, sizeof(event.name), name);
	if (!IsValidEventName(event.name))
	{
		LogError("Invalid PulseStats event name '%s' (letters, digits and _, starting with a letter)", event.name);
		return false;
	}
	if (!internal && StrEqual(event.name, PS_PAUSE_EVENT))
	{
		LogError("'%s' is the core's own event (the ranking pause): use PulseStats_SetRankingPaused", event.name);
		return false;
	}
	strcopy(event.data, sizeof(event.data), data);
	if (event.data[0] == '\0')
		strcopy(event.data, sizeof(event.data), "{}");
	else if (!encoded && !IsJsonObject(event.data))
	{
		LogError("The data of PulseStats event '%s' is not a JSON object: %s", event.name, event.data);
		return false;
	}
	event.seq = 0;
	event.time = GetTime();
	event.callback = 0;
	event.paused = g_bPaused;                 // #753: the side of the pause it was played on, kept through every resend
	event.warmup = g_bWarmup;
	event.readsChanges = callback != INVALID_FUNCTION && !displayOnly;
	event.pauseItem = internal && StrEqual(event.name, PS_PAUSE_EVENT) ? (g_bPaused ? PS_PAUSE_ENDS : PS_PAUSE_STARTS) : 0;
	// a daemon too old for the pause would count a paused event: it is never sent one, so it is not queued either -
	// a long pause would fill the queue with what can never go, and say the daemon is unreachable
	if (g_bReady && !g_bDaemonPauses && (event.paused || event.pauseItem != 0))
	{
		if (callback != INVALID_FUNCTION)             // a frame later, as a reply would be: never inside the push
			RequestFrame(Frame_DropPausedEvent, AddEventCallback(plugin, callback, cbdata, event.name));
		return true;
	}
	// the pause state at the head of the queue (PushServerInfo) is the current one when nothing is queued before
	// this event: it does not stay behind after an item the queue never kept (an older daemon, a refused item)
	if (g_alEvents.Length == 0)
		g_iHeadPauseSince = g_bPaused ? g_iPausedSince : 0;

	if (callback != INVALID_FUNCTION)
	{
		event.callback = AddEventCallback(plugin, callback, cbdata, event.name);
	}
	g_alEvents.PushArray(event);

	int limit = g_cvQueueSize.IntValue;
	if (g_alEvents.Length > limit)
	{
		if (!g_bQueueFullWarned)
		{
			LogError("The PulseStats event queue is full (%d): the oldest events are dropped until the daemon is reachable", limit);
			g_bQueueFullWarned = true;
		}
		// a tenth of the queue at once: one entry per new event moved the whole queue (4 MB at 5000) every time
		// A pause item among them (#753) is not lost: what it changed is the state the queue now starts from,
		// which the daemon is told now - after whatever it already has, before the rest - or at the handshake.
		if (DropFirstEvents(g_alEvents.Length - limit + limit / 10, "dropped", "the event queue is full") && g_bReady)
			PushServerInfo(true);
	}
	return true;
}

// ==================================================================================================
// PulseStatsEvent: an event built through natives, for plugins that do not use sm-json (pulsestats.inc)
// ==================================================================================================
// The data of each event being built, by id: a plugin holds the id, the core holds the JSON. Send() and
// Cancel() free it; so does the unload of the plugin that built it.
StringMap g_smBuilders;
int g_iLastBuilder;

enum struct EventBuilder
{
	Handle plugin;
	JSON_Object data;
	char name[PS_EVENT_NAME];
}

/** The builder of the event id that is the native's first parameter (`this`), or false with an error. */
bool GetBuilder(EventBuilder builder, char key[16])
{
	IntToString(GetNativeCell(1), key, sizeof(key));
	if (g_smBuilders == null || !g_smBuilders.GetArray(key, builder, sizeof(builder)))
	{
		ThrowNativeError(SP_ERROR_NATIVE, "Invalid PulseStatsEvent %s (already sent or cancelled?)", key);
		return false;
	}
	return true;
}

void FreeBuilder(EventBuilder builder, const char[] key)
{
	json_cleanup_and_delete(builder.data);
	g_smBuilders.Remove(key);
}

public any Native_EventBuilder_New(Handle plugin, int numParams)
{
	EventBuilder builder;
	GetNativeString(1, builder.name, sizeof(builder.name));
	if (!IsValidEventName(builder.name))
		return ThrowNativeError(SP_ERROR_NATIVE, "Invalid PulseStats event name '%s' (letters, digits and _, starting with a letter)", builder.name);
	if (g_smBuilders == null)
		g_smBuilders = new StringMap();
	builder.plugin = plugin;
	builder.data = new JSON_Object();
	g_iLastBuilder = (g_iLastBuilder % 2000000000) + 1;
	char key[16];
	IntToString(g_iLastBuilder, key, sizeof(key));
	g_smBuilders.SetArray(key, builder, sizeof(builder));
	return g_iLastBuilder;
}

public any Native_EventBuilder_SetString(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16], name[PS_EVENT_NAME], value[PS_EVENT_DATA];
	if (!GetBuilder(builder, key))
		return false;
	GetNativeString(2, name, sizeof(name));
	GetNativeString(3, value, sizeof(value));
	return builder.data.SetString(name, value);
}

public any Native_EventBuilder_SetInt(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16], name[PS_EVENT_NAME];
	if (!GetBuilder(builder, key))
		return false;
	GetNativeString(2, name, sizeof(name));
	return builder.data.SetInt(name, GetNativeCell(3));
}

public any Native_EventBuilder_SetFloat(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16], name[PS_EVENT_NAME];
	if (!GetBuilder(builder, key))
		return false;
	GetNativeString(2, name, sizeof(name));
	return builder.data.SetFloat(name, view_as<float>(GetNativeCell(3)));
}

public any Native_EventBuilder_SetBool(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16], name[PS_EVENT_NAME];
	if (!GetBuilder(builder, key))
		return false;
	GetNativeString(2, name, sizeof(name));
	return builder.data.SetBool(name, GetNativeCell(3));
}

public any Native_EventBuilder_SetClient(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16], name[PS_EVENT_NAME], id[32];
	if (!GetBuilder(builder, key))
		return false;
	GetNativeString(2, name, sizeof(name));
	if (!PulseStats_GetClientId(GetNativeCell(3), id, sizeof(id)))
		return false;
	return builder.data.SetString(name, id);
}

public any Native_EventBuilder_Send(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16];
	if (!GetBuilder(builder, key))
		return false;
	char data[PS_EVENT_DATA];
	int size = EncodeJson(builder.data, data, sizeof(data));
	bool fits = size < sizeof(data);
	FreeBuilder(builder, key);
	if (!fits)
	{
		LogError("The data of PulseStats event '%s' is too long (%d bytes, max %d)", builder.name, size, PS_EVENT_DATA - 1);
		return false;
	}
	// the daemon's notifications for it go to PulseStats_OnNotify, which the game plugin (pulsestats_css,
	// pulsestats_zombie) shows: the plugin that sent it needs neither sm-json to read them nor colours to print
	// a function in a ternary is null-checked on SourceMod 1.13, INVALID_FUNCTION included: "Null object
	// reference" for every event sent without notifications. An if picks it instead.
	if (GetNativeCell(2) && EventHasNotifications(builder.name))
		return QueueEvent(GetMyHandle(), builder.name, data, true, Core_ForwardEventNotifications, 0, false, true);
	return QueueEvent(GetMyHandle(), builder.name, data, true, INVALID_FUNCTION, 0);
}

public any Native_EventBuilder_Cancel(Handle plugin, int numParams)
{
	EventBuilder builder;
	char key[16];
	if (!GetBuilder(builder, key))
		return 0;
	FreeBuilder(builder, key);
	return 0;
}

/** An event sent with PulseStatsEvent.Send: its report goes where the daemon's own notifications go. */
public void Core_ForwardEventNotifications(const char[] name, bool success, const char[] result, any data)
{
	if (!success)
		return;
	Call_StartForward(g_fwdOnNotify);
	Call_PushString(name);
	Call_PushString(result);
	Call_Finish();
}

/** Free what a plugin that is unloaded was still building. */
void ForgetBuildersOf(Handle plugin)
{
	if (g_smBuilders == null)
		return;
	StringMapSnapshot keys = g_smBuilders.Snapshot();
	char key[16];
	EventBuilder builder;
	for (int i = 0; i < keys.Length; i++)
	{
		keys.GetKey(i, key, sizeof(key));
		if (g_smBuilders.GetArray(key, builder, sizeof(builder)) && builder.plugin == plugin)
			FreeBuilder(builder, key);
	}
	delete keys;
}

// ==================================================================================================
// PulseStatsJson: sm-json values lent to the other plugins (pulsestats.inc), so only the core needs sm-json
// ==================================================================================================
// A lent value's id is its sm-json handle: the core keeps which plugin holds it and the root of its tree. A root
// is closed by its plugin (Close) or with it (unload); the parts of its tree that were handed out (GetObject) are
// forgotten with it, so an id that outlives its tree is refused rather than read after it was freed.
#define PS_JSON_KEY 256

enum struct JsonLease
{
	Handle plugin;
	int root;                             // the id of its tree's root: its own for a root
}

StringMap g_smJsonLeases;                 // id -> JsonLease
StringMap g_smJsonParts;                  // id of a root -> ArrayList of the ids of its parts that were handed out

int LendJson(JSON_Object value, Handle plugin, int root = 0)
{
	if (value == null)
		return 0;
	if (g_smJsonLeases == null)
	{
		g_smJsonLeases = new StringMap();
		g_smJsonParts = new StringMap();
	}
	int id = view_as<int>(value);
	char key[16];
	IntToString(id, key, sizeof(key));
	JsonLease lease;
	if (g_smJsonLeases.GetArray(key, lease, sizeof(lease)))
		return id;                        // the same part asked for again: one lease, however often
	lease.plugin = plugin;
	lease.root = root != 0 ? root : id;
	g_smJsonLeases.SetArray(key, lease, sizeof(lease));
	if (root != 0)
		JsonParts(root).Push(id);
	return id;
}

ArrayList JsonParts(int root)
{
	char key[16];
	IntToString(root, key, sizeof(key));
	ArrayList parts;
	if (!g_smJsonParts.GetValue(key, parts))
	{
		parts = new ArrayList();
		g_smJsonParts.SetValue(key, parts);
	}
	return parts;
}

/** The value a native's parameter (1: this) names, or null with an error. */
JSON_Object LentJson(JsonLease lease, int param = 1)
{
	int id = GetNativeCell(param);
	char key[16];
	IntToString(id, key, sizeof(key));
	if (id == 0 || g_smJsonLeases == null || !g_smJsonLeases.GetArray(key, lease, sizeof(lease)))
	{
		ThrowNativeError(SP_ERROR_NATIVE, "Invalid PulseStatsJson %x (closed, or freed with its root?)", id);
		return null;
	}
	return view_as<JSON_Object>(id);
}

/** ...and the same for an array: null with an error for an object. */
JSON_Array LentJsonArray(JsonLease lease)
{
	JSON_Object value = LentJson(lease);
	if (value != null && !value.IsArray)
	{
		ThrowNativeError(SP_ERROR_NATIVE, "PulseStatsJson %x is not an array", view_as<int>(value));
		return null;
	}
	return view_as<JSON_Array>(value);
}

void FreeJson(int root)
{
	char key[16];
	IntToString(root, key, sizeof(key));
	ArrayList parts;
	if (g_smJsonParts.GetValue(key, parts))
	{
		char part[16];
		for (int i = 0; i < parts.Length; i++)
		{
			IntToString(parts.Get(i), part, sizeof(part));
			g_smJsonLeases.Remove(part);
		}
		delete parts;
		g_smJsonParts.Remove(key);
	}
	g_smJsonLeases.Remove(key);
	JSON_Object value = view_as<JSON_Object>(root);
	json_cleanup_and_delete(value);
}

/** Whether the native's parameter is a root of the caller's that can be put into the tree of "root". */
bool CanGraftJson(Handle plugin, int param, int root, int &id)
{
	JsonLease lease;
	if (LentJson(lease, param) == null)
		return false;
	id = GetNativeCell(param);
	if (lease.root != id || lease.plugin != plugin)
		return ThrowNativeError(SP_ERROR_NATIVE, "Only a root of your own (new PulseStatsJson, Parse) can be put into another one: %x is not", id) != 0;
	if (id == root)
		return ThrowNativeError(SP_ERROR_NATIVE, "A PulseStatsJson cannot be put into itself") != 0;
	return true;
}

/** "id" (a root) and the parts of it that were handed out are parts of "root" from now on. */
void GraftJson(int id, int root)
{
	ArrayList target = JsonParts(root);
	char key[16], part[16];
	JsonLease lease;
	IntToString(id, key, sizeof(key));
	ArrayList parts;
	if (g_smJsonParts.GetValue(key, parts))
	{
		for (int i = 0; i < parts.Length; i++)
		{
			IntToString(parts.Get(i), part, sizeof(part));
			if (g_smJsonLeases.GetArray(part, lease, sizeof(lease)))
			{
				lease.root = root;
				g_smJsonLeases.SetArray(part, lease, sizeof(lease));
			}
			target.Push(parts.Get(i));
		}
		delete parts;
		g_smJsonParts.Remove(key);
	}
	g_smJsonLeases.GetArray(key, lease, sizeof(lease));
	lease.root = root;
	g_smJsonLeases.SetArray(key, lease, sizeof(lease));
	target.Push(id);
}

/** Free what a plugin that is unloaded still held. */
void ForgetJsonOf(Handle plugin)
{
	if (g_smJsonLeases == null)
		return;
	StringMapSnapshot keys = g_smJsonLeases.Snapshot();
	ArrayList roots = new ArrayList();
	char key[16];
	JsonLease lease;
	for (int i = 0; i < keys.Length; i++)
	{
		keys.GetKey(i, key, sizeof(key));
		if (g_smJsonLeases.GetArray(key, lease, sizeof(lease)) && lease.plugin == plugin
			&& lease.root == StringToInt(key))
			roots.Push(lease.root);
	}
	delete keys;
	for (int i = 0; i < roots.Length; i++)
		FreeJson(roots.Get(i));
	delete roots;
}

PulseStatsJsonType JsonTypeOf(JSONCellType type)
{
	switch (type)
	{
		case JSON_Type_String: return PulseStatsJson_String;
		case JSON_Type_Int:    return PulseStatsJson_Int;
#if SM_INT64_SUPPORTED
		case JSON_Type_Int64:  return PulseStatsJson_Int64;
#endif
		case JSON_Type_Float:  return PulseStatsJson_Float;
		case JSON_Type_Bool:   return PulseStatsJson_Bool;
		case JSON_Type_Object: return PulseStatsJson_Object;
	}
	return PulseStatsJson_Invalid;
}

public any Native_Json_New(Handle plugin, int numParams)
{
	return LendJson(new JSON_Object(), plugin);
}

public any Native_JsonArray_New(Handle plugin, int numParams)
{
	return LendJson(new JSON_Array(), plugin);
}

public any Native_Json_Parse(Handle plugin, int numParams)
{
	int length;
	GetNativeStringLength(1, length);
	char[] text = new char[length + 1];
	GetNativeString(1, text, length + 1);
	return LendJson(json_decode(text), plugin);
}

public any Native_Json_Close(Handle plugin, int numParams)
{
	JsonLease lease;
	if (LentJson(lease) == null)
		return 0;
	int id = GetNativeCell(1);
	if (lease.root != id)
		return 0;                         // a part: freed with its root
	if (lease.plugin != plugin)
		return ThrowNativeError(SP_ERROR_NATIVE, "PulseStatsJson %x is another plugin's", id);
	FreeJson(id);
	return 0;
}

public any Native_Json_Length(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	return value != null ? value.Length : 0;
}

public any Native_Json_IsArray(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	return value != null && value.IsArray;
}

public any Native_Json_GetKey(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	int maxlen = GetNativeCell(4);
	if (value == null || maxlen < 1)
		return false;
	char[] buffer = new char[maxlen];
	if (!value.GetKey(GetNativeCell(2), buffer, maxlen))
		return false;
	SetNativeString(3, buffer, maxlen);
	return true;
}

public any Native_Json_HasKey(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null && value.HasKey(key);
}

public any Native_Json_GetType(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null ? JsonTypeOf(value.GetType(key)) : PulseStatsJson_Invalid;
}

public any Native_Json_GetString(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	int maxlen = GetNativeCell(4);
	if (value == null || maxlen < 1)
		return false;
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	char[] buffer = new char[maxlen];
	if (!value.GetString(key, buffer, maxlen))
		return false;
	SetNativeString(3, buffer, maxlen);
	return true;
}

public any Native_Json_GetInt(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null ? value.GetInt(key, GetNativeCell(3)) : GetNativeCell(3);
}

public any Native_Json_GetInt64(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	int number[2];
	bool found;
#if SM_INT64_SUPPORTED
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	found = value != null && value.GetInt64(key, number);
#endif
	if (found)
		SetNativeArray(3, number, 2);
	return found;
}

public any Native_Json_GetFloat(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	float fallback = view_as<float>(GetNativeCell(3));
	return value != null ? value.GetFloat(key, fallback) : fallback;
}

public any Native_Json_GetBool(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null ? value.GetBool(key, GetNativeCell(3)) : GetNativeCell(3);
}

public any Native_Json_GetObject(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	if (value == null)
		return 0;
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return LendJson(value.GetObject(key), lease.plugin, lease.root);
}

public any Native_Json_SetString(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	if (value == null)
		return false;
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	int length;
	GetNativeStringLength(3, length);
	char[] text = new char[length + 1];
	GetNativeString(3, text, length + 1);
	return value.SetString(key, text);
}

public any Native_Json_SetInt(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null && value.SetInt(key, GetNativeCell(3));
}

public any Native_Json_SetFloat(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null && value.SetFloat(key, view_as<float>(GetNativeCell(3)));
}

public any Native_Json_SetBool(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	return value != null && value.SetBool(key, GetNativeCell(3));
}

public any Native_Json_SetClient(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	char key[PS_JSON_KEY], id[PS_ID_SIZE];
	GetNativeString(2, key, sizeof(key));
	if (value == null || !PulseStats_GetClientId(GetNativeCell(3), id, sizeof(id)))
		return false;
	return value.SetString(key, id);
}

public any Native_Json_SetObject(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	int child;
	if (value == null || !CanGraftJson(plugin, 3, lease.root, child))
		return false;
	char key[PS_JSON_KEY];
	GetNativeString(2, key, sizeof(key));
	if (value.HasKey(key))
		return ThrowNativeError(SP_ERROR_NATIVE, "PulseStatsJson: \"%s\" is set already (an object is put in once)", key) != 0;
	if (!value.SetObject(key, view_as<JSON_Object>(child)))
		return false;
	GraftJson(child, lease.root);
	return true;
}

public any Native_Json_EncodeSize(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	return value != null ? JsonSize(value) : 0;
}

public any Native_Json_Encode(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Object value = LentJson(lease);
	int maxlen = GetNativeCell(3);
	if (value == null || maxlen < 1)
		return false;
	char[] buffer = new char[maxlen];
	if (EncodeJson(value, buffer, maxlen) >= maxlen)
		return false;
	SetNativeString(2, buffer, maxlen);
	return true;
}

public any Native_JsonArray_GetType(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? JsonTypeOf(value.GetType(GetNativeCell(2))) : PulseStatsJson_Invalid;
}

public any Native_JsonArray_GetString(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	int maxlen = GetNativeCell(4);
	if (value == null || maxlen < 1)
		return false;
	char[] buffer = new char[maxlen];
	if (!value.GetString(GetNativeCell(2), buffer, maxlen))
		return false;
	SetNativeString(3, buffer, maxlen);
	return true;
}

public any Native_JsonArray_GetInt(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? value.GetInt(GetNativeCell(2), GetNativeCell(3)) : GetNativeCell(3);
}

public any Native_JsonArray_GetInt64(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	int number[2];
	bool found;
#if SM_INT64_SUPPORTED
	found = value != null && value.GetInt64(GetNativeCell(2), number);
#endif
	if (found)
		SetNativeArray(3, number, 2);
	return found;
}

public any Native_JsonArray_GetFloat(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	float fallback = view_as<float>(GetNativeCell(3));
	return value != null ? value.GetFloat(GetNativeCell(2), fallback) : fallback;
}

public any Native_JsonArray_GetBool(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? value.GetBool(GetNativeCell(2), GetNativeCell(3)) : GetNativeCell(3);
}

public any Native_JsonArray_GetObject(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	if (value == null)
		return 0;
	return LendJson(value.GetObject(GetNativeCell(2)), lease.plugin, lease.root);
}

public any Native_JsonArray_PushString(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	if (value == null)
		return -1;
	int length;
	GetNativeStringLength(2, length);
	char[] text = new char[length + 1];
	GetNativeString(2, text, length + 1);
	return value.PushString(text);
}

public any Native_JsonArray_PushInt(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? value.PushInt(GetNativeCell(2)) : -1;
}

public any Native_JsonArray_PushFloat(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? value.PushFloat(view_as<float>(GetNativeCell(2))) : -1;
}

public any Native_JsonArray_PushBool(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	return value != null ? value.PushBool(GetNativeCell(2)) : -1;
}

public any Native_JsonArray_PushObject(Handle plugin, int numParams)
{
	JsonLease lease;
	JSON_Array value = LentJsonArray(lease);
	int child;
	if (value == null || !CanGraftJson(plugin, 2, lease.root, child))
		return -1;
	int index = value.PushObject(view_as<JSON_Object>(child));
	if (index >= 0)
		GraftJson(child, lease.root);
	return index;
}

/** How many events at the front of the queue have a seq up to `seq`: numbered events come first, in seq order. */
int CountEventsUpTo(int seq)
{
	int length = g_alEvents.Length;
	int count = 0;
	while (count < length)
	{
		int eventSeq = g_alEvents.Get(count, PS_EVENT_SEQ_BLOCK);
		if (eventSeq == 0 || eventSeq > seq)
			break;
		count++;
	}
	return count;
}

/**
 * Remove the first `count` events of the queue in one pass, then call their callbacks with `status`.
 *
 * ArrayList.Erase moves every entry after the one it removes, and an entry is 211 cells: erasing the front one
 * at a time cost count x Length x 844 bytes of memmove on the game thread - about 100 MB in one frame for the
 * 500 events a flush acknowledges on a busy server. Here each kept entry moves once. The callbacks run after
 * the queue is consistent again, because a callback may push an event.
 */
public void Frame_DropPausedEvent(int callbackId)
{
	FailEventCallback(callbackId, 0, "dropped", "the ranking is paused and the daemon is too old for it");
}

/** A pause item leaves the front of the queue: the head is now on its side of the pause (PushServerInfo). */
bool PassHeadPauseItem(int pauseItem, int time)
{
	switch (pauseItem)
	{
		case PS_PAUSE_STARTS: g_iHeadPauseSince = time;
		case PS_PAUSE_ENDS: g_iHeadPauseSince = 0;
		default: return false;
	}
	return true;
}

bool DropFirstEvents(int count, const char[] status, const char[] error)
{
	int length = g_alEvents.Length;
	if (count > length)
		count = length;
	if (count <= 0)
		return false;

	ArrayList callbacks = null;              // {callback id, seq} of the dropped events that have a callback
	bool pauseItem = false;
	for (int i = 0; i < count; i++)
	{
		if (PassHeadPauseItem(g_alEvents.Get(i, PS_EVENT_PAUSE_ITEM_BLOCK), g_alEvents.Get(i, PS_EVENT_TIME_BLOCK)))
			pauseItem = true;
		int callback = g_alEvents.Get(i, PS_EVENT_CALLBACK_BLOCK);
		if (callback == 0)
			continue;
		if (callbacks == null)
			callbacks = new ArrayList(2);
		int index = callbacks.Push(callback);
		callbacks.Set(index, g_alEvents.Get(i, PS_EVENT_SEQ_BLOCK), 1);
	}

	// every kept entry moves down `count` places (SwapAt copies inside the extension, not through the plugin),
	// which leaves the dropped ones at the end, where Resize cuts them off
	for (int i = count; i < length; i++)
		g_alEvents.SwapAt(i - count, i);
	g_alEvents.Resize(length - count);
	g_iSentEvents = g_iSentEvents > count ? g_iSentEvents - count : 0;

	if (callbacks != null)
	{
		for (int i = 0; i < callbacks.Length; i++)
			FailEventCallback(callbacks.Get(i, 0), callbacks.Get(i, 1), status, error);
		delete callbacks;
	}
	return pauseItem;
}

/** The daemon processed every event up to `lastSeq`: drop them and resend the others. */
void AcknowledgeEvents(int lastSeq)
{
	if (g_iNextSeq <= lastSeq)
		g_iNextSeq = lastSeq + 1;
	// seqs are given in queue order, so the processed events are at the front
	DropFirstEvents(CountEventsUpTo(lastSeq), "duplicate", "processed on a previous connection");
	g_iSentEvents = 0;
	g_bQueueFullWarned = false;
}

/**
 * The daemon has written every event up to `storedSeq` to its database (stored_seq of an event push reply): they never
 * need to be sent again. Without this the queue kept every event sent on the connection, filled up after
 * sm_pulsestats_queue_size events, and then erased its first entry for every new event.
 */
void ForgetStoredEvents(int storedSeq)
{
	// a callback here is not expected: the reply that stored an event also carried its report
	DropFirstEvents(CountEventsUpTo(storedSeq), "duplicate", "stored before its report arrived");
}

public Action Timer_SendEvents(Handle timer)
{
	CheckTimeouts();
	CheckStartHold();
	SendQueuedEvents();
	return Plugin_Continue;
}

/**
 * Send the next batch of queued events, unless a push is still waiting for its reply.
 *
 * One push at a time. The daemon processes a push before it reads the next frame, so pushes sent every tick
 * without waiting piled up unread in the socket buffers whenever a batch took it longer than a tick (a backlog
 * after a reconnection). Then a send could only be partly written, and the socket extension drops the rest of
 * a partial send: the next frame's header landed inside a payload, the daemon refused the stream and closed
 * the connection, and the same backlog was replayed - and refused - on every reconnection.
 *
 * Nothing during the start hold (#736): the events wait in the queue, unnumbered, until it is released or dropped.
 */
void SendQueuedEvents()
{
	if (!g_bReady || g_iPushInFlight != 0 || g_bStartHold)
		return;
	int total = g_alEvents.Length;
	if (g_iSentEvents >= total)
		return;
	int count = total - g_iSentEvents;
	if (count > PS_EVENTS_PER_PUSH)
		count = PS_EVENTS_PER_PUSH;
	if (g_iOneByOne > 0)
	{
		g_iOneByOne--;
		count = 1;
	}

	int itemSize = PS_EVENT_NAME + PS_EVENT_DATA + 128;
	int size = count * itemSize + 128;
	char[] request = new char[size];
	int requestId = NextRequestId();
	// sent_at (#736): against the time of each event, on the same clock, how long it waited here - the daemon times
	// a team change of a queued event from when it was played
	int written = FormatEx(request, size, "{\"request_id\":%d,\"method\":\"push\",\"push\":{\"type\":\"event\",\"sent_at\":%d,\"events\":[",
		requestId, GetTime());

	QueuedEvent event;
	char[] item = new char[itemSize];
	ArrayList pushed = null;          // {seq, callback id} of the events of this push that have a callback
	int included = 0;
	for (int i = 0; i < count; i++)
	{
		int index = g_iSentEvents + i;
		g_alEvents.GetArray(index, event);
		if (event.seq == 0)
		{
			event.seq = g_iNextSeq++;
			g_alEvents.SetArray(index, event);
		}
		// #753: a daemon that does not know the pause would count a paused event as any other, and refuse the
		// pause's own item. Neither is sent: the seq they took is skipped, and the queue forgets them with the
		// events stored after them.
		bool marker = event.pauseItem != 0;
		if (!g_bDaemonPauses && (event.paused || marker))
			continue;
		if (included++ > 0)
			request[written++] = ',';

		if (event.callback != 0)
		{
			if (pushed == null)
				pushed = new ArrayList(2);
			int idx = pushed.Push(event.seq);
			pushed.Set(idx, event.callback, 1);
		}

		// #1047: the changes of an event are most of its report, and decoding them all held the game thread for more
		// than a tick on a busy server. A daemon that does not know the field sends them as before.
		FormatEx(item, itemSize, "{\"name\":\"%s\",\"seq\":%d,\"time\":%d,%s%s%s\"data\":%s}", event.name, event.seq, event.time,
			event.paused && !marker ? "\"paused\":true," : "", event.warmup && !marker ? "\"warmup\":true," : "",
			event.readsChanges ? "" : "\"changes\":false,", event.data);
		written += strcopy(request[written], size - written, item);
	}
	if (included == 0)
	{
		// nothing of this batch is for this daemon: it is passed, and nothing waits for a reply - nor its id
		delete pushed;
		g_iSentEvents += count;
		if (g_iLastRequestId == requestId)
			g_iLastRequestId = requestId > 1 ? requestId - 1 : 2000000000;
		return;
	}
	written += strcopy(request[written], size - written, "]}}");
	if (pushed != null)
	{
		char key[16];
		IntToString(requestId, key, sizeof(key));
		g_smEventPushes.SetValue(key, pushed);
	}
	SendFrame(request, written);
	NoteRequestSent();
	g_iPushInFlight = requestId;
	g_iPushedEvents = count;
	g_iSentEvents += count;
}

// ==================================================================================================
// Event callbacks
// ==================================================================================================
int AddEventCallback(Handle plugin, Function callback, any data, const char[] name)
{
	g_iLastEventCallback = (g_iLastEventCallback % 2000000000) + 1;
	DataPack pack = new DataPack();
	pack.WriteCell(plugin);
	pack.WriteFunction(callback);
	pack.WriteCell(data);
	pack.WriteString(name);
	char key[16];
	IntToString(g_iLastEventCallback, key, sizeof(key));
	g_smEventCallbacks.SetValue(key, pack);
	return g_iLastEventCallback;
}

bool GetEventCallback(int id, DataPack &pack)
{
	if (id == 0)
		return false;
	char key[16];
	IntToString(id, key, sizeof(key));
	return g_smEventCallbacks.GetValue(key, pack);
}

/** Call the callback of an event once: it is forgotten before the call. */
void CallEventCallback(int id, bool success, const char[] result)
{
	DataPack pack;
	if (!GetEventCallback(id, pack))
		return;
	char key[16];
	IntToString(id, key, sizeof(key));
	g_smEventCallbacks.Remove(key);

	pack.Reset();
	Handle plugin = view_as<Handle>(pack.ReadCell());
	Function callback = pack.ReadFunction();
	any data = pack.ReadCell();
	char name[PS_EVENT_NAME];
	pack.ReadString(name, sizeof(name));
	delete pack;

	Call_StartFunction(plugin, callback);
	Call_PushString(name);
	Call_PushCell(success);
	Call_PushString(result);
	Call_PushCell(data);
	Call_Finish();
}

/** The callback of an event  the daemon: {"seq": n, "status": status, "error": error, "changes": []}. */
void FailEventCallback(int id, int seq, const char[] status, const char[] error)
{
	DataPack pack;
	if (!GetEventCallback(id, pack))
		return;
	JSON_Object result = new JSON_Object();
	result.SetInt("seq", seq);
	result.SetString("status", status);
	result.SetString("error", error);
	result.SetObject("changes", new JSON_Array());
	int size = JsonSize(result) + 1;
	char[] buffer = new char[size];
	EncodeJson(result, buffer, size);
	json_cleanup_and_delete(result);
	CallEventCallback(id, false, buffer);
}

/**
 * The reply of an event push: each event of `pushed` ({seq, callback id}) gets its entry of data.reports, in the same
 * seq order: {"seq": n, "status": "processed" | "duplicate" | "error", "changes": [...]}.
 */
void ReportEvents(ArrayList pushed, JSON_Object reply, bool success)
{
	JSON_Object data = success ? reply.GetObject("data") : null;
	JSON_Array reports = data != null ? view_as<JSON_Array>(data.GetObject("reports")) : null;
	char error[256];
	if (success)
		strcopy(error, sizeof(error), "the daemon did not report this event (is it up to date?)");
	else
		GetReplyError(reply, error, sizeof(error));

	char status[16];
	int next = 0;
	for (int i = 0; i < pushed.Length; i++)
	{
		int seq = pushed.Get(i, 0);
		int id = pushed.Get(i, 1);
		JSON_Object report = null;
		for (; reports != null && next < reports.Length; next++)
		{
			JSON_Object candidate = reports.GetObject(next);
			int candidateSeq = candidate != null ? candidate.GetInt("seq", 0) : 0;
			if (candidateSeq < seq)
				continue;
			if (candidateSeq == seq)
				report = candidate;
			break;
		}
		if (report == null)
		{
			FailEventCallback(id, seq, "error", error);
			continue;
		}
		int size = JsonSize(report) + 1;
		if (size > PS_FORWARD_MAX)
		{
			FailEventCallback(id, seq, "error", "the report is too large to hand over");
			continue;
		}
		char[] result = new char[size];
		EncodeJson(report, result, size);
		report.GetString("status", status, sizeof(status));
		CallEventCallback(id, StrEqual(status, "processed"), result);
	}
}

// ==================================================================================================
// Players and server
// ==================================================================================================
/**
 * A session starts here: the game's own `player_connect`, fired the moment the server accepted the connection.
 *
 * It used to start at OnClientPostAdminCheck, which is the END of joining - after the map download, the load
 * and the admin lookup - so every session was short of all the time a player spends waiting to play, and
 * somebody who gave up during the download had never been on the server at all. The daemon stamps a session
 * when the push arrives, so pushing earlier is the only way to move its start.
 *
 * The event carries the name because a client who is still connecting has none yet, and it fires before Steam
 * has validated some of them: then there is no id to push, and OnClientAuthorized sends it - still far earlier
 * than the admin check.
 */
public void Event_PlayerConnect(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1 || client > MaxClients)
		return;

	CloseStaleSession(client, GetClientUserId(client));
	ForgetClient(client);
	g_Clients[client].connected = true;
	event.GetString("name", g_Clients[client].name, MAX_NAME_LENGTH);
	g_Clients[client].lastActive = GetEngineTime();
	g_Clients[client].connectedAt = GetEngineTime();
	AnnounceClient(client);
}

/**
 * A bot's own `player_connect` names no client: the event fires before the bot has an index, so
 * GetClientOfUserId answers 0 and Event_PlayerConnect can do nothing with it. This forward has the index.
 *
 * Without it a bot only got a session from OnClientPostAdminCheck, and SourceMod does not call that for the
 * bots that join while a map is loading - every bot that bot_quota adds at a map change. On the GunGame server
 * with 30 bots, about half of them played each map with no session: their kills went to player entities with
 * no name ("BOT_ZiZou" in the chat line) and nothing counted their time.
 */
public void OnClientConnected(int client)
{
	if (!IsFakeClient(client))
		return;
	// a new client in this slot: forget whoever had it (their own player_disconnect closed their session)
	CloseStaleSession(client, GetClientUserId(client));
	ForgetClient(client);
	g_Clients[client].connected = true;
	g_Clients[client].connectedAt = GetEngineTime();
	g_Clients[client].lastActive = GetEngineTime();
}

/**
 * Steam validated them after `player_connect`: their id exists now, and that is all the push was missing. Somebody
 * the daemon was counting some other way meanwhile (#737) switches to it (AnnounceClient -> ApplyValidation).
 */
public void OnClientAuthorized(int client, const char[] auth)
{
	if (g_Clients[client].connected)
		AnnounceClient(client);
}

/**
 * The net at the opening end, where the session used to start: a client who reached the game with no session -
 * no `player_connect` for them, or no id yet when it fired and no authorization after it - gets one here.
 * Nobody is announced twice, so for everybody else this does nothing.
 */
public void OnClientPostAdminCheck(int client)
{
	if (!g_Clients[client].connected)
		g_Clients[client].connectedAt = GetEngineTime();     // #737: the wait before asking about them starts here
	g_Clients[client].connected = true;
	AnnounceClient(client);
}

/** SourceTV or Replay took its slot after the map started: the players have one less. */
public void OnClientPutInServer(int client)
{
	if (IsClientSourceTV(client) || IsClientReplay(client))
		CheckServerInfo();
}

/**
 * And it ends at the game's own `player_disconnect`, however they left: it is the event that pairs with
 * `player_connect`, and it fires only when somebody really leaves the server.
 *
 * It is the only end. OnClientDisconnect would be the obvious net, but it also runs when the map ends and the
 * clients are carried over to the next one, and those players never left: closing their session there would cut
 * every visit at the map change and start a new one, which is the opposite of what a session is for. The only
 * net is the next client in the same slot (CloseStaleSession).
 */
public void Event_PlayerDisconnect(Event event, const char[] name, bool dontBroadcast)
{
	int userid = event.GetInt("userid");
	int client = GetClientOfUserId(userid);
	if (client < 1 || client > MaxClients)
		client = FindAnnouncedClient(userid);
	if (client < 1)
		return;

	CloseClientSession(client);
}

/**
 * The slot whose session was announced with this userid, for a `player_disconnect` SourceMod cannot place.
 *
 * At a map change SourceMod disconnects every client on its side, and a player carried over to the next map is
 * only connected again once their client has loaded it. Somebody who leaves during that load fires a real
 * `player_disconnect`, but GetClientOfUserId answers 0 for them: their session was never closed and they stayed
 * online on the website until the daemon or the plugin restarted (GunGame, 27/11/2026: a player left 2 s into the
 * load of the next map and was still "playing" three hours later).
 */
int FindAnnouncedClient(int userid)
{
	if (userid <= 0)
		return 0;
	for (int client = 1; client <= MaxClients; client++)
	{
		if (HasDaemonId(client) && g_Clients[client].userid == userid)
			return client;
	}
	return 0;
}

/**
 * The net behind it: a new client in a slot whose previous session is still open means its owner left without a
 * `player_disconnect` this plugin could read. Close that session before the slot is forgotten, or it stays open
 * in the daemon for good.
 */
void CloseStaleSession(int client, int userid)
{
	if (HasDaemonId(client) && g_Clients[client].userid != userid)
		CloseClientSession(client);
}

/**
 * Alive or dead (#181). IsPlayerAlive is still false while player_spawn runs, so the answer is read one frame
 * later - the issue's RequestFrame - and a userid is carried across rather than a client index, because a
 * client who left in that frame would otherwise be read as somebody else.
 */
public void Event_PlayerSpawn(Event event, const char[] name, bool dontBroadcast)
{
	RequestFrame(Frame_CheckAlive, event.GetInt("userid"));
}

public void Frame_CheckAlive(any userid)
{
	int client = GetClientOfUserId(userid);
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;
	SetClientAlive(client, IsPlayerAlive(client));
}

/**
 * A death is pushed as it fires, so that it is there before the end of a round it causes. But not every player_death
 * is one: Zombie:Reloaded fires it for a human who is infected and plays on as a zombie, with no player_spawn after
 * it. So somebody with health left is not taken for dead, and the next frame says what they really are.
 */
public void Event_PlayerDeathAlive(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;
	if (GetClientHealth(client) <= 0)
		SetClientAlive(client, false);
	RequestFrame(Frame_CheckAlive, event.GetInt("userid"));
}

/** Push it only when it changed, and tell the game plugins, exactly as Timer_PlayerStates does for a state. */
void SetClientAlive(int client, bool alive)
{
	if (!g_Clients[client].announced || g_Clients[client].alive == alive)
		return;
	g_Clients[client].alive = alive;

	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", g_Clients[client].id);
	player.SetBool("alive", alive);
	PushPlayer("alive", player);

	Call_StartForward(g_fwdOnClientAlive);
	Call_PushCell(client);
	Call_PushCell(alive);
	Call_Finish();
}

/** Push the connect once the client has an id. Nothing happens twice: `announced` is the daemon's session. */
void AnnounceClient(int client)
{
	if (IsFallbackIdentity(client))
	{
		ApplyValidation(client);                  // #737: Steam validated somebody counted some other way
		return;
	}
	if (g_Clients[client].announced)
		return;
	if (!GetConnectedClientId(client, g_Clients[client].id, PS_ID_SIZE))
	{
		g_Clients[client].id[0] = '\0';
		return;                                   // not authorized yet: OnClientAuthorized announces them
	}
	g_Clients[client].identity = view_as<int>(PulseStatsIdentity_Steam);
	// #737: whoever was counted as this player while Steam had not validated them is not them: that ends first
	if (!IsFakeClient(client))
		ReleaseFallbacksOf(client, g_Clients[client].id);
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");
	g_Clients[client].alive = false;              // they are in no round yet; their first spawn says otherwise
	if (g_bReady)
		PushPlayerConnect(client);
}

/**
 * A client changed a userinfo cvar. The one PulseStats reads is cl_clanid (#304): somebody who picks another
 * Steam group's tag in the game's options is in that clan from now on, without reconnecting (CheckClan pushes it).
 */
public void OnClientSettingsChanged(int client)
{
	if (!g_bReady || !g_Clients[client].announced || !IsClientConnected(client) || IsFakeClient(client))
		return;
	char clanId[PS_CLAN_SIZE];
	if (!GetClientInfo(client, "cl_clanid", clanId, sizeof(clanId)) || StrEqual(clanId, g_Clients[client].clanId))
		return;
	g_Clients[client].clanChanged = GetEngineTime();
}

/**
 * The game told the server which tag the client wears and what its Steam group is called: a CS:S or CS:GO client
 * sends "ClanTagChanged" {"tag", "name"} when it joins and whenever it picks another group. The daemon names the
 * clan with them while Steam has not answered about it - or for good when Steam never does - and Steam's own
 * answer replaces them on the next lookup that works (a member connecting).
 */
public void OnClientCommandKeyValues_Post(int client, KeyValues kv)
{
	if (client < 1 || client > MaxClients || !IsClientConnected(client) || IsFakeClient(client))
		return;
	char section[32];
	if (!kv.GetSectionName(section, sizeof(section)) || !StrEqual(section, "ClanTagChanged", false))
		return;
	char tag[PS_CLAN_TAG_SIZE];
	char name[PS_CLAN_NAME_SIZE];
	kv.GetString("tag", tag, sizeof(tag));
	kv.GetString("name", name, sizeof(name));
	if (StrEqual(tag, g_Clients[client].clanTag) && StrEqual(name, g_Clients[client].clanName))
		return;
	strcopy(g_Clients[client].clanTag, PS_CLAN_TAG_SIZE, tag);
	strcopy(g_Clients[client].clanName, PS_CLAN_NAME_SIZE, name);
	// not announced yet: the connect push carries them
	if (g_Clients[client].announced)
		g_Clients[client].clanChanged = GetEngineTime();
}

/**
 * Push a client's clan once it has stopped changing, and only when it is not the one pushed before. A client can say
 * it has no clan while it loads a map, then its clan again: pushed as it came, that was leaving the clan on every map,
 * and the daemon held the way back for 5 minutes. Called while they are in game, so never in the middle of a load.
 */
void CheckClan(int client, float now)
{
	if (g_Clients[client].clanChanged == 0.0 || now - g_Clients[client].clanChanged < PS_CLAN_SETTLE)
		return;
	g_Clients[client].clanChanged = 0.0;
	char clanId[PS_CLAN_SIZE];
	if (!GetClientInfo(client, "cl_clanid", clanId, sizeof(clanId)))
		return;
	if (StrEqual(clanId, g_Clients[client].clanId)
		&& StrEqual(g_Clients[client].clanTag, g_Clients[client].sentClanTag)
		&& StrEqual(g_Clients[client].clanName, g_Clients[client].sentClanName))
		return;
	strcopy(g_Clients[client].clanId, PS_CLAN_SIZE, clanId);
	PushClan(client);
}

/** push player "clan": their cl_clanid, with the tag and the group's name the game gave for it when it did. */
void PushClan(int client)
{
	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", g_Clients[client].id);
	player.SetString("clan_id", g_Clients[client].clanId);
	AddClanNames(client, player);
	PushPlayer("clan", player);
}

void AddClanNames(int client, JSON_Object player)
{
	if (g_Clients[client].clanTag[0] != '\0')
		player.SetString("clan_tag", g_Clients[client].clanTag);
	if (g_Clients[client].clanName[0] != '\0')
		player.SetString("clan_name", g_Clients[client].clanName);
	strcopy(g_Clients[client].sentClanTag, PS_CLAN_TAG_SIZE, g_Clients[client].clanTag);
	strcopy(g_Clients[client].sentClanName, PS_CLAN_NAME_SIZE, g_Clients[client].clanName);
}

/** Tell the daemon the session is over (once), then forget the client. */
void CloseClientSession(int client)
{
	// an unvalidated client counted around (#737) has no session, but the daemon forgets their name the same way
	if (g_bReady && HasDaemonId(client))
	{
		JSON_Object player = new JSON_Object();
		player.SetString("unique_id", g_Clients[client].id);
		PushPlayer("disconnect", player);
	}
	ForgetClient(client);
}

void ForgetClient(int client)
{
	g_Clients[client].announced = false;
	g_Clients[client].counted = false;
	g_Clients[client].connected = false;
	g_Clients[client].id[0] = '\0';
	g_Clients[client].identity = view_as<int>(PulseStatsIdentity_None);
	g_Clients[client].unvalidatedAsked = false;
	g_Clients[client].nextAskAt = 0.0;
	g_Clients[client].askTries = 0;
	g_Clients[client].taking = false;
	g_Clients[client].userid = 0;
	g_Clients[client].name[0] = '\0';
	g_Clients[client].clanId[0] = '\0';
	g_Clients[client].clanTag[0] = '\0';
	g_Clients[client].clanName[0] = '\0';
	g_Clients[client].sentClanTag[0] = '\0';
	g_Clients[client].sentClanName[0] = '\0';
	g_Clients[client].clanChanged = 0.0;
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");
	// and the idle baseline: a slot is reused, so without this the next player to land on it inherits the
	// previous occupant's last input and is AFK from the moment they arrive
	g_Clients[client].lastActive = GetEngineTime();
	g_Clients[client].lastButtons = 0;
	g_Clients[client].lastYaw = 0.0;
	g_Clients[client].lastPitch = 0.0;
}

/** This moment counts as activity (input, chat, a menu, whatever a game plugin reports). */
void MarkClientActive(int client)
{
	g_Clients[client].lastActive = GetEngineTime();
}

/**
 * The id the daemon knows a client by, for a client who is CONNECTED but not necessarily in game: the stock
 * PulseStats_GetClientId needs IsClientInGame, and at `player_connect` nobody is in game yet.
 *
 * False while Steam has not validated them, which is exactly what makes OnClientAuthorized the retry.
 */
bool GetConnectedClientId(int client, char[] buffer, int maxlen)
{
	if (client < 1 || client > MaxClients || !IsClientConnected(client))
		return false;
	// SourceTV ("NiDE TV" on a server with tv_enable) was announced as the bot BOT_<its name>, with a session,
	// a player entity and a place among the online players: it is a camera, not a player
	if (IsClientSourceTV(client) || IsClientReplay(client))
		return false;
	if (IsFakeClient(client))
	{
		char name[MAX_NAME_LENGTH];
		strcopy(name, sizeof(name), g_Clients[client].name);
		if (name[0] == '\0' && !GetClientName(client, name, sizeof(name)))
			return false;

		FormatEx(buffer, maxlen, "BOT_%s", name);
		return true;
	}
	return GetClientAuthId(client, AuthId_SteamID64, buffer, maxlen);
}

// ==================================================================================================
// A human Steam has not validated (#737, the daemon's UnvalidatedPlayers)
// ==================================================================================================
// Until #737 such a client had no id and nothing they did was sent: no session, and every event that named them
// failed SetClient. Now the daemon is asked about them once they are in game and PS_UNVALIDATED_WAIT seconds have
// gone by, and its answer is the id their events go by:
//   - PulseStatsIdentity_IpMatch: a session as the one player their address belongs to (UnvalidatedPlayers 1);
//   - PulseStatsIdentity_Anonymous: `ANON_<userid>`, no session - the events count for the others (2);
//   - PulseStatsIdentity_Unvalidated: a session as the SteamID their client gave, which Steam did not check (3);
//   - nothing: they stay as before (0, or 1 without exactly one player to match).
// Steam validating them later ends that and announces who they are (ApplyValidation), seamlessly when it is the
// very account they were counted under. A daemon that does not say UnvalidatedPlayers (an older one) is never asked.

/** The daemon knows this client by an id: their session's, or the name an unvalidated client's events use. */
bool HasDaemonId(int client)
{
	return g_Clients[client].announced || g_Clients[client].identity == view_as<int>(PulseStatsIdentity_Anonymous);
}

/** The slot (other than `except`) the daemon knows by `id`, or 0. */
int FindClientWithDaemonId(const char[] id, int except)
{
	for (int client = 1; client <= MaxClients; client++)
	{
		if (client != except && HasDaemonId(client) && StrEqual(g_Clients[client].id, id))
			return client;
	}
	return 0;
}

/** The daemon counts this client some other way than by the SteamID Steam validated (#737). */
bool IsFallbackIdentity(int client)
{
	int identity = g_Clients[client].identity;
	return identity == view_as<int>(PulseStatsIdentity_IpMatch) || identity == view_as<int>(PulseStatsIdentity_Anonymous)
		|| identity == view_as<int>(PulseStatsIdentity_Unvalidated);
}

/**
 * End what the daemon counts a client as, other than the SteamID Steam validated: their session closes (or the
 * daemon forgets the name an unvalidated client's events used), and they have no id until they are asked about
 * again or Steam validates them. `keepCounted`: the visit was told to the daemon and goes on (a new value of
 * UnvalidatedPlayers); otherwise the next announcement of them is a connection of its own (another account).
 */
void EndFallback(int client, bool keepCounted)
{
	if (!IsFallbackIdentity(client))
		return;
	if (g_bReady && HasDaemonId(client))
	{
		JSON_Object player = new JSON_Object();
		player.SetString("unique_id", g_Clients[client].id);
		PushPlayer("disconnect", player);
	}
	g_Clients[client].announced = false;
	g_Clients[client].identity = view_as<int>(PulseStatsIdentity_None);
	g_Clients[client].id[0] = '\0';
	if (!keepCounted)
		g_Clients[client].counted = false;
}

/**
 * Steam validated a client the daemon was counting some other way. The same account as their session's: nothing
 * ends, the daemon is told the session is a validated one now (`validated`). Another account, or none (counted
 * around): that ends, and they are announced as who they are - their seconds split at this moment, nothing counted
 * twice.
 */
void ApplyValidation(int client)
{
	char id[PS_ID_SIZE];
	if (!GetConnectedClientId(client, id, sizeof(id)))
		return;
	int identity = g_Clients[client].identity;
	if ((identity == view_as<int>(PulseStatsIdentity_IpMatch) || identity == view_as<int>(PulseStatsIdentity_Unvalidated))
		&& StrEqual(id, g_Clients[client].id))
	{
		g_Clients[client].identity = view_as<int>(PulseStatsIdentity_Steam);
		if (g_bReady && g_Clients[client].announced)
		{
			JSON_Object player = new JSON_Object();
			player.SetString("unique_id", id);
			PushPlayer("validated", player);
		}
		return;
	}
	EndFallback(client, false);
	AnnounceClient(client);
}

/**
 * A client Steam validated as `id` is announced: anybody else counted as that player while Steam had not
 * validated them (an IP match, an unvalidated id) is not them. Their session ends before this one opens, and they
 * are not asked about again on this connection - the daemon would refuse it, `id` being online.
 */
void ReleaseFallbacksOf(int client, const char[] id)
{
	for (int other = 1; other <= MaxClients; other++)
	{
		if (other == client || !g_Clients[other].announced || !IsFallbackIdentity(other) || !StrEqual(g_Clients[other].id, id))
			continue;
		EndFallback(other, false);
		g_Clients[other].unvalidatedAsked = true;
	}
}

/** A human in game with no id, PS_UNVALIDATED_WAIT seconds after joining, never asked about on this connection. */
bool ShouldAskAboutUnvalidated(int client, float now)
{
	if (!g_Clients[client].connected || g_Clients[client].unvalidatedAsked || g_Clients[client].identity != view_as<int>(PulseStatsIdentity_None))
		return false;
	if (!IsClientInGame(client) || IsFakeClient(client) || IsClientSourceTV(client) || IsClientReplay(client))
		return false;
	if (now - g_Clients[client].connectedAt < PS_UNVALIDATED_WAIT || now < g_Clients[client].nextAskAt
		|| g_Clients[client].askTries >= PS_UNVALIDATED_TRIES)
		return false;
	char id[PS_ID_SIZE];
	if (GetConnectedClientId(client, id, sizeof(id)))
	{
		AnnounceClient(client);                   // validated after all, and not announced: do it now
		return false;
	}
	return true;
}

/**
 * Ask the daemon about a human Steam has not validated. Only what the server's UnvalidatedPlayers needs goes:
 * their address for an IP match (1), the SteamID their client announced for 1 (a reason to refuse an IP match
 * that would be somebody else, never their identity there) and 3 (their identity), neither for 2. The reply
 * (Core_OnUnvalidatedReply) is what their events go by.
 */
void AskAboutUnvalidated(int client)
{
	g_Clients[client].unvalidatedAsked = true;
	g_Clients[client].askTries++;
	int userid = GetClientUserId(client);
	JSON_Object player = new JSON_Object();
	player.SetInt("userid", userid);
	char name[MAX_NAME_LENGTH];
	GetClientName(client, name, sizeof(name));
	player.SetString("name", name);
	char value[64];
	if (g_iUnvalidatedMode == 1 && GetClientIP(client, value, sizeof(value)))
		player.SetString("ip", value);
	// the id the engine has for them without Steam's word; the daemon takes a SteamID64 and nothing else
	if ((g_iUnvalidatedMode == 1 || g_iUnvalidatedMode == 3) && GetClientAuthId(client, AuthId_SteamID64, value, sizeof(value), false))
		player.SetString("steamid", value);
	if (g_Clients[client].counted)
		player.SetBool("resumed", true);
	player.SetBool("alive", !IsSpectating(client) && IsPlayerAlive(client));

	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", "unvalidated");
	push.SetObject("player", player);
	int size = JsonSize(push) + 1;
	char[] buffer = new char[size];
	EncodeJson(push, buffer, size);
	json_cleanup_and_delete(push);
	SendRequest("push", buffer, null, Core_OnUnvalidatedReply, userid);
}

/** The daemon could not answer about `userid` (refused, or failed): asked again later, a few times at most. */
void RetryUnvalidated(int userid)
{
	int client = GetClientOfUserId(userid);
	if (client < 1 || client > MaxClients || g_Clients[client].identity != view_as<int>(PulseStatsIdentity_None))
		return;
	g_Clients[client].unvalidatedAsked = false;
	g_Clients[client].nextAskAt = GetEngineTime() + PS_UNVALIDATED_RETRY;
}

/**
 * The daemon's answer about an unvalidated client: {"accepted": 1, "identity": "ip_match" | "anonymous" |
 * "unvalidated", "unique_id": "..."}, or {"accepted": 0, "reason": "..."} - they stay without an id.
 *
 * An IP match or an unvalidated id is only an offer: nothing exists under it on the daemon until the core takes it
 * with a `connect` that says the identity (TakeOfferedId). So when Steam validated the client while the answer was
 * on its way, or that player joined, the offer is simply not taken - no connection, no session was counted.
 */
public void Core_OnUnvalidatedReply(int requestId, bool success, const char[] response, any userid)
{
	if (!success)
	{
		RetryUnvalidated(userid);                 // refused past the daemon's rate limit, or the connection dropped
		return;
	}
	JSON_Object reply = json_decode(response);
	if (reply == null)
		return;
	JSON_Object data = reply.GetObject("data");
	char id[PS_ID_SIZE], identity[16], reason[24];
	bool accepted = data != null && data.GetInt("accepted", 0) == 1 && data.GetString("unique_id", id, sizeof(id))
		&& data.GetString("identity", identity, sizeof(identity));
	if (data != null)
		data.GetString("reason", reason, sizeof(reason));
	json_cleanup_and_delete(reply);
	if (!accepted || id[0] == '\0')
	{
		if (StrEqual(reason, "error"))
			RetryUnvalidated(userid);
		return;
	}

	int client = GetClientOfUserId(userid);
	int kind = StrEqual(identity, "ip_match") ? view_as<int>(PulseStatsIdentity_IpMatch)
		: StrEqual(identity, "anonymous") ? view_as<int>(PulseStatsIdentity_Anonymous)
		: StrEqual(identity, "unvalidated") ? view_as<int>(PulseStatsIdentity_Unvalidated) : view_as<int>(PulseStatsIdentity_None);
	// they left, Steam validated them meanwhile, or somebody is known by that id now (that player joined): not taken
	if (client < 1 || client > MaxClients || kind == view_as<int>(PulseStatsIdentity_None) || !g_Clients[client].connected
		|| g_Clients[client].identity != view_as<int>(PulseStatsIdentity_None) || FindClientWithDaemonId(id, client) > 0)
		return;
	strcopy(g_Clients[client].id, PS_ID_SIZE, id);
	g_Clients[client].identity = kind;
	g_Clients[client].userid = userid;
	g_Clients[client].taking = false;
	if (kind != view_as<int>(PulseStatsIdentity_Anonymous))
		TakeOfferedId(client);                    // an anonymous name has no session: nothing more is pushed
}

/**
 * Take the id the daemon offered for `client`: a `connect` like PushPlayerConnect's, with the identity, which the
 * daemon opens only if its offer still holds (Core_OnTakeReply). The session's pushes (state, alive) follow it
 * from here, as for any session.
 */
void TakeOfferedId(int client)
{
	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", g_Clients[client].id);
	char name[MAX_NAME_LENGTH];
	GetClientName(client, name, sizeof(name));
	player.SetString("name", name);
	player.SetInt("userid", g_Clients[client].userid);
	player.SetBool("bot", false);
	player.SetString("identity", g_Clients[client].identity == view_as<int>(PulseStatsIdentity_IpMatch) ? "ip_match" : "unvalidated");
	char ip[64];
	if (GetClientIP(client, ip, sizeof(ip)))
		player.SetString("ip", ip);
	if (g_Clients[client].counted)
		player.SetBool("resumed", true);
	g_Clients[client].alive = !IsSpectating(client) && IsPlayerAlive(client);
	player.SetBool("alive", g_Clients[client].alive);

	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", "connect");
	push.SetObject("player", player);
	int size = JsonSize(push) + 1;
	char[] buffer = new char[size];
	EncodeJson(push, buffer, size);
	json_cleanup_and_delete(push);
	SendRequest("push", buffer, null, Core_OnTakeReply, g_Clients[client].userid);
	// not their id for the events yet (Core_GetClientIdentity): only once the daemon opened it, so no event is ever
	// built under an id the daemon then refuses - it would credit that player without a session (a late event)
	g_Clients[client].taking = true;
	g_Clients[client].announced = true;
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");
}

/** The daemon opened the offered id ({"accepted": 1}), or no longer could: then the client has no id again. */
public void Core_OnTakeReply(int requestId, bool success, const char[] response, any userid)
{
	bool opened = false;
	JSON_Object reply = success ? json_decode(response) : null;
	if (reply != null)
	{
		JSON_Object data = reply.GetObject("data");
		opened = data != null && data.GetInt("accepted", 0) > 0;
		json_cleanup_and_delete(reply);
	}
	int client = GetClientOfUserId(userid);
	if (client >= 1 && client <= MaxClients)
		g_Clients[client].taking = false;
	if (client < 1 || client > MaxClients || !g_Clients[client].announced)
		return;                                   // left, or Steam validated them as somebody else since
	if (opened)
	{
		g_Clients[client].counted = true;         // also when Steam validated them since as that very account
		return;
	}
	if (g_Clients[client].identity == view_as<int>(PulseStatsIdentity_Steam))
	{
		// Steam validated them as that account while the offer was refused: their `validated` found no session,
		// so they are announced now, as anybody Steam validated
		g_Clients[client].announced = false;
		AnnounceClient(client);
		return;
	}
	if (g_Clients[client].identity != view_as<int>(PulseStatsIdentity_IpMatch)
		&& g_Clients[client].identity != view_as<int>(PulseStatsIdentity_Unvalidated))
		return;
	g_Clients[client].announced = false;
	g_Clients[client].identity = view_as<int>(PulseStatsIdentity_None);
	g_Clients[client].id[0] = '\0';
	// the offer no longer held (that player joined, it expired), or the push was refused: asked again later
	RetryUnvalidated(userid);
}

/**
 * The id the daemon knows `client` by, and how (PulseStats_GetClientIdentity): what every event names them with.
 * A bot is BOT_<name>; a human the SteamID Steam validated, or what the daemon chose for them while it has not.
 */
PulseStatsIdentity Core_GetClientIdentity(int client, char[] buffer, int maxlen)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return PulseStatsIdentity_None;
	// SourceTV and Replay are fake clients that never play: they are not players (no id, no session, no stats)
	if (IsClientSourceTV(client) || IsClientReplay(client))
		return PulseStatsIdentity_None;
	if (IsFakeClient(client))
	{
		char name[MAX_NAME_LENGTH];
		if (!GetClientName(client, name, sizeof(name)))
			return PulseStatsIdentity_None;
		FormatEx(buffer, maxlen, "BOT_%s", name);
		return PulseStatsIdentity_Steam;
	}
	// #737: an offered id is theirs once the daemon took it (not while `taking`): until then they have none
	if (IsFallbackIdentity(client) && g_Clients[client].id[0] != '\0' && !g_Clients[client].taking)
	{
		strcopy(buffer, maxlen, g_Clients[client].id);
		return view_as<PulseStatsIdentity>(g_Clients[client].identity);
	}
	return GetClientAuthId(client, AuthId_SteamID64, buffer, maxlen) ? PulseStatsIdentity_Steam : PulseStatsIdentity_None;
}

public any Native_GetClientIdentity(Handle plugin, int numParams)
{
	int maxlen = GetNativeCell(3);
	if (maxlen <= 0)
		return PulseStatsIdentity_None;
	char[] buffer = new char[maxlen];
	PulseStatsIdentity identity = Core_GetClientIdentity(GetNativeCell(1), buffer, maxlen);
	if (identity == PulseStatsIdentity_None)
		buffer[0] = '\0';
	SetNativeString(2, buffer, maxlen);
	return identity;
}

public void OnPlayerRunCmdPost(int client, int buttons, int impulse, const float vel[3], const float angles[3], int weapon, int subtype, int cmdnum, int tickcount, int seed, const int mouse[2])
{
	if (buttons != g_Clients[client].lastButtons || angles[0] != g_Clients[client].lastPitch || angles[1] != g_Clients[client].lastYaw)
	{
		g_Clients[client].lastButtons = buttons;
		g_Clients[client].lastPitch = angles[0];
		g_Clients[client].lastYaw = angles[1];
		MarkClientActive(client);
	}
}

/**
 * Typing is being there. A player writing in chat presses no button the engine reports and does not move their
 * view, so input alone called them AFK in the middle of a sentence - and their session stopped counting that
 * time as active. Any client command counts too, which covers the menus: picking an item in a `!top` menu is a
 * `menuselect` command, and voting is a `vote` one.
 */
public Action OnClientSayCommand(int client, const char[] command, const char[] args)
{
	if (client >= 1 && client <= MaxClients)
		MarkClientActive(client);
	return Plugin_Continue;
}

public Action OnClientCommand(int client, int argc)
{
	if (client >= 1 && client <= MaxClients)
		MarkClientActive(client);
	return Plugin_Continue;
}

public Action Timer_PlayerStates(Handle timer)
{
	if (!g_bReady)
		return Plugin_Continue;
	CheckServerInfo();
	float now = GetEngineTime();
	float afkTime = g_cvAfkTime.FloatValue;
	char state[PS_STATE_SIZE];
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_iUnvalidatedMode > 0 && ShouldAskAboutUnvalidated(client, now))
			AskAboutUnvalidated(client);

		// a client whose session is open but who is still loading is in no team and sends no input: they keep
		// the "active" their session started with until they are in game and this can read something true
		if (!g_Clients[client].announced || !IsClientInGame(client))
			continue;
		CheckClan(client, now);
		if (IsSpectating(client))                             // no team yet, or the spectators
			strcopy(state, sizeof(state), "spec");
		else if (afkTime > 0.0 && !IsFakeClient(client) && now - g_Clients[client].lastActive >= afkTime)
			strcopy(state, sizeof(state), "afk");
		else
			strcopy(state, sizeof(state), "active");
		if (!StrEqual(state, g_Clients[client].state))
		{
			char previous[PS_STATE_SIZE];
			strcopy(previous, sizeof(previous), g_Clients[client].state);
			strcopy(g_Clients[client].state, PS_STATE_SIZE, state);
			JSON_Object player = new JSON_Object();
			player.SetString("unique_id", g_Clients[client].id);
			player.SetString("state", state);
			PushPlayer("state", player);

			// and tell the game plugins, so none of them has to time input again to learn the same thing
			Call_StartForward(g_fwdOnClientState);
			Call_PushCell(client);
			Call_PushString(previous);
			Call_PushString(state);
			Call_Finish();
		}
	}
	return Plugin_Continue;
}

/**
 * The event's name is used for a client who is still loading: they have no GetClientName yet. Once they are in game
 * it is the name they have now, which is no longer the event's when they renamed themselves.
 *
 * `resumed` says the daemon was told about this visit before: the connection dropped (or the plugin was
 * reloaded) and the session is announced again. The daemon opens it without firing `player_connect`, so it is
 * not counted as a connection nor announced in the chat a second time. A client who joined while the link was
 * down was never pushed, so their first push is a real connect.
 *
 * `alive` is how the session starts: somebody announced in the middle of a round is alive already, and the next push
 * about it (SetClientAlive) only comes when it changes.
 */
void PushPlayerConnect(int client)
{
	char name[MAX_NAME_LENGTH];
	strcopy(name, sizeof(name), g_Clients[client].name);
	if (name[0] == '\0' || IsClientInGame(client))
		GetClientName(client, name, sizeof(name));
	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", g_Clients[client].id);
	player.SetString("name", name);
	g_Clients[client].userid = GetClientUserId(client);
	player.SetInt("userid", g_Clients[client].userid);
	player.SetBool("bot", IsFakeClient(client));
	char ip[64];
	if (!IsFakeClient(client) && GetClientIP(client, ip, sizeof(ip)))
		player.SetString("ip", ip);
	// their clan (#304): cl_clanid is a userinfo cvar, so the server has it without asking the client
	char clanId[PS_CLAN_SIZE];
	if (!IsFakeClient(client) && GetClientInfo(client, "cl_clanid", clanId, sizeof(clanId)))
	{
		player.SetString("clan_id", clanId);
		strcopy(g_Clients[client].clanId, PS_CLAN_SIZE, clanId);
		AddClanNames(client, player);
	}
	if (g_Clients[client].counted)
		player.SetBool("resumed", true);
	g_Clients[client].alive = IsClientInGame(client) && !IsSpectating(client) && IsPlayerAlive(client);
	player.SetBool("alive", g_Clients[client].alive);
	PushPlayer("connect", player);
	g_Clients[client].announced = true;
	g_Clients[client].counted = true;
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");    // a new session starts active; the state timer updates it
}

/** push {"type": "player", "action": action, "player": player}. Takes ownership of `player`. */
void PushPlayer(const char[] action, JSON_Object player)
{
	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", action);
	push.SetObject("player", player);
	// as large as it is: a push that was cut is refused, and the player would have no session for their whole visit
	int size = JsonSize(push) + 1;
	char[] buffer = new char[size];
	EncodeJson(push, buffer, size);
	json_cleanup_and_delete(push);
	SendRequest("push", buffer);
}

/**
 * The slots a player can take. SourceTV and Replay hold one of MaxClients each and are not players: a full server of
 * 64 with SourceTV showed 64 / 65. tv_enable counts before its client is there, which is some time after the map starts.
 */
int GetPlayerSlots()
{
	bool tv, replay;
	for (int client = 1; client <= MaxClients; client++)
	{
		if (!IsClientConnected(client))
			continue;
		if (IsClientSourceTV(client))
			tv = true;
		else if (IsClientReplay(client))
			replay = true;
	}
	if (!tv)
	{
		ConVar enabled = FindConVar("tv_enable");
		tv = enabled != null && enabled.BoolValue;
	}
	return MaxClients - (tv ? 1 : 0) - (replay ? 1 : 0);
}

/**
 * The server's name, which the panel can take instead of a fixed one. Read again every few seconds rather than on the
 * convar's change: a plugin may write it many times a second.
 */
void GetHostname(char[] buffer, int maxlen)
{
	buffer[0] = '\0';
	ConVar hostname = FindConVar("hostname");
	if (hostname != null)
		hostname.GetString(buffer, maxlen);
}

/** Tell the daemon the slots and the hostname when they are not what it was told. */
void CheckServerInfo()
{
	if (!g_bReady)
		return;
	char hostname[PS_HOSTNAME_SIZE];
	GetHostname(hostname, sizeof(hostname));
	if (GetPlayerSlots() != g_iSlotsSent || !StrEqual(hostname, g_sHostnameSent))
		PushServerInfo();
}

/**
 * The core only knows max_players and the hostname; the map is a game plugin's "current_map" info (pulsestats_game.inc).
 *
 * `withPause` (the handshake, #753): the state the events not sent yet start from - the side of the first one
 * still queued (they are all unprocessed after the handshake's last_seq), or the current one when there is none.
 * Not the current state: a pause item still in the queue is what changes it, in its place among the events.
 */
void PushServerInfo(bool withPause = false)
{
	JSON_Object server = new JSON_Object();
	g_iSlotsSent = GetPlayerSlots();
	server.SetInt("max_players", g_iSlotsSent);
	GetHostname(g_sHostnameSent, sizeof(g_sHostnameSent));
	server.SetString("hostname", g_sHostnameSent);
	if (withPause)
	{
		bool queued = g_alEvents.Length > 0;
		bool paused = queued ? view_as<bool>(g_alEvents.Get(0, PS_EVENT_PAUSED_BLOCK)) : g_bPaused;
		server.SetBool("ranking_paused", paused);
		// the start of THAT pause: the current one may have ended since (resumed while the daemon was down)
		int since = queued ? g_iHeadPauseSince : g_iPausedSince;
		if (paused)
			server.SetInt("paused_since", since > 0 ? since : GetTime());
	}
	JSON_Object push = new JSON_Object();
	push.SetString("type", "server");
	push.SetObject("server", server);
	char buffer[2048];                         // every byte of the hostname may take six in JSON
	EncodeJson(push, buffer, sizeof(buffer));
	json_cleanup_and_delete(push);
	SendRequest("push", buffer);
}

// ==================================================================================================
// JSON encoding
// ==================================================================================================
// The core's own and not sm-json's Encode, which is wrong about the text players choose (names, chat, clans):
//   - a byte that is not UTF-8 (a name or a chat line cut inside a character, a cfg saved as ANSI) makes its buffer
//     too small, and the end of the text can be cut inside an escape: the push is not valid JSON any more, and the
//     daemon closes the connection on it;
//   - a character past U+FFFF (an emoji) is written as another one;
//   - a control character is left as it is, which is not valid JSON either.
// This one writes UTF-8 as it is, which is what the daemon reads, and takes one pass.

/**
 * Encode `value`. Returns the length of its whole text, as snprintf does: when that is maxlen or more, the text in
 * the buffer is cut and must not be used.
 */
int EncodeJson(JSON_Object value, char[] buffer, int maxlen)
{
	int pos = 0;
	WriteJson(value, buffer, maxlen, pos);
	if (maxlen > 0)
		buffer[pos < maxlen ? pos : maxlen - 1] = '\0';
	return pos;
}

/** The length of its text: a buffer of this + 1 fits it. */
int JsonSize(JSON_Object value)
{
	char none[1];
	return EncodeJson(value, none, 0);
}

// what these write past maxlen is only counted

void WriteJson(JSON_Object value, char[] buffer, int maxlen, int &pos)
{
	bool isArray = value.IsArray;
	WriteJsonText(isArray ? "[" : "{", buffer, maxlen, pos);
	int length = value.Length;
	bool first = true;
	for (int i = 0; i < length; i++)
	{
		int keySize = value.GetKeySize(i);
		char[] key = new char[keySize];
		value.GetKey(i, key, keySize);
		JSONCellType type = value.GetType(key);
		if (type == JSON_Type_Invalid)
			continue;

		if (!first)
			WriteJsonText(",", buffer, maxlen, pos);
		first = false;
		if (!isArray)
		{
			WriteJsonString(key, buffer, maxlen, pos);
			WriteJsonText(":", buffer, maxlen, pos);
		}

		char number[64];                                 // the longest is a float: 39 digits, the point and 6 more
		switch (type)
		{
			case JSON_Type_String:
			{
				int size = value.GetSize(key);
				char[] text = new char[size];
				value.GetString(key, text, size);
				WriteJsonString(text, buffer, maxlen, pos);
			}
			case JSON_Type_Int:
			{
				IntToString(value.GetInt(key), number, sizeof(number));
				WriteJsonText(number, buffer, maxlen, pos);
			}
#if SM_INT64_SUPPORTED
			case JSON_Type_Int64:
			{
				int int64[2];
				value.GetInt64(key, int64);
				Int64ToString(int64, number, sizeof(number));
				WriteJsonText(number, buffer, maxlen, pos);
			}
#endif
			case JSON_Type_Float:
			{
				FormatJsonFloat(value.GetFloat(key), number, sizeof(number));
				WriteJsonText(number, buffer, maxlen, pos);
			}
			case JSON_Type_Bool:
				WriteJsonText(value.GetBool(key) ? "true" : "false", buffer, maxlen, pos);
			case JSON_Type_Object:
			{
				JSON_Object child = value.GetObject(key);
				if (child != null)
					WriteJson(child, buffer, maxlen, pos);
				else
					WriteJsonText("null", buffer, maxlen, pos);
			}
		}
	}
	WriteJsonText(isArray ? "]" : "}", buffer, maxlen, pos);
}

/** "1.5", "2.0"; null for what JSON has no number for (NaN, infinity: every bit of the exponent is set). */
void FormatJsonFloat(float value, char[] buffer, int maxlen)
{
	if ((view_as<int>(value) & 0x7F800000) == 0x7F800000)
	{
		strcopy(buffer, maxlen, "null");
		return;
	}
	FloatToString(value, buffer, maxlen);
	int last = strlen(buffer) - 1;
	while (last > 1 && buffer[last] == '0' && buffer[last - 1] != '.')
		buffer[last--] = '\0';
}

/** Text that needs no escape. */
void WriteJsonText(const char[] text, char[] buffer, int maxlen, int &pos)
{
	if (pos < maxlen)
		strcopy(buffer[pos], maxlen - pos, text);
	pos += strlen(text);
}

/** A quoted string, valid JSON and valid UTF-8 whatever bytes `text` has: a broken character becomes one '?'. */
void WriteJsonString(const char[] text, char[] buffer, int maxlen, int &pos)
{
	WriteJsonText("\"", buffer, maxlen, pos);
	int i = 0;
	while (text[i] != '\0')
	{
		int c = text[i];
		int bytes = 1;
		if (c >= 0x80)
		{
			bytes = Utf8Length(text[i]);
			if (bytes == 0)
			{
				WriteJsonText("?", buffer, maxlen, pos);
				i++;
				while ((text[i] & 0xC0) == 0x80)         // the rest of the broken character
					i++;
				continue;
			}
		}
		else if (c == '"' || c == '\\')
			WriteJsonText("\\", buffer, maxlen, pos);
		else if (c < 0x20)
		{
			int digit = c & 0x0F;
			WriteJsonText(c < 0x10 ? "\\u000" : "\\u001", buffer, maxlen, pos);
			if (pos < maxlen)
				buffer[pos] = digit < 10 ? '0' + digit : 'a' + digit - 10;
			pos++;
			i++;
			continue;
		}
		for (int end = i + bytes; i < end; i++)
		{
			if (pos < maxlen)
				buffer[pos] = text[i];
			pos++;
		}
	}
	WriteJsonText("\"", buffer, maxlen, pos);
}

/**
 * How many bytes the UTF-8 character at the start of `text` (a byte of 0x80 or more) has; 0 when it is not one.
 * The terminating zero continues no character, so a text that ends inside one is never read past its end.
 */
int Utf8Length(const char[] text)
{
	int lead = text[0];
	if (lead < 0xC2 || lead > 0xF4)
		return 0;
	int bytes = lead < 0xE0 ? 2 : (lead < 0xF0 ? 3 : 4);
	for (int i = 1; i < bytes; i++)
	{
		if ((text[i] & 0xC0) != 0x80)
			return 0;
	}
	// the second byte tells what is not a character: written longer than it is, a surrogate, past U+10FFFF
	int second = text[1];
	if ((lead == 0xE0 && second < 0xA0) || (lead == 0xED && second > 0x9F)
		|| (lead == 0xF0 && second < 0x90) || (lead == 0xF4 && second > 0x8F))
		return 0;
	return bytes;
}

// ==================================================================================================
// Helpers
// ==================================================================================================
bool IsJsonObject(const char[] text)
{
	JSON_Object parsed = json_decode(text);
	if (parsed == null)
		return false;
	bool isObject = !parsed.IsArray;
	json_cleanup_and_delete(parsed);
	return isObject;
}

bool IsValidEventName(const char[] name)
{
	if (!IsCharAlpha(name[0]))
		return false;
	for (int i = 1; name[i] != '\0'; i++)
	{
		if (!IsCharAlpha(name[i]) && !IsCharNumeric(name[i]) && name[i] != '_')
			return false;
	}
	return true;
}

/** "error" is a string in the handshake reply and {"message": "..."} in request replies. */
void GetReplyError(JSON_Object reply, char[] buffer, int maxlen)
{
	strcopy(buffer, maxlen, "no error message");
	if (!reply.HasKey("error"))
		return;
	if (reply.GetType("error") == JSON_Type_String)
	{
		reply.GetString("error", buffer, maxlen);
		return;
	}
	JSON_Object error = reply.GetObject("error");
	if (error != null)
		error.GetString("message", buffer, maxlen);
}

/** A JSON number can arrive as an int (40) or a float (40.0). */
float GetJsonFloat(JSON_Object source, const char[] key, float defaultValue)
{
	if (!source.HasKey(key))
		return defaultValue;
	JSONCellType type = source.GetType(key);
	if (type == JSON_Type_Float)
		return source.GetFloat(key);
	if (type == JSON_Type_Int)
		return float(source.GetInt(key));
	return defaultValue;
}

/**
 * True for a client in no team yet or in the spectators. The spectators are team 1 in nearly every Source game,
 * but not in all of them (Insurgency: Modern Infantry Combat plays 1 and 2 and watches from 3): the team is the
 * one the game calls "Spectator", found once per map, and 1 when no team has that name.
 */
bool IsSpectating(int client)
{
	int team = GetClientTeam(client);
	if (team <= 0)
		return true;
	if (g_iSpectatorTeam < 0)
	{
		g_iSpectatorTeam = 1;
		char name[32];
		for (int index = 1; index < GetTeamCount(); index++)
		{
			GetTeamName(index, name, sizeof(name));
			if (StrContains(name, "spectat", false) != -1)
			{
				g_iSpectatorTeam = index;
				break;
			}
		}
	}
	return team == g_iSpectatorTeam;
}

// ==================================================================================================
// The ranking pause of an event (#753)
// ==================================================================================================
/**
 * Pause or resume the ranking. True when the state changed. Pausing while paused changes nothing but renews the
 * pause (sm_pulsestats_pause_map_grace); resuming while not paused does nothing.
 *
 * The pause item is queued before the state moves, so it carries the side it closes; every event queued after it
 * carries the new one. PulseStats_OnRankingPauseChanged comes last, once the state has moved, for the game plugins
 * to drop what they were adding up (hits, shots, streaks): nothing pending when it starts may count.
 */
bool SetRankingPaused(bool paused)
{
	int now = GetTime();
	if (paused)
		g_iPauseRenewed = now;
	if (paused == g_bPaused)
		return false;

	char data[32];
	FormatEx(data, sizeof(data), "{\"paused\":%s}", paused ? "true" : "false");
	QueueEvent(GetMyHandle(), PS_PAUSE_EVENT, data, true, INVALID_FUNCTION, 0, true);
	g_bPaused = paused;
	g_iPausedSince = paused ? now : 0;
	g_iLastPauseReminder = now;
	if (g_cvPaused.BoolValue != paused)
		g_cvPaused.SetBool(paused);              // OnPausedChanged finds the state already there
	LogMessage("PulseStats ranking %s", paused ? "paused: nothing played from now on counts" : "resumed");

	Call_StartForward(g_fwdOnRankingPause);
	Call_PushCell(paused);
	Call_Finish();
	return true;
}

/** sm_pulsestats_paused set from a cfg or the console. Setting it to what it already is does not renew a pause. */
public void OnPausedChanged(ConVar convar, const char[] oldValue, const char[] newValue)
{
	SetRankingPaused(convar.BoolValue);
}

/** The reminder to the admins, and the two ways a pause ends by itself. */
public Action Timer_RankingPause(Handle timer)
{
	if (!g_bPaused)
		return Plugin_Continue;
	int now = GetTime();
	int timeout = g_cvPauseTimeout.IntValue;
	if (timeout > 0 && now - g_iPausedSince >= timeout * 60)
	{
		SetRankingPaused(false);
		TellPauseAdmins("[PulseStats] The ranking pause ended by itself after %d min (sm_pulsestats_pause_timeout).", timeout);
		return Plugin_Continue;
	}
	int grace = g_cvPauseMapGrace.IntValue;
	if (grace > 0 && g_iPauseRenewed < g_iMapStartedAt && now - g_iMapStartedAt >= grace * 60)
	{
		SetRankingPaused(false);
		TellPauseAdmins("[PulseStats] The ranking pause ended: it was not renewed in the first %d min of this map (sm_pulsestats_pause_map_grace).", grace);
		return Plugin_Continue;
	}
	int reminder = g_cvPauseReminder.IntValue;
	if (reminder > 0 && now - g_iLastPauseReminder >= reminder * 60)
	{
		g_iLastPauseReminder = now;
		TellPauseAdmins("[PulseStats] The ranking has been paused for %d min. sm_pulsestats_pause 0 resumes it.", (now - g_iPausedSince) / 60);
	}
	return Plugin_Continue;
}

/** A chat line to every admin who may use sm_pulsestats_pause, and the server log. */
void TellPauseAdmins(const char[] format, any ...)
{
	char message[256];
	VFormat(message, sizeof(message), format, 2);
	LogMessage("%s", message);
	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client) && !IsFakeClient(client)
			&& CheckCommandAccess(client, "sm_pulsestats_pause", ADMFLAG_CONVARS))
			PrintToChat(client, "%s", message);
	}
}

// ==================================================================================================
// The start hold (#736)
// ==================================================================================================
/**
 * Release the hold once sm_pulsestats_start_hold seconds have passed on the startup map, as the cfg sets it: not
 * before the cfg was read, nor once the map ended (OnMapEnd decided). Every 0.25 s from Timer_SendEvents.
 */
void CheckStartHold()
{
	if (!g_bStartHold || g_bStartHoldLeft || !g_bStartHoldTimed)
		return;
	if (GetEngineTime() - g_fStartHoldSince >= g_cvStartHold.FloatValue)
		ReleaseStartHold();
}

/** A shorter hold (0: none) takes effect at once, a longer one keeps holding: the startup map is still on. */
public void OnStartHoldChanged(ConVar convar, const char[] oldValue, const char[] newValue)
{
	CheckStartHold();
}

/** The server stayed on its startup map: what was held goes as it was queued, with its own times and order. */
void ReleaseStartHold()
{
	g_bStartHold = false;
	if (g_alEvents.Length > 0)
		LogMessage("PulseStats start hold over: the startup map's %d event(s) go to the daemon as they were queued", g_alEvents.Length);
	SendQueuedEvents();
}

/**
 * The startup map ended within the hold: everything queued since the server started is dropped, unsent and unnumbered
 * - the game plugins' map_start, round_start and map_end, and the events of any other plugin, all share that fate.
 * Their callbacks get "dropped". The daemon never heard of that map: no map or round period, no `played`. A player's
 * session is not queued (its pushes go at once), so it goes on into the next map.
 *
 * A pause set or ended during the hold (a cfg of the server start) loses its item with the rest: the daemon is told
 * the state the queue starts from instead, exactly as after a full queue.
 */
void DropStartHold()
{
	g_bStartHold = false;
	g_bStartHoldLeft = false;
	int count = g_alEvents.Length;
	LogMessage("PulseStats: the server left its startup map within sm_pulsestats_start_hold (%.0f s): its %d event(s) are dropped",
		g_cvStartHold.FloatValue, count);
	if (DropFirstEvents(count, "dropped", "the server left its startup map within sm_pulsestats_start_hold") && g_bReady)
		PushServerInfo(true);
}
