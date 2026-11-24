/**
 * PulseStats (CS:S Zombie Escape)
 *
 * Zombie Escape events for PulseStats, with zombiereloaded. Needs pulsestats_core. Use it INSTEAD of pulsestats_css.
 *   player_infect   a zombie infected a human: victim, attacker (absent for the Mother Zombie's own infection),
 *                   super (the player who infected 'attacker' within sm_pulsestats_ze_super_infect_window, a chain)
 *   player_hurt     human -> zombie damage, added up per attacker, victim, weapon and hitgroup and sent every
 *                   sm_pulsestats_hits_interval seconds with `hits` (PulseStats_AddHit, pulsestats_game.inc)
 *   player_death    a human killed a zombie (zombie-caused deaths are reported as player_infect, not here)
 *   round_start / round_end    winner: "humans", "zombies" or "none"
 *   team_score / player_score  the game's own scoreboard: each team's score, and each player's score and
 *                   deaths, at the start of a round and once the round that just ended has been counted
 *   map_start / map_end        opens and closes the "map" period
 *   boss_start / boss_damage / boss_dead / boss_fight_end    BossHP fights (optional: only fires while BossHP
 *                   is loaded; boss_fight_end also needs BossHud, which is what ranks the top hitters)
 *   chat_message    buffered chat (PulseStats_HookChat), pushed every sm_pulsestats_chat_batch_interval seconds
 *
 * After player events, affected players see the configured stat changes from the daemon's notifications.
 *
 * Schema: the pack is imported into the game's defaults, not registered by the plugin (see tools/
 * import_pack_to_defaults.py --pack games/css_ze.json --game css_ze). Needs zombiereloaded.inc; BossHP and
 * BossHud are optional (boss_* events and bosses_fights_count simply never fire without them).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <json>
#include <multicolors>
#include <zombiereloaded>
// optional, as the header says: a ZE server without them still gets every other event, instead of a plugin
// that refuses to load. The boss_* forwards only fire while BossHP is loaded, so they gate themselves; the one
// native called by hand (BossHud's top hitters) is checked with GetFeatureStatus before it is used.
#undef REQUIRE_PLUGIN
#include <BossHP>
#include <BossHUD>
#define REQUIRE_PLUGIN
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES   2
#define TEAM_HUMANS    3
#define MAX_BOSS_ENTS  2048

public Plugin myinfo =
{
	name        = "PulseStats (CS:S Zombie Escape)",
	author      = "Dolly",
	description = "Zombie Escape events for PulseStats",
	version     = "1.1.1",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvSuperInfectWindow;
char g_sMap[PLATFORM_MAX_PATH];
bool g_bHasStartedMap;

// who last infected this player, and when, for the super-infection chain (reset every round and on disconnect)
int g_iInfectedBy[MAXPLAYERS + 1];
float g_fInfectedAt[MAXPLAYERS + 1];

public void OnPluginStart()
{
	AutoExecConfig(true, "pulsestats_css_ze");
	g_cvSuperInfectWindow = CreateConVar("sm_pulsestats_ze_super_infect_window", "30.0",
		"Seconds after being infected during which infecting someone else credits the original infector too.", _, true, 0.0);

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_start", Event_RoundStart);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	PulseStats_HookChat();
	PulseStats_InitHits();
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);
}

/** A reload loses no hit: what is pending goes to the core's queue (when the core is still there to take it). */
public void OnPluginEnd()
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStats_PushEvent") == FeatureStatus_Available)
		FlushHits();
}

/** The notifications of the daemon's own events (an award at the end of a map, a period that ends). Player connected. */
public void PulseStats_OnNotify(const char[] event_name, const char[] result)
{
	PulseStats_ShowConfiguredEvent(event_name, true, result, 0);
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

public void PulseStats_OnStart(int server_id)
{
	PulseStats_PushCurrentMap();
	for (int client = 1; client <= MaxClients; client++)
		PushClientTeam(client);
	// a daemon that just (re)connected mid-map knows nothing about the scoreboard: tell it now rather than
	// leaving the website showing 0 - 0 until the next round
	PushScores();
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	data.SetBool("is_change", g_bHasStartedMap);
	PulseStats_PushJsonEvent("map_start", data);
	g_bHasStartedMap = true;
}

public void OnMapEnd()
{
	// the map's damage belongs to the map period map_end closes (best_defender is a map award)
	FlushHits();
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void OnClientDisconnect(int client)
{
	// a player who leaves: the damage they did or took goes before the core closes their session
	FlushHits(client);
	g_iInfectedBy[client] = 0;
	g_fInfectedAt[client] = 0.0;
}

public void ZR_OnClientInfected(int client, int attacker, bool motherInfect, bool respawnOverride, bool respawn)
{
	// what this human did before they turned, before the infection that ends it
	FlushHits(client);
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", client))
	{
		json_cleanup_and_delete(data);
		return;
	}

	int superClient = 0;
	if (!motherInfect && attacker > 0 && attacker != client)
	{
		PulseStats_MarkPlaying(attacker);           // infecting somebody is being there (PulseStats_MarkPlaying)
		PulseStats_SetClient(data, "attacker", attacker);
		// g_iInfectedBy holds a userid (it survives a reconnect into another slot), so the chain is only
		// credited once that userid still resolves to somebody in the game
		int infectedBy = GetClientOfUserId(g_iInfectedBy[attacker]);
		if (infectedBy > 0 && IsClientInGame(infectedBy)
			&& (GetGameTime() - g_fInfectedAt[attacker]) <= g_cvSuperInfectWindow.FloatValue)
			superClient = infectedBy;
	}
	data.SetBool("mother", motherInfect);
	if (superClient > 0)
		PulseStats_SetClient(data, "super", superClient);

	PulseStats_PushJsonEvent("player_infect", data, PulseStats_ShowInfectionChanges, 0);

	g_iInfectedBy[client] = (attacker > 0 && attacker != client) ? GetClientUserId(attacker) : 0;
	g_fInfectedAt[client] = GetGameTime();
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || victim > MaxClients)
		return;
	// the hits that killed the zombie, before the kill: player_hurt fires before player_death, so they are pending
	FlushHits(victim);
	// Infection is reported by ZR_OnClientInfected; the victim may already be a zombie here.
	if (attacker > 0 && ZR_IsClientZombie(attacker)
		&& (ZR_IsClientHuman(victim) || ZR_IsClientZombie(victim)))
		return;

	// What's left: a suicide/fall death, or a human killing a zombie (attacker, when present, is a human: the
	// zombie-attacker case above was already filtered out).
	PulseStats_MarkPlaying(attacker);               // killing somebody is being there (PulseStats_MarkPlaying)
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return;
	}
	if (attacker > 0 && !PulseStats_SetClient(data, "attacker", attacker))
	{
		json_cleanup_and_delete(data);
		return;
	}
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);

	PulseStats_PushJsonEvent("player_death", data, PulseStats_ShowEventChanges, 0);
}

stock void PulseStats_ShowEventChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

stock void PulseStats_ShowInfectionChanges(const char[] name, bool success, const char[] result, any data)
{
	PulseStats_ShowConfiguredEvent(name, success, result, data);
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || attacker > MaxClients || victim < 1 || victim > MaxClients || attacker == victim)
		return;
	// only what a human does to a zombie counts (a zombie's hit infects, it is player_infect)
	if (!ZR_IsClientHuman(attacker) || !ZR_IsClientZombie(victim))
		return;

	// a human holding +attack on one chokepoint changes neither a button nor an angle, so the core's input
	// check calls them AFK while they are shooting: hitting a zombie is what says otherwise
	PulseStats_MarkPlaying(attacker);
	char weapon[32];
	event.GetString("weapon", weapon, sizeof(weapon));
	// an unauthorized attacker or victim is not added (nothing to name them by)
	PulseStats_AddHit(attacker, victim, weapon, event.GetInt("hitgroup"), event.GetInt("dmg_health"));
}

/** One line of added-up hits as one player_hurt: `hits` of them, `damage` in all. */
void PushZeHurt(PulseStatsHits hit)
{
	JSON_Object data = new JSON_Object();
	data.SetString("victim", hit.victimId);
	data.SetString("attacker", hit.attackerId);
	data.SetString("weapon", hit.weapon);
	data.SetInt("damage", hit.damage);
	data.SetInt("hits", hit.hits);
	data.SetInt("hitgroup", hit.hitgroup);
	PulseStats_PushJsonEvent("player_hurt", data, PulseStats_ShowConfiguredEvent, 0);
}

/** Push the pending hits: all of them (client 0), or the ones this client is the attacker or the victim of. */
void FlushHits(int client = 0)
{
	ArrayList hits = PulseStats_TakeHits(client);
	PulseStatsHits hit;
	for (int i = 0; i < hits.Length; i++)
	{
		hits.GetArray(i, hit);
		PushZeHurt(hit);
	}
	delete hits;
}

public Action Timer_FlushHits(Handle timer)
{
	FlushHits();
	// re-read every time: a changed sm_pulsestats_hits_interval takes effect on the next flush
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);
	return Plugin_Stop;
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	// what was hit after round_end is not the next round's
	FlushHits();
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iInfectedBy[client] = 0;
		g_fInfectedAt[client] = 0.0;
	}

	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	PulseStats_PushJsonEvent("round_start", data);
	PushScores();
}

/**
 * The scoreboard as the game itself keeps it: each team's score (humans and zombies), and each player's score
 * and deaths.
 *
 * The daemon stores them as the team's `current_score` info and the player's `current_score` and
 * `current_deaths` ones (games/css_ze.json), so the website's online list shows the same numbers the players
 * see in game - and a score on its own says nothing: 30 kills is a good map with 5 deaths and a bad one with
 * 40. A team's scoreboard line is its score and nothing else, so a team has no deaths.
 *
 * Pushed at the start of a round, and a second AFTER round_end rather than inside it: the game increments the
 * team score once the round has been counted, so reading it in the event itself is always one round behind.
 */
void PushScores()
{
	PushTeamScore(TEAM_HUMANS);
	PushTeamScore(TEAM_ZOMBIES);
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
	char teamStr[8];
	GetZeTeamName(team, teamStr, sizeof(teamStr));

	JSON_Object data = new JSON_Object();
	data.SetString("team", teamStr);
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

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	// the round's damage belongs to the round period round_end closes
	FlushHits();
	int winner = event.GetInt("winner");
	JSON_Object data = new JSON_Object();
	data.SetString("map", g_sMap);
	switch (winner)
	{
		case TEAM_HUMANS:
		{
			data.SetString("winner", "humans");
			data.SetString("team", "humans");
		}
		case TEAM_ZOMBIES:
		{
			data.SetString("winner", "zombies");
			data.SetString("team", "zombies");
		}
		default:
		{
			data.SetString("winner", "none");
		}
	}
	PulseStats_PushJsonEvent("round_end", data, PulseStats_ShowEventChanges, 0);
	// after the round has been counted, not during it: see PushScores(). NO_MAPCHANGE so a round that ends the
	// map does not push the scores the next map has already reset.
	CreateTimer(1.0, Timer_PushScores, 0, TIMER_FLAG_NO_MAPCHANGE);
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	int oldteam = event.GetInt("oldteam");
	if (client > 0)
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

	char teamStr[8], oldTeamStr[8];
	GetZeTeamName(team, teamStr, sizeof(teamStr));
	GetZeTeamName(oldteam, oldTeamStr, sizeof(oldTeamStr));
	data.SetString("team", teamStr);
	data.SetString("oldteam", oldTeamStr);
	PulseStats_PushJsonEvent("player_team", data);
}

void GetZeTeamName(int team_id, char[] buff, int max_len)
{
	switch (team_id)
	{
		case TEAM_HUMANS:  strcopy(buff, max_len, "humans");
		case TEAM_ZOMBIES: strcopy(buff, max_len, "zombies");
		case 1:            strcopy(buff, max_len, "spec");
		default:           strcopy(buff, max_len, "none");
	}
}

public void BossHP_OnBossInitialized(CBoss boss)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;

	char bossName[PLATFORM_MAX_PATH];
	GetBossName(boss, bossName, sizeof(bossName));
	if (!bossName[0])
		return;

	int humansCount, zombiesCount;
	GetTeamsCount(humansCount, zombiesCount);

	JSON_Object data = new JSON_Object();
	data.SetString("boss", bossName);
	data.SetString("map", g_sMap);
	// how full the server was when the fight started: games/css_ze.json declares both as required, and a stat
	// about a boss fight is meaningless without knowing how many people were in it
	data.SetInt("humans_count", humansCount);
	data.SetInt("zombies_count", zombiesCount);
	PulseStats_PushJsonEvent("boss_start", data);
/*
	// Edit the display name of the boss. (it's guranteed that the boss entity will exist)
	JSON_Object super_data = new JSON_Object();
	JSON_Object edit_data = new JSON_Object();
	edit_data.SetString("type", "entity");
	edit_data.
	RequestManager.Edit()
*/
}

public void BossHP_OnBossDamaged(CBoss boss, CConfig config, int activator, float damage)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;

	char bossName[PLATFORM_MAX_PATH];
	GetBossName(boss, bossName, sizeof(bossName));

	JSON_Object data = new JSON_Object();
	data.SetString("boss", bossName);
	if (activator >= 1 && activator <= MaxClients && IsClientInGame(activator))
		PulseStats_SetClient(data, "attacker", activator);

	data.SetInt("damage", RoundToNearest(damage));
	PulseStats_PushJsonEvent("boss_damage", data);
}

public void BossHP_OnBossDead(CBoss boss)
{
	int entity = boss.iEntity;
	if (entity < 0 || entity >= MAX_BOSS_ENTS)
		return;

	char bossName[PLATFORM_MAX_PATH];
	GetBossName(boss, bossName, sizeof(bossName));
	if (!bossName[0])
		return;

	int humansCount, zombiesCount;
	GetTeamsCount(humansCount, zombiesCount);

	JSON_Object data = new JSON_Object();
	data.SetString("boss", bossName);
	data.SetString("map", g_sMap);
	data.SetInt("humans_count", humansCount);
	data.SetInt("zombies_count", zombiesCount);

	PulseStats_PushJsonEvent("boss_dead", data);

	// one boss_fight_end per top hitter, in BossHud's own order: that order IS the rank. BossHP can be loaded
	// without BossHud, and the native is optional, so it is only called once it is actually there.
	if (GetFeatureStatus(FeatureType_Native, "BossHUD_GetBossTopHits") != FeatureStatus_Available)
		return;

	int max = MaxClients + 1;
	int[] clients = new int[max];
	int hitters = BossHUD_GetBossTopHits(entity, max, clients);
	for (int i = 0; i < hitters && i < max; i++)
	{
		int client = clients[i];
		if (client < 1 || client > MaxClients || !IsClientInGame(client))
			continue;

		JSON_Object fightData = new JSON_Object();
		fightData.SetString("boss", bossName);
		fightData.SetString("map", g_sMap);
		fightData.SetInt("humans_count", humansCount);
		fightData.SetInt("zombies_count", zombiesCount);
		fightData.SetInt("rank", i + 1);
		if (!PulseStats_SetClient(fightData, "attacker", client))
		{
			json_cleanup_and_delete(fightData);
			continue;
		}

		PulseStats_PushJsonEvent("boss_fight_end", fightData, PulseStats_ShowEventChanges, 0);
	}
}

void GetTeamsCount(int &humans, int &zombies)
{
	for (int i = 1; i <= MaxClients; i++)
	{
		if (!IsClientInGame(i) || !IsPlayerAlive(i))
			continue;

		if (ZR_IsClientHuman(i))
			humans++;
		else
			zombies++;
	}
}

void GetBossName(CBoss boss, char[] buff, int maxlen)
{
	char bossName[64];
	boss.dConfig.GetName(bossName, sizeof(bossName));

	FormatEx(buff, maxlen, "%s_%s", g_sMap, bossName);
}
