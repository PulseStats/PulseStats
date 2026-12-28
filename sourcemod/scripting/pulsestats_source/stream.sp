/**
 * The event stream every Source game shares, as one module: pulsestats_source and every game plugin
 * (pulsestats_tf2, pulsestats_l4d, ...) #include it, and only add what their game has of its own.
 *
 *   player_death   attacker, victim, weapon, headshot: plus the kill streaks, the headshot, the domination and
 *                  the revenge as actions of their own
 *   player_hurt    added up per attacker, victim and hitgroup and sent every sm_pulsestats_hits_interval seconds
 *                  with "hits" (PulseStats_AddHit, pulsestats_game.inc)
 *   weapon_fire    added up per shooter like the hits, "shots" saying how many (where the game has the event)
 *   round_start / round_end   whichever of the game's round events it has (Stream_HookRounds): the winner is a
 *                  team, and a won round is also ONE round_win team reward naming it
 *   map_start / map_end, player_team, team_score / player_score, chat, name changes: as pulsestats_css does
 *
 * Teams are named after the game's own: GetTeamName() in lower case, so "red" / "blue" in TF2, "survivor" /
 * "infected" in Left 4 Dead, "allies" / "axis" in Day of Defeat: Source. 1 is always "spec" and no team "none".
 * A game whose names are not what its pack calls its teams gives its own (PS_GAME_TEAM_NAME below).
 *
 * A plugin that includes it defines PS_GAME_CONFIG (its AutoExecConfig name), and before the #include any of
 * these to add to (or replace) what the module does:
 *   PS_GAME_START          void Game_OnPluginStart()                 hook the game's own events
 *   PS_GAME_MAP_START      void Game_OnMapStart()
 *   PS_GAME_DISCONNECT     void Game_OnClientDisconnect(int client)
 *   PS_GAME_SPAWN          void Game_OnPlayerSpawn(Event event, int client)
 *   PS_GAME_IGNORE_DEATH   bool Game_IgnoreDeath(Event event)        true: not a death at all (TF2's Dead Ringer)
 *   PS_GAME_DEATH          void Game_OnPlayerDeath(Event event, int attacker, int victim)
 *                              after the kill was sent, and only while points are counted (#254)
 *   PS_GAME_ROUND_START    void Game_OnRoundStart()
 *   PS_GAME_ROUND_END      void Game_OnRoundEnd(int winner)          winner is a team index, 0 for none
 *   PS_GAME_ROUND_WINNER   int Game_RoundWinner(Event event, const char[] name, int winner)
 *                              the winner of a round end the stream cannot read (GoldenEye's "teamid", ...)
 *   PS_GAME_TEAM_NAME      bool Game_TeamName(int team, char[] name, int maxlen)    false: the default name
 *   PS_GAME_DEATH_WEAPON   void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
 *   PS_GAME_HEADSHOT       bool Game_IsHeadshot(Event event, int victim)
 *   PS_GAME_HURT_DAMAGE    int Game_HurtDamage(Event event, int victim)
 *   PS_GAME_HURT_ATTACKER  int Game_HurtAttacker(Event event)        the client, for a game that gives no userid
 *   PS_GAME_FIRST_TEAM     the first team that plays, when it is not 2
 *   PS_GAME_FLUSH          void Game_FlushPending(int client)        send what the game plugin adds up itself:
 *                              everything (0), or this client's - with the hits, at the same moments
 *
 * MinPlayers (#254): as in pulsestats_css, what is only points (the kill, the hits, the shots, the actions, the
 * team rewards) is not sent below the minimum, and what carries state (the map, the rounds, the teams, the
 * scoreboard, the chat) always is.
 */

#if defined _pulsestats_source_stream_included
	#endinput
#endif
#define _pulsestats_source_stream_included

#define PS_TEAM_NAME 32
#if !defined PS_GAME_FIRST_TEAM
	#define PS_GAME_FIRST_TEAM 2
#endif

char g_sMap[PLATFORM_MAX_PATH];
int g_iKillStreak[MAXPLAYERS + 1];
// weapon_fire, added up per shooter like the hits (see pulsestats_css)
int g_iShots[MAXPLAYERS + 1];
stock bool g_bHasWeaponFire;              // the game has weapon_fire: one without calls Stream_AddShot itself
char g_sShooterId[MAXPLAYERS + 1][32];
bool g_bHasStartedMap;
bool g_bLateLoad;                         // OnMapStart of a late load is not the start of a map
// the hitgroup of a victim's last bullet (TraceAttack), for the games whose player_hurt / player_death do not
// say where somebody was hit: valid on the tick it was read in only
int g_iHitGroup[MAXPLAYERS + 1];
int g_iHitGroupTick[MAXPLAYERS + 1] = {-1, ...};
// a player's health, for the games whose player_hurt carries what is left and not what was taken
int g_iHealth[MAXPLAYERS + 1];
// 0 = not known (a plugin loaded mid-round), 1 = a round is on, 2 = it ended: a game that fires two of the events
// for one round end (round_end and teamplay_round_win) counts it once
int g_iRoundState;
// when the round being played started (GetGameTime), 0 while none has: round_end sends how long it lasted
// (`duration`, whole seconds) and the pack decides whether that was long enough (MinRoundSeconds)
float g_fRoundStartedAt;

public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	g_bLateLoad = late;
	return APLRes_Success;
}

public void OnPluginStart()
{
	AutoExecConfig(true, PS_GAME_CONFIG);

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	HookEvent("player_spawn", Event_PlayerSpawn);
	// not every game has it: one that does not has no shots, and nothing else changes
	g_bHasWeaponFire = HookEventEx("weapon_fire", Event_WeaponFire);
	Stream_HookRounds();
	PulseStats_HookChat();
	PulseStats_InitHits();
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);

	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client))
			OnClientPutInServer(client);
	}
#if defined PS_GAME_START
	Game_OnPluginStart();
#endif
}

/**
 * The round events of every game the module knows: whichever of them the game has are hooked, the others are
 * not there to be. A game that fires two of them for one round counts it once (g_iRoundState).
 * teamplay_round_stalemate is not one of them: it is the start of a sudden death, and the round still ends with a
 * teamplay_round_win (of no team when nobody wins it).
 */
void Stream_HookRounds()
{
	HookEventEx("round_start", Event_RoundStart);
	HookEventEx("teamplay_round_start", Event_RoundStart);      // Team Fortress 2
	HookEventEx("dod_round_start", Event_RoundStart);           // Day of Defeat: Source
	HookEventEx("round_end", Event_RoundEnd);
	HookEventEx("teamplay_round_win", Event_RoundEnd);
	HookEventEx("dod_round_win", Event_RoundEnd);
	HookEventEx("round_win", Event_RoundEnd);                   // Nuclear Dawn
}

/** A reload loses no hit: what is pending goes to the core's queue (when the core is still there to take it). */
public void OnPluginEnd()
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") == FeatureStatus_Available)
		FlushPending();
}

public void OnClientPutInServer(int client)
{
	SDKHook(client, SDKHook_TraceAttackPost, Stream_OnTraceAttackPost);
	g_iHitGroupTick[client] = -1;
	g_iHealth[client] = 0;
}

public void Stream_OnTraceAttackPost(int victim, int attacker, int inflictor, float damage, int damagetype, int ammotype, int hitbox, int hitgroup)
{
	if (victim < 1 || victim > MaxClients)
		return;
	g_iHitGroup[victim] = hitgroup;
	g_iHitGroupTick[victim] = GetGameTickCount();
}

/** Where the victim was hit on this tick, or -1 when no bullet said so. */
int Stream_LastHitGroup(int victim)
{
	if (victim < 1 || victim > MaxClients || g_iHitGroupTick[victim] != GetGameTickCount())
		return -1;
	return g_iHitGroup[victim];
}

/** A player who leaves: their hits and shots go before the core closes their session. */
public void OnClientDisconnect(int client)
{
	FlushHits(client);
	FlushShots(client);
#if defined PS_GAME_FLUSH
	Game_FlushPending(client);
#endif
	g_iKillStreak[client] = 0;
#if defined PS_GAME_DISCONNECT
	Game_OnClientDisconnect(client);
#endif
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
	// a daemon that just (re)connected mid-map knows nothing about the scoreboard: tell it now
	PushScores();
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	g_iRoundState = 0;
	g_fRoundStartedAt = 0.0;                      // the game clock starts again with the map
	// SourceMod calls OnMapStart for a plugin loaded in the middle of a map too: that is not the start of a map
	if (g_bLateLoad)
	{
		g_bLateLoad = false;
		g_bHasStartedMap = true;
		return;
	}
	PulseStatsEvent data = new PulseStatsEvent("map_start");
	data.SetString("map", g_sMap);
	data.SetBool("is_change", g_bHasStartedMap);
	data.Send();
	g_bHasStartedMap = true;
#if defined PS_GAME_MAP_START
	Game_OnMapStart();
#endif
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

/** Stats started or stopped counting (MinPlayers, #254): no streak goes across that line. */
public void PulseStats_OnCountingChanged(bool counted, int players, int minPlayers)
{
	for (int client = 1; client <= MaxClients; client++)
		g_iKillStreak[client] = 0;
}

/**
 * The ranking was paused or resumed for an event (#753): what was being added up is dropped, not sent, and no streak
 * goes across the line either way (see pulsestats_css).
 */
public void PulseStats_OnRankingPauseChanged(bool paused)
{
	delete PulseStats_TakeHits();
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iKillStreak[client] = 0;
		g_iShots[client] = 0;
	}
#if defined PS_GAME_FLUSH
	// what the game plugin adds up itself only it can empty: sent now, as a part of the pause, it counts nothing
	if (paused)
		Game_FlushPending(0);
#endif
}

public void Event_PlayerSpawn(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1)
		return;

	g_iKillStreak[client] = 0;
	if (IsClientInGame(client))
		g_iHealth[client] = GetClientHealth(client);
#if defined PS_GAME_SPAWN
	Game_OnPlayerSpawn(event, client);
#endif
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
#if defined PS_GAME_IGNORE_DEATH
	// a death the game fakes (a spy's Dead Ringer) is nobody's kill and ends nobody's streak
	if (Game_IgnoreDeath(event))
		return;
#endif
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	int victim = GetClientOfUserId(event.GetInt("userid"));
	// killing somebody is being there, whatever their mouse has been doing: see PulseStats_MarkPlaying
	PulseStats_MarkPlaying(attacker);
	// a death always ends the victim's streak, and killing a teammate ends the killer's
	if (victim > 0)
		g_iKillStreak[victim] = 0;
	bool teamKill = PulseStats_IsTeamKill(attacker, victim, PS_GAME_FIRST_TEAM);
	if (teamKill)
		g_iKillStreak[attacker] = 0;
	// nothing is being counted (#254): a death, the hits behind it and the streaks are points and nothing else.
	// A kill that counted nothing is not part of a streak either (see pulsestats_css): a streak is made of
	// counted kills, and PulseStats_OnCountingChanged starts every streak again.
	if (!PulseStats_ShouldPushPoints("player_death"))
		return;
	// the hits that killed them, before the kill: player_hurt fires before player_death, so they are pending
	if (victim > 0)
		FlushHits(victim);
	// a teammate: a team kill and not a kill - no kill, no headshot, no streak, no domination (PulseStats_IsTeamKill)
	if (teamKill)
	{
		char weapon[64];
#if defined PS_GAME_DEATH_WEAPON
		Game_DeathWeapon(event, weapon, sizeof(weapon));
#else
		event.GetString("weapon", weapon, sizeof(weapon));
#endif
		PulseStats_PushTeamKill(attacker, victim, weapon, g_sMap);
		return;
	}
	bool headshot = Stream_IsHeadshot(event, victim);
	Stream_PushDeath(event, attacker, victim, headshot);

	// a kill the daemon does not count has no headshot and is no part of a streak: a bot's, or one whose victim is
	// not a player at all (Left 4 Dead's common infected and Witch die in player_death too, with userid 0)
	if (attacker > 0 && attacker != victim && PulseStats_IsCountedVictim(victim))
	{
		g_iKillStreak[attacker]++;
		if (headshot)
			Stream_PushAction("headshot", attacker);
		if (event.GetBool("dominated"))
			Stream_PushPlayerAction("domination", attacker, victim);
		if (event.GetBool("revenge"))
			Stream_PushPlayerAction("revenge", attacker, victim);
		if (g_iKillStreak[attacker] >= 2)
		{
			char action[32];
			FormatEx(action, sizeof(action), "kill_streak_%d", g_iKillStreak[attacker] > 12 ? 12 : g_iKillStreak[attacker]);
			Stream_PushAction(action, attacker);
		}
	}
#if defined PS_GAME_DEATH
	Game_OnPlayerDeath(event, attacker, victim);
#endif
}

bool Stream_IsHeadshot(Event event, int victim)
{
#if defined PS_GAME_HEADSHOT
	return Game_IsHeadshot(event, victim);
#else
	// the games that say so, then the ones whose last bullet did (HITGROUP_HEAD)
	return event.GetBool("headshot") || Stream_LastHitGroup(victim) == 1;
#endif
}

bool Stream_PushDeath(Event event, int attacker, int victim, bool headshot)
{
	PulseStatsEvent data = new PulseStatsEvent("player_death");
	if (!data.SetClient("victim", victim))
	{
		data.Cancel();
		return false;
	}
	// an attacker who is a player but not authorized: nothing is sent
	if (attacker > 0 && !data.SetClient("attacker", attacker))
	{
		data.Cancel();
		return false;
	}

	char weapon[64];
#if defined PS_GAME_DEATH_WEAPON
	Game_DeathWeapon(event, weapon, sizeof(weapon));
#else
	event.GetString("weapon", weapon, sizeof(weapon));
#endif
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", headshot);
	data.SetBool("attacker_present", attacker > 0);
	data.SetString("map", g_sMap);
	return data.Send();
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
#if defined PS_GAME_HURT_ATTACKER
	int attacker = Game_HurtAttacker(event);
#else
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
#endif

	// hitting somebody is being there (PulseStats_MarkPlaying), whatever the player count is
	PulseStats_MarkPlaying(attacker);
	int damage = Stream_HurtDamage(event, victim);
	if (victim > 0 && victim <= MaxClients)
		g_iHealth[victim] = event.GetInt("health", g_iHealth[victim]);
	// nothing is being counted (#254): not even added up
	if (!PulseStats_ShouldPushPoints("player_hurt"))
		return;
	int hitgroup = Stream_LastHitGroup(victim);
	if (hitgroup < 0)
		hitgroup = event.GetInt("hitgroup");
	PulseStats_AddHit(attacker, victim, "", hitgroup, damage);
}

/** The health a hit took: what the game's player_hurt says it took, or what it says is left subtracted. */
int Stream_HurtDamage(Event event, int victim)
{
#if defined PS_GAME_HURT_DAMAGE
	return Game_HurtDamage(event, victim);
#else
	int damage = event.GetInt("dmg_health");
	if (damage <= 0)
		damage = event.GetInt("damageamount");          // Team Fortress 2
	if (damage <= 0)
		damage = event.GetInt("damage");
	if (damage <= 0 && victim > 0 && victim <= MaxClients && g_iHealth[victim] > 0)
	{
		int left = event.GetInt("health", -1);
		if (left >= 0 && left < g_iHealth[victim])
			damage = g_iHealth[victim] - left;
	}
	return damage > 0 ? damage : 0;
#endif
}

/** One line of added-up hits as one player_hurt: hits of them, damage in all (no attacker for the world). */
bool Stream_PushHurt(PulseStatsHits hit)
{
	PulseStatsEvent data = new PulseStatsEvent("player_hurt");
	if (hit.attackerId[0] != '\0')
		data.SetString("attacker", hit.attackerId);
	data.SetString("victim", hit.victimId);
	data.SetInt("damage", hit.damage);
	data.SetInt("hits", hit.hits);
	data.SetInt("hitgroup", hit.hitgroup);
	data.SetString("map", g_sMap);
	return data.Send();
}

/** Push the pending hits: all of them (client 0), or the ones this client is the attacker or the victim of. */
void FlushHits(int client = 0)
{
	ArrayList hits = PulseStats_TakeHits(client);
	PulseStatsHits hit;
	for (int i = 0; i < hits.Length; i++)
	{
		hits.GetArray(i, hit);
		Stream_PushHurt(hit);
	}
	delete hits;
}

/** Everything that is added up, before an event whose rules or period should see it first. */
void FlushPending()
{
	FlushHits();
	FlushShots();
#if defined PS_GAME_FLUSH
	Game_FlushPending(0);
#endif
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
	Stream_AddShot(GetClientOfUserId(event.GetInt("userid")));
}

/** One shot of a player, added up until the next flush (a game without weapon_fire may call it itself). */
void Stream_AddShot(int client)
{
	if (client < 1 || client > MaxClients || g_sMap[0] == '\0')
		return;
	if (!PulseStats_ShouldPushPoints("weapon_fire"))     // #254: a shot counter is points too
		return;
	// the id is read for the first shot only: the others of the interval are an increment
	if (g_iShots[client] == 0 && !PulseStats_GetClientId(client, g_sShooterId[client], sizeof(g_sShooterId[])))
		return;
	g_iShots[client]++;
}

/** Push the pending shots: every shooter's (client 0), or this client's. */
void FlushShots(int client = 0)
{
	if (client > 0)
	{
		PushShots(client);
		return;
	}
	for (int shooter = 1; shooter <= MaxClients; shooter++)
		PushShots(shooter);
}

/** A shooter's shots since the last flush as one weapon_fire with shots. */
void PushShots(int client)
{
	if (client < 1 || client > MaxClients || g_iShots[client] == 0)
		return;

	PulseStatsEvent data = new PulseStatsEvent("weapon_fire");
	data.SetString("attacker", g_sShooterId[client]);
	data.SetInt("shots", g_iShots[client]);
	data.SetString("map", g_sMap);
	g_iShots[client] = 0;
	data.Send();
}

/**
 * An action of a player, as an event of its own name, with the map it happened on: the pack decides what it is
 * worth. Points and nothing else, so nothing is sent while nothing is counted (#254).
 */
bool Stream_PushAction(const char[] name, int attacker)
{
	if (!PulseStats_ShouldPushPoints(name))
		return false;

	PulseStatsEvent data = new PulseStatsEvent(name);
	if (!data.SetClient("attacker", attacker))
	{
		data.Cancel();
		return false;
	}
	data.SetString("map", g_sMap);
	return data.Send();
}

/** An action of a player on another one (a domination, a revenge, a game's own): both, and the map. */
bool Stream_PushPlayerAction(const char[] name, int attacker, int victim)
{
	if (!PulseStats_ShouldPushPoints(name))
		return false;

	PulseStatsEvent data = new PulseStatsEvent(name);
	if (!data.SetClient("attacker", attacker) || !data.SetClient("victim", victim))
	{
		data.Cancel();
		return false;
	}
	data.SetString("map", g_sMap);
	return data.Send();
}

/**
 * A team reward is ONE event naming the team (#215): the pack's rewarded_players team stat goes through the
 * online players on that team and gives each one the points.
 */
void Stream_PushTeamReward(const char[] action, int team)
{
	if (!Stream_IsPlayingTeam(team) || !PulseStats_ShouldPushPoints(action))            // #254
		return;

	char team_str[PS_TEAM_NAME];
	Stream_TeamName(team, team_str, sizeof(team_str));
	PulseStatsEvent data = new PulseStatsEvent(action);
	data.SetString("team", team_str);
	data.Send();
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	// what was hit after round_end is not the next round's
	FlushPending();
	if (g_iRoundState == 1)            // the same round start, told twice
		return;
	g_iRoundState = 1;
	g_fRoundStartedAt = GetGameTime();

	PulseStatsEvent data = new PulseStatsEvent("round_start");
	data.SetString("map", g_sMap);
	data.Send();
	PushScores();
#if defined PS_GAME_ROUND_START
	Game_OnRoundStart();
#endif
}

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	// the round's hits and shots belong to the round period round_end closes
	FlushPending();
	if (g_iRoundState == 2)            // the same round end, told twice
		return;
	g_iRoundState = 2;

	// round_end says "winner", the team-play games' round wins say "team" (0 when nobody won)
	int winner = event.GetInt(StrEqual(name, "round_end") ? "winner" : "team");
#if defined PS_GAME_ROUND_WINNER
	winner = Game_RoundWinner(event, name, winner);
#endif
	if (!Stream_IsPlayingTeam(winner))
		winner = 0;

	PulseStatsEvent data = new PulseStatsEvent("round_end");
	data.SetString("map", g_sMap);
	if (winner > 0)
	{
		char team_str[PS_TEAM_NAME];
		Stream_TeamName(winner, team_str, sizeof(team_str));
		data.SetString("winner", team_str);
		data.SetString("team", team_str);
	}
	else
		data.SetString("winner", "none");
	// how long the round lasted; not sent for a round whose start this plugin did not see (loaded mid-round)
	if (g_fRoundStartedAt > 0.0)
		data.SetInt("duration", RoundToFloor(GetGameTime() - g_fRoundStartedAt));
	data.Send();

	if (winner > 0)
		Stream_PushTeamReward("round_win", winner);
#if defined PS_GAME_ROUND_END
	Game_OnRoundEnd(winner);
#endif
	// after the round has been counted, not during it: see PushScores(). NO_MAPCHANGE so a round that ends the
	// map does not push the scores the next map has already reset.
	CreateTimer(1.0, Timer_PushScores, PulseStats_IsPausedNow(), TIMER_FLAG_NO_MAPCHANGE);
}

/**
 * The scoreboard as the game itself keeps it: each playing team's score, and each player's score and deaths,
 * stored as the team's current_score and the player's current_score and current_deaths infos.
 */
void PushScores()
{
	for (int team = 1; team < GetTeamCount(); team++)
	{
		if (Stream_IsPlayingTeam(team))
			PushTeamScore(team);
	}
	for (int client = 1; client <= MaxClients; client++)
		PushPlayerScore(client);
}

public Action Timer_PushScores(Handle timer, bool roundEndPaused)
{
	// a round that ended paused (#753): once the ranking has resumed its scoreboard would arrive as counted. The
	// next round_start sends the scores again.
	if (!roundEndPaused || PulseStats_IsPausedNow())
		PushScores();
	return Plugin_Stop;
}

void PushTeamScore(int team)
{
	char team_str[PS_TEAM_NAME];
	Stream_TeamName(team, team_str, sizeof(team_str));

	PulseStatsEvent data = new PulseStatsEvent("team_score");
	data.SetString("team", team_str);
	data.SetInt("score", GetTeamScore(team));
	data.Send();
}

void PushPlayerScore(int client)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;

	PulseStatsEvent data = new PulseStatsEvent("player_score");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.SetInt("score", GetClientFrags(client));
	data.SetInt("deaths", GetClientDeaths(client));
	data.Send();
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	int oldteam = event.GetInt("oldteam");
	if (client < 1)
		return;
	// what they did on their old team goes before player_team changes it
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

	PulseStatsEvent data = new PulseStatsEvent("player_team");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}

	char team_str[PS_TEAM_NAME], oldteam_str[PS_TEAM_NAME];
	Stream_TeamName(team, team_str, sizeof(team_str));
	Stream_TeamName(oldteam, oldteam_str, sizeof(oldteam_str));
	data.SetString("team", team_str);
	data.SetString("oldteam", oldteam_str);
	data.Send();
}

/**
 * The target name of a team: "spec" for 1, "none" for no team, and for the others the game's own name in lower
 * case, each run of characters that are not letters or digits one underscore, none at either end ("Red" -> "red",
 * "U.S. Marines" -> "u_s_marines", "#FF_TEAM_YELLOW" -> "ff_team_yellow"). A plugin whose pack names its teams
 * otherwise, or whose game numbers them otherwise, answers first (PS_GAME_TEAM_NAME).
 */
void Stream_TeamName(int team, char[] buffer, int maxlen)
{
#if defined PS_GAME_TEAM_NAME
	if (Game_TeamName(team, buffer, maxlen))
		return;
#endif
	if (team == 1)
	{
		strcopy(buffer, maxlen, "spec");
		return;
	}
	if (team < 2 || team >= GetTeamCount())
	{
		strcopy(buffer, maxlen, "none");
		return;
	}
	char raw[PS_TEAM_NAME];
	GetTeamName(team, raw, sizeof(raw));
	int length = 0;
	bool separator = false;
	for (int i = 0; raw[i] != '\0' && length < maxlen - 1; i++)
	{
		if (!IsCharAlpha(raw[i]) && !IsCharNumeric(raw[i]))
		{
			separator = true;
			continue;
		}
		if (separator && length > 0)
		{
			if (length >= maxlen - 2)
				break;
			buffer[length++] = '_';
		}
		separator = false;
		if (IsCharAlpha(raw[i]))
			buffer[length++] = CharToLower(raw[i]);
		else
			buffer[length++] = raw[i];
	}
	buffer[length] = '\0';
	if (buffer[0] == '\0')
		strcopy(buffer, maxlen, "none");
}

/** A team that plays: any but the spectators and no team at all, by the name the stream gives it. */
bool Stream_IsPlayingTeam(int team)
{
	if (team < 0 || team >= GetTeamCount())
		return false;
	char name[PS_TEAM_NAME];
	Stream_TeamName(team, name, sizeof(name));
	return !StrEqual(name, "spec") && !StrEqual(name, "none");
}
