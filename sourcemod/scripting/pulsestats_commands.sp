/**
 * PulseStats (Commands)
 *
 * Player commands, for every game. Needs pulsestats_core.
 *   sm_stats [player]                  a player's stats (yours by default), in a menu
 *   sm_top [stat]                      the best players, by the server's main stat by default, in a menu
 *   sm_getstats <type> [target]        an entity leaderboard or that entity's stats, in a menu
 *   sm_getserver                       this server's stats and main player stat, in a menu
 *   sm_ps_settings                     manage your public rank and profile visibility
 *
 * Each command is one request to the daemon (a leaderboard also writes the unsaved stats first), so a player waits
 * sm_pulsestats_commands_cooldown seconds between two of them. Leaderboard entries open the entity detail menu.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <pulsestats>

#define PS_LINE_LENGTH 150
#define PS_MENU_ITEM_LENGTH 256

public Plugin myinfo =
{
	name        = "PulseStats (Commands)",
	author      = "Dolly",
	description = "Menu-based PulseStats lookups and player privacy settings",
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
	g_cvTopCount = CreateConVar("sm_pulsestats_top_count", "10", "Entries in !top and !getstats <type> menus.", _, true, 1.0, true, 50.0);
	AutoExecConfig(true, "pulsestats_commands");

	RegConsoleCmd("sm_stats", Command_Stats, "sm_stats [player] - a player's stats (yours by default)");
	RegConsoleCmd("sm_top", Command_Top, "sm_top [stat] - the best players (default: server main stat)");
	RegConsoleCmd("sm_getstats", Command_GetStats, "sm_getstats <type> [target] - an entity leaderboard or its stats");
	RegConsoleCmd("sm_getserver", Command_GetServer, "sm_getserver - this server's stats, infos and config");
	RegConsoleCmd("sm_ps_settings", Command_PlayerSettings, "sm_ps_settings - manage your PulseStats visibility");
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

public Action Command_GetServer(int client, int args)
{
	if (!CanRun(client))
		return Plugin_Handled;

	JSON_Object get = new JSON_Object();
	get.SetString("type", "server");
	Send(client, get, OnServer, NewReply(client));
	return Plugin_Handled;
}

public Action Command_PlayerSettings(int client, int args)
{
	if (client < 1)
	{
		ReplyToCommand(client, "[PulseStats] This command is only available to players.");
		return Plugin_Handled;
	}
	if (!CanRun(client))
		return Plugin_Handled;

	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
	{
		Reply(client, "Your account is not authenticated yet.");
		return Plugin_Handled;
	}
	RequestPlayerSettings(client, id);
	return Plugin_Handled;
}

// ==================================================================================================
// Requests
// ==================================================================================================
/** get entity: {"type": "entity", "entity_type": type, "target_name": target}. `title` names its menu. */
void RequestEntity(int client, const char[] type, const char[] target, const char[] title, bool enforceCooldown = true)
{
	if (!CanRun(client, enforceCooldown))
		return;
	JSON_Object get = new JSON_Object();
	get.SetString("type", "entity");
	get.SetString("entity_type", type);
	if (target[0] != '\0')
		get.SetString("target_name", target);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(title);
	Send(client, get, OnEntity, pack);
}

/** get leaderboard: {"type": "leaderboard", "entity_type": type, "stat_key": stat or the type's main stat, "limit": n}. */
void RequestLeaderboard(int client, const char[] type, const char[] stat, bool enforceCooldown = true, int limit = -1)
{
	if (!CanRun(client, enforceCooldown))
		return;
	JSON_Object get = new JSON_Object();
	get.SetString("type", "leaderboard");
	get.SetString("entity_type", type);
	if (stat[0] != '\0')
		get.SetString("stat_key", stat);
	get.SetInt("limit", limit > 0 ? limit : g_cvTopCount.IntValue);
	AddViewer(get, client);
	Send(client, get, OnLeaderboard, NewReply(client));
}

void AddViewer(JSON_Object get, int client)
{
	get.SetBool("admin", IsStatsAdmin(client));
	if (client < 1)
		return;
	char id[32];
	if (PulseStats_GetClientId(client, id, sizeof(id)))
		get.SetString("viewer_id", id);
}

void RequestPlayerSettings(int client, const char[] id)
{
	JSON_Object get = new JSON_Object();
	get.SetString("type", "entity");
	get.SetString("entity_type", "player");
	get.SetString("target_name", id);
	get.SetString("viewer_id", id);
	Send(client, get, OnPlayerSettings, NewReply(client));
}

void PushPlayerSettings(int client, const char[] hideRank, const char[] hideProfile)
{
	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
	{
		Reply(client, "Your account is not authenticated yet.");
		return;
	}

	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", id);
	player.SetBool("hide_rank", StringToInt(hideRank) != 0);
	player.SetBool("hide_profile", StringToInt(hideProfile) != 0);
	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", "privacy");
	push.SetObject("player", player);
	SendPush(client, push, OnPlayerSettingsUpdated, NewReply(client));
}

/** False (and a reply saying why) while the daemon is not reachable or the player sent a command a moment ago. */
bool CanRun(int client, bool enforceCooldown = true)
{
	if (!PulseStats_IsReady())
	{
		Reply(client, "The stats are not reachable right now, try again later.");
		return false;
	}
	if (client > 0 && enforceCooldown)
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

void SendPush(int client, JSON_Object push, PulseStats_RequestCallback callback, DataPack pack)
{
	int size = push.EncodeSize() + 1;
	char[] encoded = new char[size];
	push.Encode(encoded, size);
	json_cleanup_and_delete(push);
	if (RequestManager.Push(encoded, callback, pack) == 0)
	{
		delete pack;
		Reply(client, "The stats are not reachable right now, try again later.");
	}
}

// ==================================================================================================
// Results and menus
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
		if (client > 0)
		{
			char entityName[MAX_NAME_LENGTH * 2];
			char entityType[64];
			if (result.GetString("name", entityName, sizeof(entityName)) && entityName[0] != '\0'
				&& result.GetString("entity_type", entityType, sizeof(entityType)))
				FormatEx(title, sizeof(title), "%s: %s", entityType, entityName);
			bool showInfos = IsStatsAdmin(client);
			ShowEntityMenu(client, title, entityType,
				result.GetObject("stats"), names != null ? names.GetObject("stats") : null,
				view_as<JSON_Array>(result.GetObject("stat_order")),
				view_as<JSON_Array>(result.GetObject("leaderboard_stats")),
				showInfos ? result.GetObject("infos") : null,
				showInfos && names != null ? names.GetObject("infos") : null);
		}
		else
		{
			Reply(client, "Stats of %s:", title);
			int shown = PrintValues(client, result.GetObject("stats"), names != null ? names.GetObject("stats") : null);
			shown += PrintValues(client, result.GetObject("infos"), names != null ? names.GetObject("infos") : null);
			if (shown == 0)
				Reply(client, "Nothing yet.");
		}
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
		if (client > 0)
		{
			ShowLeaderboardMenu(client, type, stat, rows);
		}
		else
		{
			Reply(client, "Best %s by %s:", type, stat);
			for (int i = 0; rows != null && i < rows.Length; i++)
			{
				JSON_Object row = rows.GetObject(i);
				if (row == null)
					continue;
				if (row.GetType("name") != JSON_Type_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
					row.GetString("target_name", name, sizeof(name));
				FormatValue(row, "value", value, sizeof(value));
				Reply(client, "%d. %s: %s", i + 1, name, value);
			}
			if (rows == null || rows.Length == 0)
				Reply(client, "Nobody is ranked yet.");
		}
	}
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

public void OnServer(int request_id, bool success, const char[] response, any data)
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
	else if (client > 0)
		ShowServerMenu(client, result, IsStatsAdmin(client));
	else
	{
		char name[PS_MENU_ITEM_LENGTH];
		char shortName[PS_MENU_ITEM_LENGTH];
		char mainStat[PS_MENU_ITEM_LENGTH];
		GetJsonString(result, "name", name, sizeof(name));
		GetJsonString(result, "short_name", shortName, sizeof(shortName));
		GetJsonString(result, "main_player_stat", mainStat, sizeof(mainStat));
		Reply(client, "Server: %s (%s)", name, shortName);
		Reply(client, "Players: %d / %d | Main player stat: %s", result.GetInt("players"),
			result.GetInt("max_players"), mainStat);
		PrintValues(client, result.GetObject("stats"), null);
		PrintValues(client, result.GetObject("infos"), null);
		PrintValues(client, result.GetObject("config"), null);
	}
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

public void OnPlayerSettings(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client < 1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	JSON_Object reply = json_decode(response);
	JSON_Object result = success && reply != null ? reply.GetObject("data") : null;
	JSON_Object privacy = result != null ? result.GetObject("privacy") : null;
	if (privacy == null)
		ReplyError(client, reply);
	else
		ShowPrivacyMenu(client, privacy.GetBool("hide_rank"), privacy.GetBool("hide_profile"));
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

public void OnPlayerSettingsUpdated(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client < 1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	JSON_Object reply = json_decode(response);
	JSON_Object result = success && reply != null ? reply.GetObject("data") : null;
	JSON_Object privacy = result != null ? result.GetObject("privacy") : null;
	if (privacy == null)
		ReplyError(client, reply);
	else
		ShowPrivacyMenu(client, privacy.GetBool("hide_rank"), privacy.GetBool("hide_profile"));
	if (reply != null)
		json_cleanup_and_delete(reply);
	SetCmdReplySource(previous);
}

void ShowPrivacyMenu(int client, bool hideRank, bool hideProfile)
{
	Menu menu = new Menu(MenuHandler_Privacy);
	menu.SetTitle("PULSESTATS | PRIVACY\nChoose what others can see");
	char info[16];
	char item[PS_MENU_ITEM_LENGTH];
	FormatEx(info, sizeof(info), "%d\t%d", !hideRank, hideProfile);
	FormatEx(item, sizeof(item), "Hide my leaderboard rank: %s", hideRank ? "ON" : "OFF");
	menu.AddItem(info, item);
	FormatEx(info, sizeof(info), "%d\t%d", hideRank, !hideProfile);
	FormatEx(item, sizeof(item), "Hide my profile details: %s", hideProfile ? "ON" : "OFF");
	menu.AddItem(info, item);
	menu.AddItem("", "You can always view your own stats.", ITEMDRAW_DISABLED);
	menu.AddItem("", "Admins can view hidden profiles.", ITEMDRAW_DISABLED);
	if (!menu.Display(client, MENU_TIME_FOREVER))
		delete menu;
}

void ShowEntityMenu(int client, const char[] title, const char[] type,
	JSON_Object stats, JSON_Object statNames, JSON_Array statOrder, JSON_Array leaderboardStats,
	JSON_Object infos, JSON_Object infoNames)
{
	Menu menu = new Menu(MenuHandler_Stats);
	menu.SetTitle("PULSESTATS | %s\nSelect a stat for its top 10", title);
	if (statOrder != null)
	{
		menu.AddItem("", "STATS | Select a ranked stat", ITEMDRAW_DISABLED);
		AddStatsToMenu(menu, type, stats, statNames, statOrder, leaderboardStats);
	}
	else
		AddValuesToMenu(menu, "STATS", stats, statNames);

	if (infos != null && infos.Length > 0)
		AddValuesToMenu(menu, "INFO | ADMIN", infos, infoNames);
	if ((stats == null || stats.Length == 0) && (infos == null || infos.Length == 0))
		menu.AddItem("", "No visible stats or infos.", ITEMDRAW_DISABLED);
	DisplayReadOnlyMenu(client, menu);
}

int AddStatsToMenu(Menu menu, const char[] type, JSON_Object stats,
	JSON_Object names, JSON_Array order, JSON_Array leaderboardStats)
{
	if (stats == null || order == null)
		return 0;
	char key[64];
	char label[128];
	char value[128];
	char line[PS_MENU_ITEM_LENGTH];
	char itemInfo[160];
	int shown = 0;
	for (int i = 0; i < order.Length; i++)
	{
		if (!order.GetString(i, key, sizeof(key)) || stats.GetType(key) == JSON_Type_Invalid)
			continue;
		if (names == null || !names.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(stats, key, value, sizeof(value));
		bool rankable = ArrayContainsString(leaderboardStats, key);
		FormatEx(line, sizeof(line), "%s  |  %s%s", label, value, rankable ? "  >" : "");
		FormatEx(itemInfo, sizeof(itemInfo), "%s\t%s", type, key);
		menu.AddItem(itemInfo, line, rankable ? ITEMDRAW_DEFAULT : ITEMDRAW_DISABLED);
		shown++;
	}
	return shown;
}

bool ArrayContainsString(JSON_Array values, const char[] wanted)
{
	char item[64];
	for (int i = 0; values != null && i < values.Length; i++)
	{
		if (values.GetString(i, item, sizeof(item)) && StrEqual(item, wanted))
			return true;
	}
	return false;
}

void ShowLeaderboardMenu(int client, const char[] type, const char[] stat, JSON_Array rows)
{
	Menu menu = new Menu(MenuHandler_Leaderboard);
	menu.SetTitle("PULSESTATS | TOP %s\nRanked by %s", type, stat);
	char identity[PS_MENU_ITEM_LENGTH];
	char label[PS_MENU_ITEM_LENGTH];
	char name[MAX_NAME_LENGTH];
	char value[64];
	for (int i = 0; rows != null && i < rows.Length; i++)
	{
		JSON_Object row = rows.GetObject(i);
		if (row == null)
			continue;
		if (row.GetType("name") != JSON_Type_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
			row.GetString("target_name", name, sizeof(name));
		FormatValue(row, "value", value, sizeof(value));
		char target[128];
		GetJsonString(row, "target_name", target, sizeof(target));
		FormatEx(identity, sizeof(identity), "%s\t%s", type, target);
		FormatEx(label, sizeof(label), "%02d. %s  |  %s", i + 1, name, value);
		menu.AddItem(identity, label);
	}
	if (rows == null || rows.Length == 0)
		menu.AddItem("", "Nobody is ranked yet.", ITEMDRAW_DISABLED);
	DisplayReadOnlyMenu(client, menu);
}

void ShowServerMenu(int client, JSON_Object result, bool isAdmin)
{
	Menu menu = new Menu(MenuHandler_ReadOnly);
	char name[PS_MENU_ITEM_LENGTH];
	GetJsonString(result, "name", name, sizeof(name));
	menu.SetTitle("PULSESTATS | SERVER\n%s", name);
	char line[PS_MENU_ITEM_LENGTH];
	char mainStat[PS_MENU_ITEM_LENGTH];
	GetJsonString(result, "main_player_stat", mainStat, sizeof(mainStat));
	FormatEx(line, sizeof(line), "Players: %d / %d", result.GetInt("players"), result.GetInt("max_players"));
	menu.AddItem("", line, ITEMDRAW_DISABLED);
	FormatEx(line, sizeof(line), "Main player stat: %s", mainStat);
	menu.AddItem("", line, ITEMDRAW_DISABLED);
	menu.AddItem("", "STATS", ITEMDRAW_DISABLED);
	AddValuesToMenu(menu, "", result.GetObject("stats"), null);
	if (isAdmin)
	{
		AddValuesToMenu(menu, "INFO | ADMIN", result.GetObject("infos"), null);
		AddValuesToMenu(menu, "CONFIG | ADMIN", result.GetObject("config"), null);
	}
	DisplayReadOnlyMenu(client, menu);
}

int AddValuesToMenu(Menu menu, const char[] section, JSON_Object values, JSON_Object labels)
{
	if (values == null || values.Length == 0)
		return 0;
	if (section[0] != '\0')
		menu.AddItem("", section, ITEMDRAW_DISABLED);

	char key[64];
	char label[128];
	char value[256];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; i < values.Length; i++)
	{
		if (!values.GetKey(i, key, sizeof(key)))
			continue;
		if (labels == null || !labels.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(values, key, value, sizeof(value));
		FormatEx(line, sizeof(line), "%s: %s", label, value);
		menu.AddItem("", line, ITEMDRAW_DISABLED);
		shown++;
	}
	return shown;
}

void DisplayReadOnlyMenu(int client, Menu menu)
{
	if (!menu.Display(client, MENU_TIME_FOREVER))
		delete menu;
}

public int MenuHandler_ReadOnly(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
		delete menu;
	return 0;
}

public int MenuHandler_Stats(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		delete menu;
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char info[160];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	char parts[2][80];
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) != 2)
		return 0;
	RequestLeaderboard(client, parts[0], parts[1], false, 10);
	return 0;
}

public int MenuHandler_Privacy(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		delete menu;
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char info[32];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	char values[2][8];
	if (ExplodeString(info, "\t", values, sizeof(values), sizeof(values[])) != 2)
		return 0;
	PushPlayerSettings(client, values[0], values[1]);
	return 0;
}

public int MenuHandler_Leaderboard(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		delete menu;
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char identity[PS_MENU_ITEM_LENGTH];
	char title[PS_MENU_ITEM_LENGTH];
	char type[64];
	char target[128];
	int style;
	menu.GetItem(item, identity, sizeof(identity), style, title, sizeof(title));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	int separator = FindCharInString(identity, '\t');
	if (separator <= 0)
		return 0;
	identity[separator] = '\0';
	strcopy(type, sizeof(type), identity);
	strcopy(target, sizeof(target), identity[separator + 1]);
	RequestEntity(client, type, target, title, false);
	return 0;
}

void GetJsonString(JSON_Object source, const char[] key, char[] value, int maxlen)
{
	if (source == null || !source.GetString(key, value, maxlen) || value[0] == '\0')
		strcopy(value, maxlen, "-");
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

/** A JSON value as text: 1005, 0.75, yes / no, a string, the target name of an entity, "-" for null. */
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
		case JSON_Type_Object:
		{
			// an entity info whose entity is in the daemon's memory: {"target_name": "de_dust2", "stats": {...}, ...}
			JSON_Object entity = source.GetObject(key);
			if (entity == null || !entity.GetString("target_name", buffer, maxlen) || buffer[0] == '\0')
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

/** The console, generic admins and root admins (testing the bit of the generic flag would miss a root-only admin). */
bool IsStatsAdmin(int client)
{
	return client == 0 || CheckCommandAccess(client, "sm_pulsestats_admin", ADMFLAG_GENERIC, true);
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
