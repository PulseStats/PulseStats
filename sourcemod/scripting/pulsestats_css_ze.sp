/**
 * PulseStats (CS:S Zombie Escape)
 *
 * Zombie Escape events for PulseStats, with zombiereloaded. Needs pulsestats_core. Use it INSTEAD of pulsestats_css.
 *   player_infect  attacker (absent for a mother zombie), victim, mother
 *   player_hurt    damage of a human to a zombie, added up per attacker/victim and sent once a second
 *   player_death   attacker, victim, weapon, headshot
 *   round_end      winner: "humans", "zombies" or "none"
 *   map_start / map_end    map (opens and closes the "map" period)
 *
 * After player events, affected players see main-stat changes plus the requested changes from the report.
 *
 * Schema: copy games/css.json of the PulseStats repository to addons/sourcemod/configs/pulsestats/css.json (it has
 * the infection and damage point stats, and their css_zescape.* config defaults).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <multicolors>
#include <zombiereloaded>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES 2
#define TEAM_HUMANS  3

public Plugin myinfo =
{
	name        = "PulseStats (CS:S Zombie Escape)",
	author      = "Dolly",
	description = "Zombie Escape events for PulseStats",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvPack;
ConVar g_cvChatStats;
char g_sMap[PLATFORM_MAX_PATH];
char g_sMainPlayerStat[64];

// damage of attacker -> victim not sent yet (a ZE round has thousands of hits: one event per pair and second is enough)
int g_iDamage[MAXPLAYERS + 1][MAXPLAYERS + 1];

public void OnPluginStart()
{
	g_cvPack = CreateConVar("sm_pulsestats_ze_pack", "css.json", "Pack file in addons/sourcemod/configs/pulsestats/ registered on connect.");
	g_cvChatStats = CreateConVar("sm_pulsestats_ze_chat_stats", "skill, infect_points", "Stats whose change the players see in chat: stat keys separated by commas, * = every leaderboard stat, empty = main player stat only.");
	AutoExecConfig(true, "pulsestats_css_ze");

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	CreateTimer(1.0, Timer_SendDamage, _, TIMER_REPEAT);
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
	PulseStats_SetTeamNames("Humans", "Zombies", "Spectator");
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
	PulseStats_PushCurrentMap();          // after the schema: the daemon handles the requests in order
	PulseStats_GetServerMainPlayerStat(g_sMainPlayerStat, sizeof(g_sMainPlayerStat));
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	PulseStats_PushMapEvent("map_start", g_sMap);
	PulseStats_PushCurrentMap();
}

public void OnMapEnd()
{
	SendDamage();
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void OnClientDisconnect(int client)
{
	// the client's id is still known now, not after the disconnect
	for (int other = 1; other <= MaxClients; other++)
	{
		SendPairDamage(client, other);
		SendPairDamage(other, client);
	}
}

public void ZR_OnClientInfected(int client, int attacker, bool motherInfect, bool respawnOverride, bool respawn)
{
	JSON_Object data = new JSON_Object();
	char victimId[32];
	if (!PulseStats_GetClientId(client, victimId, sizeof(victimId))
		|| !data.SetString("victim", victimId))
	{
		json_cleanup_and_delete(data);
		return;
	}
	if (attacker != client)
		PulseStats_SetClient(data, "attacker", attacker);
	data.SetBool("mother", motherInfect);
	char report[256];
	PulseStats_GetChatReport(report, sizeof(report));
	PulseStats_PushJsonEvent("player_infect", data, PulseStats_ShowInfectionChanges, 0, report);
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || victim > MaxClients)
		return;
	// Infection is reported by ZR_OnClientInfected; the victim may already be a zombie here.
	if (attacker > 0 && ZR_IsClientZombie(attacker)
		&& (ZR_IsClientHuman(victim) || ZR_IsClientZombie(victim)))
		return;

	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return;
	}
	bool attackerPresent = attacker > 0 && PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	data.SetBool("attacker_present", attackerPresent);

	char report[256];
	PulseStats_GetChatReport(report, sizeof(report));
	PulseStats_PushJsonEvent("player_death", data, PulseStats_ShowEventChanges, 0, report);
}

void PulseStats_GetChatReport(char[] report, int maxlen)
{
	g_cvChatStats.GetString(report, maxlen);
	PulseStats_AddReportStat(report, maxlen, g_sMainPlayerStat);
}

stock void PulseStats_ShowEventChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

stock void PulseStats_ShowInfectionChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || attacker > MaxClients || victim < 1 || victim > MaxClients || attacker == victim)
		return;
	// only what a human does to a zombie counts (a zombie's hit infects, it is player_infect)
	if (!ZR_IsClientHuman(attacker) || !ZR_IsClientZombie(victim))
		return;
	g_iDamage[attacker][victim] += event.GetInt("dmg_health");
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	SendDamage();
	int winner = event.GetInt("winner");
	if (winner == TEAM_HUMANS)
		PulseStats_PushRoundEnd("humans", "ct");
	else if (winner == TEAM_ZOMBIES)
		PulseStats_PushRoundEnd("zombies", "t");
	else
		PulseStats_PushRoundEnd("none");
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
		case TEAM_HUMANS:  PulseStats_SetClientInfo(client, "current_team", "ct");
		case TEAM_ZOMBIES: PulseStats_SetClientInfo(client, "current_team", "t");
		case 1:            PulseStats_SetClientInfo(client, "current_team", "spec");
	}
}

public Action Timer_SendDamage(Handle timer)
{
	SendDamage();
	return Plugin_Continue;
}

void SendDamage()
{
	for (int attacker = 1; attacker <= MaxClients; attacker++)
	{
		for (int victim = 1; victim <= MaxClients; victim++)
			SendPairDamage(attacker, victim);
	}
}

void SendPairDamage(int attacker, int victim)
{
	int damage = g_iDamage[attacker][victim];
	if (damage <= 0)
		return;
	g_iDamage[attacker][victim] = 0;
	char report[256];
	PulseStats_GetChatReport(report, sizeof(report));
	PulseStats_PushHurt(attacker, victim, damage, PulseStats_ShowEventChanges, 0, report);
}
