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
 * After a kill or an infection, the players involved see in chat how the stats of sm_pulsestats_ze_chat_stats changed
 * ("[PulseStats] Infection points: 4 (+2)").
 *
 * Schema: copy games/css.json of the PulseStats repository to addons/sourcemod/configs/pulsestats/css.json (it has
 * the infection and damage point stats, and their css_zescape.* config defaults).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <zombiereloaded>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES 2
#define TEAM_HUMANS  3

// the entity types, the current_map info and the events this plugin pushes; the same definitions as games/css.json
#define FALLBACK_SCHEMA "{\"entity_types\":[{\"code\":\"weapon\",\"display_name\":\"Weapons\",\"data\":{\"auto_create\":true}},{\"code\":\"map\",\"display_name\":\"Maps\",\"data\":{\"auto_create\":true}},{\"code\":\"team\",\"display_name\":\"Teams\",\"data\":{\"auto_create\":true}}],\"infos\":[{\"entity_type\":\"server\",\"info_key\":\"current_map\",\"display_name\":\"Current map\",\"description\":\"The map the game server is currently running\",\"value_type\":\"entity_map\",\"default_value\":\"\"}],\"events\":[{\"event_name\":\"player_death\",\"event_displayname\":\"Player death\",\"event_entity_type\":\"player\",\"roles\":{\"attacker\":\"player\",\"victim\":\"player\",\"weapon\":\"weapon\"},\"event_data\":{\"headshot\":{\"type\":\"bool\",\"default\":false}}},{\"event_name\":\"player_hurt\",\"event_displayname\":\"Player hurt\",\"roles\":{\"attacker\":\"player\",\"victim\":\"player\"},\"event_data\":{\"damage\":{\"type\":\"int\",\"required\":true}}},{\"event_name\":\"player_infect\",\"event_displayname\":\"Zombie infected a human\",\"roles\":{\"attacker\":\"player\",\"victim\":\"player\"},\"event_data\":{\"mother\":{\"type\":\"bool\",\"default\":false}}},{\"event_name\":\"round_end\",\"event_displayname\":\"Round end\",\"roles\":{\"srv\":\"server\",\"team\":\"team\"},\"event_data\":{\"winner\":{\"type\":\"string\",\"default\":\"none\"}}},{\"event_name\":\"map_start\",\"event_displayname\":\"Map started\",\"roles\":{\"map\":\"map\"}},{\"event_name\":\"map_end\",\"event_displayname\":\"Map ended\",\"roles\":{\"map\":\"map\"}}]}"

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

// damage of attacker -> victim not sent yet (a ZE round has thousands of hits: one event per pair and second is enough)
int g_iDamage[MAXPLAYERS + 1][MAXPLAYERS + 1];

public void OnPluginStart()
{
	g_cvPack = CreateConVar("sm_pulsestats_ze_pack", "css.json", "Pack file in addons/sourcemod/configs/pulsestats/ registered on connect.");
	g_cvChatStats = CreateConVar("sm_pulsestats_ze_chat_stats", "skill, infect_points", "Stats whose change the players see in chat after a kill or an infection: stat keys separated by commas, * = every leaderboard stat, empty = none.");
	AutoExecConfig(true, "pulsestats_css_ze");

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	CreateTimer(1.0, Timer_SendDamage, _, TIMER_REPEAT);
}

public void PulseStats_OnStart(int server_id)
{
	char pack[PLATFORM_MAX_PATH];
	g_cvPack.GetString(pack, sizeof(pack));
	PulseStats_RegisterSchema(pack, FALLBACK_SCHEMA);
	PulseStats_RegisterTeamSchema();
	PulseStats_SetTeamNames("Humans", "Zombies", "Spectator");
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
	PulseStats_PushCurrentMap();          // after the schema: the daemon handles the requests in order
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
	if (!PulseStats_SetClient(data, "victim", client))
	{
		json_cleanup_and_delete(data);
		return;
	}
	if (attacker != client)
		PulseStats_SetClient(data, "attacker", attacker);
	data.SetBool("mother", motherInfect);
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	PulseStats_PushJsonEventShown("player_infect", data, report);
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	PulseStats_PushDeath(event, report);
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
	PulseStats_PushHurt(attacker, victim, damage);
}
