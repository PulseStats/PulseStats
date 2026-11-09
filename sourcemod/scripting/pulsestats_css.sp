/**
 * PulseStats (CS:S)
 *
 * Counter-Strike: Source events for PulseStats. Needs pulsestats_core.
 *   player_death   attacker, victim, weapon, headshot
 *   player_hurt    attacker, victim, damage (health damage)
 *   bomb, hostage, MVP and kill events    individual CSS actions
 *   round_end      winner: "t", "ct" or "none", plus round outcome actions
 *   map_start / map_end    map (opens and closes the "map" period)
 *
 * After a player event changes the server's main player stat, the affected players see the point change and the
 * other participant's current stat. Other requested stat changes are also shown.
 *
 * Schema: copy games/css_default.json to addons/sourcemod/configs/pulsestats/css_default.json. The plugin registers
 * the whole pack (stats, events, config defaults) on every connection.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <cstrike>
#include <json>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_T  CS_TEAM_T
#define TEAM_CT CS_TEAM_CT


public Plugin myinfo =
{
	name        = "PulseStats (CS:S)",
	author      = "Dolly",
	description = "Counter-Strike: Source events for PulseStats",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvPack;
ConVar g_cvChatStats;
char g_sMap[PLATFORM_MAX_PATH];
char g_sMainPlayerStat[64];
int g_iKillStreak[MAXPLAYERS + 1];
bool g_bHasStartedMap;
bool g_bTargetBombedRewardSent;

public void OnPluginStart()
{
	g_cvPack = CreateConVar("sm_pulsestats_css_pack", "css_default.json", "Pack file in addons/sourcemod/configs/pulsestats/ registered on connect.");
	g_cvChatStats = CreateConVar("sm_pulsestats_css_chat_stats", "skill", "Stats whose change the players see in chat: stat keys separated by commas, * = every leaderboard stat, empty = main player stat only.");
	AutoExecConfig(true, "pulsestats_css");

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("weapon_fire", Event_WeaponFire);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("round_start", Event_RoundStart);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	HookEvent("player_spawn", Event_PlayerSpawn);
	HookEvent("bomb_begindefuse", Event_BombBeginDefuse);
	HookEvent("bomb_planted", Event_BombPlanted);
	HookEvent("bomb_defused", Event_BombDefused);
	HookEvent("bomb_exploded", Event_BombExploded);
	HookEvent("bomb_dropped", Event_BombDropped);
	HookEvent("bomb_pickup", Event_BombPickup);
	HookEvent("hostage_follows", Event_HostageFollows);
	HookEvent("hostage_rescued", Event_HostageRescued);
	HookEvent("hostage_killed", Event_HostageKilled);
	HookEvent("hostage_rescued_all", Event_HostagesRescuedAll);
	HookEvent("vip_escaped", Event_VipEscaped);
	HookEvent("vip_killed", Event_VipKilled);
	HookEvent("round_mvp", Event_RoundMVP);
}

public void PulseStats_OnStart(int server_id)
{
	char pack[PLATFORM_MAX_PATH];
	g_cvPack.GetString(pack, sizeof(pack));
	PulseStats_RegisterSchema(pack);
	PulseStats_RegisterTeamSchema();
	PulseStats_SetTeamNames("Counter-Terrorist", "Terrorist", "Spectator");
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
	PulseStats_PushCurrentMap();          // after the schema: the daemon handles the requests in order
	PulseStats_RefreshMainPlayerStat();
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	data.SetBool("is_change", g_bHasStartedMap);
	PulseStats_PushJsonEvent("map_start", data);
	g_bHasStartedMap = true;
	PulseStats_PushCurrentMap();
}

public void OnMapEnd()
{
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void Event_PlayerChangeName(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0 && IsClientInGame(client))
	{
		char newName[MAX_NAME_LENGTH];
		event.GetString("newname", newName, sizeof(newName));
		PulseStats_PushClientName(client, newName);
	}
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_RefreshMainPlayerStat();
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	int victim = GetClientOfUserId(event.GetInt("userid"));
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	if (PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
	{
		DataPack callbackData = new DataPack();
		callbackData.WriteCell(event.GetInt("attacker"));
		callbackData.WriteCell(event.GetInt("userid"));
		if (!PulseStats_PushCssDeath(event, report, PulseStats_ShowPlayerEventChanges, callbackData))
			delete callbackData;
	}
	else
		PulseStats_PushCssDeath(event);

	if (victim > 0)
		g_iKillStreak[victim] = 0;
	if (attacker < 1 || attacker == victim)
		return;

	g_iKillStreak[attacker]++;
	if (event.GetBool("headshot"))
		PulseStats_PushCssAction("headshot", attacker);
	if (event.GetBool("dominated"))
		PulseStats_PushCssAction("domination", attacker, victim);
	if (event.GetBool("revenge"))
		PulseStats_PushCssAction("revenge", attacker, victim);
	if (g_iKillStreak[attacker] >= 2 && g_iKillStreak[attacker] <= 12)
	{
		char action[32];
		FormatEx(action, sizeof(action), "kill_streak_%d", g_iKillStreak[attacker]);
		PulseStats_PushCssAction(action, attacker);
	}
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_RefreshMainPlayerStat();
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	if (!PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
	{
		PulseStats_PushCssHurt(attacker, victim, event.GetInt("dmg_health"));
		return;
	}
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(event.GetInt("attacker"));
	callbackData.WriteCell(event.GetInt("userid"));
	if (!PulseStats_PushCssHurt(attacker, victim, event.GetInt("dmg_health"),
		PulseStats_ShowPlayerEventChanges, callbackData, report))
		delete callbackData;
}

bool PulseStats_PushCssDeath(Event event, const char[] report = "",
	PulseStats_EventCallback callback = INVALID_FUNCTION, any callbackData = 0)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	data.SetBool("attacker_present", attacker > 0);
	data.SetString("map", g_sMap);
	if (callback != INVALID_FUNCTION)
		return PulseStats_PushJsonEvent("player_death", data, callback, callbackData, report);
	return PulseStats_PushJsonEvent("player_death", data);
}

bool PulseStats_PushCssHurt(int attacker, int victim, int damage,
	PulseStats_EventCallback callback = INVALID_FUNCTION, any callbackData = 0, const char[] report = "")
{
	JSON_Object data = new JSON_Object();
	if (damage < 0 || !PulseStats_SetClient(data, "attacker", attacker)
		|| !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	data.SetInt("damage", damage);
	data.SetString("map", g_sMap);
	return PulseStats_PushJsonEvent("player_hurt", data, callback, callbackData, report);
}

public void Event_WeaponFire(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1 || g_sMap[0] == '\0')
		return;

	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "attacker", client))
	{
		json_cleanup_and_delete(data);
		return;
	}
	data.SetString("map", g_sMap);
	PulseStats_PushJsonEvent("weapon_fire", data);
}

public void Event_PlayerSpawn(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;

	g_iKillStreak[client] = 0;
	if (GetPlayerWeaponSlot(client, 4) != -1)
		PulseStats_PushCssAction("spawned_with_the_bomb", client);
	if (HasEntProp(client, Prop_Send, "m_bIsVIP") && GetEntProp(client, Prop_Send, "m_bIsVIP"))
		PulseStats_PushCssAction("became_vip", client);
}

public void Event_BombBeginDefuse(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction(event.GetBool("haskit") ? "begin_bomb_defuse_with_kit" : "begin_bomb_defuse_without_kit", client);
}

public void Event_BombPlanted(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("planted_the_bomb", client, 0, TEAM_T, true, true);
}

public void Event_BombDefused(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("defused_the_bomb", client, 0, 0, false, true);
}

public void Event_BombExploded(Event event, const char[] name, bool dontBroadcast)
{
	if (g_bTargetBombedRewardSent)
		return;

	g_bTargetBombedRewardSent = true;
	PulseStats_PushTeamRewardToPlayers("target_bombed", TEAM_T);
}

public void Event_BombDropped(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("dropped_the_bomb", client);
}

public void Event_BombPickup(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("got_the_bomb", client);
}

public void Event_HostageFollows(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("touched_a_hostage", client);
}

public void Event_HostageRescued(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("rescued_a_hostage", client, 0, TEAM_CT, true);
}

public void Event_HostageKilled(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("killed_a_hostage", client, 0, TEAM_CT, true);
}

public void Event_HostagesRescuedAll(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamRewardToPlayers("all_hostages_rescued", TEAM_CT);
}

public void Event_VipEscaped(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamRewardToPlayers("escaped_as_vip", TEAM_CT);
}

public void Event_VipKilled(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamRewardToPlayers("assassinated_the_vip", TEAM_T);
}

public void Event_RoundMVP(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("round_mvp", client);
}

bool PulseStats_PushCssAction(const char[] name, int attacker = 0, int victim = 0, int team = 0,
	bool includeTeam = false, bool includeMap = false)
{
	PulseStats_RefreshMainPlayerStat();
	JSON_Object data = new JSON_Object();
	if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	if (victim > 0 && !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	if (includeTeam)
	{
		if (team == TEAM_CT)
			data.SetString("team", "ct");
		else if (team == TEAM_T)
			data.SetString("team", "t");
		else
		{
			json_cleanup_and_delete(data);
			return false;
		}
	}
	if (includeMap)
		data.SetString("map", g_sMap);

	if (attacker < 1 || g_sMainPlayerStat[0] == '\0')
		return PulseStats_PushJsonEvent(name, data);

	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	if (!PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
		return PulseStats_PushJsonEvent(name, data);
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(GetClientUserId(attacker));
	callbackData.WriteCell(victim > 0 ? GetClientUserId(victim) : 0);
	if (!PulseStats_PushJsonEvent(name, data, PulseStats_ShowPlayerEventChanges, callbackData, report))
	{
		delete callbackData;
		return false;
	}
	return true;
}

stock void PulseStats_ShowPlayerEventChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_RefreshMainPlayerStat();
	DataPack callbackData = view_as<DataPack>(data);
	callbackData.Reset();
	int attacker = GetClientOfUserId(callbackData.ReadCell());
	int victim = GetClientOfUserId(callbackData.ReadCell());
	delete callbackData;
	if (!success)
		return;

	JSON_Object parsed = json_decode(result);
	if (parsed == null)
		return;
	JSON_Array changes = view_as<JSON_Array>(parsed.GetObject("changes"));
	char type[32];
	char stat[64];
	char label[128];
	char targetId[32];
	char value[64];
	char mainLabel[128];
	char attackerValue[64];
	char victimValue[64];
	char attackerDelta[32];
	char victimDelta[32];
	char attackerAction[64];
	char victimAction[64];
	char reason[96];
	bool hasAttacker = false;
	bool hasVictim = false;
	bool attackerGained = false;
	bool victimGained = false;
	mainLabel[0] = '\0';
	strcopy(attackerAction, sizeof(attackerAction), StrEqual(name, "player_death") ? "for killing" : "during this event");
	strcopy(victimAction, sizeof(victimAction), StrEqual(name, "player_death") ? "after being killed by" : "during this event");
	PulseStats_GetEventReason(name, false, reason, sizeof(reason));
	for (int i = 0; changes != null && i < changes.Length; i++)
	{
		JSON_Object change = changes.GetObject(i);
		if (change == null)
			continue;
		change.GetString("entity_type", type, sizeof(type));
		if (!StrEqual(type, "player"))
			continue;
		change.GetString("target_name", targetId, sizeof(targetId));
		int client = PulseStats_FindClient(targetId);
		if (client < 1)
			continue;
		change.GetString("stat_key", stat, sizeof(stat));
		change.GetString("display_name", label, sizeof(label));
		if (g_sMainPlayerStat[0] != '\0' && StrEqual(stat, g_sMainPlayerStat))
		{
			strcopy(mainLabel, sizeof(mainLabel), label);
			if (client == attacker)
				hasAttacker = PulseStats_FormatMainStatChange(change, attackerValue, sizeof(attackerValue),
					attackerDelta, sizeof(attackerDelta), attackerGained);
			if (client == victim)
				hasVictim = PulseStats_FormatMainStatChange(change, victimValue, sizeof(victimValue),
					victimDelta, sizeof(victimDelta), victimGained);
			continue;
		}
		if (IsFakeClient(client))
			continue;
		PulseStats_FormatChange(change, value, sizeof(value));
		CPrintToChat(client, "{green}[PulseStats]{default} %s: %s", label, value);
	}

	if (mainLabel[0] != '\0')
	{
		if (hasAttacker && attacker > 0 && !IsFakeClient(attacker))
		{
			if (hasVictim && victim > 0)
				CPrintToChat(attacker, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) %s {lightgreen}%N{default} ({olive}%s{default}).",
					attackerGained ? "gained" : "lost", attackerDelta, mainLabel, attackerValue, attackerAction, victim, victimValue);
			else if (StrEqual(name, "player_death") && victim > 0)
				PulseStats_RequestCounterpartStat(attacker, victim, true, mainLabel, attackerValue, attackerDelta, attackerGained);
			else
				CPrintToChat(attacker, "{green}[PulseStats]{default} You %s {olive}%s point(s){default} for {olive}%s{default}. Your {olive}%s{default}: %s.",
					attackerGained ? "gained" : "lost", attackerDelta, reason, mainLabel, attackerValue);
		}
		if (hasVictim && victim > 0 && victim != attacker && !IsFakeClient(victim))
		{
			if (hasAttacker && attacker > 0)
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) %s {lightgreen}%N{default} ({olive}%s{default}).",
					victimGained ? "gained" : "lost", victimDelta, mainLabel, victimValue, victimAction, attacker, attackerValue);
			else if (StrEqual(name, "player_death") && attacker > 0)
				PulseStats_RequestCounterpartStat(victim, attacker, false, mainLabel, victimValue, victimDelta, victimGained);
			else
			{
				PulseStats_GetEventReason(name, true, reason, sizeof(reason));
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s point(s){default} for {olive}%s{default}. Your {olive}%s{default}: %s.",
					victimGained ? "gained" : "lost", victimDelta, reason, mainLabel, victimValue);
			}
		}
	}
	json_cleanup_and_delete(parsed);
}

stock void PulseStats_GetEventReason(const char[] name, bool victim, char[] reason, int maxlen)
{
	if (StrEqual(name, "player_death"))
		strcopy(reason, maxlen, victim ? "being killed by a player" : "killing a player");
	else if (StrEqual(name, "player_hurt"))
		strcopy(reason, maxlen, victim ? "being hurt by another player" : "damaging a player");
	else if (StrEqual(name, "begin_bomb_defuse_without_kit"))
		strcopy(reason, maxlen, "starting to defuse the bomb without a kit");
	else if (StrEqual(name, "begin_bomb_defuse_with_kit"))
		strcopy(reason, maxlen, "starting to defuse the bomb with a kit");
	else if (StrEqual(name, "planted_the_bomb"))
		strcopy(reason, maxlen, "planting the bomb");
	else if (StrEqual(name, "defused_the_bomb"))
		strcopy(reason, maxlen, "defusing the bomb");
	else if (StrEqual(name, "touched_a_hostage"))
		strcopy(reason, maxlen, "touching a hostage");
	else if (StrEqual(name, "rescued_a_hostage"))
		strcopy(reason, maxlen, "rescuing a hostage");
	else if (StrEqual(name, "killed_a_hostage"))
		strcopy(reason, maxlen, "killing a hostage");
	else if (StrEqual(name, "spawned_with_the_bomb"))
		strcopy(reason, maxlen, "spawning with the bomb");
	else if (StrEqual(name, "got_the_bomb"))
		strcopy(reason, maxlen, "picking up the bomb");
	else if (StrEqual(name, "dropped_the_bomb"))
		strcopy(reason, maxlen, "dropping the bomb");
	else if (StrEqual(name, "cts_win") || StrEqual(name, "terrorists_win"))
		strcopy(reason, maxlen, "your team winning the round");
	else if (StrEqual(name, "all_hostages_rescued"))
		strcopy(reason, maxlen, "your team rescuing all hostages");
	else if (StrEqual(name, "target_bombed"))
		strcopy(reason, maxlen, "your team detonating the bomb");
	else if (StrEqual(name, "bomb_defused"))
		strcopy(reason, maxlen, "your team defusing the bomb");
	else if (StrEqual(name, "escaped_as_vip"))
		strcopy(reason, maxlen, "escaping as the VIP");
	else if (StrEqual(name, "assassinated_the_vip"))
		strcopy(reason, maxlen, "your team assassinating the VIP");
	else if (StrEqual(name, "became_vip"))
		strcopy(reason, maxlen, "becoming the VIP");
	else if (StrEqual(name, "headshot"))
		strcopy(reason, maxlen, "scoring a headshot");
	else if (StrEqual(name, "round_mvp"))
		strcopy(reason, maxlen, "earning Round MVP");
	else if (StrEqual(name, "domination"))
		strcopy(reason, maxlen, "dominating an opponent");
	else if (StrEqual(name, "revenge"))
		strcopy(reason, maxlen, "getting revenge");
	else if (StrContains(name, "kill_streak_") == 0)
		FormatEx(reason, maxlen, "reaching a %s-kill streak", name[12]);
	else if (StrEqual(name, "round_end"))
		strcopy(reason, maxlen, "the round ending");
	else if (StrEqual(name, "map_start"))
		strcopy(reason, maxlen, "the map starting");
	else if (StrEqual(name, "map_end"))
		strcopy(reason, maxlen, "the map ending");
	else
	{
		char readable[64];
		strcopy(readable, sizeof(readable), name);
		ReplaceString(readable, sizeof(readable), "_", " ");
		FormatEx(reason, maxlen, "triggering %s", readable);
	}
}

stock void PulseStats_RefreshMainPlayerStat()
{
	if (PulseStats_IsReady())
		PulseStats_GetServerMainPlayerStat(g_sMainPlayerStat, sizeof(g_sMainPlayerStat));
}

stock void PulseStats_RequestCounterpartStat(int recipient, int other, bool recipientIsAttacker,
	const char[] label, const char[] currentValue, const char[] delta, bool gained)
{
	char targetId[32];
	char otherName[MAX_NAME_LENGTH];
	if (!PulseStats_GetClientId(other, targetId, sizeof(targetId)))
		targetId[0] = '\0';
	GetClientName(other, otherName, sizeof(otherName));

	DataPack callbackData = new DataPack();
	callbackData.WriteCell(GetClientUserId(recipient));
	callbackData.WriteString(otherName);
	callbackData.WriteCell(recipientIsAttacker);
	callbackData.WriteString(label);
	callbackData.WriteString(currentValue);
	callbackData.WriteString(delta);
	callbackData.WriteCell(gained);

	if (targetId[0] == '\0')
	{
		PulseStats_ShowUnavailableCounterpart(callbackData);
		return;
	}

	JSON_Object get = new JSON_Object();
	get.SetString("type", "entity");
	get.SetString("entity_type", "player");
	get.SetString("target_name", targetId);
	int size = get.EncodeSize() + 1;
	char[] encoded = new char[size];
	get.Encode(encoded, size);
	json_cleanup_and_delete(get);
	if (RequestManager.Get(encoded, PulseStats_OnCounterpartStat, callbackData) == 0)
		PulseStats_ShowUnavailableCounterpart(callbackData);
}

public void PulseStats_OnCounterpartStat(int requestId, bool success, const char[] response, any data)
{
	DataPack callbackData = view_as<DataPack>(data);
	callbackData.Reset();
	int recipient = GetClientOfUserId(callbackData.ReadCell());
	char otherName[MAX_NAME_LENGTH];
	callbackData.ReadString(otherName, sizeof(otherName));
	bool recipientIsAttacker = callbackData.ReadCell() != 0;
	char label[128];
	char currentValue[64];
	char delta[32];
	callbackData.ReadString(label, sizeof(label));
	callbackData.ReadString(currentValue, sizeof(currentValue));
	callbackData.ReadString(delta, sizeof(delta));
	bool gained = callbackData.ReadCell() != 0;
	delete callbackData;
	if (recipient < 1 || IsFakeClient(recipient))
		return;

	char otherValue[64];
	if (success && PulseStats_ExtractMainStat(response, otherValue, sizeof(otherValue)))
	{
		if (recipientIsAttacker)
			CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) for killing {lightgreen}%s{default} ({olive}%s{default}).",
				gained ? "gained" : "lost", delta, label, currentValue, otherName, otherValue);
		else
			CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) after being killed by {lightgreen}%s{default} ({olive}%s{default}).",
				gained ? "gained" : "lost", delta, label, currentValue, otherName, otherValue);
		return;
	}

	if (recipientIsAttacker)
		CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) for killing {lightgreen}%s{default} ({olive}%s unavailable{default}).",
			gained ? "gained" : "lost", delta, label, currentValue, otherName, label);
	else
		CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) after being killed by {lightgreen}%s{default} ({olive}%s unavailable{default}).",
			gained ? "gained" : "lost", delta, label, currentValue, otherName, label);
}

stock void PulseStats_ShowUnavailableCounterpart(DataPack callbackData)
{
	callbackData.Reset();
	int recipient = GetClientOfUserId(callbackData.ReadCell());
	char otherName[MAX_NAME_LENGTH];
	callbackData.ReadString(otherName, sizeof(otherName));
	bool recipientIsAttacker = callbackData.ReadCell() != 0;
	char label[128];
	char currentValue[64];
	char delta[32];
	callbackData.ReadString(label, sizeof(label));
	callbackData.ReadString(currentValue, sizeof(currentValue));
	callbackData.ReadString(delta, sizeof(delta));
	bool gained = callbackData.ReadCell() != 0;
	delete callbackData;
	if (recipient < 1 || IsFakeClient(recipient))
		return;
	if (recipientIsAttacker)
		CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) for killing {lightgreen}%s{default} ({olive}%s unavailable{default}).",
			gained ? "gained" : "lost", delta, label, currentValue, otherName, label);
	else
		CPrintToChat(recipient, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) after being killed by {lightgreen}%s{default} ({olive}%s unavailable{default}).",
			gained ? "gained" : "lost", delta, label, currentValue, otherName, label);
}

stock bool PulseStats_ExtractMainStat(const char[] response, char[] value, int maxlen)
{
	JSON_Object reply = json_decode(response);
	if (reply == null)
		return false;
	JSON_Object result = reply.GetObject("data");
	JSON_Object stats = result != null ? result.GetObject("stats") : null;
	bool found = false;
	if (stats != null)
	{
		switch (stats.GetType(g_sMainPlayerStat))
		{
			case JSON_Type_Int:
			{
				FormatEx(value, maxlen, "%d", stats.GetInt(g_sMainPlayerStat));
				found = true;
			}
			case JSON_Type_Float:
			{
				FormatEx(value, maxlen, "%.2f", stats.GetFloat(g_sMainPlayerStat));
				found = true;
			}
		}
	}
	json_cleanup_and_delete(reply);
	return found;
}

stock bool PulseStats_FormatMainStatChange(JSON_Object change, char[] currentValue, int currentMax,
	char[] delta, int deltaMax, bool& increased)
{
	switch (change.GetType("new"))
	{
		case JSON_Type_Int:
		{
			int oldValue = change.GetInt("old");
			int newValue = change.GetInt("new");
			FormatEx(currentValue, currentMax, "%d", newValue);
			FormatEx(delta, deltaMax, "%d", newValue >= oldValue ? newValue - oldValue : oldValue - newValue);
			increased = newValue >= oldValue;
			return true;
		}
		case JSON_Type_Float:
		{
			float oldValue = change.GetFloat("old");
			float newValue = change.GetFloat("new");
			FormatEx(currentValue, currentMax, "%.2f", newValue);
			float difference = newValue >= oldValue ? newValue - oldValue : oldValue - newValue;
			FormatEx(delta, deltaMax, "%.2f", difference);
			increased = newValue >= oldValue;
			return true;
		}
	}
	return false;
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	int winner = event.GetInt("winner");
	int reason = event.GetInt("reason");
	if (winner == TEAM_T)
	{
		PulseStats_PushCssRoundEnd("t", "t");
		PulseStats_PushTeamRewardToPlayers("terrorists_win", TEAM_T);
	}
	else if (winner == TEAM_CT)
	{
		PulseStats_PushCssRoundEnd("ct", "ct");
		PulseStats_PushTeamRewardToPlayers("cts_win", TEAM_CT);
	}
	else
		PulseStats_PushCssRoundEnd("none");

	switch (reason)
	{
		case CSRoundEnd_TargetBombed:
		{
			if (!g_bTargetBombedRewardSent)
			{
				g_bTargetBombedRewardSent = true;
				PulseStats_PushTeamRewardToPlayers("target_bombed", TEAM_T);
			}
		}
		case CSRoundEnd_BombDefused: PulseStats_PushTeamRewardToPlayers("bomb_defused", TEAM_CT);
	}
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	g_bTargetBombedRewardSent = false;
}

void PulseStats_PushCssRoundEnd(const char[] winner, const char[] team = "")
{
	JSON_Object data = new JSON_Object();
	data.SetString("winner", winner);
	data.SetString("map", g_sMap);
	if (team[0] != '\0')
		data.SetString("team", team);
	PulseStats_PushJsonEvent("round_end", data);
}

void PulseStats_PushTeamRewardToPlayers(const char[] action, int team)
{
	PulseStats_PushTeamRewardAnnouncement(action, team);
	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client) && GetClientTeam(client) == team)
			PulseStats_PushCssAction(action, client);
	}
}

void PulseStats_PushTeamRewardAnnouncement(const char[] action, int team)
{
	JSON_Object data = new JSON_Object();
	data.SetString("team", team == TEAM_T ? "t" : "ct");

	DataPack callbackData = new DataPack();
	callbackData.WriteCell(team);
	if (!PulseStats_PushJsonEvent(action, data, PulseStats_ShowTeamReward, callbackData, "team.team_points"))
		delete callbackData;
}

public void PulseStats_ShowTeamReward(const char[] name, bool success, const char[] result, any data)
{
	DataPack callbackData = view_as<DataPack>(data);
	callbackData.Reset();
	int team = callbackData.ReadCell();
	delete callbackData;
	if (!success)
		return;

	JSON_Object parsed = json_decode(result);
	if (parsed == null)
		return;

	JSON_Array changes = view_as<JSON_Array>(parsed.GetObject("changes"));
	char type[32];
	char stat[64];
	char teamName[32];
	strcopy(teamName, sizeof(teamName), team == TEAM_T ? "Terrorists" : "Counter-Terrorists");
	for (int i = 0; changes != null && i < changes.Length; i++)
	{
		JSON_Object change = changes.GetObject(i);
		if (change == null)
			continue;
		change.GetString("entity_type", type, sizeof(type));
		change.GetString("stat_key", stat, sizeof(stat));
		if (!StrEqual(type, "team") || !StrEqual(stat, "team_points"))
			continue;

		int oldValue = change.GetInt("old");
		int newValue = change.GetInt("new");
		int delta = newValue - oldValue;
		if (delta > 0)
			CPrintToChatAll("{green}[PulseStats]{default} {olive}%s{default} got %d team point(s) for winning the round.", teamName, delta);
		else if (delta < 0)
			CPrintToChatAll("{green}[PulseStats]{default} {olive}%s{default} lost %d team point(s) for winning the round.", teamName, -delta);
		break;
	}
	json_cleanup_and_delete(parsed);
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PushClientTeam(client, event.GetInt("team"));
}

void PushClientTeam(int client, int team = -1)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;
	if (team == -1)
		team = GetClientTeam(client);

	switch (team)
	{
		case TEAM_CT: PulseStats_SetClientInfo(client, "current_team", "ct");
		case TEAM_T:  PulseStats_SetClientInfo(client, "current_team", "t");
		case 1:       PulseStats_SetClientInfo(client, "current_team", "spec");
	}
}
