/**
 * PulseStats (Core)
 *
 * Connects the game server to the PulseStats daemon and gives game plugins a small API (include/pulsestats.inc).
 *
 * Wire format (both directions): 4 bytes big-endian length + a UTF-8 JSON object.
 *   1. handshake: {"token": "...", "version": 1}  ->  {"success": true, "id": 1, "last_seq": 41, "heartbeat": 40.0, ...}
 *   2. requests:  {"request_id": 7, "method": "push", "push": {...}}  ->  {"request_id": 7, "success": true, "data": {...}}
 *
 * What the core does for every game:
 *   - authenticates, sends a ping every `heartbeat` seconds, reconnects after sm_pulsestats_reconnect_delay seconds;
 *   - pushes player connect / disconnect / state (active, afk, spec) and max_players (the map is a game plugin's
 *     "current_map" info, see PulseStats_PushCurrentMap in pulsestats_game.inc);
 *   - numbers events (seq), sends them in batches, and after a reconnection sends again the ones above the daemon's
 *     last_seq. The queue keeps the most recent events while the daemon is unreachable.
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
#define PS_RECEIVE_BUFFER     262144      // bytes kept while a frame is incomplete (the daemon's replies are small)
#define PS_EVENT_NAME         64
#define PS_EVENT_DATA         768
#define PS_EVENTS_PER_PUSH    500         // the daemon accepts up to 1000 events in one push
#define PS_ID_SIZE            32
#define PS_STATE_SIZE         8
#define PS_AUTH_RETRY_DELAY   60.0        // a refused token: retry slowly (the daemon blocks an IP after 5 failures/minute)

enum struct QueuedEvent
{
	int seq;                              // 0 until the event is sent for the first time
	int time;                             // unix seconds
	char name[PS_EVENT_NAME];
	char data[PS_EVENT_DATA];
}

enum struct ClientInfo
{
	bool announced;                       // the daemon has a session for this client (push player connect was sent)
	char id[PS_ID_SIZE];                  // SteamID64 or BOT_<userid>
	char state[PS_STATE_SIZE];            // the last state pushed: active / afk / spec
	float lastActive;                     // GetGameTime() of the last input
	int lastButtons;
	float lastYaw;
	float lastPitch;
}

public Plugin myinfo =
{
	name        = "PulseStats (Core)",
	author      = "Dolly",
	description = "Connects the server to the PulseStats daemon",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvHost;
ConVar g_cvPort;
ConVar g_cvToken;
ConVar g_cvReconnectDelay;
ConVar g_cvQueueSize;
ConVar g_cvAfkTime;

GlobalForward g_fwdOnStart;
GlobalForward g_fwdOnStop;

Socket g_Socket = null;
bool g_bConnected;                        // TCP connected
bool g_bReady;                            // the daemon accepted the token
bool g_bAuthRefused;
int g_iServerId = -1;
float g_fHeartbeat = 40.0;
Handle g_hReconnectTimer = null;
Handle g_hPingTimer = null;

char g_sReceive[PS_RECEIVE_BUFFER];
int g_iReceived;

int g_iLastRequestId;
StringMap g_smCallbacks;                  // request id -> DataPack (plugin, function, data)

ArrayList g_alEvents;                     // QueuedEvent, oldest first
int g_iSentEvents;                        // the first g_iSentEvents entries were sent on this connection
int g_iNextSeq = 1;
bool g_bQueueFullWarned;

ClientInfo g_Clients[MAXPLAYERS + 1];

// ==================================================================================================
// Plugin
// ==================================================================================================
public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	CreateNative("RequestManager.Register", Native_Register);
	CreateNative("RequestManager.Push", Native_Push);
	CreateNative("RequestManager.Get", Native_Get);
	CreateNative("RequestManager.Trigger", Native_Trigger);
	CreateNative("RequestManager.Edit", Native_Edit);
	CreateNative("RequestManager.Ping", Native_Ping);
	CreateNative("PulseStats_PushEvent", Native_PushEvent);
	CreateNative("PulseStats_IsReady", Native_IsReady);
	CreateNative("PulseStats_GetServerId", Native_GetServerId);

	g_fwdOnStart = new GlobalForward("PulseStats_OnStart", ET_Ignore, Param_Cell);
	g_fwdOnStop = new GlobalForward("PulseStats_OnStop", ET_Ignore);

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
	AutoExecConfig(true, "pulsestats_core");

	RegAdminCmd("sm_pulsestats_status", Command_Status, ADMFLAG_RCON, "Show the connection to the PulseStats daemon.");
	RegAdminCmd("sm_pulsestats_reconnect", Command_Reconnect, ADMFLAG_RCON, "Connect to the PulseStats daemon again (after changing a cvar).");

	g_smCallbacks = new StringMap();
	g_alEvents = new ArrayList(sizeof(QueuedEvent));

	CreateTimer(0.25, Timer_SendEvents, _, TIMER_REPEAT);
	CreateTimer(5.0, Timer_PlayerStates, _, TIMER_REPEAT);

	for (int client = 1; client <= MaxClients; client++)     // late load
	{
		if (IsClientInGame(client) && IsClientAuthorized(client))
			OnClientPostAdminCheck(client);
	}
}

public void OnPluginEnd()
{
	CloseConnection();
}

public void OnMapStart()
{
	if (g_bReady)
		PushServerInfo();
}

public void OnConfigsExecuted()
{
	if (g_Socket == null && g_hReconnectTimer == null)
		Connect();
}

public void OnNotifyPluginUnloaded(Handle plugin)
{
	// never call back into a plugin that is gone
	StringMapSnapshot snapshot = g_smCallbacks.Snapshot();
	char key[16];
	for (int i = 0; i < snapshot.Length; i++)
	{
		snapshot.GetKey(i, key, sizeof(key));
		DataPack pack;
		if (!g_smCallbacks.GetValue(key, pack))
			continue;
		pack.Reset();
		if (view_as<Handle>(pack.ReadCell()) == plugin)
		{
			delete pack;
			g_smCallbacks.Remove(key);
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
	ReplyToCommand(client, "[PulseStats] %s:%d - %s, server id %d, %d queued event(s), %d sent on this connection, %d pending request(s)",
		host, g_cvPort.IntValue, g_bReady ? "ready" : (g_bConnected ? "authenticating" : "disconnected"),
		g_iServerId, g_alEvents.Length, g_iSentEvents, g_smCallbacks.Size);
	return Plugin_Handled;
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

	g_iReceived = 0;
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
	g_iReceived = 0;
	g_iSentEvents = 0;          // everything still queued is sent again on the next connection
	delete g_hPingTimer;

	for (int client = 1; client <= MaxClients; client++)
		g_Clients[client].announced = false;          // the daemon closed their sessions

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
	hello.Encode(buffer, sizeof(buffer));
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

// ==================================================================================================
// Framing
// ==================================================================================================
void SendFrame(const char[] payload, int length)
{
	if (!g_bConnected || g_Socket == null)
		return;
	char[] frame = new char[length + PS_HEADER_SIZE];
	frame[0] = (length >>> 24) & 0xFF;
	frame[1] = (length >>> 16) & 0xFF;
	frame[2] = (length >>> 8) & 0xFF;
	frame[3] = length & 0xFF;
	for (int i = 0; i < length; i++)
		frame[PS_HEADER_SIZE + i] = payload[i];
	g_Socket.Send(frame, length + PS_HEADER_SIZE);
}

public void OnSocketReceive(Socket socket, const char[] data, const int size, any arg)
{
	if (g_iReceived + size > PS_RECEIVE_BUFFER)
	{
		LogError("A reply of the PulseStats daemon is larger than %d bytes, reconnecting", PS_RECEIVE_BUFFER);
		DropConnection();
		return;
	}
	for (int i = 0; i < size; i++)
		g_sReceive[g_iReceived + i] = data[i];
	g_iReceived += size;

	// one receive can hold part of a frame or several frames
	while (g_iReceived >= PS_HEADER_SIZE)
	{
		int length = ((g_sReceive[0] & 0xFF) << 24) | ((g_sReceive[1] & 0xFF) << 16) | ((g_sReceive[2] & 0xFF) << 8) | (g_sReceive[3] & 0xFF);
		if (length <= 0 || length > PS_RECEIVE_BUFFER - PS_HEADER_SIZE)
		{
			LogError("Invalid frame from the PulseStats daemon (length %d), reconnecting", length);
			DropConnection();
			return;
		}
		if (g_iReceived < PS_HEADER_SIZE + length)
			return;

		char[] message = new char[length + 1];
		for (int i = 0; i < length; i++)
			message[i] = g_sReceive[PS_HEADER_SIZE + i];
		message[length] = '\0';

		int rest = g_iReceived - PS_HEADER_SIZE - length;
		for (int i = 0; i < rest; i++)
			g_sReceive[i] = g_sReceive[PS_HEADER_SIZE + length + i];
		g_iReceived = rest;

		HandleMessage(message);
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
	g_iServerId = reply.GetInt("id", -1);
	g_fHeartbeat = GetJsonFloat(reply, "heartbeat", 40.0);
	if (g_fHeartbeat < 1.0)
		g_fHeartbeat = 1.0;
	AcknowledgeEvents(reply.GetInt("last_seq", 0));
	g_hPingTimer = CreateTimer(g_fHeartbeat, Timer_Ping, _, TIMER_REPEAT);
	LogMessage("Connected to PulseStats as server #%d (%d event(s) to send)", g_iServerId, g_alEvents.Length);

	// the daemon forgot this server's sessions when the last connection dropped: tell it who is here
	PushServerInfo();
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_Clients[client].id[0] != '\0' && IsClientInGame(client))
			PushPlayerConnect(client);
	}

	Call_StartForward(g_fwdOnStart);
	Call_PushCell(g_iServerId);
	Call_Finish();

	SendQueuedEvents();
}

void HandleReply(JSON_Object reply, const char[] message)
{
	int requestId = reply.GetInt("request_id", -1);
	bool success = reply.GetBool("success", false);

	char key[16];
	IntToString(requestId, key, sizeof(key));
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
	int size = strlen(section) + 2 * strlen(method) + 64;
	char[] request = new char[size];
	if (section[0] == '\0')
		FormatEx(request, size, "{\"request_id\":%d,\"method\":\"%s\"}", id, method);
	else
		FormatEx(request, size, "{\"request_id\":%d,\"method\":\"%s\",\"%s\":%s}", id, method, method, section);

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
	return id;
}

void RunCallback(DataPack pack, int requestId, bool success, const char[] message)
{
	pack.Reset();
	Handle plugin = view_as<Handle>(pack.ReadCell());
	Function callback = pack.ReadFunction();
	any data = pack.ReadCell();
	delete pack;

	Call_StartFunction(plugin, callback);
	Call_PushCell(requestId);
	Call_PushCell(success);
	Call_PushString(message);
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

// ==================================================================================================
// Events
// ==================================================================================================
public any Native_PushEvent(Handle plugin, int numParams)
{
	QueuedEvent event;
	GetNativeString(1, event.name, sizeof(event.name));
	if (!IsValidEventName(event.name))
	{
		LogError("Invalid PulseStats event name '%s' (letters, digits and _, starting with a letter)", event.name);
		return false;
	}
	int length;
	GetNativeStringLength(2, length);
	if (length >= PS_EVENT_DATA)
	{
		LogError("The data of PulseStats event '%s' is too long (%d bytes, max %d)", event.name, length, PS_EVENT_DATA - 1);
		return false;
	}
	GetNativeString(2, event.data, sizeof(event.data));
	if (event.data[0] == '\0')
		strcopy(event.data, sizeof(event.data), "{}");
	else if (!IsJsonObject(event.data))
	{
		LogError("The data of PulseStats event '%s' is not a JSON object: %s", event.name, event.data);
		return false;
	}
	event.seq = 0;
	event.time = GetTime();
	g_alEvents.PushArray(event);

	int limit = g_cvQueueSize.IntValue;
	if (g_alEvents.Length > limit)
	{
		if (!g_bQueueFullWarned)
		{
			LogError("The PulseStats event queue is full (%d): the oldest events are dropped until the daemon is reachable", limit);
			g_bQueueFullWarned = true;
		}
		while (g_alEvents.Length > limit)
		{
			g_alEvents.Erase(0);
			if (g_iSentEvents > 0)
				g_iSentEvents--;
		}
	}
	return true;
}

/** The daemon processed every event up to `lastSeq`: drop them and resend the others. */
void AcknowledgeEvents(int lastSeq)
{
	if (g_iNextSeq <= lastSeq)
		g_iNextSeq = lastSeq + 1;
	QueuedEvent event;
	for (int i = g_alEvents.Length - 1; i >= 0; i--)
	{
		g_alEvents.GetArray(i, event);
		if (event.seq != 0 && event.seq <= lastSeq)
			g_alEvents.Erase(i);
	}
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
	QueuedEvent event;
	while (g_alEvents.Length > 0)
	{
		g_alEvents.GetArray(0, event);           // numbered events come first, in seq order
		if (event.seq == 0 || event.seq > storedSeq)
			break;
		g_alEvents.Erase(0);
		if (g_iSentEvents > 0)
			g_iSentEvents--;
	}
}

public Action Timer_SendEvents(Handle timer)
{
	SendQueuedEvents();
	return Plugin_Continue;
}

void SendQueuedEvents()
{
	if (!g_bReady)
		return;
	int total = g_alEvents.Length;
	if (g_iSentEvents >= total)
		return;
	int count = total - g_iSentEvents;
	if (count > PS_EVENTS_PER_PUSH)
		count = PS_EVENTS_PER_PUSH;

	int itemSize = PS_EVENT_NAME + PS_EVENT_DATA + 64;
	int size = count * itemSize + 128;
	char[] request = new char[size];
	int written = FormatEx(request, size, "{\"request_id\":%d,\"method\":\"push\",\"push\":{\"type\":\"event\",\"events\":[", NextRequestId());

	QueuedEvent event;
	char[] item = new char[itemSize];
	for (int i = 0; i < count; i++)
	{
		int index = g_iSentEvents + i;
		g_alEvents.GetArray(index, event);
		if (event.seq == 0)
		{
			event.seq = g_iNextSeq++;
			g_alEvents.SetArray(index, event);
		}
		if (i > 0)
			request[written++] = ',';
		FormatEx(item, itemSize, "{\"name\":\"%s\",\"seq\":%d,\"time\":%d,\"data\":%s}", event.name, event.seq, event.time, event.data);
		written += strcopy(request[written], size - written, item);
	}
	written += strcopy(request[written], size - written, "]}}");
	SendFrame(request, written);
	g_iSentEvents += count;
}

// ==================================================================================================
// Players and server
// ==================================================================================================
public void OnClientPostAdminCheck(int client)
{
	g_Clients[client].announced = false;
	if (!PulseStats_GetClientId(client, g_Clients[client].id, PS_ID_SIZE))
	{
		g_Clients[client].id[0] = '\0';
		return;
	}
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");
	g_Clients[client].lastActive = GetGameTime();
	if (g_bReady)
		PushPlayerConnect(client);
}

public void OnClientDisconnect(int client)
{
	if (g_bReady && g_Clients[client].announced)
	{
		JSON_Object player = new JSON_Object();
		player.SetString("unique_id", g_Clients[client].id);
		PushPlayer("disconnect", player);
	}
	g_Clients[client].announced = false;
	g_Clients[client].id[0] = '\0';
}

public void OnPlayerRunCmdPost(int client, int buttons, int impulse, const float vel[3], const float angles[3], int weapon, int subtype, int cmdnum, int tickcount, int seed, const int mouse[2])
{
	if (buttons != g_Clients[client].lastButtons || angles[0] != g_Clients[client].lastPitch || angles[1] != g_Clients[client].lastYaw)
	{
		g_Clients[client].lastButtons = buttons;
		g_Clients[client].lastPitch = angles[0];
		g_Clients[client].lastYaw = angles[1];
		g_Clients[client].lastActive = GetGameTime();
	}
}

public Action Timer_PlayerStates(Handle timer)
{
	if (!g_bReady)
		return Plugin_Continue;
	float now = GetGameTime();
	float afkTime = g_cvAfkTime.FloatValue;
	char state[PS_STATE_SIZE];
	for (int client = 1; client <= MaxClients; client++)
	{
		if (!g_Clients[client].announced || !IsClientInGame(client))
			continue;
		if (GetClientTeam(client) <= 1)                       // 0 = no team yet, 1 = spectator
			strcopy(state, sizeof(state), "spec");
		else if (afkTime > 0.0 && !IsFakeClient(client) && now - g_Clients[client].lastActive >= afkTime)
			strcopy(state, sizeof(state), "afk");
		else
			strcopy(state, sizeof(state), "active");
		if (!StrEqual(state, g_Clients[client].state))
		{
			strcopy(g_Clients[client].state, PS_STATE_SIZE, state);
			JSON_Object player = new JSON_Object();
			player.SetString("unique_id", g_Clients[client].id);
			player.SetString("state", state);
			PushPlayer("state", player);
		}
	}
	return Plugin_Continue;
}

void PushPlayerConnect(int client)
{
	char name[MAX_NAME_LENGTH];
	GetClientName(client, name, sizeof(name));
	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", g_Clients[client].id);
	player.SetString("name", name);
	player.SetInt("userid", GetClientUserId(client));
	player.SetBool("bot", IsFakeClient(client));
	char ip[64];
	if (!IsFakeClient(client) && GetClientIP(client, ip, sizeof(ip)))
		player.SetString("ip", ip);
	PushPlayer("connect", player);
	g_Clients[client].announced = true;
	strcopy(g_Clients[client].state, PS_STATE_SIZE, "active");    // a new session starts active; the state timer updates it
}

/** push {"type": "player", "action": action, "player": player}. Takes ownership of `player`. */
void PushPlayer(const char[] action, JSON_Object player)
{
	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", action);
	push.SetObject("player", player);
	char buffer[1024];
	push.Encode(buffer, sizeof(buffer));
	json_cleanup_and_delete(push);
	SendRequest("push", buffer);
}

/** The core only knows max_players; the map is a game plugin's "current_map" info (pulsestats_game.inc). */
void PushServerInfo()
{
	JSON_Object server = new JSON_Object();
	server.SetInt("max_players", MaxClients);
	JSON_Object push = new JSON_Object();
	push.SetString("type", "server");
	push.SetObject("server", server);
	char buffer[512];
	push.Encode(buffer, sizeof(buffer));
	json_cleanup_and_delete(push);
	SendRequest("push", buffer);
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
