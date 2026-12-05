/**
 * PulseStats (Dino D-Day)
 *
 * Dino D-Day events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits, kill streaks,
 * headshots, dominations and revenges, rounds, teams, the scoreboard, the map, the chat - is
 * pulsestats_source/stream.sp; this adds what Dino D-Day has of its own:
 *   teams              allies and axis (the game names them #DDD_Team_Blue and #DDD_Team_Red)
 *   player_class       the class a player spawns as, of their team (their current_class info, the lives per class)
 *   kill_assist        the player who helped with a kill
 *   point_captured     every capper of a point, and team_point_captured for their team
 *   killed_goat        a goat murdered (a Dilophosaurus eating one is not), which is no death of the player's
 *   rounds             the game's round score (update_roundscore) is the end of a round, naming its winner
 *   weapon_fire        where the game has none, each shot is its "Shotgun Shot" temp entity
 *
 * Schema: games/dinodday.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_dinodday"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_IGNORE_DEATH
#define PS_GAME_DEATH
#define PS_GAME_ROUND_END
#define PS_GAME_ROUND_WINNER
#define PS_GAME_TEAM_NAME

#include "pulsestats_source/stream.sp"

#define DDD_TEAM_ALLIES             2
#define DDD_TEAM_AXIS               3
#define DDD_CLASS_DILOPHOSAURUS     5       // an axis class
#define DDD_CUSTOMKILL_GOAT         5
// a round end told twice (the round score and a round event of the game) is one: the second within this many seconds
#define DDD_SAME_ROUND_END          5.0

public Plugin myinfo =
{
	name        = "PulseStats (Dino D-Day)",
	author      = "Dolly",
	description = "Dino D-Day events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

float g_fLastRoundEnd = -100.0;

void Game_OnPluginStart()
{
	HookEvent("update_roundscore", Event_RoundScore);
	HookEvent("teamplay_point_captured", Event_PointCaptured);
	if (!g_bHasWeaponFire)
		AddTempEntHook("Shotgun Shot", TE_ShotgunShot);
}

bool Game_TeamName(int team, char[] name, int maxlen)
{
	if (team == DDD_TEAM_ALLIES)
		strcopy(name, maxlen, "allies");
	else if (team == DDD_TEAM_AXIS)
		strcopy(name, maxlen, "axis");
	else
		return false;
	return true;
}

/** Every bullet of every gun is one "Shotgun Shot" temp entity, its shooter's index minus one. */
public Action TE_ShotgunShot(const char[] te_name, const int[] players, int numClients, float delay)
{
	Stream_AddShot(TE_ReadNum("m_iPlayer") + 1);
	return Plugin_Continue;
}

// --------------------------------------------------------------------------------------------------
// Classes
// --------------------------------------------------------------------------------------------------
void Game_OnPlayerSpawn(Event event, int client)
{
	#pragma unused event
	if (!IsClientInGame(client) || !HasEntProp(client, Prop_Send, "m_iPlayerClass"))
		return;
	char class_name[24];
	if (!ClassName(GetClientTeam(client), GetEntProp(client, Prop_Send, "m_iPlayerClass"), class_name, sizeof(class_name)))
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

bool ClassName(int team, int class, char[] buffer, int maxlen)
{
	if (team == DDD_TEAM_ALLIES)
	{
		switch (class)
		{
			case 0: strcopy(buffer, maxlen, "hardgrave");
			case 1: strcopy(buffer, maxlen, "spencer");
			case 2: strcopy(buffer, maxlen, "blithe_crossley");
			case 3: strcopy(buffer, maxlen, "vike");
			case 4: strcopy(buffer, maxlen, "brun");
			case 5: strcopy(buffer, maxlen, "frank");
			case 6: strcopy(buffer, maxlen, "trigger");
			default: return false;
		}
		return true;
	}
	if (team == DDD_TEAM_AXIS)
	{
		switch (class)
		{
			case 0: strcopy(buffer, maxlen, "streicher");
			case 1: strcopy(buffer, maxlen, "hissmann");
			case 2: strcopy(buffer, maxlen, "von_graff");
			case 3: strcopy(buffer, maxlen, "velociraptor");
			case 4: strcopy(buffer, maxlen, "desmatosuchus");
			case 5: strcopy(buffer, maxlen, "dilophosaurus");
			case 6: strcopy(buffer, maxlen, "stygimoloch");
			case 7: strcopy(buffer, maxlen, "styracosaurus");
			case 8: strcopy(buffer, maxlen, "trex");
			case 9: strcopy(buffer, maxlen, "compsognathus");
			case 10: strcopy(buffer, maxlen, "microraptor");
			default: return false;
		}
		return true;
	}
	return false;
}

// --------------------------------------------------------------------------------------------------
// Kills
// --------------------------------------------------------------------------------------------------
/**
 * A goat killed is a player_death whose victim is its killer: no death of theirs. Murdering it is killed_goat,
 * a Dilophosaurus eating it is nothing at all.
 */
bool Game_IgnoreDeath(Event event)
{
	if (event.GetInt("customkill") != DDD_CUSTOMKILL_GOAT)
		return false;
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || attacker != victim)
		return false;
	bool dilophosaurus = IsClientInGame(attacker) && GetClientTeam(attacker) == DDD_TEAM_AXIS
		&& HasEntProp(attacker, Prop_Send, "m_iPlayerClass")
		&& GetEntProp(attacker, Prop_Send, "m_iPlayerClass") == DDD_CLASS_DILOPHOSAURUS;
	if (!dilophosaurus)
		Stream_PushAction("killed_goat", attacker);
	return true;
}

void Game_OnPlayerDeath(Event event, int attacker, int victim)
{
	if (attacker < 1 || victim < 1 || attacker == victim)
		return;
	int assister = GetClientOfUserId(event.GetInt("assister"));
	if (assister > 0 && assister != attacker && assister != victim)
		Stream_PushPlayerAction("kill_assist", assister, victim);
}

// --------------------------------------------------------------------------------------------------
// Points and rounds
// --------------------------------------------------------------------------------------------------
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
		if (client < 1 || client > MaxClients || !IsClientInGame(client))
			continue;
		Stream_PushAction("point_captured", client);
		team = GetClientTeam(client);
	}
	if (team == 0)
		team = event.GetInt("team");
	Stream_PushTeamReward("team_point_captured", team);
}

/**
 * The round score is the end of a round. A game without a round start the stream can read would leave it waiting
 * for one, so a round score long enough after the last round end is a new round.
 */
public void Event_RoundScore(Event event, const char[] name, bool dontBroadcast)
{
	if (GetGameTime() - g_fLastRoundEnd > DDD_SAME_ROUND_END && g_iRoundState == 2)
		g_iRoundState = 1;
	Event_RoundEnd(event, name, dontBroadcast);
}

int Game_RoundWinner(Event event, const char[] name, int winner)
{
	if (StrEqual(name, "update_roundscore"))
		return event.GetInt("team_that_won");
	return winner;
}

void Game_OnRoundEnd(int winner)
{
	#pragma unused winner
	g_fLastRoundEnd = GetGameTime();
}
