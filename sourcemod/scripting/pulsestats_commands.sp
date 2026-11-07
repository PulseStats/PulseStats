/**
 * PulseStats (Commands)
 *
 * Player commands, for every game. Needs pulsestats_core.
 *   sm_stats [player]                  a player's stats and infos (yours by default)
 *   sm_top [stat]                      the best players, by the server's main stat by default
 *                                      (pulsestats_servers.main_player_stat, else the player stat with is_main)
 *   sm_getstats <type> [target]        the best entities of a type ("!getstats map", "!getstats weapon"), by its main
 *                                      stat; with a target, the stats and infos of that one ("!getstats map de_dust2")
 *
 * Each command is one request to the daemon (a leaderboard also writes the unsaved stats first), so a player waits
 * sm_pulsestats_commands_cooldown seconds between two of them.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <pulsestats>

#define PS_LINE_LENGTH 150      // a chat line holds about 190 characters, the "[PulseStats] " prefix included

public Plugin myinfo =
{
	name        = "PulseStats (Commands)",
	author      = "Dolly",
	description = "Player commands for PulseStats: !stats, !top, !getstats",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvCooldown;
ConVar g_cvTopCount;
float g_fNextCommand[MAXPLAYERS + 1];

public void OnPluginStart()
{
	LoadTranslations("common.phrases");          // FindTarget's messages

	g_cvCooldown = CreateConVar("sm_pulsestats_commands_cooldown", "3", "Seconds a player waits between two PulseStats commands.", _, true, 0.0);
	g_cvTopCount = CreateConVar("sm_pulsestats_top_count", "10", "Lines of !top and !getstats <type>.", _, true, 1.0, true, 50.0);
	AutoExecConfig(true, "pulsestats_commands");

	RegConsoleCmd("sm_stats", Command_Stats, "sm_stats [player] - a player's stats (yours by default)");
	RegConsoleCmd("sm_top", Command_Top, "sm_top [stat] - the best players");
	RegConsoleCmd("sm_getstats", Command_GetStats, "sm_getstats <type> [target] - the best entities of a type (map, weapon...), or the stats of one");
}

public void OnClientDisconnect(int client)
{
	g_fNextCommand[client] = 0.0;
}

// ==================================================================================================
// Commands
// ==================================================================================================
public Action Command_Stats(int client, int args)
{
	int target = client;
	if (args > 0)
	{
		char pattern[MAX_NAME_LENGTH];
		GetCmdArgString(pattern, sizeof(pattern));
		StripQuotes(pattern);
		TrimString(pattern);
		target = FindTarget(client, pattern, true, false);
		if (target == -1)
			return Plugin_Handled;          // FindTarget told why
	}
	if (target == 0)
	{
		ReplyToCommand(client, "[PulseStats] Usage: sm_stats <player>");
		return Plugin_Handled;
	}
	char id[32];
	if (!PulseStats_GetClientId(target, id, sizeof(id)))
	{
		Reply(client, "%N is not authenticated yet.", target);
		return Plugin_Handled;
	}
	char name[MAX_NAME_LENGTH];
	GetClientName(target, name, sizeof(name));
	RequestEntity(client, "player", id, name);
	return Plugin_Handled;
}

public Action Command_Top(int client, int args)
{
	char stat[64];
	if (args > 0)
		GetCmdArg(1, stat, sizeof(stat));
	RequestLeaderboard(client, "player", stat);
	return Plugin_Handled;
}

public Action Command_GetStats(int client, int args)
{
	if (args < 1)
	{
		ReplyToCommand(client, "[PulseStats] Usage: sm_getstats <type> [target] - e.g. sm_getstats map, sm_getstats weapon ak47");
		return Plugin_Handled;
	}
	char line[256];
	char type[64];
	char target[128];
	GetCmdArgString(line, sizeof(line));
	int rest = BreakString(line, type, sizeof(type));
	if (rest != -1)
	{
		strcopy(target, sizeof(target), line[rest]);
		StripQuotes(target);
		TrimString(target);
	}

	if (target[0] == '\0')
	{
		if (StrEqual(type, "server"))
			RequestEntity(client, "server", "", "this server");     // a server only has its own entity
		else
			RequestLeaderboard(client, type, "");
		return Plugin_Handled;
	}

	// a player is a SteamID64 for the daemon: a name is looked up among the players online
	if (StrEqual(type, "player") && !IsSteamId64(target))
	{
		int player = FindTarget(client, target, true, false);
		if (player == -1)
			return Plugin_Handled;
		char name[MAX_NAME_LENGTH];
		GetClientName(player, name, sizeof(name));
		if (!PulseStats_GetClientId(player, target, sizeof(target)))
		{
			Reply(client, "%s is not authenticated yet.", name);
			return Plugin_Handled;
		}
		RequestEntity(client, "player", target, name);
		return Plugin_Handled;
	}
	RequestEntity(client, type, target, target);
	return Plugin_Handled;
}

// ==================================================================================================
// Requests
// ==================================================================================================
/** get entity: {"type": "entity", "entity_type": type, "target_name": target}. `title` names it in the reply. */
void RequestEntity(int client, const char[] type, const char[] target, const char[] title)
{
	if (!CanRun(client))
		return;
	JSON_Object get = new JSON_Object();
	get.SetString("type", "entity");
	get.SetString("entity_type", type);
	if (target[0] != '\0')
		get.SetString("target_name", target);
	DataPack pack = NewReply(client);
	pack.WriteString(title);
	Send(client, get, OnEntity, pack);
}

/** get leaderboard: {"type": "leaderboard", "entity_type": type, "stat_key": stat or the type's main stat, "limit": n}. */
void RequestLeaderboard(int client, const char[] type, const char[] stat)
{
	if (!CanRun(client))
		return;
	JSON_Object get = new JSON_Object();
	get.SetString("type", "leaderboard");
	get.SetString("entity_type", type);
	if (stat[0] != '\0')
		get.SetString("stat_key", stat);
	get.SetInt("limit", g_cvTopCount.IntValue);
	Send(client, get, OnLeaderboard, NewReply(client));
}

/** False (and a reply saying why) while the daemon is not reachable or the player sent a command a moment ago. */
bool CanRun(int client)
{
	if (!PulseStats_IsReady())
	{
		Reply(client, "The stats are not reachable right now, try again later.");
		return false;
	}
	if (client > 0)
	{
		float now = GetEngineTime();
		if (now < g_fNextCommand[client])
		{
			Reply(client, "Wait %.0f second(s) before the next stats command.", g_fNextCommand[client] - now + 0.5);
			return false;
		}
		g_fNextCommand[client] = now + g_cvCooldown.FloatValue;
	}
	return true;
}

/** Send `get` (and free it). The callback gets `pack`; it is freed here when nothing could be sent. */
void Send(int client, JSON_Object get, PulseStats_RequestCallback callback, DataPack pack)
{
	int size = get.EncodeSize() + 1;
	char[] encoded = new char[size];
	get.Encode(encoded, size);
	json_cleanup_and_delete(get);
	if (RequestManager.Get(encoded, callback, pack) == 0)
	{
		delete pack;
		Reply(client, "The stats are not reachable right now, try again later.");
	}
}

// ==================================================================================================
// Replies
// ==================================================================================================
public void OnEntity(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char title[MAX_NAME_LENGTH * 2];
	pack.ReadString(title, sizeof(title));
	delete pack;
	if (client == -1)
		return;                                  // the player left

	ReplySource previous = SetCmdReplySource(source);
	JSON_Object reply = json_decode(response);
	JSON_Object result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else
	{
		JSON_Object names = result.GetObject("display_names");
		Reply(client, "Stats of %s:", title);
		int shown = PrintValues(client, result.GetObject("stats"), names != null ? names.GetObject("stats") : null);
		shown += PrintValues(client, result.GetObject("infos"), names != null ? names.GetObject("infos") : null);
		if (shown == 0)
			Reply(client, "Nothing yet.");
	}
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

public void OnLeaderboard(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	JSON_Object reply = json_decode(response);
	JSON_Object result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else
	{
		char type[64];
		char stat[128];
		char name[MAX_NAME_LENGTH];
		char value[64];
		result.GetString("entity_type", type, sizeof(type));
		result.GetString("display_name", stat, sizeof(stat));
		JSON_Array rows = view_as<JSON_Array>(result.GetObject("rows"));
		Reply(client, "Best %s by %s:", type, stat);
		for (int i = 0; rows != null && i < rows.Length; i++)
		{
			JSON_Object row = rows.GetObject(i);
			if (row == null)
				continue;
			// a player has a name; any other entity is its target_name (the map, the weapon...)
			if (row.GetType("name") != JSON_Type_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
				row.GetString("target_name", name, sizeof(name));
			FormatValue(row, "value", value, sizeof(value));
			Reply(client, "%d. %s: %s", i + 1, name, value);
		}
		if (rows == null || rows.Length == 0)
			Reply(client, "Nobody is ranked yet.");
	}
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

/**
 * "Label: value" for each key of `values`, several per line. `labels` gives the display names (the key without it).
 * Returns how many values were shown.
 */
int PrintValues(int client, JSON_Object values, JSON_Object labels)
{
	if (values == null)
		return 0;
	char key[64];
	char label[128];
	char value[64];
	char line[PS_LINE_LENGTH + 128];
	line[0] = '\0';
	int shown = 0;
	for (int i = 0; i < values.Length; i++)
	{
		if (!values.GetKey(i, key, sizeof(key)))
			continue;
		if (labels == null || !labels.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(values, key, value, sizeof(value));
		if (line[0] != '\0' && strlen(line) + strlen(label) + strlen(value) + 4 > PS_LINE_LENGTH)
		{
			Reply(client, "%s", line);
			line[0] = '\0';
		}
		Format(line, sizeof(line), "%s%s%s: %s", line, line[0] != '\0' ? " | " : "", label, value);
		shown++;
	}
	if (line[0] != '\0')
		Reply(client, "%s", line);
	return shown;
}

/** A JSON value as text: 1005, 0.75, yes / no, a string, "-" for null. */
void FormatValue(JSON_Object source, const char[] key, char[] buffer, int maxlen)
{
	switch (source.GetType(key))
	{
		case JSON_Type_Int:
			IntToString(source.GetInt(key), buffer, maxlen);
#if SM_INT64_SUPPORTED
		case JSON_Type_Int64:
		{
			int value[2];
			source.GetInt64(key, value);
			Int64ToString(value, buffer, maxlen);
		}
#endif
		case JSON_Type_Float:
			FormatEx(buffer, maxlen, "%.2f", source.GetFloat(key));
		case JSON_Type_Bool:
			strcopy(buffer, maxlen, source.GetBool(key) ? "yes" : "no");
		case JSON_Type_String:
		{
			source.GetString(key, buffer, maxlen);
			if (buffer[0] == '\0')
				strcopy(buffer, maxlen, "-");
		}
		default:
			strcopy(buffer, maxlen, "-");
	}
}

void ReplyError(int client, JSON_Object reply)
{
	char error[256] = "no reply";
	JSON_Object details = reply != null ? reply.GetObject("error") : null;
	if (details != null)
		details.GetString("message", error, sizeof(error));
	Reply(client, "%s", error);
}

// ==================================================================================================
// Helpers
// ==================================================================================================
/** Who asked, and where (chat or console): the reply arrives later, when the command's reply source is gone. */
DataPack NewReply(int client)
{
	DataPack pack = new DataPack();
	pack.WriteCell(client > 0 ? GetClientUserId(client) : 0);
	pack.WriteCell(GetCmdReplySource());
	return pack;
}

/** Reads what NewReply wrote: the client to answer (0 = the server console), or -1 when the player left. */
int ReadReplyTarget(DataPack pack, ReplySource &source)
{
	pack.Reset();
	int userid = pack.ReadCell();
	source = view_as<ReplySource>(pack.ReadCell());
	if (userid == 0)
		return 0;
	int client = GetClientOfUserId(userid);
	return client > 0 ? client : -1;
}

/** "[PulseStats] ..." in the chat or the console, wherever the command was typed. */
void Reply(int client, const char[] format, any ...)
{
	char buffer[256];
	VFormat(buffer, sizeof(buffer), format, 3);
	if (client > 0 && GetCmdReplySource() == SM_REPLY_TO_CHAT)
		PrintToChat(client, "\x04[PulseStats]\x01 %s", buffer);
	else
		ReplyToCommand(client, "[PulseStats] %s", buffer);
}

bool IsSteamId64(const char[] text)
{
	int length = strlen(text);
	if (length != 17)
		return false;
	for (int i = 0; i < length; i++)
	{
		if (!IsCharNumeric(text[i]))
			return false;
	}
	return true;
}
