/**
 * PulseStats (CS:S Zombie Escape)
 *
 * Zombie Escape events for PulseStats, with zombiereloaded. Needs pulsestats_core. Use it INSTEAD of pulsestats_css.
 *   player_infect   a zombie infected a human: victim, attacker (absent for the Mother Zombie's own infection),
 *                   super (the player who infected 'attacker' within sm_pulsestats_ze_super_infect_window, a chain)
 *   player_hurt     human -> zombie damage, added up per attacker/victim pair and sent once a second
 *   player_death    a human killed a zombie (zombie-caused deaths are reported as player_infect, not here)
 *   round_start / round_end    winner: "humans", "zombies" or "none"
 *   map_start / map_end        opens and closes the "map" period
 *   boss_damage / boss_dead / boss_fight_end    BossHP fights (optional: only fires while BossHP is loaded)
 *   chat_message    buffered chat (PulseStats_HookChat), pushed every sm_pulsestats_chat_batch_interval seconds
 *
 * After player events, affected players see the configured stat changes from the daemon's notifications.
 *
 * Schema: the pack is imported into the game's defaults, not registered by the plugin (see tools/
 * import_pack_to_defaults.py --pack games/css_ze.json --game css_ze). Needs zombiereloaded.inc; BossHP.inc is
 * optional (boss_* events and bosses_fights_count simply never fire without it).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <multicolors>
#include <zombiereloaded>
#include <BossHP>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES   2
#define TEAM_HUMANS    3
#define MAX_BOSS_ENTS  2048

public Plugin myinfo =
{
	name        = "PulseStats (CS:S Zombie Escape)",
	author      = "Dolly",
	description = "Zombie Escape events for PulseStats",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvSuperInfectWindow;
char g_sMap[PLATFORM_MAX_PATH];
char g_sMainPlayerStat[64];
bool g_bHasStartedMap;

// damage of attacker -> victim not sent per hit (a ZE round has thousands of hits): one event per pair, per second
int g_iDamage[MAXPLAYERS + 1][MAXPLAYERS + 1];
char g_sLastWeapon[MAXPLAYERS + 1][MAXPLAYERS + 1][32];

// who last infected this player, and when, for the super-infection chain (reset every round and on disconnect)
int g_iInfectedBy[MAXPLAYERS + 1];
float g_fInfectedAt[MAXPLAYERS + 1];

// which players damaged a given boss entity during its current fight (BossHP is optional; harmless if never loaded)
bool g_bBossParticipant[MAX_BOSS_ENTS][MAXPLAYERS + 1];

public void OnPluginStart()
{
	AutoExecConfig(true, "pulsestats_css_ze");
	g_cvSuperInfectWindow = CreateConVar("sm_pulsestats_ze_super_infect_window", "30.0",
		"Seconds after being infected during which infecting someone else credits the original infector too.", _, true, 0.0);

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_start", Event_RoundStart);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	CreateTimer(1.0, Timer_SendDamage, _, TIMER_REPEAT);
	PulseStats_HookChat();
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

public void PulseStats_OnStart(int server_id)
{
	PulseStats_PushCurrentMap();
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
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
	g_iInfectedBy[client] = 0;
	g_fInfectedAt[client] = 0.0;
}

public void ZR_OnClientInfected(int client, int attacker, bool motherInfect, bool respawnOverride, bool respawn)
{
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", client))
	{
		json_cleanup_and_delete(data);
		return;
	}

	int superClient = 0;
	if (!motherInfect && attacker > 0 && attacker != client)
	{
		PulseStats_SetClient(data, "attacker", attacker);
		if (g_iInfectedBy[attacker] > 0 && IsClientInGame(g_iInfectedBy[attacker])
			&& (GetGameTime() - g_fInfectedAt[attacker]) <= g_cvSuperInfectWindow.FloatValue)
			superClient = g_iInfectedBy[attacker];
	}
	data.SetBool("mother", motherInfect);
	if (superClient > 0)
		PulseStats_SetClient(data, "super", superClient);

	PulseStats_PushJsonEvent("player_infect", data, PulseStats_ShowInfectionChanges, 0);

	g_iInfectedBy[client] = (attacker > 0 && attacker != client) ? attacker : 0;
	g_fInfectedAt[client] = GetGameTime();
	PulseStats_RefreshMainPlayerStat();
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

	// What's left: a suicide/fall death, or a human killing a zombie (attacker, when present, is a human: the
	// zombie-attacker case above was already filtered out).
	PulseStats_RefreshMainPlayerStat();
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return;
	}
	if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))
	{
		json_cleanup_and_delete(data);
		return;
	}
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);

	PulseStats_PushJsonEvent("player_death", data, PulseStats_ShowEventChanges, 0);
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

	char weapon[32];
	event.GetString("weapon", weapon, sizeof(weapon));
	g_iDamage[attacker][victim] += event.GetInt("dmg_health");
	strcopy(g_sLastWeapon[attacker][victim], sizeof(g_sLastWeapon[]), weapon);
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
	PulseStats_PushHurt(attacker, victim, damage, g_sLastWeapon[attacker][victim], PulseStats_ShowEventChanges, 0);
	g_sLastWeapon[attacker][victim][0] = '\0';
}

bool PulseStats_PushHurt(int attacker, int victim, int damage, const char[] weapon,
	PulseStats_EventCallback callback = INVALID_FUNCTION, any cbdata = 0)
{
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "attacker", attacker) || !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	data.SetInt("damage", damage);
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	return PulseStats_PushJsonEvent("player_hurt", data, callback, cbdata);
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iInfectedBy[client] = 0;
		g_fInfectedAt[client] = 0.0;
	}

	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	PulseStats_PushJsonEvent("round_start", data);
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	SendDamage();
	int winner = event.GetInt("winner");
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	switch (winner)
	{
		case TEAM_HUMANS:
		{
			data.SetString("winner", "humans");
			data.SetString("team", "humans");
		}
		case TEAM_ZOMBIES:
		{
			data.SetString("winner", "zombies");
			data.SetString("team", "zombies");
		}
		default:
		{
			data.SetString("winner", "none");
		}
	}
	PulseStats_PushJsonEvent("round_end", data, PulseStats_ShowEventChanges, 0);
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

	char teamStr[8], oldTeamStr[8];
	GetZeTeamName(team, teamStr, sizeof(teamStr));
	GetZeTeamName(oldteam, oldTeamStr, sizeof(oldTeamStr));
	data.SetString("team", teamStr);
	data.SetString("oldteam", oldTeamStr);
	PulseStats_PushJsonEvent("player_team", data);
}

void GetZeTeamName(int team_id, char[] buff, int max_len)
{
	switch (team_id)
	{
		case TEAM_HUMANS:  strcopy(buff, max_len, "humans");
		case TEAM_ZOMBIES: strcopy(buff, max_len, "zombies");
		case 1:            strcopy(buff, max_len, "spec");
		default:           strcopy(buff, max_len, "none");
	}
}

public void BossHP_OnBossInitialized(CBoss boss)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;
	for (int client = 1; client <= MaxClients; client++)
		g_bBossParticipant[entity][client] = false;
}

public void BossHP_OnBossDamaged(CBoss boss, CConfig config, int activator, float damage)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;

	char bossName[64];
	config.GetName(bossName, sizeof(bossName));

	JSON_Object data = new JSON_Object();
	data.SetString("boss", bossName);
	if (activator >= 1 && activator <= MaxClients && IsClientInGame(activator))
	{
		g_bBossParticipant[entity][activator] = true;
		PulseStats_SetClient(data, "attacker", activator);
	}
	data.SetInt("damage", RoundToNearest(damage));
	PulseStats_PushJsonEvent("boss_damage", data);
}

public void BossHP_OnBossDead(CBoss boss)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;

	char bossName[64];
	boss.dConfig.GetName(bossName, sizeof(bossName));

	JSON_Object data = new JSON_Object();
	data.SetString("boss", bossName);
	PulseStats_PushJsonEvent("boss_dead", data);

	for (int client = 1; client <= MaxClients; client++)
	{
		if (!g_bBossParticipant[entity][client])
			continue;
		g_bBossParticipant[entity][client] = false;

		JSON_Object fightData = new JSON_Object();
		fightData.SetString("boss", bossName);
		if (!PulseStats_SetClient(fightData, "attacker", client))
		{
			json_cleanup_and_delete(fightData);
			continue;
		}
		PulseStats_PushJsonEvent("boss_fight_end", fightData, PulseStats_ShowEventChanges, 0);
	}
}

stock void PulseStats_RefreshMainPlayerStat()
{
	if (PulseStats_IsReady())
		PulseStats_GetServerMainPlayerStat(g_sMainPlayerStat, sizeof(g_sMainPlayerStat));
}
