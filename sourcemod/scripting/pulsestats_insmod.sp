/**
 * PulseStats (Insurgency: Modern Infantry Combat)
 *
 * Insurgency: Modern Infantry Combat events for PulseStats. Needs pulsestats_core. What every Source game has -
 * kills, hits, kill streaks, rounds, the scoreboard, the map, the chat - is pulsestats_source/stream.sp; this adds
 * what the mod has of its own:
 *   teams                the mod plays 1 (the U.S. Marines) and 2 (the Iraqi Insurgents) and watches from 3, where
 *                        every other Source game watches from 1: they are "marines", "insurgents" and "spec"
 *   weapons              the mod's names without their "weapon_" ("weapon_ak47" is "ak47"). Its player_death has no
 *                        weapon: a kill's is the one of the killer's last hit
 *   hits                 the attacker of the mod's player_hurt is a client index, not a userid
 *   objective_captured   an objective a team took, from the mod's own ObjMsg message: ONE event naming the team
 *
 * Schema: games/insmod.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_insmod"
#define PS_GAME_START
#define PS_GAME_TEAM_NAME
#define PS_GAME_DEATH_WEAPON
#define PS_GAME_HURT_ATTACKER
#define PS_GAME_DISCONNECT
#define PS_GAME_FIRST_TEAM 1          // the Marines

#include "pulsestats_source/stream.sp"

#define INS_TEAM_MARINES    1
#define INS_TEAM_INSURGENTS 2
// ObjMsg's capture status: 1 a capture began, 2 it was finished
#define INS_CAPTURE_DONE    2

public Plugin myinfo =
{
	name        = "PulseStats (Insurgency)",
	author      = "Dolly",
	description = "Insurgency: Modern Infantry Combat events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

char g_sLastWeapon[MAXPLAYERS + 1][64];

void Game_OnPluginStart()
{
	UserMsg objective = GetUserMessageId("ObjMsg");
	if (objective != INVALID_MESSAGE_ID)
		HookUserMessage(objective, Msg_Objective);
}

bool Game_TeamName(int team, char[] name, int maxlen)
{
	switch (team)
	{
		case INS_TEAM_MARINES:    strcopy(name, maxlen, "marines");
		case INS_TEAM_INSURGENTS: strcopy(name, maxlen, "insurgents");
		case 0:                   strcopy(name, maxlen, "none");
		default:                  strcopy(name, maxlen, "spec");
	}
	return true;
}

void Game_OnClientDisconnect(int client)
{
	g_sLastWeapon[client][0] = '\0';
}

/** Who hit, and what with: the hit that kills comes before the player_death. */
int Game_HurtAttacker(Event event)
{
	int attacker = event.GetInt("attacker");
	if (attacker < 1 || attacker > MaxClients || !IsClientInGame(attacker))
		return 0;

	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	for (int i = 0; weapon[i] != '\0'; i++)
		weapon[i] = CharToLower(weapon[i]);
	strcopy(g_sLastWeapon[attacker], sizeof(g_sLastWeapon[]), weapon[StrContains(weapon, "weapon_") == 0 ? 7 : 0]);
	return attacker;
}

void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
{
	weapon[0] = '\0';
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	// a suicide is not the weapon's of their last hit
	if (attacker > 0 && attacker != GetClientOfUserId(event.GetInt("userid")))
		strcopy(weapon, maxlen, g_sLastWeapon[attacker]);
}

/** An objective point's status: the point (1 is A), the status, the team. Only a finished capture is sent. */
public Action Msg_Objective(UserMsg msg_id, BfRead msg, const int[] players, int playersNum, bool reliable, bool init)
{
	msg.ReadByte();                          // the point: every one is worth the same
	int status = msg.ReadByte();
	int team = msg.ReadByte();
	if (status == INS_CAPTURE_DONE && (team == INS_TEAM_MARINES || team == INS_TEAM_INSURGENTS))
		RequestFrame(Frame_ObjectiveCaptured, team);       // nothing is sent from inside a message hook
	return Plugin_Continue;
}

public void Frame_ObjectiveCaptured(int team)
{
	Stream_PushTeamReward("objective_captured", team);
}
