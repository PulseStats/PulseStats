/**
 * PulseStats (GoldenEye: Source)
 *
 * GoldenEye: Source events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits, kill
 * streaks, headshots, rounds, teams (mi6, janus), the scoreboard, the map, the chat - is
 * pulsestats_source/stream.sp; this adds what GoldenEye: Source has of its own:
 *   player_class       the character a player plays (player_changeident), their current_class info, and the
 *                      lives per character
 *   round_won          the player who won a round that is not a team's (the winner of a team round is its team)
 *   award_<name>       the awards of the round's end (Most Deadly, Most Honorable, Lemming...): their winners
 *   weapons            the game's names without their "#GE_" ("#GE_PP7" -> "pp7", "#GE_GoldenGun" -> "goldengun")
 *   weapon_fire        the game has none: each shot is its player_shoot
 *
 * Schema: games/ges.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_ges"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_DISCONNECT
#define PS_GAME_DEATH_WEAPON
#define PS_GAME_ROUND_WINNER

#include "pulsestats_source/stream.sp"

#define GES_AWARDS          6       // award1_id .. award6_id
// the end of the match fires round_end again for its last round: its winner and awards are the same ones
#define GES_SAME_ROUND_END  2.0

public Plugin myinfo =
{
	name        = "PulseStats (GoldenEye: Source)",
	author      = "Dolly",
	description = "GoldenEye: Source events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

char g_sCharacter[MAXPLAYERS + 1][32];
float g_fLastRoundEnd = -100.0;

void Game_OnPluginStart()
{
	HookEvent("player_changeident", Event_ChangeIdent);
	HookEvent("round_end", Event_GesRoundEnd);
	if (!g_bHasWeaponFire)
		HookEvent("player_shoot", Event_PlayerShoot);
}

void Game_OnClientDisconnect(int client)
{
	g_sCharacter[client][0] = '\0';
}

/** "#GE_PP7" is "pp7": the print name the game gives its kills, without the token's prefix, in lower case. */
void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
{
	event.GetString("weapon", weapon, maxlen);
	if (strncmp(weapon, "#GE_", 4, false) == 0)
		strcopy(weapon, maxlen, weapon[4]);
	for (int i = 0; weapon[i] != '\0'; i++)
		weapon[i] = CharToLower(weapon[i]);
}

public void Event_PlayerShoot(Event event, const char[] name, bool dontBroadcast)
{
	Stream_AddShot(GetClientOfUserId(event.GetInt("userid")));
}

// --------------------------------------------------------------------------------------------------
// Characters
// --------------------------------------------------------------------------------------------------
public void Event_ChangeIdent(Event event, const char[] name, bool dontBroadcast)
{
	int client = event.GetInt("playerid");            // a client index, not a userid
	if (!IsPlayer(client))
		return;
	char ident[32];
	event.GetString("ident", ident, sizeof(ident));
	for (int i = 0; ident[i] != '\0'; i++)
		ident[i] = CharToLower(ident[i]);
	if (ident[0] == '\0' || StrEqual(ident, g_sCharacter[client]))
		return;
	strcopy(g_sCharacter[client], sizeof(g_sCharacter[]), ident);
	PushCharacter(client, false);
}

void Game_OnPlayerSpawn(Event event, int client)
{
	#pragma unused event
	PushCharacter(client, true);
}

/** The character a player plays: state (their current_class info), so it is sent whatever the player count is. */
void PushCharacter(int client, bool spawned)
{
	if (g_sCharacter[client][0] == '\0')
		return;
	PulseStatsEvent data = new PulseStatsEvent("player_class");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.SetString("class_name", g_sCharacter[client]);
	data.SetBool("spawned", spawned);
	data.Send();
}

// --------------------------------------------------------------------------------------------------
// Rounds
// --------------------------------------------------------------------------------------------------
/** round_end names the winning team as "teamid" (0 in a free-for-all round, or a draw). */
int Game_RoundWinner(Event event, const char[] name, int winner)
{
	if (StrEqual(name, "round_end"))
		return event.GetInt("teamid");
	return winner;
}

/** The round's winner when it is a player, and the awards of its end: client indexes, not userids. */
public void Event_GesRoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	float now = GetEngineTime();                // the game time starts again with every map
	bool again = now - g_fLastRoundEnd < GES_SAME_ROUND_END;
	g_fLastRoundEnd = now;
	if (again)
		return;

	int winner = event.GetInt("winnerid");
	if (event.GetInt("teamid") <= 0 && IsPlayer(winner))
		Stream_PushAction("round_won", winner);

	char field[16];
	for (int i = 1; i <= GES_AWARDS; i++)
	{
		FormatEx(field, sizeof(field), "award%d_winner", i);
		int client = event.GetInt(field);
		if (!IsPlayer(client))
			continue;
		FormatEx(field, sizeof(field), "award%d_id", i);
		PushAward(event.GetInt(field, -1), client);
	}
}

void PushAward(int award, int client)
{
	switch (award)
	{
		case 0:  Stream_PushAction("award_most_deadly", client);
		case 1:  Stream_PushAction("award_most_honorable", client);
		case 2:  Stream_PushAction("award_most_professional", client);
		case 3:  Stream_PushAction("award_marksmanship", client);
		case 4:  Stream_PushAction("award_ac10", client);
		case 5:  Stream_PushAction("award_most_frantic", client);
		case 6:  Stream_PushAction("award_wheres_the_ammo", client);
		case 7:  Stream_PushAction("award_lemming", client);
		case 8:  Stream_PushAction("award_longest_innings", client);
		case 9:  Stream_PushAction("award_shortest_innings", client);
		case 10: Stream_PushAction("award_most_dishonorable", client);
		case 11: Stream_PushAction("award_wheres_the_armor", client);
		case 12: Stream_PushAction("award_mostly_harmless", client);
	}
}

/** A client index an event gives as is (not a userid), in game. */
bool IsPlayer(int client)
{
	return client > 0 && client <= MaxClients && IsClientInGame(client);
}
