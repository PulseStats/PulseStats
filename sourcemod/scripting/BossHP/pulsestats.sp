// PulseStats: the boss fight, as events for the daemon. The only file of this fork that is not upstream's
// (sourcemod/scripting/FORKS.md). Everything it needs is inside the plugin - the hits table, the boss's
// config, its health - which is why the fork exists instead of a plugin listening to the forwards.
//
//   boss_start    a fight began: the boss, the map, how full the server was, the health it started with.
//                 Sent on the boss's FIRST READ HEALTH and not when it is initialized, which is a frame or
//                 more earlier and before `iBaseHealth` exists (BossHP/boss.sp reads it in Boss_Process):
//                 pushed at initialization it carried max_health 0 for every fight, and it counted a fight
//                 for a misconfigured boss the plugin drops a moment later (#241)
//   boss_damage   what a human dealt, added up PER BOSS AND PER PLAYER and sent every
//                 sm_bosshp_pulsestats_interval seconds, with `hits`: it hangs off Hits_Add(), the one place
//                 every hit on a boss goes through, so a counter boss gives 1 per hit and a breakable one
//                 the health it actually lost
//   boss_hurt     what the boss dealt to a human, added up per victim the same way
//   boss_kill     that damage killed them: the boss's own kill
//   boss_dead     it was defeated, then one boss_fight_end per hitter in the fork's own ranking, with `rank`
//   boss_win      the round ended with the zombies while the fight was still on: it wiped the humans
//
// What any of it is WORTH is the game pack's (games/css_ze.json), not this plugin's: the humans are rewarded
// for a kill by the humans team's `rewarded_players` loop and the boss takes points for every human it kills.
//
// MinPlayers (#254): the damage a fight is made of is points, and while the daemon counts nothing (fewer than
// `MinPlayers` on the server) none of it is added up or sent - PS_Points() is that test. `boss_start` and
// `boss_dead` are not points: a fight on a quiet server happened, it had that much health and it was won or
// lost, so games/css_ze.json marks both `ignore_min_players` and the daemon counts them whatever the count is.
//
// PulseStats is optional at every level: without pulsestats_core loaded, PS_Ready() is false and this file
// does nothing at all - the plugin is BossHP first. It does not implement PulseStats_OnNotify either: the
// core fires that in every plugin that has it, and pulsestats_zombie is the one that shows the messages.

#define PS_TEAM_ZOMBIES   2
#define PS_TEAM_HUMANS    3
// "<map>_<boss>", and it has to survive the trip: the daemon stores an entity's target_name in a
// VARCHAR(128) and refuses a longer one outright (pulsestats/utils/common.py, MAX_TARGET_NAME)
#define PS_BOSS_NAME      128

ConVar g_cvPsEnable;
ConVar g_cvPsInterval;
ConVar g_cvPsKillWindow;
ConVar g_cvPsOwnEntities;

char g_sPsMap[PLATFORM_MAX_PATH];

// The fight the humans are in. The damage dealt TO a boss is kept on the boss itself, so a map running two
// at once counts both; the damage a boss deals to a human cannot be told apart that way (it arrives through
// the map's own triggers, see PS_OnClientTakeDamage), so it is credited to the fight that started last.
bool g_bPsFight;
char g_sPsBoss[PS_BOSS_NAME];
int g_iPsFightHumans;
int g_iPsFightZombies;
// whether boss_start went out for the fight that started last. A boss whose health is never read is not a
// fight that happened, so the events that close one (boss_win) wait for this rather than for g_bPsFight.
bool g_bPsStarted;

int g_iPsTaken[MAXPLAYERS + 1];
int g_iPsTakenHits[MAXPLAYERS + 1];
float g_fPsTakenAt[MAXPLAYERS + 1];

void PS_OnPluginStart()
{
	g_cvPsEnable = CreateConVar("sm_bosshp_pulsestats", "1",
		"Send the boss fights to PulseStats (0 = off; nothing is sent either way without pulsestats_core).",
		_, true, 0.0, true, 1.0);
	g_cvPsInterval = CreateConVar("sm_bosshp_pulsestats_interval", "2.0",
		"Seconds the damage of a fight is added up per player before it is sent as one boss_damage / boss_hurt.",
		_, true, 0.5, true, 30.0);
	g_cvPsKillWindow = CreateConVar("sm_bosshp_pulsestats_kill_window", "1.0",
		"Seconds after the boss damaged a human during which their death counts as the boss's kill.",
		_, true, 0.0, true, 10.0);
	g_cvPsOwnEntities = CreateConVar("sm_bosshp_pulsestats_own_entities", "0",
		"1: only count damage to a human whose inflictor is an entity this plugin owns. 0: any damage a human takes from something that is not a player while a fight is on (a boss hurts through its map's triggers, which it does not own).",
		_, true, 0.0, true, 1.0);

	// round_end is not hooked here: the plugin's own handler frees the bosses, and the damage still pending
	// on them has to go first, so the call is at the top of that handler instead (BossHP.sp)
	HookEvent("player_death", PS_Event_PlayerDeath, EventHookMode_Post);
	CreateTimer(g_cvPsInterval.FloatValue, PS_Timer_Flush);

	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client))
			PS_OnClientPutInServer(client);
	}
}

/** True while there is a core to take the events. It queues them itself while the daemon is unreachable. */
bool PS_Ready()
{
	return g_cvPsEnable.BoolValue
		&& GetFeatureStatus(FeatureType_Native, "PulseStats_PushEvent") == FeatureStatus_Available;
}

/**
 * True while an event worth POINTS is worth sending: the daemon is counting stats (#254).
 *
 * `boss_start` and `boss_dead` do not go through this - they are the fight's own record, and the daemon counts
 * them below MinPlayers because their event type says so. Everything per player does: the damage dealt, the
 * damage taken, the kill, the per-hitter ranking of a dead boss.
 */
bool PS_Points(const char[] name)
{
	if (!PS_Ready())
		return false;
	if (GetFeatureStatus(FeatureType_Native, "PulseStats_AreStatsCounted") != FeatureStatus_Available)
		return true;                           // an older core: nothing to ask, everything is sent as before
	return PulseStats_ShouldPushPoints(name);
}

void PS_OnMapStart()
{
	GetCurrentMap(g_sPsMap, sizeof(g_sPsMap));
	PS_EndFight();
}

void PS_OnMapEnd()
{
	// the map's boss damage belongs to the map period pulsestats_zombie's map_end closes
	PS_Flush();
	PS_EndFight();
}

void PS_OnClientPutInServer(int client)
{
	SDKHook(client, SDKHook_OnTakeDamage, PS_OnClientTakeDamage);
}

void PS_OnClientDisconnect(int client)
{
	// what they dealt and took goes before the core closes their session
	PS_Flush(client);
	g_fPsTakenAt[client] = 0.0;
}

void PS_OnRoundStart()
{
	PS_Flush();                  // what was hit after round_end is not the next round's
	PS_EndFight();
}

// --------------------------------------------------------------------------------------------------
// The fight
// --------------------------------------------------------------------------------------------------
/**
 * A boss's entities were found: the humans are in a fight with it.
 *
 * It does NOT push boss_start - PS_PushStart does, on the first health the plugin reads off the boss. What
 * happens here is only what the fight IS: who is in it, and which boss the damage a human takes belongs to.
 */
void PS_OnBossInitialized(CBoss Boss)
{
	char sName[PS_BOSS_NAME];
	if (!PS_BossName(Boss, sName, sizeof(sName)))
		return;

	strcopy(g_sPsBoss, sizeof(g_sPsBoss), sName);
	PS_CountTeams(g_iPsFightHumans, g_iPsFightZombies);
	g_bPsFight = true;
	g_bPsStarted = false;
}

/**
 * The boss was processed: its health is known now, which is the moment the fight is worth an event (#241).
 *
 * Called from the plugin's own per-frame processing (BossHP/boss.sp), right where it raises `iBaseHealth`,
 * and it is cheap on purpose - a boss is processed every frame, so for the rest of the fight this reads one
 * flag off the boss and returns.
 */
void PS_OnBossProcessed(CBoss Boss)
{
	if (Boss.GetBool("bPsStarted", false) || Boss.iBaseHealth <= 0)
		return;

	char sName[PS_BOSS_NAME];
	if (PS_BossName(Boss, sName, sizeof(sName)))
		PS_PushStart(Boss, sName);
}

/**
 * boss_start, once per boss and never twice.
 *
 * Every other event of a fight goes through here first, so the daemon cannot be told that a boss took damage,
 * died or wiped the humans before it was told that the fight began - which is also what keeps a fight counted
 * when a boss is beaten in the same frame its health first appeared.
 */
void PS_PushStart(CBoss Boss, const char[] sName)
{
	if (Boss.GetBool("bPsStarted", false))
		return;

	Boss.SetBool("bPsStarted", true);
	if (StrEqual(sName, g_sPsBoss))
		g_bPsStarted = true;
	if (!PS_Ready())
		return;

	JSON_Object start = new JSON_Object();
	start.SetString("boss", sName);
	start.SetString("map", g_sPsMap);
	// how full the server was when it started: games/css_ze.json declares both as required, and a stat about
	// a boss fight is meaningless without knowing how many people were in it
	start.SetInt("humans_count", g_iPsFightHumans);
	start.SetInt("zombies_count", g_iPsFightZombies);
	// the health it really started with. iBaseHealth is 0 until the boss has been processed once, which is
	// what this event now waits for: "a fight against a boss with 0 health" was every fight ever stored
	start.SetInt("max_health", Boss.iBaseHealth);
	PulseStats_PushJsonEvent("boss_start", start);
}

/**
 * One hit on a boss, from Hits_Add(): the one place every hit goes through, whatever reported it - an entity
 * output, a hurttrigger, the health of a breakable boss. `iAmount` is what the hits table counts, so the
 * damage of a breakable boss and 1 per hit of a counter one, which is why `hits` travels beside it.
 *
 * It is added to the boss rather than sent: a human emptying a P90 into a boss is sixty health changes a
 * second, and one event per change would be sixty events, sixty rows and sixty passes of every rule.
 */
void PS_OnBossHit(CBoss Boss, int client, int iAmount)
{
	if (client < 1 || client > MaxClients || iAmount <= 0)
		return;

	// shooting a boss from one chokepoint changes neither a button nor an angle, so the core's input check
	// calls that AFK: hitting the boss is what says otherwise
	if (GetFeatureStatus(FeatureType_Native, "PulseStats_MarkClientActive") == FeatureStatus_Available)
		PulseStats_MarkPlaying(client);

	// nothing is being counted (#254): not even added up, or the first flush after the minimum is reached
	// would carry damage dealt before it
	if (!PS_Points("boss_damage"))
		return;

	int iDamage[MAXPLAYERS + 1];
	int iHits[MAXPLAYERS + 1];
	PS_GetPending(Boss, iDamage, iHits);
	iDamage[client] += iAmount;
	iHits[client]++;
	PS_SetPending(Boss, iDamage, iHits);
}

void PS_OnBossDead(CBoss Boss)
{
	char sName[PS_BOSS_NAME];
	if (!PS_BossName(Boss, sName, sizeof(sName)))
		return;

	// a boss beaten before it was ever processed - a one-hit counter boss, one killed by its map's own
	// trigger the frame it appeared - still fought: the fight is opened here rather than lost (#241)
	PS_PushStart(Boss, sName);

	// the fight's damage belongs to the fight, so it goes before the kill the pack rewards
	PS_FlushBoss(Boss, sName);

	if (PS_Ready())
	{
		JSON_Object dead = new JSON_Object();
		dead.SetString("boss", sName);
		dead.SetString("map", g_sPsMap);
		// the humans are the side that killed it: the pack's reward for everybody on it hangs off this role
		dead.SetString("team", "humans");
		dead.SetInt("humans_count", g_iPsFightHumans);
		dead.SetInt("zombies_count", g_iPsFightZombies);
		PulseStats_PushJsonEvent("boss_dead", dead);

		PS_PushFightEnd(Boss, sName);
	}

	if (StrEqual(sName, g_sPsBoss))
		PS_EndFight();
}

/** One boss_fight_end per hitter, in the plugin's own ranking: that order IS the rank it is given. */
void PS_PushFightEnd(CBoss Boss, const char[] sName)
{
	if (!PS_Points("boss_fight_end"))          // #254: a podium of hitters is points
		return;

	int iHits[MAXPLAYERS + 1];
	Hits_Get(Boss, iHits);

	int aClients[MAXPLAYERS];
	int iCount = Hits_GetRanking(iHits, aClients);
	for (int i = 0; i < iCount; i++)
	{
		int client = aClients[i];
		if (!IsValidClient(client, g_cvIgnoreBots.BoolValue))
			continue;

		JSON_Object fight = new JSON_Object();
		if (!PulseStats_SetClient(fight, "attacker", client))
		{
			json_cleanup_and_delete(fight);
			continue;
		}
		fight.SetString("boss", sName);
		fight.SetString("map", g_sPsMap);
		fight.SetInt("humans_count", g_iPsFightHumans);
		fight.SetInt("zombies_count", g_iPsFightZombies);
		fight.SetInt("rank", i + 1);
		fight.SetInt("hits", iHits[client]);
		PulseStats_PushJsonEvent("boss_fight_end", fight);
	}
}

/**
 * The humans failed: the round ended with the zombies winning while the boss was still standing.
 *
 * Called from the plugin's own round_end handler rather than from a hook of its own, because that handler
 * resets the bosses - and the damage of the round's last seconds is still pending on them.
 */
void PS_OnRoundEnd(Event event)
{
	// the round's damage belongs to the round period pulsestats_zombie's round_end closes
	PS_Flush();
	// g_bPsStarted as well as g_bPsFight: a boss whose health was never read never became a fight, and
	// the zombies cannot have won one the daemon was never told about
	if (g_bPsFight && g_bPsStarted && event.GetInt("winner") == PS_TEAM_ZOMBIES && PS_Ready())
	{
		JSON_Object win = new JSON_Object();
		win.SetString("boss", g_sPsBoss);
		win.SetString("map", g_sPsMap);
		win.SetString("team", "zombies");
		win.SetInt("humans_count", g_iPsFightHumans);
		win.SetInt("zombies_count", g_iPsFightZombies);
		PulseStats_PushJsonEvent("boss_win", win);
	}
	PS_EndFight();
}

void PS_EndFight()
{
	g_bPsFight = false;
	g_bPsStarted = false;
	g_sPsBoss[0] = '\0';
	g_iPsFightHumans = 0;
	g_iPsFightZombies = 0;
}

// --------------------------------------------------------------------------------------------------
// What the boss does to the humans
// --------------------------------------------------------------------------------------------------
/**
 * A boss hurts the humans with a trigger_hurt brush, a laser or a point_hurt of its own map, and none of
 * those is an entity this plugin owns: "the boss hurt me" cannot be read off an inflictor in the general
 * case, inside the plugin any more than outside it. What it can be read off is the fight - while one is on,
 * damage a human takes from something that is not another player is the boss's, their own fall and drowning
 * excluded. sm_bosshp_pulsestats_own_entities 1 is the strict reading for a map whose boss does hurt through
 * its own entities, and counts nothing else.
 */
public Action PS_OnClientTakeDamage(int victim, int &attacker, int &inflictor, float &damage, int &damagetype)
{
	if (!g_bPsFight || victim < 1 || victim > MaxClients || !IsClientInGame(victim))
		return Plugin_Continue;
	if (attacker >= 1 && attacker <= MaxClients)                      // a player hurt them, not the boss
		return Plugin_Continue;
	if (damagetype & (DMG_FALL | DMG_DROWN))
		return Plugin_Continue;
	if (GetClientTeam(victim) != PS_TEAM_HUMANS)                      // a zombie in a boss's way is not news
		return Plugin_Continue;
	if (g_cvPsOwnEntities.BoolValue && !PS_IsBossEntity(inflictor) && !PS_IsBossEntity(attacker))
		return Plugin_Continue;

	int iDealt = RoundToNearest(damage);
	if (iDealt <= 0)
		return Plugin_Continue;

	g_iPsTaken[victim] += iDealt;
	g_iPsTakenHits[victim]++;
	g_fPsTakenAt[victim] = GetGameTime();
	return Plugin_Continue;
}

bool PS_IsBossEntity(int entity)
{
	CBoss Boss;
	return entity > 0 && IsValidEntity(entity) && IsBossEntity(entity, Boss);
}

void PS_Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || victim > MaxClients)
		return;

	// the boss's kill: it damaged them a moment ago and nobody else finished them off
	if (g_bPsFight && (attacker < 1 || attacker > MaxClients || attacker == victim)
		&& g_fPsTakenAt[victim] > 0.0
		&& (GetGameTime() - g_fPsTakenAt[victim]) <= g_cvPsKillWindow.FloatValue)
	{
		PS_FlushTaken(victim);                 // the damage that did it goes before the kill
		if (PS_Points("boss_kill"))            // #254
		{
			JSON_Object kill = new JSON_Object();
			if (PulseStats_SetClient(kill, "victim", victim))
			{
				kill.SetString("boss", g_sPsBoss);
				kill.SetString("map", g_sPsMap);
				kill.SetString("team", "humans");
				PulseStats_PushJsonEvent("boss_kill", kill);
			}
			else
			{
				json_cleanup_and_delete(kill);
			}
		}
	}
	g_fPsTakenAt[victim] = 0.0;
}

// --------------------------------------------------------------------------------------------------
// The batches
// --------------------------------------------------------------------------------------------------
void PS_GetPending(CBoss Boss, int iDamage[MAXPLAYERS + 1], int iHits[MAXPLAYERS + 1])
{
	if (!Boss.GetArray("aPsDamage", iDamage, sizeof(iDamage)))
	{
		for (int i = 0; i < sizeof(iDamage); i++)
			iDamage[i] = 0;
	}
	if (!Boss.GetArray("aPsHits", iHits, sizeof(iHits)))
	{
		for (int i = 0; i < sizeof(iHits); i++)
			iHits[i] = 0;
	}
}

void PS_SetPending(CBoss Boss, const int iDamage[MAXPLAYERS + 1], const int iHits[MAXPLAYERS + 1])
{
	Boss.SetArray("aPsDamage", iDamage, sizeof(iDamage));
	Boss.SetArray("aPsHits", iHits, sizeof(iHits));
}

/** Send what is pending: for every client (0), or for one of them. */
void PS_Flush(int client = 0)
{
	if (g_aBoss)
	{
		for (int i = 0; i < g_aBoss.Length; i++)
		{
			CBoss Boss = g_aBoss.Get(i);
			char sName[PS_BOSS_NAME];
			if (PS_BossName(Boss, sName, sizeof(sName)))
				PS_FlushBoss(Boss, sName, client);
		}
	}

	if (client > 0)
	{
		PS_FlushTaken(client);
		return;
	}
	for (int i = 1; i <= MaxClients; i++)
		PS_FlushTaken(i);
}

void PS_FlushBoss(CBoss Boss, const char[] sName, int client = 0)
{
	int iDamage[MAXPLAYERS + 1];
	int iHits[MAXPLAYERS + 1];
	PS_GetPending(Boss, iDamage, iHits);

	bool bChanged = false;
	for (int i = 1; i <= MaxClients; i++)
	{
		if (iHits[i] <= 0 || (client > 0 && i != client))
			continue;

		if (PS_Ready())
		{
			// somebody hit it, so it is a fight whatever its health reads as: the start goes first, because a
			// boss_damage for a boss the daemon has no fight for is damage nothing began
			PS_PushStart(Boss, sName);
			PS_PushBossDamage(sName, i, iDamage[i], iHits[i]);
		}
		iDamage[i] = 0;
		iHits[i] = 0;
		bChanged = true;
	}
	if (bChanged)
		PS_SetPending(Boss, iDamage, iHits);
}

void PS_PushBossDamage(const char[] sName, int client, int iDamage, int iHits)
{
	JSON_Object hit = new JSON_Object();
	if (!PulseStats_SetClient(hit, "attacker", client))
	{
		json_cleanup_and_delete(hit);
		return;
	}
	hit.SetString("boss", sName);
	hit.SetString("map", g_sPsMap);
	hit.SetString("team", "humans");
	hit.SetInt("damage", iDamage);
	hit.SetInt("hits", iHits);
	PulseStats_PushJsonEvent("boss_damage", hit);     // what was added up: PS_OnBossHit had the say (#254)
}

void PS_FlushTaken(int client)
{
	if (g_iPsTakenHits[client] <= 0)
		return;

	int iDamage = g_iPsTaken[client];
	int iHits = g_iPsTakenHits[client];
	g_iPsTaken[client] = 0;
	g_iPsTakenHits[client] = 0;
	if (!PS_Points("boss_hurt"))                      // #254
		return;

	JSON_Object hurt = new JSON_Object();
	if (!PulseStats_SetClient(hurt, "victim", client))
	{
		json_cleanup_and_delete(hurt);
		return;
	}
	hurt.SetString("boss", g_sPsBoss);
	hurt.SetString("map", g_sPsMap);
	hurt.SetString("team", "humans");
	hurt.SetInt("damage", iDamage);
	hurt.SetInt("hits", iHits);
	PulseStats_PushJsonEvent("boss_hurt", hurt);
}

public Action PS_Timer_Flush(Handle timer)
{
	PS_Flush();
	// re-read every time: a changed sm_bosshp_pulsestats_interval takes effect on the next flush
	CreateTimer(g_cvPsInterval.FloatValue, PS_Timer_Flush);
	return Plugin_Stop;
}

// --------------------------------------------------------------------------------------------------
// Helpers
// --------------------------------------------------------------------------------------------------
/**
 * "<map>_<the boss's name in its config>": one entity per boss of a map, not one per map.
 *
 * `GetName` is CHECKED here, and that is the repair this file was waiting for (#241). SourcePawn does not
 * clear a local array, so a config that carries no name left the buffer holding whatever the last call left
 * on the stack: unterminated, and not even text. That went into the JSON of boss_start, where it either took
 * the plugin down on the read looking for a terminator - inside the boss's initialization, in the frame the
 * fight began, which is exactly when a server was seen to go - or reached the daemon as a target_name nothing
 * can resolve. Either way the fight was never counted.
 *
 * The map is the name a person uses for it: `GetCurrentMap` on a workshop server answers
 * "workshop/3070321923/ze_fapescape_rote_v1_3", and that plus a boss name is past the 128 characters the
 * daemon accepts for a target_name (PS_BOSS_NAME), so every fight on a workshop map was refused on arrival.
 * A map served the usual way has no directory in its name and comes out of this untouched, so the bosses
 * already in the database keep theirs.
 */
bool PS_BossName(CBoss Boss, char[] buffer, int maxlen)
{
	buffer[0] = '\0';

	char sName[64];
	sName[0] = '\0';
	if (!Boss.dConfig.GetName(sName, sizeof(sName)) || !sName[0] || !g_sPsMap[0])
		return false;

	char sMap[PLATFORM_MAX_PATH];
	if (!GetMapDisplayName(g_sPsMap, sMap, sizeof(sMap)) || !sMap[0])
		strcopy(sMap, sizeof(sMap), g_sPsMap);

	FormatEx(buffer, maxlen, "%s_%s", sMap, sName);
	return buffer[0] != '\0';
}

void PS_CountTeams(int &humans, int &zombies)
{
	humans = 0;
	zombies = 0;
	for (int client = 1; client <= MaxClients; client++)
	{
		if (!IsClientInGame(client) || !IsPlayerAlive(client))
			continue;

		if (GetClientTeam(client) == PS_TEAM_HUMANS)
			humans++;
		else if (GetClientTeam(client) == PS_TEAM_ZOMBIES)
			zombies++;
	}
}
