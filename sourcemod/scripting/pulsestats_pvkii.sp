/**
 * PulseStats (Pirates, Vikings and Knights II)
 *
 * Pirates, Vikings and Knights II events for PulseStats. Needs pulsestats_core. What every Source game has -
 * kills, hits, kill streaks, rounds, teams (pirates, vikings, knights), the scoreboard, the map, the chat - is
 * pulsestats_source/stream.sp; this adds what the game has of its own:
 *   player_class                   the class a player spawns as (their current_class info, and the lives per class)
 *   domination / revenge           the game's own player_nemesis / player_revenge
 *   kill_assist                    the player who helped with a kill
 *   objective_completed            a player completed an objective
 *   chest_captured                 a player brought a chest home
 *   chest_defended / grail_defended   the carrier of a chest or of the grail killed
 *   mvp_1 / mvp_2 / mvp_3          the round's end panel, which is also its end: the winner is its team
 *   weapon_fire                    the game has none: each ranged attack is its player_ranged_impact
 *
 * Schema: games/pvkii.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_pvkii"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_DEATH
#define PS_GAME_DISCONNECT
#define PS_GAME_ROUND_END
#define PS_GAME_ROUND_WINNER

#include "pulsestats_source/stream.sp"

// a round end told twice (the panel and a round event of the game) is one: the second within this many seconds
#define PVKII_SAME_ROUND_END 5.0

public Plugin myinfo =
{
	name        = "PulseStats (Pirates, Vikings and Knights II)",
	author      = "Dolly",
	description = "Pirates, Vikings and Knights II events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

bool g_bHasChest[MAXPLAYERS + 1];
bool g_bHasGrail[MAXPLAYERS + 1];
float g_fLastRoundEnd = -100.0;

void Game_OnPluginStart()
{
	// the game's own dominations and revenges: its player_death does not say so
	HookEvent("player_nemesis", Event_PlayerNemesis);
	HookEvent("player_revenge", Event_PlayerRevenge);
	HookEvent("player_objective", Event_PlayerObjective);
	HookEvent("chest_capture", Event_ChestCapture);
	HookEvent("chest_pickup", Event_ChestPickup);
	HookEvent("chest_drop", Event_ChestDrop);
	HookEvent("grail_pickup", Event_GrailPickup);
	HookEvent("grail_drop", Event_GrailDrop);
	HookEvent("update_mvp_panel", Event_MvpPanel);
	// no weapon_fire: a ranged attack is one player_ranged_impact, hit or missed
	if (!g_bHasWeaponFire)
		HookEvent("player_ranged_impact", Event_RangedImpact);
}

void Game_OnClientDisconnect(int client)
{
	g_bHasChest[client] = false;
	g_bHasGrail[client] = false;
}

// --------------------------------------------------------------------------------------------------
// Classes
// --------------------------------------------------------------------------------------------------
void Game_OnPlayerSpawn(Event event, int client)
{
	#pragma unused event
	g_bHasChest[client] = false;
	g_bHasGrail[client] = false;
	if (!IsClientInGame(client) || !HasEntProp(client, Prop_Send, "m_iPlayerClass"))
		return;
	char class_name[16];
	if (!ClassName(GetEntProp(client, Prop_Send, "m_iPlayerClass"), class_name, sizeof(class_name)))
		return;

	// state (their current_class info), so it is sent whatever the player count is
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

bool ClassName(int class, char[] buffer, int maxlen)
{
	switch (class)
	{
		case 0: strcopy(buffer, maxlen, "skirmisher");
		case 1: strcopy(buffer, maxlen, "captain");
		case 3: strcopy(buffer, maxlen, "berserker");
		case 4: strcopy(buffer, maxlen, "huscarl");
		case 5: strcopy(buffer, maxlen, "gestir");
		case 6: strcopy(buffer, maxlen, "heavy_knight");
		case 7: strcopy(buffer, maxlen, "archer");
		default: return false;
	}
	return true;
}

// --------------------------------------------------------------------------------------------------
// Kills
// --------------------------------------------------------------------------------------------------
void Game_OnPlayerDeath(Event event, int attacker, int victim)
{
	if (victim < 1)
		return;
	bool chest = g_bHasChest[victim], grail = g_bHasGrail[victim];
	g_bHasChest[victim] = false;
	g_bHasGrail[victim] = false;
	if (attacker < 1 || attacker == victim)
		return;

	if (chest)
		Stream_PushPlayerAction("chest_defended", attacker, victim);
	if (grail)
		Stream_PushPlayerAction("grail_defended", attacker, victim);
	// the assister is a client index, not a userid
	int assister = event.GetInt("assistid");
	if (IsPlayer(assister) && assister != attacker && assister != victim)
		Stream_PushPlayerAction("kill_assist", assister, victim);
}

public void Event_PlayerNemesis(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("userid"));
	int victim = GetClientOfUserId(event.GetInt("victim"));
	if (attacker > 0 && victim > 0)
		Stream_PushPlayerAction("domination", attacker, victim);
}

public void Event_PlayerRevenge(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("userid"));
	int victim = GetClientOfUserId(event.GetInt("victim"));
	if (attacker > 0 && victim > 0)
		Stream_PushPlayerAction("revenge", attacker, victim);
}

public void Event_RangedImpact(Event event, const char[] name, bool dontBroadcast)
{
	Stream_AddShot(GetClientOfUserId(event.GetInt("userid")));
}

// --------------------------------------------------------------------------------------------------
// Objectives
// --------------------------------------------------------------------------------------------------
public void Event_PlayerObjective(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("objective_completed", client);
}

public void Event_ChestCapture(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	g_bHasChest[client] = false;
	Stream_PushAction("chest_captured", client);
}

public void Event_ChestPickup(Event event, const char[] name, bool dontBroadcast)
{
	SetCarrying(g_bHasChest, GetClientOfUserId(event.GetInt("userid")), true);
}

public void Event_ChestDrop(Event event, const char[] name, bool dontBroadcast)
{
	SetCarrying(g_bHasChest, GetClientOfUserId(event.GetInt("userid")), false);
}

public void Event_GrailPickup(Event event, const char[] name, bool dontBroadcast)
{
	SetCarrying(g_bHasGrail, GetClientOfUserId(event.GetInt("userid")), true);
}

public void Event_GrailDrop(Event event, const char[] name, bool dontBroadcast)
{
	SetCarrying(g_bHasGrail, GetClientOfUserId(event.GetInt("userid")), false);
}

void SetCarrying(bool[] carrying, int client, bool value)
{
	if (client > 0 && client <= MaxClients)
		carrying[client] = value;
}

// --------------------------------------------------------------------------------------------------
// Rounds
// --------------------------------------------------------------------------------------------------
/**
 * The round's end panel: its three best players, and the end of the round. A game without a round start the
 * stream can read would leave it waiting for one, so a panel long enough after the last round end is a new round.
 */
public void Event_MvpPanel(Event event, const char[] name, bool dontBroadcast)
{
	if (GetGameTime() - g_fLastRoundEnd > PVKII_SAME_ROUND_END && g_iRoundState == 2)
		g_iRoundState = 1;
	Event_RoundEnd(event, name, dontBroadcast);

	// client indexes, not userids
	int first = event.GetInt("pid_1"), second = event.GetInt("pid_2"), third = event.GetInt("pid_3");
	if (IsPlayer(first))
		Stream_PushAction("mvp_1", first);
	if (IsPlayer(second))
		Stream_PushAction("mvp_2", second);
	if (IsPlayer(third))
		Stream_PushAction("mvp_3", third);
}

int Game_RoundWinner(Event event, const char[] name, int winner)
{
	if (StrEqual(name, "update_mvp_panel"))
		return event.GetInt("winner");
	return winner;
}

void Game_OnRoundEnd(int winner)
{
	#pragma unused winner
	g_fLastRoundEnd = GetGameTime();
	for (int client = 1; client <= MaxClients; client++)
	{
		g_bHasChest[client] = false;
		g_bHasGrail[client] = false;
	}
}

/** A client index an event gives as is (not a userid), in game. */
bool IsPlayer(int client)
{
	return client > 0 && client <= MaxClients && IsClientInGame(client);
}
