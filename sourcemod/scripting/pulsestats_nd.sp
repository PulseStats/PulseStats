/**
 * PulseStats (Nuclear Dawn)
 *
 * Nuclear Dawn events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits, kill
 * streaks, rounds (round_win), teams (consortium, empire), the scoreboard, the map, the chat - is
 * pulsestats_source/stream.sp; this adds what Nuclear Dawn has of its own:
 *   promoted_to_commander, killed_commander
 *   destroyed_<structure>      the thirteen kinds of structure, and team_structure_destroyed for the team
 *   resource_captured          a resource point a team took
 *   bunker_damaged             every tenth hit a team lands on the enemy bunker
 *   round_lost                 the team that lost a round (a won round is the stream's round_win)
 *   weapons                    the commander's ability is its damage or its poison, as the game logs them
 *
 * Schema: games/nd.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_nd"
#define PS_GAME_START
#define PS_GAME_DEATH
#define PS_GAME_DEATH_WEAPON
#define PS_GAME_ROUND_END
#define PS_GAME_TEAM_NAME

#include "pulsestats_source/stream.sp"

#define ND_TEAM_CONSORTIUM  2
#define ND_TEAM_EMPIRE      3
#define ND_BUNKER_HITS      10          // hits on a bunker that make one bunker_damaged

public Plugin myinfo =
{
	name        = "PulseStats (Nuclear Dawn)",
	author      = "Dolly",
	description = "Nuclear Dawn events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

int g_iBunkerHits[2];

void Game_OnPluginStart()
{
	HookEvent("promoted_to_commander", Event_PromotedToCommander);
	HookEvent("resource_captured", Event_ResourceCaptured);
	HookEvent("structure_damage_sparse", Event_StructureDamageSparse);
	HookEvent("structure_death", Event_StructureDeath);
}

/** The game's own names are tokens ("#ND_Consortium", "#ND_Empire"): the pack's teams are "consortium" and "empire". */
bool Game_TeamName(int team, char[] name, int maxlen)
{
	if (team == ND_TEAM_CONSORTIUM)
		strcopy(name, maxlen, "consortium");
	else if (team == ND_TEAM_EMPIRE)
		strcopy(name, maxlen, "empire");
	else
		return false;
	return true;
}

/** The commander's ability is one weapon to the game: its poison and its blast are two to the pack. */
void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
{
	event.GetString("weapon", weapon, maxlen);
	if (!StrEqual(weapon, "commander ability"))
		return;
	int bits = event.GetInt("damagebits");
	if (bits & DMG_ENERGYBEAM)
		strcopy(weapon, maxlen, "commander poison");
	else if (bits & DMG_BLAST)
		strcopy(weapon, maxlen, "commander damage");
}

void Game_OnPlayerDeath(Event event, int attacker, int victim)
{
	#pragma unused event
	if (attacker < 1 || victim < 1 || attacker == victim)
		return;
	if (GameRules_GetPropEnt("m_hCommanders", ND_TEAM_CONSORTIUM - 2) == victim
		|| GameRules_GetPropEnt("m_hCommanders", ND_TEAM_EMPIRE - 2) == victim)
		Stream_PushPlayerAction("killed_commander", attacker, victim);
}

void Game_OnRoundEnd(int winner)
{
	g_iBunkerHits[0] = 0;
	g_iBunkerHits[1] = 0;
	if (winner == ND_TEAM_CONSORTIUM)
		Stream_PushTeamReward("round_lost", ND_TEAM_EMPIRE);
	else if (winner == ND_TEAM_EMPIRE)
		Stream_PushTeamReward("round_lost", ND_TEAM_CONSORTIUM);
}

public void Event_PromotedToCommander(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("promoted_to_commander", client);
}

public void Event_ResourceCaptured(Event event, const char[] name, bool dontBroadcast)
{
	Stream_PushTeamReward("resource_captured", event.GetInt("team"));
}

public void Event_StructureDamageSparse(Event event, const char[] name, bool dontBroadcast)
{
	if (!event.GetBool("bunker"))
		return;
	int owner = event.GetInt("ownerteam");
	if (owner != ND_TEAM_CONSORTIUM && owner != ND_TEAM_EMPIRE)
		return;
	if (++g_iBunkerHits[owner - 2] < ND_BUNKER_HITS)
		return;
	g_iBunkerHits[owner - 2] = 0;
	Stream_PushTeamReward("bunker_damaged", owner == ND_TEAM_CONSORTIUM ? ND_TEAM_EMPIRE : ND_TEAM_CONSORTIUM);
}

public void Event_StructureDeath(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	int entity = event.GetInt("entindex");
	if (attacker < 1 || !IsClientInGame(attacker) || entity <= MaxClients || !IsValidEntity(entity))
		return;

	char classname[40];
	GetEntityClassname(entity, classname, sizeof(classname));
	bool known = true;
	if (StrEqual(classname, "struct_armoury"))
		Stream_PushAction("destroyed_armoury", attacker);
	else if (StrEqual(classname, "struct_artillery_explosion"))
		Stream_PushAction("destroyed_artillery", attacker);
	else if (StrEqual(classname, "struct_assembler"))
		Stream_PushAction("destroyed_assembler", attacker);
	else if (StrEqual(classname, "struct_flamethrower_turret"))
		Stream_PushAction("destroyed_flamethrower_turret", attacker);
	else if (StrEqual(classname, "struct_fusion_reactor"))
		Stream_PushAction("destroyed_wireless_repeater", attacker);
	else if (StrEqual(classname, "struct_power_station"))
		Stream_PushAction("destroyed_power_station", attacker);
	else if (StrEqual(classname, "struct_radar"))
		Stream_PushAction("destroyed_radar", attacker);
	else if (StrEqual(classname, "struct_power_relay"))
		Stream_PushAction("destroyed_power_relay", attacker);
	else if (StrEqual(classname, "struct_rocket_turret"))
		Stream_PushAction("destroyed_rocket_turret", attacker);
	else if (StrEqual(classname, "struct_sonic_turret"))
		Stream_PushAction("destroyed_sonic_turret", attacker);
	else if (StrEqual(classname, "struct_support_station"))
		Stream_PushAction("destroyed_supply_station", attacker);
	else if (StrEqual(classname, "struct_transport_gate"))
		Stream_PushAction("destroyed_transport_gate", attacker);
	else if (StrEqual(classname, "struct_machinegun_turret"))
		Stream_PushAction("destroyed_machinegun_turret", attacker);
	else
		known = false;
	if (known)
		Stream_PushTeamReward("team_structure_destroyed", GetClientTeam(attacker));
}
