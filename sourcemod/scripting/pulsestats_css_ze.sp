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

	if (report[0] == '\0')
	{
		PulseStats_PushJsonEvent("player_infect", data);
		return;
	}

	DataPack callbackData = new DataPack();
	callbackData.WriteCell(attacker > 0 ? GetClientUserId(attacker) : 0);
	callbackData.WriteString(victimId);
	char victimName[MAX_NAME_LENGTH];
	GetClientName(client, victimName, sizeof(victimName));
	callbackData.WriteString(victimName);
	if (!PulseStats_PushJsonEvent("player_infect", data, PulseStats_ShowInfectionChanges, callbackData, report))
		delete callbackData;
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
	PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));

	char report[256];
	PulseStats_GetChatReport(report, sizeof(report));
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(event.GetInt("attacker"));
	callbackData.WriteCell(event.GetInt("userid"));
	if (!PulseStats_PushJsonEvent("player_death", data, PulseStats_ShowEventChanges, callbackData, report))
		delete callbackData;
}

void PulseStats_GetChatReport(char[] report, int maxlen)
{
	g_cvChatStats.GetString(report, maxlen);
	PulseStats_AddReportStat(report, maxlen, g_sMainPlayerStat);
}

stock void PulseStats_ShowEventChanges(const char[] name, bool success, const char[] result, any data)
{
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
	char value[64];
	char targetId[32];
	char mainLabel[128];
	char attackerMainValue[64];
	char victimMainValue[64];
	char attackerDelta[32];
	char victimDelta[32];
	char attackerAction[64];
	char victimAction[64];
	bool hasAttackerMainValue = false;
	bool hasVictimMainValue = false;
	bool attackerGained = false;
	bool victimGained = false;
	mainLabel[0] = '\0';
	attackerMainValue[0] = '\0';
	victimMainValue[0] = '\0';
	attackerDelta[0] = '\0';
	victimDelta[0] = '\0';
	strcopy(attackerAction, sizeof(attackerAction), StrEqual(name, "player_death") ? "for killing" : "during this event");
	strcopy(victimAction, sizeof(victimAction), StrEqual(name, "player_death") ? "after being killed by" : "during this event");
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
		if (client == 0)
			continue;

		change.GetString("stat_key", stat, sizeof(stat));
		change.GetString("display_name", label, sizeof(label));
		if (g_sMainPlayerStat[0] != '\0' && StrEqual(stat, g_sMainPlayerStat))
		{
			strcopy(mainLabel, sizeof(mainLabel), label);
			if (client == attacker)
				hasAttackerMainValue = PulseStats_FormatInfectionSkillChange(change, attackerMainValue,
					sizeof(attackerMainValue), attackerDelta, sizeof(attackerDelta), attackerGained);
			if (client == victim)
				hasVictimMainValue = PulseStats_FormatInfectionSkillChange(change, victimMainValue,
					sizeof(victimMainValue), victimDelta, sizeof(victimDelta), victimGained);
		}
		else if (!IsFakeClient(client))
		{
			PulseStats_FormatChange(change, value, sizeof(value));
			CPrintToChat(client, "{green}[PulseStats]{default} %s: %s", label, value);
		}
	}

	if (mainLabel[0] != '\0')
	{
		if (attacker > 0 && attacker != victim && !IsFakeClient(attacker) && hasAttackerMainValue)
		{
			if (hasVictimMainValue && victim > 0)
				CPrintToChat(attacker, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) %s {lightgreen}%N{default} ({olive}%s{default}).",
					attackerGained ? "gained" : "lost", attackerDelta, mainLabel, attackerMainValue, attackerAction, victim, victimMainValue);
			else
				CPrintToChat(attacker, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s).",
					attackerGained ? "gained" : "lost", attackerDelta, mainLabel, attackerMainValue);
		}
		if (victim > 0 && victim != attacker && !IsFakeClient(victim) && hasVictimMainValue)
		{
			if (hasAttackerMainValue && attacker > 0)
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) %s {lightgreen}%N{default} ({olive}%s{default}).",
					victimGained ? "gained" : "lost", victimDelta, mainLabel, victimMainValue, victimAction, attacker, attackerMainValue);
			else
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s).",
					victimGained ? "gained" : "lost", victimDelta, mainLabel, victimMainValue);
		}
	}
	json_cleanup_and_delete(parsed);
}

stock void PulseStats_ShowInfectionChanges(const char[] name, bool success, const char[] result, any data)
{
	DataPack callbackData = view_as<DataPack>(data);
	callbackData.Reset();
	int attacker = GetClientOfUserId(callbackData.ReadCell());
	char victimId[32];
	char victimName[MAX_NAME_LENGTH];
	callbackData.ReadString(victimId, sizeof(victimId));
	callbackData.ReadString(victimName, sizeof(victimName));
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
	char mainLabel[128];
	char currentValue[64];
	char changeValue[32];
	bool increased = false;
	bool hasMainChange = false;
	mainLabel[0] = '\0';
	currentValue[0] = '\0';
	changeValue[0] = '\0';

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
		change.GetString("stat_key", stat, sizeof(stat));
		change.GetString("display_name", label, sizeof(label));

		if (g_sMainPlayerStat[0] != '\0' && StrEqual(stat, g_sMainPlayerStat))
		{
			if (client == attacker && PulseStats_FormatInfectionSkillChange(change, currentValue,
				sizeof(currentValue), changeValue, sizeof(changeValue), increased))
			{
				strcopy(mainLabel, sizeof(mainLabel), label);
				hasMainChange = true;
			}
			continue;
		}

		if (client > 0 && !IsFakeClient(client))
		{
			char value[64];
			PulseStats_FormatChange(change, value, sizeof(value));
			CPrintToChat(client, "{green}[PulseStats]{default} %s: %s", label, value);
		}
	}
	json_cleanup_and_delete(parsed);

	if (!hasMainChange || attacker < 1 || IsFakeClient(attacker))
		return;

	JSON_Object get = new JSON_Object();
	get.SetString("type", "entity");
	get.SetString("entity_type", "player");
	get.SetString("target_name", victimId);
	int size = get.EncodeSize() + 1;
	char[] encoded = new char[size];
	get.Encode(encoded, size);
	json_cleanup_and_delete(get);

	DataPack victimData = new DataPack();
	victimData.WriteCell(GetClientUserId(attacker));
	victimData.WriteString(victimName);
	victimData.WriteString(mainLabel);
	victimData.WriteString(currentValue);
	victimData.WriteString(changeValue);
	victimData.WriteCell(increased);
	if (RequestManager.Get(encoded, PulseStats_ShowInfectionVictimStat, victimData) == 0)
	{
		delete victimData;
		CPrintToChat(attacker, "{green}[PulseStats]{default} Your {olive}%s{default} is now %s after infecting %s; their stat is unavailable.",
			mainLabel, currentValue, victimName);
	}
}

stock bool PulseStats_FormatInfectionSkillChange(JSON_Object change, char[] currentValue, int currentMax,
	char[] changeValue, int changeMax, bool& increased)
{
	switch (change.GetType("new"))
	{
		case JSON_Type_Int:
		{
			int oldValue = change.GetInt("old");
			int newValue = change.GetInt("new");
			FormatEx(currentValue, currentMax, "%d", newValue);
			FormatEx(changeValue, changeMax, "%d", newValue >= oldValue ? newValue - oldValue : oldValue - newValue);
			increased = newValue >= oldValue;
			return true;
		}
		case JSON_Type_Float:
		{
			float oldValue = change.GetFloat("old");
			float newValue = change.GetFloat("new");
			FormatEx(currentValue, currentMax, "%.2f", newValue);
			float difference = newValue >= oldValue ? newValue - oldValue : oldValue - newValue;
			FormatEx(changeValue, changeMax, "%.2f", difference);
			increased = newValue >= oldValue;
			return true;
		}
	}
	return false;
}

public void PulseStats_ShowInfectionVictimStat(int request_id, bool success, const char[] response, any data)
{
	DataPack callbackData = view_as<DataPack>(data);
	callbackData.Reset();
	int attacker = GetClientOfUserId(callbackData.ReadCell());
	char victimName[MAX_NAME_LENGTH];
	char label[128];
	char currentValue[64];
	char changeValue[32];
	callbackData.ReadString(victimName, sizeof(victimName));
	callbackData.ReadString(label, sizeof(label));
	callbackData.ReadString(currentValue, sizeof(currentValue));
	callbackData.ReadString(changeValue, sizeof(changeValue));
	bool increased = callbackData.ReadCell() != 0;
	delete callbackData;

	if (attacker < 1 || IsFakeClient(attacker))
		return;

	JSON_Object parsed = json_decode(response);
	JSON_Object result = success && parsed != null ? parsed.GetObject("data") : null;
	JSON_Object stats = result != null ? result.GetObject("stats") : null;
	if (stats == null)
	{
		CPrintToChat(attacker, "{green}[PulseStats]{default} Your {olive}%s{default} is now %s after infecting %s; their stat is unavailable.",
			label, currentValue, victimName);
		if (parsed != null)
			json_cleanup_and_delete(parsed);
		return;
	}

	char victimValue[64];
	victimValue[0] = '\0';
	bool hasVictimValue = false;
	switch (stats.GetType(g_sMainPlayerStat))
	{
		case JSON_Type_Int:
		{
			FormatEx(victimValue, sizeof(victimValue), "%d", stats.GetInt(g_sMainPlayerStat));
			hasVictimValue = true;
		}
		case JSON_Type_Float:
		{
			FormatEx(victimValue, sizeof(victimValue), "%.2f", stats.GetFloat(g_sMainPlayerStat));
			hasVictimValue = true;
		}
	}
	if (!hasVictimValue)
	{
		CPrintToChat(attacker, "{green}[PulseStats]{default} Your {olive}%s{default} is now %s after infecting %s; their stat is unavailable.",
			label, currentValue, victimName);
		if (parsed != null)
			json_cleanup_and_delete(parsed);
		return;
	}
	if (increased)
		CPrintToChat(attacker, "{green}[PulseStats]{default} You gained {olive}%s points{default} for your {olive}%s{default} (%s) for infecting {lightgreen}%s{default} ({olive}%s{default}).",
			changeValue, label, currentValue, victimName, victimValue);
	else
		CPrintToChat(attacker, "{green}[PulseStats]{default} You lost {olive}%s points{default} for your {olive}%s{default} (%s) for infecting {lightgreen}%s{default} ({olive}%s{default}).",
			changeValue, label, currentValue, victimName, victimValue);
	if (parsed != null)
		json_cleanup_and_delete(parsed);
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
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(GetClientUserId(attacker));
	callbackData.WriteCell(GetClientUserId(victim));
	if (!PulseStats_PushHurt(attacker, victim, damage, PulseStats_ShowEventChanges, callbackData, report))
		delete callbackData;
}
