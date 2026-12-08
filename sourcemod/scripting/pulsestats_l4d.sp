/**
 * PulseStats (Left 4 Dead and Left 4 Dead 2)
 *
 * Left 4 Dead (1 and 2) events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits,
 * shots, rounds, teams (survivor, infected), the scoreboard, the map, the chat - is pulsestats_source/stream.sp;
 * this adds what Left 4 Dead has of its own:
 *   special infected    killed_<smoker|boomer|hunter|tank|witch|spitter|jockey|charger>, credited to the killer
 *                       alone: in a campaign they are bots, and an event that names a bot is dropped (unless the
 *                       server includes the bots)
 *   the horde           infected_kills: the common infected each survivor killed, added up and sent with the hits
 *   survivors           healed / revived / defibrillated teammates, closet rescues, adrenaline, friendly fire,
 *                       Witches startled, killed and crowned, bile on a Tank
 *   infected players    pounces, tongue grabs, bile, Jockey rides, Charger pummels, survivors incapacitated
 *   player_class        survivor or the special infected a player spawned as (their current_class info)
 *   weapons             a melee kill in Left 4 Dead 2 is the melee weapon's own name (katana, fireaxe...)
 *
 * Schema: games/l4d.json on Left 4 Dead, games/l4d2.json on Left 4 Dead 2 (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_l4d"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_DEATH
#define PS_GAME_DEATH_WEAPON
#define PS_GAME_TEAM_NAME
#define PS_GAME_FLUSH

#include "pulsestats_source/stream.sp"

#define TEAM_SURVIVOR 2
#define TEAM_INFECTED 3
#define TEAM_L4D1_SURVIVOR 4             // Left 4 Dead 2's passing survivors

public Plugin myinfo =
{
	name        = "PulseStats (Left 4 Dead)",
	author      = "Dolly",
	description = "Left 4 Dead and Left 4 Dead 2 events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

bool g_bL4D2;
// the common infected killed since the last flush, per survivor, and the id of the first of them (see FlushShots)
int g_iCommonKills[MAXPLAYERS + 1];
int g_iCommonHeadshots[MAXPLAYERS + 1];
char g_sKillerId[MAXPLAYERS + 1][32];
// friendly fire is counted at most once a second per player: the game tells it per pellet
float g_fLastFriendlyFire[MAXPLAYERS + 1];

void Game_OnPluginStart()
{
	g_bL4D2 = GetEngineVersion() == Engine_Left4Dead2;

	HookEvent("infected_death", Event_InfectedDeath);
	HookEvent("witch_killed", Event_WitchKilled);
	HookEvent("witch_harasser_set", Event_WitchHarasserSet);
	HookEvent("heal_success", Event_HealSuccess);
	HookEvent("revive_success", Event_ReviveSuccess);
	HookEvent("survivor_rescued", Event_SurvivorRescued);
	HookEvent("lunge_pounce", Event_LungePounce);
	HookEvent("tongue_grab", Event_TongueGrab);
	HookEvent("player_now_it", Event_PlayerNowIt);
	HookEvent("player_incapacitated", Event_PlayerIncapacitated);
	HookEvent("friendly_fire", Event_FriendlyFire);
	// Left 4 Dead 2 only
	HookEventEx("defibrillator_used", Event_DefibrillatorUsed);
	HookEventEx("adrenaline_used", Event_AdrenalineUsed);
	HookEventEx("jockey_ride", Event_JockeyRide);
	HookEventEx("charger_pummel_start", Event_ChargerPummelStart);
	HookEventEx("vomit_bomb_tank", Event_VomitBombTank);
}

/** The passing survivors of Left 4 Dead 2 (team 4) are survivors too. */
bool Game_TeamName(int team, char[] name, int maxlen)
{
	if (team == TEAM_SURVIVOR || team == TEAM_L4D1_SURVIVOR)
	{
		strcopy(name, maxlen, "survivor");
		return true;
	}
	if (team == TEAM_INFECTED)
	{
		strcopy(name, maxlen, "infected");
		return true;
	}
	return false;
}

// --------------------------------------------------------------------------------------------------
// Classes
// --------------------------------------------------------------------------------------------------
void Game_OnPlayerSpawn(Event event, int client)
{
	#pragma unused event
	char class_name[16];
	if (!IsClientInGame(client) || !ClassName(client, class_name, sizeof(class_name)))
		return;

	PulseStatsEvent data = new PulseStatsEvent("player_class");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.SetString("class_name", class_name);
	data.SetBool("spawned", true);
	data.Send();
}

/** "survivor", or the special infected a player of the infected team is (m_zombieClass). */
bool ClassName(int client, char[] buffer, int maxlen)
{
	int team = GetClientTeam(client);
	if (team == TEAM_SURVIVOR || team == TEAM_L4D1_SURVIVOR)
	{
		strcopy(buffer, maxlen, "survivor");
		return true;
	}
	if (team != TEAM_INFECTED || !HasEntProp(client, Prop_Send, "m_zombieClass"))
		return false;

	int zombie = GetEntProp(client, Prop_Send, "m_zombieClass");
	if (g_bL4D2)
	{
		switch (zombie)
		{
			case 1: strcopy(buffer, maxlen, "smoker");
			case 2: strcopy(buffer, maxlen, "boomer");
			case 3: strcopy(buffer, maxlen, "hunter");
			case 4: strcopy(buffer, maxlen, "spitter");
			case 5: strcopy(buffer, maxlen, "jockey");
			case 6: strcopy(buffer, maxlen, "charger");
			case 8: strcopy(buffer, maxlen, "tank");
			default: return false;
		}
		return true;
	}
	switch (zombie)
	{
		case 1: strcopy(buffer, maxlen, "smoker");
		case 2: strcopy(buffer, maxlen, "boomer");
		case 3: strcopy(buffer, maxlen, "hunter");
		case 5: strcopy(buffer, maxlen, "tank");
		default: return false;
	}
	return true;
}

// --------------------------------------------------------------------------------------------------
// Kills
// --------------------------------------------------------------------------------------------------
/** A melee kill of Left 4 Dead 2 says "melee": the weapon's own name is on the weapon (m_strMapSetScriptName). */
void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
{
	event.GetString("weapon", weapon, maxlen);
	if (!StrEqual(weapon, "melee"))
		return;
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || !IsClientInGame(attacker))
		return;
	int active = GetEntPropEnt(attacker, Prop_Send, "m_hActiveWeapon");
	if (active > MaxClients && IsValidEntity(active) && HasEntProp(active, Prop_Data, "m_strMapSetScriptName"))
	{
		char script[32];
		GetEntPropString(active, Prop_Data, "m_strMapSetScriptName", script, sizeof(script));
		if (script[0] != '\0')
			strcopy(weapon, maxlen, script);
	}
}

/**
 * A special infected killed, credited to the killer alone: in a campaign the infected are bots, and an event
 * naming a bot is dropped. A Witch is witch_killed's, not this.
 */
void Game_OnPlayerDeath(Event event, int attacker, int victim)
{
	#pragma unused event
	if (attacker < 1 || victim < 1 || attacker == victim || !IsClientInGame(victim) || GetClientTeam(victim) != TEAM_INFECTED)
		return;
	if (!IsClientInGame(attacker) || GetClientTeam(attacker) == TEAM_INFECTED)
		return;

	char class_name[16], action[32];
	if (!ClassName(victim, class_name, sizeof(class_name)))
		return;
	FormatEx(action, sizeof(action), "killed_%s", class_name);
	PushSpecialKill(action, attacker);
}

/** The eight killed_<class> events, each written out so the pack and the plugin can be checked against each other. */
void PushSpecialKill(const char[] action, int attacker)
{
	if (StrEqual(action, "killed_smoker"))
		Stream_PushAction("killed_smoker", attacker);
	else if (StrEqual(action, "killed_boomer"))
		Stream_PushAction("killed_boomer", attacker);
	else if (StrEqual(action, "killed_hunter"))
		Stream_PushAction("killed_hunter", attacker);
	else if (StrEqual(action, "killed_tank"))
		Stream_PushAction("killed_tank", attacker);
	else if (StrEqual(action, "killed_spitter"))
		Stream_PushAction("killed_spitter", attacker);
	else if (StrEqual(action, "killed_jockey"))
		Stream_PushAction("killed_jockey", attacker);
	else if (StrEqual(action, "killed_charger"))
		Stream_PushAction("killed_charger", attacker);
}

/** A common infected killed: added up per survivor, sent with the hits (Game_FlushPending). */
public void Event_InfectedDeath(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || g_sMap[0] == '\0')
		return;
	PulseStats_MarkPlaying(attacker);
	// a special infected hits the horde too, and the game names it as the killer
	if (!IsClientInGame(attacker) || GetClientTeam(attacker) == TEAM_INFECTED)
		return;
	if (!PulseStats_ShouldPushPoints("infected_kills"))     // #254
		return;
	if (g_iCommonKills[attacker] == 0 && !PulseStats_GetClientId(attacker, g_sKillerId[attacker], sizeof(g_sKillerId[])))
		return;
	g_iCommonKills[attacker]++;
	if (event.GetBool("headshot"))
		g_iCommonHeadshots[attacker]++;
}

void Game_FlushPending(int client)
{
	if (client > 0)
	{
		PushCommonKills(client);
		return;
	}
	for (int killer = 1; killer <= MaxClients; killer++)
		PushCommonKills(killer);
}

void PushCommonKills(int client)
{
	if (client < 1 || client > MaxClients || g_iCommonKills[client] == 0)
		return;

	PulseStatsEvent data = new PulseStatsEvent("infected_kills");
	data.SetString("attacker", g_sKillerId[client]);
	data.SetInt("kills", g_iCommonKills[client]);
	data.SetInt("headshots", g_iCommonHeadshots[client]);
	data.SetString("map", g_sMap);
	g_iCommonKills[client] = 0;
	g_iCommonHeadshots[client] = 0;
	data.Send();
}

// --------------------------------------------------------------------------------------------------
// Survivors
// --------------------------------------------------------------------------------------------------
public void Event_WitchKilled(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	Stream_PushAction("killed_witch", client);
	if (event.GetBool("oneshot"))
		Stream_PushAction("crowned_witch", client);
}

public void Event_WitchHarasserSet(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("startled_witch", client);
}

public void Event_HealSuccess(Event event, const char[] name, bool dontBroadcast)
{
	int healer = GetClientOfUserId(event.GetInt("userid"));
	int subject = GetClientOfUserId(event.GetInt("subject"));
	// healing yourself is not helping a teammate
	if (healer > 0 && subject > 0 && healer != subject)
		Stream_PushAction("healed_teammate", healer);
}

public void Event_ReviveSuccess(Event event, const char[] name, bool dontBroadcast)
{
	int reviver = GetClientOfUserId(event.GetInt("userid"));
	int subject = GetClientOfUserId(event.GetInt("subject"));
	if (reviver > 0 && subject > 0 && reviver != subject)
		Stream_PushAction("revived_teammate", reviver);
}

public void Event_SurvivorRescued(Event event, const char[] name, bool dontBroadcast)
{
	int rescuer = GetClientOfUserId(event.GetInt("rescuer"));
	if (rescuer > 0)
		Stream_PushAction("rescued_survivor", rescuer);
}

public void Event_DefibrillatorUsed(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("defibrillated_teammate", client);
}

public void Event_AdrenalineUsed(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("used_adrenaline", client);
}

public void Event_VomitBombTank(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("bilebomb_tank", client);
}

public void Event_FriendlyFire(Event event, const char[] name, bool dontBroadcast)
{
	int guilty = GetClientOfUserId(event.GetInt("guilty"));
	if (guilty < 1 || IsFakeClient(guilty))
		return;
	float now = GetEngineTime();                // the game time starts again with every map
	if (now - g_fLastFriendlyFire[guilty] < 1.0)
		return;
	g_fLastFriendlyFire[guilty] = now;
	Stream_PushAction("friendly_fire", guilty);
}

// --------------------------------------------------------------------------------------------------
// Infected players
// --------------------------------------------------------------------------------------------------
public void Event_LungePounce(Event event, const char[] name, bool dontBroadcast)
{
	int hunter = GetClientOfUserId(event.GetInt("userid"));
	if (hunter > 0)
		Stream_PushAction("hunter_pounce", hunter);
}

public void Event_TongueGrab(Event event, const char[] name, bool dontBroadcast)
{
	int smoker = GetClientOfUserId(event.GetInt("userid"));
	if (smoker > 0)
		Stream_PushAction("smoker_grab", smoker);
}

public void Event_PlayerNowIt(Event event, const char[] name, bool dontBroadcast)
{
	int boomer = GetClientOfUserId(event.GetInt("attacker"));
	if (boomer > 0 && event.GetBool("by_boomer") && IsClientInGame(boomer) && GetClientTeam(boomer) == TEAM_INFECTED)
		Stream_PushAction("boomer_vomit", boomer);
}

public void Event_JockeyRide(Event event, const char[] name, bool dontBroadcast)
{
	int jockey = GetClientOfUserId(event.GetInt("userid"));
	if (jockey > 0)
		Stream_PushAction("jockey_ride", jockey);
}

public void Event_ChargerPummelStart(Event event, const char[] name, bool dontBroadcast)
{
	int charger = GetClientOfUserId(event.GetInt("userid"));
	if (charger > 0)
		Stream_PushAction("charger_pummel", charger);
}

public void Event_PlayerIncapacitated(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || victim < 1 || attacker == victim || !IsClientInGame(attacker))
		return;
	if (GetClientTeam(attacker) == TEAM_INFECTED && GetClientTeam(victim) != TEAM_INFECTED)
		Stream_PushAction("incapacitated_survivor", attacker);
}
