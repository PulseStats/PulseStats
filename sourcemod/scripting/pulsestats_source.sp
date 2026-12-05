/**
 * PulseStats (Source games)
 *
 * The events every Source game has, for any game or mod without a plugin of its own: kills, hits, shots,
 * kill streaks, headshots, dominations and revenges, rounds (whichever round events the game has), teams named
 * after the game's own, the scoreboard, the map and the chat. Needs pulsestats_core. Everything is in
 * pulsestats_source/stream.sp, which the game plugins (pulsestats_tf2, pulsestats_l4d, ...) include as well.
 *
 * Schema: games/source_default.json, or the pack of the game when it has one (every one of them extends it).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_source"

#include "pulsestats_source/stream.sp"

public Plugin myinfo =
{
	name        = "PulseStats (Source games)",
	author      = "Dolly",
	description = "The events every Source game has, for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};
