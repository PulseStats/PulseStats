/**
 * PulseStats (Counter-Strike: Global Offensive)
 *
 * Counter-Strike: Global Offensive events for PulseStats. Needs pulsestats_core. What every Source game has -
 * kills (with the game's headshots, dominations and revenges), hits, shots, kill streaks, rounds, teams, the
 * scoreboard, the map, the chat - is pulsestats_source/stream.sp; this adds what CS:GO has of its own, under the
 * names games/css_default.json gives them:
 *   the bomb       planted_the_bomb (and team_planted_the_bomb), defused_the_bomb, begin_bomb_defuse_with_kit /
 *                  _without_kit, spawned_with_the_bomb, got_the_bomb, dropped_the_bomb
 *   the hostages   touched_a_hostage, rescued_a_hostage, killed_a_hostage
 *   round_mvp
 *   team rewards   target_bombed, bomb_defused, all_hostages_rescued: ONE event naming the team, the pack gives
 *                  each of its players the points
 * The teams are "t" and "ct", as in Counter-Strike: Source.
 *
 * Schema: games/csgo.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <cstrike>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_csgo"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_ROUND_START
#define PS_GAME_TEAM_NAME

#include "pulsestats_source/stream.sp"

public Plugin myinfo =
{
	name        = "PulseStats (CS:GO)",
	author      = "Dolly",
	description = "Counter-Strike: Global Offensive events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

bool g_bTargetBombed;          // bomb_exploded fires once, but a reload mid-round must not give it twice
int g_iSpawnTick[MAXPLAYERS + 1] = {-1, ...};

void Game_OnPluginStart()
{
	HookEvent("bomb_planted", Event_BombPlanted);
	HookEvent("bomb_defused", Event_BombDefused);
	HookEvent("bomb_exploded", Event_BombExploded);
	HookEvent("bomb_begindefuse", Event_BombBeginDefuse);
	HookEvent("bomb_pickup", Event_BombPickup);
	HookEvent("bomb_dropped", Event_BombDropped);
	HookEvent("hostage_follows", Event_HostageFollows);
	HookEvent("hostage_rescued", Event_HostageRescued);
	HookEvent("hostage_killed", Event_HostageKilled);
	HookEvent("hostage_rescued_all", Event_HostagesRescuedAll);
	HookEvent("round_mvp", Event_RoundMVP);
}

bool Game_TeamName(int team, char[] name, int maxlen)
{
	if (team == CS_TEAM_T)
		strcopy(name, maxlen, "t");
	else if (team == CS_TEAM_CT)
		strcopy(name, maxlen, "ct");
	else
		return false;
	return true;
}

void Game_OnRoundStart()
{
	g_bTargetBombed = false;
}

void Game_OnPlayerSpawn(Event event, int client)
{
	#pragma unused event
	g_iSpawnTick[client] = GetGameTickCount();
}

public void Event_BombPlanted(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	Stream_PushAction("planted_the_bomb", client);
	Stream_PushTeamReward("team_planted_the_bomb", CS_TEAM_T);
}

public void Event_BombDefused(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("defused_the_bomb", client);
	Stream_PushTeamReward("bomb_defused", CS_TEAM_CT);
}

public void Event_BombExploded(Event event, const char[] name, bool dontBroadcast)
{
	if (g_bTargetBombed)
		return;
	g_bTargetBombed = true;
	Stream_PushTeamReward("target_bombed", CS_TEAM_T);
}

public void Event_BombBeginDefuse(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction(event.GetBool("haskit") ? "begin_bomb_defuse_with_kit" : "begin_bomb_defuse_without_kit", client);
}

public void Event_BombPickup(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	// a new round spawns everybody first and gives the bomb after that, on the same tick and with this same event
	if (g_iSpawnTick[client] == GetGameTickCount())
		Stream_PushAction("spawned_with_the_bomb", client);
	else
		Stream_PushAction("got_the_bomb", client);
}

public void Event_BombDropped(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	// the bomb a carrier drops by dying is the kill's, not something they did. It drops before the game marks them
	// dead: they still read as alive, with no health left
	if (client > 0 && IsClientInGame(client) && IsPlayerAlive(client) && GetClientHealth(client) > 0)
		Stream_PushAction("dropped_the_bomb", client);
}

public void Event_HostageFollows(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("touched_a_hostage", client);
}

public void Event_HostageRescued(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("rescued_a_hostage", client);
}

public void Event_HostageKilled(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("killed_a_hostage", client);
}

public void Event_HostagesRescuedAll(Event event, const char[] name, bool dontBroadcast)
{
	Stream_PushTeamReward("all_hostages_rescued", CS_TEAM_CT);
}

public void Event_RoundMVP(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		Stream_PushAction("round_mvp", client);
}
