/**
 * PulseStats (CS:S)
 *
 * Counter-Strike: Source events for PulseStats. Needs pulsestats_core.
 *   player_death   attacker, victim, weapon, headshot
 *   player_hurt    attacker, victim, damage (health damage)
 *   bomb, hostage, MVP and kill events    individual CSS actions
 *   round_end      winner: "t", "ct" or "none", plus round outcome actions
 *   map_start / map_end    map (opens and closes the "map" period; map_start also sets server.current_map)
 *   player_team    player, team, oldteam: "t", "ct", "spec" or "none" (sets the player's current_team)
 *
 * Event notifications are configured in the game pack. Events without a template show their requested stat changes.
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

/** The notifications of the daemon's own events (an award at the end of a map, a period that ends). */
public void PulseStats_OnNotify(const char[] event_name, const char[] result)
{
	PulseStats_ShowConfiguredEvent(event_name, true, result, 0);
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
	if (!PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
		report[0] = '\0';
	PulseStats_PushCssDeath(event, report, PulseStats_ShowPlayerEventChanges);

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
		report[0] = '\0';
	PulseStats_PushCssHurt(attacker, victim, event.GetInt("dmg_health"),
		PulseStats_ShowPlayerEventChanges, 0, report);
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
	bool attackerPresent = attacker > 0 && PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	data.SetBool("attacker_present", attackerPresent);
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
		report[0] = '\0';
	return PulseStats_PushJsonEvent(name, data, PulseStats_ShowPlayerEventChanges, 0, report);
}

stock void PulseStats_ShowPlayerEventChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

stock void PulseStats_RefreshMainPlayerStat()
{
	if (PulseStats_IsReady())
		PulseStats_GetServerMainPlayerStat(g_sMainPlayerStat, sizeof(g_sMainPlayerStat));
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

	PulseStats_PushJsonEvent(action, data, PulseStats_ShowTeamReward, 0, "team.team_points");
}

public void PulseStats_ShowTeamReward(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	int oldteam = event.GetInt("oldteam");
	if (client > 0)
		PushClientTeam(client, event.GetInt("team"), oldteam);
}

void PushClientTeam(int client, int team = -1, int oldteam = -1)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;
	if (team == -1)
		team = GetClientTeam(client);

	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "player", client))
	{
		json_cleanup_and_delete(data);
		return;
	}

	char team_str[5], oldteam_str[5];
	GetTeamNameShortened(team, team_str, sizeof(team_str));
	GetTeamNameShortened(oldteam, oldteam_str, sizeof(oldteam_str));
	data.SetString("team", team_str);
	data.SetString("oldteam", oldteam_str);
	PulseStats_PushJsonEvent("player_team", data);
}

void GetTeamNameShortened(int team_id, char[] buff, int max_len)
{
	switch (team_id)
	{
		case TEAM_T:
		{
			FormatEx(buff, max_len, "t");
		}
		case TEAM_CT:
		{
			FormatEx(buff, max_len, "ct");
		}
		case CS_TEAM_SPECTATOR:
		{
			FormatEx(buff, max_len, "spec");
		}
		default:
		{
			FormatEx(buff, max_len, "none");
		}
	}
}
