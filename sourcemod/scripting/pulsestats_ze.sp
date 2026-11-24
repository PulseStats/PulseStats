/**
 * PulseStats (CS:S Zombie Escape)
 *
 * What only Zombie Escape has: the boss fights, and the round's top defender and top infector. Run it NEXT TO
 * pulsestats_zombie (which is the zombie half - infections, defending damage, zombie kills, rounds, the
 * scoreboard - and used to carry the boss code as `pulsestats_css_ze`, #225) and load games/css_ze.json.
 *
 *   boss_start        a fight began: the boss, how full the server was, the health it started with
 *   boss_damage       what a human dealt to the boss, added up per attacker and sent every
 *                     sm_pulsestats_ze_boss_interval seconds, with `hits` - never one event per hit
 *   boss_hurt         what the boss dealt to a human, added up per victim the same way
 *   boss_kill         that damage killed the human: the boss's own kill
 *   boss_dead         the boss was defeated, followed by one boss_fight_end per top hitter with its rank
 *   boss_win          the round ended with the zombies winning while the fight was still on: it wiped them
 *   round_top_defender / round_top_infector   one per player on the round's podium, best first
 *
 * The pack decides what any of it is worth: the humans are rewarded for a boss kill by the humans team's
 * `rewarded_players` loop over the players who are on the server, and the boss takes points for every human
 * it kills and for a wipe (games/css_ze.json, server_config css_zescape.*).
 *
 * Three plugins are optional and nothing here refuses to load without them:
 *   BossHP         https://github.com/srcdslab/sm-plugin-BossHP - the boss_* events need it, and its forwards
 *                  only fire while it is loaded, so they gate themselves. Its top-hits natives are what rank
 *                  the hitters of a fight (BossHud is no longer needed for that).
 *   TopDefenders   https://github.com/srcdslab/sm-plugin-TopDefenders
 *   TopInfectors   https://github.com/srcdslab/sm-plugin-TopInfectors - with either one loaded, the podium
 *                  that gets the points is the podium the players were shown; without it, this plugin's own
 *                  count of the round decides, so the events fire on a server that has neither.
 *
 * It does NOT implement PulseStats_OnNotify and does NOT call PulseStats_HookChat: the core fires that
 * forward in every plugin that has it, so a second one would print every notification twice.
 * pulsestats_zombie is the one that shows them.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <json>
#include <multicolors>
#include <zombiereloaded>
// optional, as the header says
#undef REQUIRE_PLUGIN
#include <BossHP>
#include <TopDefenders>
#include <TopInfectors>
#define REQUIRE_PLUGIN
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES   2
#define TEAM_HUMANS    3

public Plugin myinfo =
{
	name        = "PulseStats (CS:S Zombie Escape)",
	author      = "Dolly",
	description = "Zombie Escape boss fights and round podiums for PulseStats",
	version     = "1.0.0",
	url         = "https://github.com/Dolly132/PulseStats"
};

ConVar g_cvBossInterval;
ConVar g_cvBossKillWindow;
ConVar g_cvBossOwnEntitiesOnly;
ConVar g_cvTopCount;

char g_sMap[PLATFORM_MAX_PATH];

// The fight being counted. A map runs its bosses one after another, and the one that was initialized last is
// the one the damage of the moment belongs to: a new boss flushes what the previous one still had pending.
bool g_bFightActive;
char g_sBossName[128];
int g_iFightHumans;
int g_iFightZombies;

// What is waiting to be sent, per client: the damage of a second of shooting is one event, not sixty
int g_iBossDamage[MAXPLAYERS + 1];
int g_iBossHits[MAXPLAYERS + 1];
int g_iHurtDamage[MAXPLAYERS + 1];
int g_iHurtHits[MAXPLAYERS + 1];
float g_fLastHurtAt[MAXPLAYERS + 1];

// The round, as this plugin counts it: what the podium events carry, and the podium itself when neither
// TopDefenders nor TopInfectors is loaded to be asked
int g_iRoundDamage[MAXPLAYERS + 1];
int g_iRoundKills[MAXPLAYERS + 1];
int g_iRoundInfections[MAXPLAYERS + 1];

public void OnPluginStart()
{
	AutoExecConfig(true, "pulsestats_ze");
	g_cvBossInterval = CreateConVar("sm_pulsestats_ze_boss_interval", "2.0",
		"Seconds boss damage is added up per player before it is sent as one boss_damage / boss_hurt.", _, true, 0.5, true, 30.0);
	g_cvBossKillWindow = CreateConVar("sm_pulsestats_ze_boss_kill_window", "1.0",
		"Seconds after the boss damaged a human during which their death counts as the boss's kill.", _, true, 0.0, true, 10.0);
	g_cvBossOwnEntitiesOnly = CreateConVar("sm_pulsestats_ze_boss_own_entities", "0",
		"1: only count damage to a human whose inflictor is an entity BossHP owns. 0: any damage a human takes from something that is not a player while a fight is on (a boss hurts through its map's triggers, which BossHP does not own).",
		_, true, 0.0, true, 1.0);
	g_cvTopCount = CreateConVar("sm_pulsestats_ze_top_count", "3",
		"How many of the round's top defenders and top infectors get an event (0 = none).", _, true, 0.0, true, 16.0);

	HookEvent("round_start", Event_RoundStart);
	HookEvent("round_end", Event_RoundEnd);
	HookEvent("player_death", Event_PlayerDeath, EventHookMode_Post);
	HookEvent("player_hurt", Event_PlayerHurt);
	CreateTimer(g_cvBossInterval.FloatValue, Timer_FlushBoss);

	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client))
			OnClientPutInServer(client);
	}
}

/** A reload loses no damage: what is pending goes to the core's queue, while the core is still there to take it. */
public void OnPluginEnd()
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStats_PushEvent") == FeatureStatus_Available)
		FlushBoss();
}

public void OnClientPutInServer(int client)
{
	SDKHook(client, SDKHook_OnTakeDamage, OnClientTakeDamage);
}

public void OnClientDisconnect(int client)
{
	// what they dealt and took goes before the core closes their session
	FlushBoss(client);
	g_fLastHurtAt[client] = 0.0;
	g_iRoundDamage[client] = 0;
	g_iRoundKills[client] = 0;
	g_iRoundInfections[client] = 0;
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	EndFight();
}

public void OnMapEnd()
{
	// the map's boss damage belongs to the map period pulsestats_zombie's map_end closes
	FlushBoss();
	EndFight();
}

// --------------------------------------------------------------------------------------------------
// The boss fight
// --------------------------------------------------------------------------------------------------
public void BossHP_OnBossInitialized(CBoss boss)
{
	FlushBoss();                      // whatever the previous boss of this map still had pending

	char name[128];
	GetBossName(boss, name, sizeof(name));
	if (!name[0])
		return;

	strcopy(g_sBossName, sizeof(g_sBossName), name);
	GetTeamsCount(g_iFightHumans, g_iFightZombies);
	g_bFightActive = true;

	PushBossStart(boss);
}

void PushBossStart(CBoss boss)
{
	JSON_Object start = new JSON_Object();
	start.SetString("boss", g_sBossName);
	start.SetString("map", g_sMap);
	// how full the server was when the fight started: games/css_ze.json declares both as required, and a stat
	// about a boss fight is meaningless without knowing how many people were in it
	start.SetInt("humans_count", g_iFightHumans);
	start.SetInt("zombies_count", g_iFightZombies);
	start.SetInt("max_health", boss.iBaseHealth);
	PulseStats_PushJsonEvent("boss_start", start);
}

/**
 * One hit on the boss. BossHP calls this for every health change of the boss, with the real damage when it
 * read an OnTakeDamage and 1.0 when all it has is an entity output (a math_counter boss counts hits, not
 * health), which is why `hits` is counted here beside the damage: a counter boss gives a damage of 1 per hit
 * and the pack's "how many times did this player hit a boss" still answers.
 */
public void BossHP_OnBossDamaged(CBoss boss, CConfig config, int activator, float damage)
{
	if (!g_bFightActive || activator < 1 || activator > MaxClients || !IsClientInGame(activator))
		return;

	// shooting a boss from one chokepoint changes neither a button nor an angle: the core's input check calls
	// that AFK, and hitting the boss is what says otherwise (PulseStats_MarkPlaying)
	PulseStats_MarkPlaying(activator);
	g_iBossDamage[activator] += RoundToNearest(damage);
	g_iBossHits[activator]++;
}

public void BossHP_OnBossDead(CBoss boss)
{
	char name[128];
	GetBossName(boss, name, sizeof(name));
	if (!name[0])
		return;

	// the fight's damage belongs to the fight, so it goes before the kill the pack rewards
	FlushBoss();
	PushBossDead(name);
	PushTopHitters(boss, name);
	EndFight();
}

void PushBossDead(const char[] name)
{
	JSON_Object dead = new JSON_Object();
	dead.SetString("boss", name);
	dead.SetString("map", g_sMap);
	// the humans are the side that killed it: the pack's reward for everybody on it hangs off this role
	dead.SetString("team", "humans");
	dead.SetInt("humans_count", g_iFightHumans);
	dead.SetInt("zombies_count", g_iFightZombies);
	PulseStats_PushJsonEvent("boss_dead", dead);
}

/**
 * One boss_fight_end per player who hit the boss, in BossHP's own order of its top hitters: that order IS the
 * rank, and `hits` is what it counted for them. BossHP can be absent and the natives are optional, so they are
 * only called once they are actually there - which is also why this does not need BossHud any more.
 */
void PushTopHitters(CBoss boss, const char[] name)
{
	if (GetFeatureStatus(FeatureType_Native, "BossHP_GetBossTopHits") != FeatureStatus_Available)
		return;

	int max = MaxClients + 1;
	int[] clients = new int[max];
	int hitters = BossHP_GetBossTopHits(boss.iEntity, max, clients);
	for (int i = 0; i < hitters && i < max; i++)
	{
		int client = clients[i];
		if (client < 1 || client > MaxClients || !IsClientInGame(client))
			continue;

		JSON_Object fight = new JSON_Object();
		if (!PulseStats_SetClient(fight, "attacker", client))
		{
			json_cleanup_and_delete(fight);
			continue;
		}
		fight.SetString("boss", name);
		fight.SetString("map", g_sMap);
		fight.SetInt("humans_count", g_iFightHumans);
		fight.SetInt("zombies_count", g_iFightZombies);
		fight.SetInt("rank", i + 1);
		fight.SetInt("hits", BossHP_GetBossHitsByClient(boss.iEntity, client));
		PulseStats_PushJsonEvent("boss_fight_end", fight);
	}
}

/** The humans failed: the round ended with the zombies winning while the boss was still standing. */
void PushBossWin()
{
	JSON_Object win = new JSON_Object();
	win.SetString("boss", g_sBossName);
	win.SetString("map", g_sMap);
	win.SetString("team", "zombies");
	win.SetInt("humans_count", g_iFightHumans);
	win.SetInt("zombies_count", g_iFightZombies);
	PulseStats_PushJsonEvent("boss_win", win);
}

void EndFight()
{
	g_bFightActive = false;
	g_sBossName[0] = '\0';
	g_iFightHumans = 0;
	g_iFightZombies = 0;
}

// --------------------------------------------------------------------------------------------------
// What the boss does to the humans
// --------------------------------------------------------------------------------------------------
/**
 * A boss hurts through the triggers of its own map - a trigger_hurt brush, a laser, a point_hurt - and none of
 * those is an entity BossHP owns, so "the boss damaged me" cannot be read off an inflictor in the general
 * case. What it can be read off is the fight: while one is on, damage a human takes from something that is not
 * another player is the boss's (fall and drowning damage excluded, which is the human's own doing).
 * sm_pulsestats_ze_boss_own_entities 1 is the strict reading for a map whose boss does hurt through its own
 * entities, and counts nothing else.
 */
public Action OnClientTakeDamage(int victim, int &attacker, int &inflictor, float &damage, int &damagetype)
{
	if (!g_bFightActive || victim < 1 || victim > MaxClients || !IsClientInGame(victim))
		return Plugin_Continue;
	if (attacker >= 1 && attacker <= MaxClients)                       // a player hurt them, not the boss
		return Plugin_Continue;
	if (damagetype & (DMG_FALL | DMG_DROWN))
		return Plugin_Continue;
	if (!ZR_IsClientHuman(victim))                                     // a zombie in a boss's way is not news
		return Plugin_Continue;
	if (g_cvBossOwnEntitiesOnly.BoolValue && !IsBossEntity(inflictor) && !IsBossEntity(attacker))
		return Plugin_Continue;

	int dealt = RoundToNearest(damage);
	if (dealt <= 0)
		return Plugin_Continue;

	g_iHurtDamage[victim] += dealt;
	g_iHurtHits[victim]++;
	g_fLastHurtAt[victim] = GetGameTime();
	return Plugin_Continue;
}

bool IsBossEntity(int entity)
{
	if (entity <= 0 || !IsValidEntity(entity)
		|| GetFeatureStatus(FeatureType_Native, "BossHP_IsBossEnt") != FeatureStatus_Available)
		return false;
	return BossHP_IsBossEnt(entity);
}

/** The boss killed them: the damage that did it goes first, so the pack's rules see it before the kill. */
void PushBossKill(int client)
{
	FlushBossHurt(client);

	JSON_Object kill = new JSON_Object();
	if (!PulseStats_SetClient(kill, "victim", client))
	{
		json_cleanup_and_delete(kill);
		return;
	}
	kill.SetString("boss", g_sBossName);
	kill.SetString("map", g_sMap);
	kill.SetString("team", "humans");
	PulseStats_PushJsonEvent("boss_kill", kill);
}

// --------------------------------------------------------------------------------------------------
// The batches
// --------------------------------------------------------------------------------------------------
/** Send what is pending: for every client (0), or for one of them. */
void FlushBoss(int client = 0)
{
	if (client > 0)
	{
		FlushBossDamage(client);
		FlushBossHurt(client);
		return;
	}
	for (int i = 1; i <= MaxClients; i++)
	{
		FlushBossDamage(i);
		FlushBossHurt(i);
	}
}

void FlushBossDamage(int client)
{
	if (g_iBossHits[client] <= 0)
		return;

	int damage = g_iBossDamage[client];
	int hits = g_iBossHits[client];
	g_iBossDamage[client] = 0;
	g_iBossHits[client] = 0;

	JSON_Object hit = new JSON_Object();
	if (!PulseStats_SetClient(hit, "attacker", client))
	{
		json_cleanup_and_delete(hit);
		return;
	}
	hit.SetString("boss", g_sBossName);
	hit.SetString("map", g_sMap);
	hit.SetString("team", "humans");
	hit.SetInt("damage", damage);
	hit.SetInt("hits", hits);
	PulseStats_PushJsonEvent("boss_damage", hit);
}

void FlushBossHurt(int client)
{
	if (g_iHurtHits[client] <= 0)
		return;

	int damage = g_iHurtDamage[client];
	int hits = g_iHurtHits[client];
	g_iHurtDamage[client] = 0;
	g_iHurtHits[client] = 0;

	JSON_Object hurt = new JSON_Object();
	if (!PulseStats_SetClient(hurt, "victim", client))
	{
		json_cleanup_and_delete(hurt);
		return;
	}
	hurt.SetString("boss", g_sBossName);
	hurt.SetString("map", g_sMap);
	hurt.SetString("team", "humans");
	hurt.SetInt("damage", damage);
	hurt.SetInt("hits", hits);
	PulseStats_PushJsonEvent("boss_hurt", hurt);
}

public Action Timer_FlushBoss(Handle timer)
{
	FlushBoss();
	// re-read every time: a changed sm_pulsestats_ze_boss_interval takes effect on the next flush
	CreateTimer(g_cvBossInterval.FloatValue, Timer_FlushBoss);
	return Plugin_Stop;
}

// --------------------------------------------------------------------------------------------------
// The round
// --------------------------------------------------------------------------------------------------
public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	FlushBoss();                 // what was hit after round_end is not the next round's
	EndFight();
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iRoundDamage[client] = 0;
		g_iRoundKills[client] = 0;
		g_iRoundInfections[client] = 0;
		g_fLastHurtAt[client] = 0.0;
	}
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	// the round's damage belongs to the round period pulsestats_zombie's round_end closes
	FlushBoss();
	char winner[16];
	GetWinnerName(event.GetInt("winner"), winner, sizeof(winner));
	if (g_bFightActive && StrEqual(winner, "zombies"))
		PushBossWin();
	EndFight();

	PushTopDefenders();
	PushTopInfectors();
}

/** Human -> zombie damage, for the defenders' podium only: pulsestats_zombie is what counts it as a stat. */
public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	int victim = GetClientOfUserId(event.GetInt("userid"));
	if (attacker < 1 || attacker > MaxClients || victim < 1 || victim > MaxClients || attacker == victim)
		return;
	if (!ZR_IsClientHuman(attacker) || !ZR_IsClientZombie(victim))
		return;

	g_iRoundDamage[attacker] += event.GetInt("dmg_health");
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || victim > MaxClients)
		return;

	if (attacker > 0 && attacker <= MaxClients && attacker != victim && ZR_IsClientHuman(attacker))
		g_iRoundKills[attacker]++;

	// the boss's kill: it damaged them a moment ago and nobody else finished them off
	if (g_bFightActive && (attacker < 1 || attacker > MaxClients || attacker == victim)
		&& g_fLastHurtAt[victim] > 0.0
		&& (GetGameTime() - g_fLastHurtAt[victim]) <= g_cvBossKillWindow.FloatValue)
		PushBossKill(victim);
	g_fLastHurtAt[victim] = 0.0;
}

public void ZR_OnClientInfected(int client, int attacker, bool motherInfect, bool respawnOverride, bool respawn)
{
	if (!motherInfect && attacker >= 1 && attacker <= MaxClients && attacker != client)
		g_iRoundInfections[attacker]++;
	// they are a zombie now: what the boss did to them while they were human goes before the infection does
	FlushBossHurt(client);
	g_fLastHurtAt[client] = 0.0;
}

// --------------------------------------------------------------------------------------------------
// The round's podiums
// --------------------------------------------------------------------------------------------------
/**
 * One round_top_defender per player on the podium, best first.
 *
 * TopDefenders is asked for the ranks when it is loaded, so the podium that gets the points is the podium the
 * players were shown on their screen - it has its own idea of what a defender is (damage or kills, its
 * sm_topdefenders_display_type) and the two disagreeing would be the server rewarding one player and
 * announcing another. Without it, the damage and kills counted here decide.
 */
void PushTopDefenders()
{
	int top = g_cvTopCount.IntValue;
	if (top > MaxClients)
		top = MaxClients;
	if (top <= 0)
		return;

	int[] ranked = new int[MaxClients + 1];
	int count = TopDefenderRanks(ranked, top);
	for (int rank = 1; rank <= count; rank++)
	{
		int client = ranked[rank];
		if (client < 1 || client > MaxClients || !IsClientInGame(client))
			continue;

		JSON_Object defender = new JSON_Object();
		if (!PulseStats_SetClient(defender, "player", client))
		{
			json_cleanup_and_delete(defender);
			continue;
		}
		defender.SetString("team", "humans");
		defender.SetString("map", g_sMap);
		defender.SetInt("rank", rank);
		defender.SetInt("damage", g_iRoundDamage[client]);
		defender.SetInt("kills", g_iRoundKills[client]);
		PulseStats_PushJsonEvent("round_top_defender", defender);
	}
}

void PushTopInfectors()
{
	int top = g_cvTopCount.IntValue;
	if (top > MaxClients)
		top = MaxClients;
	if (top <= 0)
		return;

	int[] ranked = new int[MaxClients + 1];
	int count = TopInfectorRanks(ranked, top);
	for (int rank = 1; rank <= count; rank++)
	{
		int client = ranked[rank];
		if (client < 1 || client > MaxClients || !IsClientInGame(client))
			continue;

		JSON_Object infector = new JSON_Object();
		if (!PulseStats_SetClient(infector, "player", client))
		{
			json_cleanup_and_delete(infector);
			continue;
		}
		infector.SetString("team", "zombies");
		infector.SetString("map", g_sMap);
		infector.SetInt("rank", rank);
		infector.SetInt("infections", g_iRoundInfections[client]);
		PulseStats_PushJsonEvent("round_top_infector", infector);
	}
}

/** ranked[rank] = the client of that rank (1-based), and how many ranks were filled. */
int TopDefenderRanks(int[] ranked, int top)
{
	if (GetFeatureStatus(FeatureType_Native, "TopDefenders_GetClientRank") == FeatureStatus_Available)
		return RanksFromPlugin(ranked, top, true);
	return RanksFromCounters(ranked, top, g_iRoundDamage, g_iRoundKills);
}

int TopInfectorRanks(int[] ranked, int top)
{
	if (GetFeatureStatus(FeatureType_Native, "TopInfectors_GetClientRank") == FeatureStatus_Available)
		return RanksFromPlugin(ranked, top, false);
	return RanksFromCounters(ranked, top, g_iRoundInfections, g_iRoundInfections);
}

int RanksFromPlugin(int[] ranked, int top, bool defenders)
{
	int filled = 0;
	for (int rank = 1; rank <= top; rank++)
		ranked[rank] = 0;

	for (int client = 1; client <= MaxClients; client++)
	{
		if (!IsClientInGame(client))
			continue;
		int rank = defenders ? TopDefenders_GetClientRank(client) : TopInfectors_GetClientRank(client);
		if (rank < 1 || rank > top)
			continue;
		ranked[rank] = client;
		if (rank > filled)
			filled = rank;
	}
	return filled;
}

/**
 * This plugin's own podium: `first` decides it and `second` breaks a tie. A selection sort over the clients,
 * which is a handful of comparisons for the three names a podium holds.
 */
int RanksFromCounters(int[] ranked, int top, const int[] first, const int[] second)
{
	bool[] taken = new bool[MaxClients + 1];
	int filled = 0;
	for (int rank = 1; rank <= top; rank++)
	{
		int best = 0;
		for (int client = 1; client <= MaxClients; client++)
		{
			if (taken[client] || !IsClientInGame(client) || first[client] <= 0)
				continue;
			if (best == 0 || first[client] > first[best]
				|| (first[client] == first[best] && second[client] > second[best]))
				best = client;
		}
		if (best == 0)
			break;
		taken[best] = true;
		ranked[rank] = best;
		filled = rank;
	}
	return filled;
}

// --------------------------------------------------------------------------------------------------
// Helpers
// --------------------------------------------------------------------------------------------------
void GetWinnerName(int team, char[] buffer, int maxlen)
{
	switch (team)
	{
		case TEAM_HUMANS:  strcopy(buffer, maxlen, "humans");
		case TEAM_ZOMBIES: strcopy(buffer, maxlen, "zombies");
		default:           strcopy(buffer, maxlen, "none");
	}
}

void GetTeamsCount(int &humans, int &zombies)
{
	humans = 0;
	zombies = 0;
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

/** "<map>_<the boss's name in its config>": one entity per boss of a map, not one per map. */
void GetBossName(CBoss boss, char[] buffer, int maxlen)
{
	char name[64];
	boss.dConfig.GetName(name, sizeof(name));
	if (!name[0])
	{
		buffer[0] = '\0';
		return;
	}
	FormatEx(buffer, maxlen, "%s_%s", g_sMap, name);
}
