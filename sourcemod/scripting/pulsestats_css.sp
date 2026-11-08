/**
 * PulseStats (CS:S)
 *
 * Counter-Strike: Source events for PulseStats. Needs pulsestats_core.
 *   player_death   attacker, victim, weapon, headshot
 *   player_hurt    attacker, victim, damage (health damage)
 *   round_end      winner: "t", "ct" or "none"
 *   map_start / map_end    map (opens and closes the "map" period)
 *
 * After a player event changes the server's main player stat, the affected players see the point change and the
 * other participant's current stat. Other requested stat changes are also shown.
 *
 * Schema: copy games/css.json of the PulseStats repository to addons/sourcemod/configs/pulsestats/css.json and the
 * plugin registers the whole pack (stats, events, config defaults) on every connection. Without it only the events
 * below are registered.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <json>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_T  2
#define TEAM_CT 3

// the entity types, the current_map info and the events this plugin pushes; the same definitions as games/css.json
#define FALLBACK_SCHEMA "{\"entity_types\":[{\"code\":\"weapon\",\"display_name\":\"Weapons\",\"data\":{\"auto_create\":true}},{\"code\":\"map\",\"display_name\":\"Maps\",\"data\":{\"auto_create\":true}},{\"code\":\"team\",\"display_name\":\"Teams\",\"data\":{\"auto_create\":true}}],\"infos\":[{\"entity_type\":\"server\",\"info_key\":\"current_map\",\"display_name\":\"Current map\",\"description\":\"The map the game server is currently running\",\"value_type\":\"entity_map\",\"default_value\":\"\"}],\"events\":[{\"event_name\":\"player_death\",\"event_displayname\":\"Player death\",\"event_entity_type\":\"player\",\"roles\":{\"attacker\":\"player\",\"victim\":\"player\",\"weapon\":\"weapon\"},\"event_data\":{\"headshot\":{\"type\":\"bool\",\"default\":false}}},{\"event_name\":\"player_hurt\",\"event_displayname\":\"Player hurt\",\"roles\":{\"attacker\":\"player\",\"victim\":\"player\"},\"event_data\":{\"damage\":{\"type\":\"int\",\"required\":true}}},{\"event_name\":\"round_end\",\"event_displayname\":\"Round end\",\"roles\":{\"srv\":\"server\",\"team\":\"team\"},\"event_data\":{\"winner\":{\"type\":\"string\",\"default\":\"none\"}}},{\"event_name\":\"map_start\",\"event_displayname\":\"Map started\",\"roles\":{\"map\":\"map\"}},{\"event_name\":\"map_end\",\"event_displayname\":\"Map ended\",\"roles\":{\"map\":\"map\"}}]}"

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

public void OnPluginStart()
{
	g_cvPack = CreateConVar("sm_pulsestats_css_pack", "css.json", "Pack file in addons/sourcemod/configs/pulsestats/ registered on connect.");
	g_cvChatStats = CreateConVar("sm_pulsestats_css_chat_stats", "skill", "Stats whose change the players see in chat: stat keys separated by commas, * = every leaderboard stat, empty = main player stat only.");
	AutoExecConfig(true, "pulsestats_css");

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
}

public void PulseStats_OnStart(int server_id)
{
	char pack[PLATFORM_MAX_PATH];
	g_cvPack.GetString(pack, sizeof(pack));
	PulseStats_RegisterSchema(pack, FALLBACK_SCHEMA);
	PulseStats_RegisterTeamSchema();
	PulseStats_SetTeamNames("Counter-Terrorist", "Terrorist", "Spectator");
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
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	if (!PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
		return;
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(event.GetInt("attacker"));
	callbackData.WriteCell(event.GetInt("userid"));
	if (!PulseStats_PushDeath(event, report, PulseStats_ShowPlayerEventChanges, callbackData))
		delete callbackData;
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	char report[256];
	g_cvChatStats.GetString(report, sizeof(report));
	if (!PulseStats_AddReportStat(report, sizeof(report), g_sMainPlayerStat))
		return;
	DataPack callbackData = new DataPack();
	callbackData.WriteCell(event.GetInt("attacker"));
	callbackData.WriteCell(event.GetInt("userid"));
	if (!PulseStats_PushHurt(attacker, victim, event.GetInt("dmg_health"),
		PulseStats_ShowPlayerEventChanges, callbackData, report))
		delete callbackData;
}

stock void PulseStats_ShowPlayerEventChanges(const char[] name, bool success, const char[] result, any data)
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
	char targetId[32];
	char value[64];
	char mainLabel[128];
	char attackerValue[64];
	char victimValue[64];
	char attackerDelta[32];
	char victimDelta[32];
	char attackerAction[64];
	char victimAction[64];
	bool hasAttacker = false;
	bool hasVictim = false;
	bool attackerGained = false;
	bool victimGained = false;
	mainLabel[0] = '\0';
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
			else
				CPrintToChat(attacker, "{green}[PulseStats]{default} You %s {olive}%s point(s){default} for your {olive}%s{default} (%s).",
					attackerGained ? "gained" : "lost", attackerDelta, mainLabel, mainLabel, attackerValue);
		}
		if (hasVictim && victim > 0 && victim != attacker && !IsFakeClient(victim))
		{
			if (hasAttacker && attacker > 0)
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s points{default} for your {olive}%s{default} (%s) %s {lightgreen}%N{default} ({olive}%s{default}).",
					victimGained ? "gained" : "lost", victimDelta, mainLabel, victimValue, victimAction, attacker, attackerValue);
			else
				CPrintToChat(victim, "{green}[PulseStats]{default} You %s {olive}%s point(s){default} for your {olive}%s{default} (%s).",
					victimGained ? "gained" : "lost", victimDelta, mainLabel, mainLabel, victimValue);
		}
	}
	json_cleanup_and_delete(parsed);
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
	if (winner == TEAM_T)
		PulseStats_PushRoundEnd("t", "t");
	else if (winner == TEAM_CT)
		PulseStats_PushRoundEnd("ct", "ct");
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
		case TEAM_CT: PulseStats_SetClientInfo(client, "current_team", "ct");
		case TEAM_T:  PulseStats_SetClientInfo(client, "current_team", "t");
		case 1:       PulseStats_SetClientInfo(client, "current_team", "spec");
	}
}
