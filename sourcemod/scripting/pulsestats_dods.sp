/**
 * PulseStats (Day of Defeat: Source)
 *
 * Day of Defeat: Source events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits,
 * kill streaks, rounds (dod_round_start / dod_round_win), teams (allies, axis), the scoreboard, the map, the chat
 * - is pulsestats_source/stream.sp; this adds what Day of Defeat: Source has of its own:
 *   point_captured     every capper of an area, and team_point_captured for their team
 *   capture_blocked    the blocker and the player whose capture they stopped
 *   bomb_planted / bomb_defused     the player, and team_bomb_planted / team_bomb_defused for their team
 *   killed_planter / killed_defuser
 *   weapon_fire        the game has none: each attack is its dod_stats_weapon_attack
 * A headshot is a kill whose last bullet hit the head (the stream reads it off the bullet).
 *
 * Schema: games/dods.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_dods"
#define PS_GAME_START

#include "pulsestats_source/stream.sp"

public Plugin myinfo =
{
	name        = "PulseStats (Day of Defeat: Source)",
	author      = "Dolly",
	description = "Day of Defeat: Source events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

void Game_OnPluginStart()
{
	HookEvent("dod_point_captured", Event_PointCaptured);
	HookEvent("dod_capture_blocked", Event_CaptureBlocked);
	HookEvent("dod_bomb_planted", Event_BombPlanted);
	HookEvent("dod_bomb_defused", Event_BombDefused);
	HookEvent("dod_kill_planter", Event_KillPlanter);
	HookEvent("dod_kill_defuser", Event_KillDefuser);
	HookEvent("dod_stats_weapon_attack", Event_WeaponAttack);
}

/** Every attack: Day of Defeat: Source's shots (it has no weapon_fire). */
public void Event_WeaponAttack(Event event, const char[] name, bool dontBroadcast)
{
	Stream_AddShot(GetClientOfUserId(event.GetInt("attacker")));
}

public void Event_PointCaptured(Event event, const char[] name, bool dontBroadcast)
{
	// every capper is one character of the string: its client index
	char cappers[MAXPLAYERS + 1];
	event.GetString("cappers", cappers, sizeof(cappers));
	int length = strlen(cappers);
	int team = 0;
	for (int i = 0; i < length; i++)
	{
		int client = cappers[i];
		if (!IsPlayer(client))
			continue;
		Stream_PushAction("point_captured", client);
		team = GetClientTeam(client);
	}
	if (team == 0)
		team = event.GetInt("team");
	Stream_PushTeamReward("team_point_captured", team);
}

public void Event_CaptureBlocked(Event event, const char[] name, bool dontBroadcast)
{
	int blocker = event.GetInt("blocker");
	int victim = event.GetInt("victim");
	if (IsPlayer(blocker) && IsPlayer(victim))
		Stream_PushPlayerAction("capture_blocked", blocker, victim);
}

public void Event_BombPlanted(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	Stream_PushAction("bomb_planted", client);
	Stream_PushTeamReward("team_bomb_planted", GetClientTeam(client));
}

public void Event_BombDefused(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;
	Stream_PushAction("bomb_defused", client);
	Stream_PushTeamReward("team_bomb_defused", GetClientTeam(client));
}

public void Event_KillPlanter(Event event, const char[] name, bool dontBroadcast)
{
	int killer = GetClientOfUserId(event.GetInt("userid"));
	int planter = GetClientOfUserId(event.GetInt("victimid"));
	if (killer > 0 && planter > 0)
		Stream_PushPlayerAction("killed_planter", killer, planter);
}

public void Event_KillDefuser(Event event, const char[] name, bool dontBroadcast)
{
	int killer = GetClientOfUserId(event.GetInt("userid"));
	int defuser = GetClientOfUserId(event.GetInt("victimid"));
	if (killer > 0 && defuser > 0)
		Stream_PushPlayerAction("killed_defuser", killer, defuser);
}

/** A client index an event gives as is (not a userid), in game. */
bool IsPlayer(int client)
{
	return client > 0 && client <= MaxClients && IsClientInGame(client);
}
