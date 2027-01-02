/**
 * PulseStats (Mapchooser Extended)
 *
 * What srcdslab's Mapchooser Extended knows about a map, on that map's page: its description, its tier, the players
 * and the hours it can be nominated with, its cooldown, who may nominate it, its extends. Needs pulsestats_core, and
 * does nothing on a server without Mapchooser Extended.
 *
 * The infos games/css_ze.json declares on the map (`push entity`), read through Mapchooser Extended's own natives:
 *   sm_pulsestats_mce 1        the map being played, when it starts
 *   sm_pulsestats_mce 2        every map of the map list too, a few at a time: a page for the maps nobody has played
 *                              since PulseStats is there, and every map's cooldown up to date
 *   sm_pulsestats_mce_names 1  the website calls a map by its DisplayName, unless somebody renamed it in the panel
 *
 * The description is what the pack splits the maps by (Nemesis, Knife, MG, Normal), so every map's is sent by default.
 * And what happens to the maps, as events of the same pack, from the forwards of Mapchooser Extended and Nominations
 * Extended:
 *   next_map          the next map was set, by the vote or an admin
 *   map_nominated     a player nominated a map; map_unnominated: it was taken back, by them, by an admin, for another
 *                     map, or because they left. One that made it to the vote stays counted
 *   map_vote_won      the map that won the end-of-map vote; map_extended: the vote extended the one being played
 *
 * A tier is an entity of its own (`map_tier`), named after the tier's `_name`.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <pulsestats>

// a request stays far from the daemon's frame limit, and a frame of the server is not spent on the whole map list
#define MAPS_PER_PUSH    20
#define SECONDS_BETWEEN  0.5
// Mapchooser Extended reads its config in OnConfigsExecuted, and the map's own entity comes with map_start
#define START_DELAY      10.0
// a SteamID64, or "BOT_" and a name
#define MAX_ID           (MAX_NAME_LENGTH + 8)

// Mapchooser Extended (sm-plugin-mapchooser-extended), optional: declared here rather than through its include, so
// this plugin builds without it, and marked optional in AskPluginLoad2.
native bool MCE_GetMapDescription(const char[] map, char[] buffer, int maxlen);
native bool MCE_GetMapDisplayName(const char[] map, char[] buffer, int maxlen);
native int GetMapTier(const char[] map);
native bool GetTierNameFromInt(int tier, char[] tierName, int maxlen);
native int GetTiersCount();
native int GetMapMinPlayers(const char[] map);
native int GetMapMaxPlayers(const char[] map);
native int GetMapMinTime(const char[] map);
native int GetMapMaxTime(const char[] map);
native int GetMapCooldown(const char[] map);
native int GetMapCooldownTime(const char[] map);
native int GetMapMaxExtends(const char[] map);
native int GetMapExtendTime(const char[] map);
native bool IsMapVIPRestricted(const char[] map);
native bool IsMapAdminRestricted(const char[] map);
native bool IsMapLeaderRestricted(const char[] map);

char g_sNatives[][] =
{
	"MCE_GetMapDescription", "MCE_GetMapDisplayName", "GetMapTier", "GetTierNameFromInt", "GetTiersCount",
	"GetMapMinPlayers", "GetMapMaxPlayers", "GetMapMinTime", "GetMapMaxTime", "GetMapCooldown", "GetMapCooldownTime",
	"GetMapMaxExtends", "GetMapExtendTime", "IsMapVIPRestricted", "IsMapAdminRestricted", "IsMapLeaderRestricted"
};

public Plugin myinfo =
{
	name        = "PulseStats (Mapchooser Extended)",
	author      = "Dolly",
	description = "What Mapchooser Extended knows about each map, for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

ConVar g_cvMaps;
ConVar g_cvNames;
KeyValues g_kvConfig;                     // mapchooser_extended.cfg while the maps are sent: each map's own cooldown
ArrayList g_aMaps;                        // the maps still to send
Handle g_hTimer;
char g_sNominated[MAXPLAYERS + 1][PLATFORM_MAX_PATH];     // what each player has nominated on this map
char g_sNominatorId[MAXPLAYERS + 1][MAX_ID];              // and who they are, for when they are gone
int g_iNominator[MAXPLAYERS + 1];                         // their userid
bool g_bRemoved[MAXPLAYERS + 1];                          // Mapchooser Extended removed it this very frame

public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	for (int i = 0; i < sizeof(g_sNatives); i++)
		MarkNativeAsOptional(g_sNatives[i]);
	return APLRes_Success;
}

public void OnPluginStart()
{
	g_cvMaps = CreateConVar("sm_pulsestats_mce", "2",
		"Maps whose Mapchooser Extended infos are sent: 0 = none, 1 = the map being played, 2 = every map of the map list.",
		_, true, 0.0, true, 2.0);
	g_cvNames = CreateConVar("sm_pulsestats_mce_names", "0",
		"Name the maps on the website after their DisplayName (a name given in the panel is kept).", _, true, 0.0, true, 1.0);
	AutoExecConfig(true, "pulsestats_mce");
	g_aMaps = new ArrayList(ByteCountToCells(PLATFORM_MAX_PATH));
	HookEvent("player_disconnect", Event_PlayerDisconnect, EventHookMode_Pre);
}

public void OnMapStart()
{
	for (int client = 1; client <= MaxClients; client++)
		Forget(client);
	Restart();
}

public void OnMapEnd()
{
	g_hTimer = null;                      // TIMER_FLAG_NO_MAPCHANGE closes it
	g_aMaps.Clear();
	delete g_kvConfig;
}

// ==================================================================================================
// What happens to the maps
// ==================================================================================================
/** Mapchooser Extended: the next map was set. */
public void OnSetNextMap(const char[] map)
{
	SendMapEvent("next_map", map);
}

/** Mapchooser Extended: the vote is over. An extension, or "don't change", is not a map. */
public void OnMapVoteEnd(const char[] map)
{
	if (StrEqual(map, "##extend##", false))
	{
		char current[PLATFORM_MAX_PATH];
		GetCurrentMap(current, sizeof(current));
		SendMapEvent("map_extended", current);
	}
	else if (map[0] != '\0' && map[0] != '#')
		SendMapEvent("map_vote_won", map);
}

public void NE_OnPublicMapInsert(int client, char[] mapname, bool IsVIP, bool IsLeader, bool IsAdmin)
{
	Nominated(client, mapname, IsVIP, IsLeader, IsAdmin);
}

public void NE_OnPublicMapReplaced(int client, char[] mapname, bool IsVIP, bool IsLeader, bool IsAdmin)
{
	Nominated(client, mapname, IsVIP, IsLeader, IsAdmin);
}

/**
 * Mapchooser Extended: a nomination is no longer there, whoever took it away: its player, an admin, a nomination ban, a
 * restriction, another map in its place. It counts for nothing then, or nominating and taking it back would be a way to
 * a high count. The ones a vote uses, and the ones a map change clears, come here too and stay counted, which only what
 * follows in the same frame tells (OnMapVoteStarted, OnNominationDisconnect): the answer waits for the next one.
 */
public void OnNominationRemoved(const char[] map, int owner)
{
	if (owner < 1 || owner > MaxClients || !StrEqual(g_sNominated[owner], map, false))
		return;
	g_bRemoved[owner] = true;
	RequestFrame(Frame_Removed, owner);
}

public void Frame_Removed(any owner)
{
	if (g_bRemoved[owner])
		TakeBack(owner);
}

/** The nominations removed just before are in the vote: they count. */
public void OnMapVoteStarted()
{
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_bRemoved[client])
			Forget(client);
	}
}

/** Right after OnNominationRemoved: the player left, or the map changes. Only a real leave is a player_disconnect. */
public void OnNominationDisconnect(char[] oldmap, int owner)
{
	if (owner > 0 && owner <= MaxClients)
		g_bRemoved[owner] = false;
}

/** Nominating, leaving, and nominating again after coming back is one nomination. */
public void Event_PlayerDisconnect(Event event, const char[] name, bool dontBroadcast)
{
	int userid = event.GetInt("userid");
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_iNominator[client] == userid)
			TakeBack(client);
	}
}

void Forget(int client)
{
	g_sNominated[client][0] = '\0';
	g_sNominatorId[client][0] = '\0';
	g_iNominator[client] = 0;
	g_bRemoved[client] = false;
}

/** One nomination less, for the map, the player and the server. By the id: the player may be gone already. */
void TakeBack(int client)
{
	if (g_sNominated[client][0] != '\0')
		SendMapEvent("map_unnominated", g_sNominated[client], g_sNominatorId[client]);
	Forget(client);
}

void Nominated(int client, const char[] map, bool vip, bool leader, bool admin)
{
	if (client < 1 || client > MaxClients || (StrEqual(g_sNominated[client], map, false) && !g_bRemoved[client]))
		return;
	TakeBack(client);                     // the one it replaces
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") != FeatureStatus_Available)
		return;

	char id[MAX_ID];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
		return;
	strcopy(g_sNominated[client], sizeof(g_sNominated[]), map);
	strcopy(g_sNominatorId[client], sizeof(g_sNominatorId[]), id);
	g_iNominator[client] = GetClientUserId(client);

	PulseStatsEvent event = new PulseStatsEvent("map_nominated");
	event.SetString("player", id);
	event.SetString("map", map);
	event.SetBool("vip", vip);
	event.SetBool("leader", leader);
	event.SetBool("admin", admin);
	event.Send();
}

void SendMapEvent(const char[] name, const char[] map, const char[] player = "")
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") != FeatureStatus_Available)
		return;
	PulseStatsEvent event = new PulseStatsEvent(name);
	if (player[0] != '\0')
		event.SetString("player", player);
	event.SetString("map", map);
	event.Send();
}

/** The daemon took this server's token: after a restart of the daemon it may be a new database. */
public void PulseStats_OnStart(int server_id)
{
	Restart();
}

void Restart()
{
	delete g_hTimer;
	delete g_kvConfig;
	g_aMaps.Clear();
	g_hTimer = CreateTimer(START_DELAY, Timer_Start, _, TIMER_FLAG_NO_MAPCHANGE);
}

/** Every native this file calls is there: an older Mapchooser Extended without the tiers sends nothing. */
bool HasMapchooser()
{
	for (int i = 0; i < sizeof(g_sNatives); i++)
	{
		if (GetFeatureStatus(FeatureType_Native, g_sNatives[i]) != FeatureStatus_Available)
			return false;
	}
	return GetFeatureStatus(FeatureType_Native, "PulseStatsJson.PulseStatsJson") == FeatureStatus_Available;
}

public Action Timer_Start(Handle timer)
{
	g_hTimer = null;
	if (g_cvMaps.IntValue == 0 || !HasMapchooser() || !PulseStats_IsReady())
		return Plugin_Stop;               // not connected yet: PulseStats_OnStart starts it again

	if (g_cvMaps.IntValue == 2)
	{
		int serial = -1;
		ReadMapList(g_aMaps, serial, "mapchooser", MAPLIST_FLAG_CLEARARRAY|MAPLIST_FLAG_MAPSFOLDER);
	}

	char sMap[PLATFORM_MAX_PATH];
	GetCurrentMap(sMap, sizeof(sMap));
	if (g_aMaps.FindString(sMap) == -1)
		g_aMaps.PushString(sMap);

	ReadConfig();
	SendTiers();
	g_hTimer = CreateTimer(SECONDS_BETWEEN, Timer_SendMaps, _, TIMER_REPEAT|TIMER_FLAG_NO_MAPCHANGE);
	return Plugin_Stop;
}

/**
 * Mapchooser Extended's config: no native tells the cooldown a map is given, only what is left of it. Read again on every
 * map, as Mapchooser Extended does.
 */
void ReadConfig()
{
	delete g_kvConfig;
	char sPath[PLATFORM_MAX_PATH];
	BuildPath(Path_SM, sPath, sizeof(sPath), "configs/mapchooser_extended.cfg");
	g_kvConfig = new KeyValues("mapchooser_extended");
	if (!FileExists(sPath) || !g_kvConfig.ImportFromFile(sPath))
		delete g_kvConfig;
}

/**
 * The cooldown a map is given each time it is played, in maps and in seconds: its own Cooldown and CooldownTime in the
 * config, else mce_exclude and mce_exclude_time (the time only for a map the config has, as in Mapchooser Extended).
 * What mce_cooldown_mode does not use is 0.
 */
void GetFixedCooldown(const char[] sMap, int &iMaps, int &iSeconds)
{
	ConVar cvMaps = FindConVar("mce_exclude"), cvTime = FindConVar("mce_exclude_time"), cvMode = FindConVar("mce_cooldown_mode");
	iMaps = cvMaps != null ? cvMaps.IntValue : 0;
	iSeconds = 0;
	if (g_kvConfig != null)
	{
		g_kvConfig.Rewind();
		if (g_kvConfig.JumpToKey(sMap))
		{
			iMaps = g_kvConfig.GetNum("Cooldown", iMaps);
			char sTime[32];
			g_kvConfig.GetString("CooldownTime", sTime, sizeof(sTime));
			if (!sTime[0] && cvTime != null)
				cvTime.GetString(sTime, sizeof(sTime));
			iSeconds = TimeToSeconds(sTime);
		}
	}

	switch (cvMode != null ? cvMode.IntValue : 0)
	{
		case 1: iSeconds = 0;             // maps only
		case 2: iMaps = 0;                // time only
		case 3:                           // the time when it has one, else the maps
		{
			if (iSeconds > 0)
				iMaps = 0;
		}
	}
}

/** Mapchooser Extended's times: "90" is minutes, "5h" hours, "1h30" both. Anything else ends it. */
int TimeToSeconds(const char[] sTime)
{
	int iSeconds, iAt;
	while (sTime[iAt])
	{
		int iValue, iRead = StringToIntEx(sTime[iAt], iValue);
		if (iRead == 0)
			break;
		iAt += iRead;
		if (sTime[iAt] == 'h')
		{
			iValue *= 60;
			iAt++;
		}
		iSeconds += iValue * 60;
	}
	return iSeconds;
}

/** The tiers before the maps: a map's `tier` can only name one the daemon has. */
void SendTiers()
{
	PulseStatsJsonArray tiers = new PulseStatsJsonArray();
	int iCount = GetTiersCount();
	for (int tier = 1; tier <= iCount; tier++)
	{
		char sTier[16], sName[64];
		IntToString(tier, sTier, sizeof(sTier));
		if (!GetTierNameFromInt(tier, sName, sizeof(sName)))
			FormatEx(sName, sizeof(sName), "Tier %d", tier);

		PulseStatsJson entity = new PulseStatsJson();
		entity.SetString("target_name", sTier);
		entity.SetString("display_name", sName);
		tiers.PushObject(entity);
	}
	SendEntities("map_tier", tiers);
}

public Action Timer_SendMaps(Handle timer)
{
	if (!PulseStats_IsReady() || !HasMapchooser())
	{
		g_hTimer = null;
		return Plugin_Stop;
	}

	PulseStatsJsonArray maps = new PulseStatsJsonArray();
	for (int i = 0; i < MAPS_PER_PUSH && g_aMaps.Length > 0; i++)
	{
		char sMap[PLATFORM_MAX_PATH];
		g_aMaps.GetString(g_aMaps.Length - 1, sMap, sizeof(sMap));
		g_aMaps.Erase(g_aMaps.Length - 1);
		maps.PushObject(MapEntity(sMap));
	}
	SendEntities("map", maps);

	if (g_aMaps.Length > 0)
		return Plugin_Continue;
	delete g_kvConfig;
	g_hTimer = null;
	return Plugin_Stop;
}

void SendEntities(const char[] sType, PulseStatsJsonArray entities)
{
	if (entities.Length == 0)
	{
		entities.Close();
		return;
	}
	PulseStatsJson push = new PulseStatsJson();
	push.SetString("type", "entity");
	push.SetString("entity_type", sType);
	push.SetObject("entities", entities);
	PulseStats_SendJson("push", push);
}

/** One map as `push entity` takes it. Every info is sent, the empty ones too: a line taken out of the config goes. */
PulseStatsJson MapEntity(const char[] sMap)
{
	PulseStatsJson entity = new PulseStatsJson();
	entity.SetString("target_name", sMap);

	char sText[256];                      // the daemon keeps 255 characters of a text
	if (g_cvNames.BoolValue && MCE_GetMapDisplayName(sMap, sText, sizeof(sText)))
		entity.SetString("display_name", sText);

	PulseStatsJson infos = new PulseStatsJson();
	sText[0] = '\0';
	MCE_GetMapDescription(sMap, sText, sizeof(sText));
	infos.SetString("description", sText);

	int iTier = GetMapTier(sMap);
	if (iTier > 0 && iTier <= GetTiersCount())
	{
		IntToString(iTier, sText, sizeof(sText));
		infos.SetString("tier", sText);
	}

	infos.SetInt("min_players", GetMapMinPlayers(sMap));
	infos.SetInt("max_players", GetMapMaxPlayers(sMap));

	int iFrom = GetMapMinTime(sMap), iTo = GetMapMaxTime(sMap);       // HHMM: 2200, 930
	sText[0] = '\0';
	if (iFrom != iTo)
		FormatEx(sText, sizeof(sText), "%02d:%02d - %02d:%02d", iFrom / 100, iFrom % 100, iTo / 100, iTo % 100);
	infos.SetString("nominate_hours", sText);

	sText[0] = '\0';
	if (IsMapVIPRestricted(sMap))
		StrCat(sText, sizeof(sText), "VIP");
	if (IsMapLeaderRestricted(sMap))
		StrCat(sText, sizeof(sText), sText[0] ? ", Leader" : "Leader");
	if (IsMapAdminRestricted(sMap))
		StrCat(sText, sizeof(sText), sText[0] ? ", Admin" : "Admin");
	infos.SetString("nominate_only", sText);

	infos.SetInt("max_extends", GetMapMaxExtends(sMap));
	infos.SetInt("extend_minutes", GetMapExtendTime(sMap));

	// the cooldown it is given each time it is played, whatever is left of it now
	int iCooldown, iCooldownTime;
	GetFixedCooldown(sMap, iCooldown, iCooldownTime);
	infos.SetInt("fixed_cooldown", iCooldown);
	infos.SetInt("fixed_cooldown_time", iCooldownTime);

	// what is left of the cooldown now: the other maps' move without them being played, so only while all are sent
	if (g_cvMaps.IntValue == 2)
	{
		int iUntil = GetMapCooldownTime(sMap);
		infos.SetInt("cooldown_maps", GetMapCooldown(sMap));
		infos.SetInt("available_at", iUntil > GetTime() ? iUntil : 0);
	}

	entity.SetObject("infos", infos);
	return entity;
}
