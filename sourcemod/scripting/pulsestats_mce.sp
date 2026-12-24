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
 *   map_nominated     a player nominated a map; map_unnominated: they took it back, or nominated another one instead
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
ArrayList g_aMaps;                        // the maps still to send
Handle g_hTimer;
char g_sNominated[MAXPLAYERS + 1][PLATFORM_MAX_PATH];     // what each player has nominated on this map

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
}

public void OnMapStart()
{
	for (int client = 1; client <= MaxClients; client++)
		g_sNominated[client][0] = '\0';
	Restart();
}

public void OnMapEnd()
{
	g_hTimer = null;                      // TIMER_FLAG_NO_MAPCHANGE closes it
	g_aMaps.Clear();
}

public void OnClientDisconnect(int client)
{
	g_sNominated[client][0] = '\0';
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

public void NE_OnMapNominationRemove(int client, char[] mapname)
{
	// an admin may remove somebody else's: only one's own is taken back
	if (client < 1 || client > MaxClients || !StrEqual(g_sNominated[client], mapname, false))
		return;
	SendMapEvent("map_unnominated", mapname, client);
	g_sNominated[client][0] = '\0';
}

void Nominated(int client, const char[] map, bool vip, bool leader, bool admin)
{
	if (client < 1 || client > MaxClients || StrEqual(g_sNominated[client], map, false))
		return;
	if (g_sNominated[client][0] != '\0')
		SendMapEvent("map_unnominated", g_sNominated[client], client);      // the one it replaces
	strcopy(g_sNominated[client], sizeof(g_sNominated[]), map);
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") != FeatureStatus_Available)
		return;

	PulseStatsEvent event = new PulseStatsEvent("map_nominated");
	if (!event.SetClient("player", client))
	{
		event.Cancel();
		return;
	}
	event.SetString("map", map);
	event.SetBool("vip", vip);
	event.SetBool("leader", leader);
	event.SetBool("admin", admin);
	event.Send();
}

void SendMapEvent(const char[] name, const char[] map, int client = 0)
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") != FeatureStatus_Available)
		return;
	PulseStatsEvent event = new PulseStatsEvent(name);
	if (client > 0 && !event.SetClient("player", client))
	{
		event.Cancel();
		return;
	}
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

	SendTiers();
	g_hTimer = CreateTimer(SECONDS_BETWEEN, Timer_SendMaps, _, TIMER_REPEAT|TIMER_FLAG_NO_MAPCHANGE);
	return Plugin_Stop;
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
