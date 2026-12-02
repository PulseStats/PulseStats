/**
 * PulseStats (CS:S)
 *
 * Counter-Strike: Source events for PulseStats. Needs pulsestats_core.
 *   player_death   attacker, victim, weapon, headshot
 *   player_hurt    attacker, victim, hitgroup, damage (health damage): added up per attacker, victim and hitgroup,
 *                  sent every sm_pulsestats_hits_interval seconds with `hits` (PulseStats_AddHit, pulsestats_game.inc)
 *   weapon_fire    attacker: added up per shooter and sent with the hits, `shots` saying how many
 *   bomb, hostage, MVP and kill events    individual CSS actions
 *   round_end      winner: "t", "ct" or "none", plus round outcome actions
 *   team rewards   cts_win, terrorists_win, target_bombed, bomb_defused, all_hostages_rescued, escaped_as_vip,
 *                  assassinated_the_vip: ONE event naming the team, the pack hands each of its players the skill
 *   map_start / map_end    map (opens and closes the "map" period; map_start also sets server.current_map)
 *   player_team    player, team, oldteam: "t", "ct", "spec" or "none" (sets the player's current_team)
 *   team_score / player_score    the game's own scoreboard: each team's score, and each player's score and
 *                                deaths, at the start of a round and once the round that just ended has been counted
 *
 * Event notifications are configured in the game pack. Events without a template show their requested stat changes.
 *
 * MinPlayers (#254): while the daemon is counting nothing (fewer than `MinPlayers` on the server) the events
 * whose only purpose is points are not sent at all - the kill, the hits, the shots, the streaks, the bomb and
 * hostage actions, the team rewards, the MVP. The ones that carry STATE still go out whatever the count is,
 * because the daemon's info rules run below the minimum and its periods still open and close: `map_start` /
 * `map_end`, `round_start` / `round_end`, `player_team`, `team_score` / `player_score` and the chat.
 *
 * Schema: the plugin does not register its pack. Load games/css_default.json into the server from the panel ("Load a
 * pack") or import it into the game's defaults (tools/import_pack_to_defaults.py --pack games/css_default.json --game css).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <cstrike>
#include <json>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_T  CS_TEAM_T
#define TEAM_CT CS_TEAM_CT


public Plugin myinfo =
{
	name        = "PulseStats (CS:S)",
	author      = "Dolly",
	description = "Counter-Strike: Source events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

char g_sMap[PLATFORM_MAX_PATH];
int g_iKillStreak[MAXPLAYERS + 1];
// weapon_fire, added up per shooter like the hits: how many since the last flush, and the shooter's id from the
// first of them (a player who leaves before the flush keeps their shots)
int g_iShots[MAXPLAYERS + 1];
char g_sShooterId[MAXPLAYERS + 1][32];
bool g_bHasStartedMap;
bool g_bLateLoad;                         // OnMapStart of a late load is not the start of a map
bool g_bTargetBombedRewardSent;

public void OnPluginStart()
{
	AutoExecConfig(true, "pulsestats_css");

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("weapon_fire", Event_WeaponFire);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("round_start", Event_RoundStart);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	HookEvent("player_spawn", Event_PlayerSpawn);
	HookEvent("bomb_begindefuse", Event_BombBeginDefuse);
	HookEvent("bomb_planted", Event_BombPlanted);
	HookEvent("bomb_defused", Event_BombDefused);
	HookEvent("bomb_exploded", Event_BombExploded);
	HookEvent("bomb_dropped", Event_BombDropped);
	HookEvent("bomb_pickup", Event_BombPickup);
	HookEvent("hostage_follows", Event_HostageFollows);
	HookEvent("hostage_rescued", Event_HostageRescued);
	HookEvent("hostage_killed", Event_HostageKilled);
	HookEvent("hostage_rescued_all", Event_HostagesRescuedAll);
	HookEvent("vip_escaped", Event_VipEscaped);
	HookEvent("vip_killed", Event_VipKilled);
	HookEvent("round_mvp", Event_RoundMVP);
	PulseStats_HookChat();
	PulseStats_InitHits();
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);
}

/** A reload loses no hit: what is pending goes to the core's queue (when the core is still there to take it). */
public void OnPluginEnd()
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStats_PushEvent") == FeatureStatus_Available)
		FlushPending();
}

/** A player who leaves: their hits and shots go before the core closes their session. */
public void OnClientDisconnect(int client)
{
	FlushHits(client);
	FlushShots(client);
}

/** The notifications of the daemon's own events (an award at the end of a map, a period that ends). */
public void PulseStats_OnNotify(const char[] event_name, const char[] result)
{
	PulseStats_ShowConfiguredEvent(event_name, true, result, 0);
}

public void PulseStats_OnStart(int server_id)
{
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
	PulseStats_PushCurrentMap();
	// a daemon that just (re)connected mid-map knows nothing about the scoreboard: tell it now rather than
	// leaving the website showing 0 - 0 until the next round
	PushScores();
}

public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	g_bLateLoad = late;
	return APLRes_Success;
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	// SourceMod calls OnMapStart for a plugin loaded in the middle of a map too (a reload, an update): that is not
	// the start of a map. Pushed, map_start closed the map period that was running - its awards given out on half
	// a map - and opened a second one. The next map is a change.
	if (g_bLateLoad)
	{
		g_bLateLoad = false;
		g_bHasStartedMap = true;
		return;
	}
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	data.SetBool("is_change", g_bHasStartedMap);
	PulseStats_PushJsonEvent("map_start", data);
	g_bHasStartedMap = true;
}

public void OnMapEnd()
{
	// the map's hits belong to the map period map_end closes
	FlushPending();
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void Event_PlayerChangeName(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0 && IsClientInGame(client))
	{
		char newName[MAX_NAME_LENGTH];
		event.GetString("newname", newName, sizeof(newName));
		PulseStats_PushClientName(client, newName);
	}
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	int victim = GetClientOfUserId(event.GetInt("userid"));
	// killing somebody is being there, whatever their mouse has been doing: see PulseStats_MarkPlaying
	PulseStats_MarkPlaying(attacker);
	// the streak is kept whether or not anything is sent: it is this plugin's own count of what happened, so
	// a kill nobody counted still ends the victim's streak and still adds to the attacker's. The first streak
	// event after the minimum is reached therefore stands for the kills they really got.
	if (victim > 0)
		g_iKillStreak[victim] = 0;
	// nothing is being counted (#254): a death, the hits behind it and the streaks are points and nothing else
	if (!PulseStats_ShouldPushPoints("player_death"))
	{
		if (attacker > 0 && attacker != victim)
			g_iKillStreak[attacker]++;
		return;
	}
	// the hits that killed them, before the kill: player_hurt fires before player_death, so they are pending
	// (client 0 would be every line: a victim who is gone already had theirs sent when they left)
	if (victim > 0)
		FlushHits(victim);
	PulseStats_PushCssDeath(event, PulseStats_ShowConfiguredEvent);

	if (attacker < 1 || attacker == victim)
		return;

	g_iKillStreak[attacker]++;
	if (event.GetBool("headshot"))
		PulseStats_PushCssAction("headshot", attacker);
	if (event.GetBool("dominated"))
		PulseStats_PushCssAction("domination", attacker, victim);
	if (event.GetBool("revenge"))
		PulseStats_PushCssAction("revenge", attacker, victim);
	if (g_iKillStreak[attacker] >= 2 && g_iKillStreak[attacker] <= 12)
	{
		char action[32];
		FormatEx(action, sizeof(action), "kill_streak_%d", g_iKillStreak[attacker]);
		PulseStats_PushCssAction(action, attacker);
	}
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));

	// a sniper holding +attack on one chokepoint changes neither a button nor an angle: hitting somebody is
	// what says they are playing, and the core cannot see it (PulseStats_MarkPlaying). This happens whatever
	// the player count is: being AFK or not is not a stat.
	PulseStats_MarkPlaying(attacker);
	// nothing is being counted (#254): not even added up, or the first line after the minimum is reached
	// would carry damage from before it
	if (!PulseStats_ShouldPushPoints("player_hurt"))
		return;
	// css_default.json's player_hurt has no weapon role: a line is one attacker, victim and hitgroup
	PulseStats_AddHit(attacker, victim, "", event.GetInt("hitgroup"), event.GetInt("dmg_health"));
}

bool PulseStats_PushCssDeath(Event event, PulseStats_EventCallback callback = INVALID_FUNCTION, any callbackData = 0)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	// If the attacker is a player but not authorized then stop
	if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))
	{
		json_cleanup_and_delete(data);
		return false;
	}

	bool attackerPresent = attacker > 0;

	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	data.SetBool("attacker_present", attackerPresent);
	data.SetString("map", g_sMap);
	if (callback != INVALID_FUNCTION)
		return PulseStats_PushJsonEvent("player_death", data, callback, callbackData);
	return PulseStats_PushJsonEvent("player_death", data);
}

/** One line of added-up hits as one player_hurt: `hits` of them, `damage` in all (no attacker for the world). */
bool PulseStats_PushCssHurt(PulseStatsHits hit)
{
	JSON_Object data = new JSON_Object();
	if (hit.attackerId[0] != '\0')
		data.SetString("attacker", hit.attackerId);
	data.SetString("victim", hit.victimId);
	data.SetInt("damage", hit.damage);
	data.SetInt("hits", hit.hits);
	data.SetInt("hitgroup", hit.hitgroup);
	data.SetString("map", g_sMap);
	return PulseStats_PushJsonEvent("player_hurt", data, PulseStats_ShowConfiguredEvent, 0);
}

/** Push the pending hits: all of them (client 0), or the ones this client is the attacker or the victim of. */
void FlushHits(int client = 0)
{
	ArrayList hits = PulseStats_TakeHits(client);
	PulseStatsHits hit;
	for (int i = 0; i < hits.Length; i++)
	{
		hits.GetArray(i, hit);
		PulseStats_PushCssHurt(hit);
	}
	delete hits;
}

/** Everything that is added up, before an event whose rules or period should see it first. */
void FlushPending()
{
	FlushHits();
	FlushShots();
}

public Action Timer_FlushHits(Handle timer)
{
	FlushPending();
	// re-read every time: a changed sm_pulsestats_hits_interval takes effect on the next flush
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);
	return Plugin_Stop;
}

public void Event_WeaponFire(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1 || g_sMap[0] == '\0')
		return;

	if (!PulseStats_ShouldPushPoints("weapon_fire"))     // #254: a shot counter is points too
		return;
	// the id is read for the first shot only: the others of the second are an increment
	if (g_iShots[client] == 0 && !PulseStats_GetClientId(client, g_sShooterId[client], sizeof(g_sShooterId[])))
		return;
	g_iShots[client]++;
}

/** Push the pending shots: every shooter's (client 0), or this client's. */
void FlushShots(int client = 0)
{
	if (client > 0)
	{
		PushCssShots(client);
		return;
	}
	for (int shooter = 1; shooter <= MaxClients; shooter++)
		PushCssShots(shooter);
}

/** A shooter's shots since the last flush as one weapon_fire with `shots`. */
void PushCssShots(int client)
{
	if (client < 1 || client > MaxClients || g_iShots[client] == 0)
		return;

	JSON_Object data = new JSON_Object();
	data.SetString("attacker", g_sShooterId[client]);
	data.SetInt("shots", g_iShots[client]);
	data.SetString("map", g_sMap);
	g_iShots[client] = 0;
	PulseStats_PushJsonEvent("weapon_fire", data);
}

public void Event_PlayerSpawn(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;

	g_iKillStreak[client] = 0;
	if (GetPlayerWeaponSlot(client, 4) != -1)
		PulseStats_PushCssAction("spawned_with_the_bomb", client);
	if (HasEntProp(client, Prop_Send, "m_bIsVIP") && GetEntProp(client, Prop_Send, "m_bIsVIP"))
		PulseStats_PushCssAction("became_vip", client);
}

public void Event_BombBeginDefuse(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction(event.GetBool("haskit") ? "begin_bomb_defuse_with_kit" : "begin_bomb_defuse_without_kit", client);
}

public void Event_BombPlanted(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("planted_the_bomb", client, 0, TEAM_T, true, true);
}

public void Event_BombDefused(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("defused_the_bomb", client, 0, 0, false, true);
}

public void Event_BombExploded(Event event, const char[] name, bool dontBroadcast)
{
	if (g_bTargetBombedRewardSent)
		return;

	g_bTargetBombedRewardSent = true;
	PulseStats_PushTeamReward("target_bombed", TEAM_T);
}

public void Event_BombDropped(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("dropped_the_bomb", client);
}

public void Event_BombPickup(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("got_the_bomb", client);
}

public void Event_HostageFollows(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("touched_a_hostage", client);
}

public void Event_HostageRescued(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("rescued_a_hostage", client, 0, TEAM_CT, true);
}

public void Event_HostageKilled(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("killed_a_hostage", client, 0, TEAM_CT, true);
}

public void Event_HostagesRescuedAll(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamReward("all_hostages_rescued", TEAM_CT);
}

public void Event_VipEscaped(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamReward("escaped_as_vip", TEAM_CT);
}

public void Event_VipKilled(Event event, const char[] name, bool dontBroadcast)
{
	PulseStats_PushTeamReward("assassinated_the_vip", TEAM_T);
}

public void Event_RoundMVP(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		PulseStats_PushCssAction("round_mvp", client);
}

bool PulseStats_PushCssAction(const char[] name, int attacker = 0, int victim = 0, int team = 0,
	bool includeTeam = false, bool includeMap = false)
{
	// every one of these is a reward: the headshot, the streak, the bomb, the hostages, the VIP, the MVP (#254)
	if (!PulseStats_ShouldPushPoints(name))
		return false;

	JSON_Object data = new JSON_Object();
	if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	if (victim > 0 && !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	if (includeTeam)
	{
		if (team == TEAM_CT)
			data.SetString("team", "ct");
		else if (team == TEAM_T)
			data.SetString("team", "t");
		else
		{
			json_cleanup_and_delete(data);
			return false;
		}
	}
	if (includeMap)
		data.SetString("map", g_sMap);

	if (attacker < 1)
		return PulseStats_PushJsonEvent(name, data);

	return PulseStats_PushJsonEvent(name, data, PulseStats_ShowConfiguredEvent, 0);
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	// the round's hits and shots belong to the round period round_end closes
	FlushPending();
	int winner = event.GetInt("winner");
	int reason = event.GetInt("reason");
	if (winner == TEAM_T)
	{
		PulseStats_PushCssRoundEnd("t", "t");
		PulseStats_PushTeamReward("terrorists_win", TEAM_T);
	}
	else if (winner == TEAM_CT)
	{
		PulseStats_PushCssRoundEnd("ct", "ct");
		PulseStats_PushTeamReward("cts_win", TEAM_CT);
	}
	else
		PulseStats_PushCssRoundEnd("none");

	switch (reason)
	{
		case CSRoundEnd_TargetBombed:
		{
			if (!g_bTargetBombedRewardSent)
			{
				g_bTargetBombedRewardSent = true;
				PulseStats_PushTeamReward("target_bombed", TEAM_T);
			}
		}
		case CSRoundEnd_BombDefused: PulseStats_PushTeamReward("bomb_defused", TEAM_CT);
	}

	// after the round has been counted, not during it: see PushScores(). NO_MAPCHANGE so a round that ends the
	// map does not push the scores the next map has already reset.
	CreateTimer(1.0, Timer_PushScores, 0, TIMER_FLAG_NO_MAPCHANGE);
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	// what was hit after round_end is not the next round's
	FlushPending();
	g_bTargetBombedRewardSent = false;
	PulseStats_PushCssRoundStart();
	PushScores();
}

/**
 * The scoreboard as the game itself keeps it: each team's score, and each player's score and deaths.
 *
 * The daemon stores them as the team's `current_score` info and the player's `current_score` and
 * `current_deaths` ones (games/css_default.json), so the website's online list shows the same numbers the
 * players are looking at in game - and a score on its own says nothing: 30 kills is a good map with 5 deaths
 * and a bad one with 40. A team's scoreboard line in CS:S is its score and nothing else, so a team has no deaths.
 *
 * Pushed at the start of a round, and a second AFTER round_end rather than inside it: the game increments the
 * team score once the round has been counted, so reading it in the event itself is always one round behind.
 */
void PushScores()
{
	PushTeamScore(TEAM_CT);
	PushTeamScore(TEAM_T);
	for (int client = 1; client <= MaxClients; client++)
		PushPlayerScore(client);
}

public Action Timer_PushScores(Handle timer)
{
	PushScores();
	return Plugin_Stop;
}

void PushTeamScore(int team)
{
	char team_str[5];
	GetTeamNameShortened(team, team_str, sizeof(team_str));

	JSON_Object data = new JSON_Object();
	data.SetString("team", team_str);
	data.SetInt("score", GetTeamScore(team));
	PulseStats_PushJsonEvent("team_score", data);
}

void PushPlayerScore(int client)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;

	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "player", client))
	{
		json_cleanup_and_delete(data);
		return;
	}
	data.SetInt("score", GetClientFrags(client));
	data.SetInt("deaths", GetClientDeaths(client));
	PulseStats_PushJsonEvent("player_score", data);
}

void PulseStats_PushCssRoundEnd(const char[] winner, const char[] team = "")
{
	JSON_Object data = new JSON_Object();
	data.SetString("winner", winner);
	data.SetString("map", g_sMap);
	if (team[0] != '\0')
		data.SetString("team", team);
	PulseStats_PushJsonEvent("round_end", data);
}

void PulseStats_PushCssRoundStart()
{
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	PulseStats_PushJsonEvent("round_start", data);
}

/**
 * A team reward (a round win, the bomb, the hostages, the VIP) is ONE event naming the team (#215). The pack's
 * `rewarded_players` team stat goes through the online players on that team and gives each one the skill: this
 * used to push one more copy of the event per player of the team as well, so a round end on a full server was
 * a burst of 30 requests for what the daemon can work out from one.
 */
void PulseStats_PushTeamReward(const char[] action, int team)
{
	if (!PulseStats_ShouldPushPoints(action))            // #254
		return;

	JSON_Object data = new JSON_Object();
	data.SetString("team", team == TEAM_T ? "t" : "ct");

	PulseStats_PushJsonEvent(action, data, PulseStats_ShowTeamReward, 0);
}

public void PulseStats_ShowTeamReward(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	int oldteam = event.GetInt("oldteam");
	if (client < 1)
		return;
	// ct_hits / ts_shots read the attacker's current_team when the event is processed: what they did on their
	// old team goes before player_team changes it
	FlushHits(client);
	FlushShots(client);
	PushClientTeam(client, event.GetInt("team"), oldteam);
}

void PushClientTeam(int client, int team = -1, int oldteam = -1)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;
	if (team == -1)
		team = GetClientTeam(client);

	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "player", client))
	{
		json_cleanup_and_delete(data);
		return;
	}

	char team_str[5], oldteam_str[5];
	GetTeamNameShortened(team, team_str, sizeof(team_str));
	GetTeamNameShortened(oldteam, oldteam_str, sizeof(oldteam_str));
	data.SetString("team", team_str);
	data.SetString("oldteam", oldteam_str);
	PulseStats_PushJsonEvent("player_team", data);
}

void GetTeamNameShortened(int team_id, char[] buff, int max_len)
{
	switch (team_id)
	{
		case TEAM_T:
		{
			FormatEx(buff, max_len, "t");
		}
		case TEAM_CT:
		{
			FormatEx(buff, max_len, "ct");
		}
		case CS_TEAM_SPECTATOR:
		{
			FormatEx(buff, max_len, "spec");
		}
		default:
		{
			FormatEx(buff, max_len, "none");
		}
	}
}
