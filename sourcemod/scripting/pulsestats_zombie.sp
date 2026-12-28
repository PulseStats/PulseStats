/**
 * PulseStats (zombie mods)
 *
 * Zombie-mod events for PulseStats, with zombiereloaded: infections, human -> zombie damage, zombie kills,
 * rounds and the game's own scoreboard. Needs pulsestats_core. Use it INSTEAD of pulsestats_css.
 *   player_infect   a zombie infected a human: victim, attacker (absent for the Mother Zombie's own infection),
 *                   super (the player who infected 'attacker' within sm_pulsestats_zombie_super_infect_window,
 *                   a chain); killed: the zombie killed the human instead of infecting them (#791, immunity mode
 *                   "kill": the Nemesis zombies), read off the real player_death
 *   player_hurt     human -> zombie damage, added up per attacker, victim, weapon and hitgroup and sent every
 *                   sm_pulsestats_hits_interval seconds with `hits` (PulseStats_AddHit, pulsestats_game.inc). A hit
 *                   that kills counts the health it took, not the damage the game says it carried (DamageTaken)
 *   player_death    a human killed a zombie (a zombie's victims are player_infect, the killed ones too, not here):
 *                   victim, attacker, weapon, headshot (the game's own; sent with the attacker only, a death
 *                   to the world is nobody's headshot)
 *
 * MinPlayers (#254): while the daemon counts nothing, the infection, the kill and the damage are not sent at
 * all - they are points. What carries state still goes: the map, the round, the team, the scoreboard, the chat.
 *   player_suicide  a player typed kill (or explode) during a round: an admin's slay, a fall and the map are not one
 *   mother_zombie_left  a Mother Zombie left the server by themselves before the round ended: "Disconnect by user", not
 *                   a crash, a timeout, a kick or a map change. Its player is named by the id they were infected
 *                   with, because the core has already closed their session
 *   round_start / round_end    winner: "humans", "zombies" or "none"
 *   team_score / player_score  the game's own scoreboard: each team's score, and each player's score and
 *                   deaths, at the start of a round and once the round that just ended has been counted
 *   map_start / map_end        opens and closes the "map" period
 *   round_top_defender / round_top_infector
 *                   the podiums srcdslab's TopDefenders and TopInfectors crown when a round ends, one event per
 *                   player on them with their `rank`: read off those plugins' own natives a frame after round_end,
 *                   so nothing is counted twice and the player rewarded is the one they announced. Sent only while
 *                   the plugin is loaded; neither is needed.
 *   chat_message    buffered chat (PulseStats_HookChat), pushed every sm_pulsestats_chat_batch_interval seconds;
 *                   none with sm_pulsestats_chat 0
 *
 * After player events, affected players see the configured stat changes from the daemon's notifications.
 *
 * This is every mod where humans are infected and turn into zombies - Zombie Riot, Zombie Plague, Zombie
 * Escape - and nothing in it is about escaping: it was `pulsestats_css_ze` while the boss fights of Zombie
 * Escape were in it (#225). Those are sent by srcdslab's BossHP itself (2.1.0 or newer), so a ZE server runs
 * this plugin AND BossHP; every other zombie server runs this one alone.
 *
 * Schema: the pack is imported into the game's defaults, not registered by the plugin (see tools/
 * import_pack_to_defaults.py --pack games/css_zombie.json --game css_zombie). Needs zombiereloaded.inc.
 * On a Zombie Escape server, load games/css_ze.json instead: it is this pack plus the boss fights BossHP sends.
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <multicolors>
#include <zombiereloaded>
#include <pulsestats>
#include <pulsestats_game>

#define TEAM_ZOMBIES   2
#define TEAM_HUMANS    3
// one field of round_end's living players: the daemon takes 255 characters of a text
#define PS_ALIVE_SIZE  250
// How long after a win the winners must stay alive, in seconds. A map's nuke kills the last zombie and wins the round
// in the middle of what it does: the humans it reaches a moment later died to it too, and did not win.
#define PS_WIN_SECONDS 1.0

// srcdslab's TopDefenders and TopInfectors (sm-plugin-TopDefenders, sm-plugin-TopInfectors), both optional: their
// natives are declared here rather than through their includes, so this plugin builds and runs without them, and
// marked optional in AskPluginLoad2. Each returns the client's 1-based place in the plugin's own ranking, -1 if
// they are not in it.
native int TopDefenders_GetClientRank(int client);
native int TopInfectors_GetClientRank(int client);

public Plugin myinfo =
{
	name        = "PulseStats (zombie mods)",
	author      = "Dolly",
	description = "Zombie-mod events for PulseStats (zombiereloaded)",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

ConVar g_cvSuperInfectWindow;
char g_sMap[PLATFORM_MAX_PATH];
// when the round being played started (GetGameTime), 0 while none has: round_end sends how long it lasted
// (`duration`, whole seconds) and the pack decides whether that was long enough (MinRoundSeconds)
float g_fRoundStartedAt;
bool g_bHasStartedMap;
bool g_bLateLoad;                         // OnMapStart of a late load is not the start of a map

// who last infected this player, and when, for the super-infection chain (reset every round and on disconnect)
int g_iInfectedBy[MAXPLAYERS + 1];
float g_fInfectedAt[MAXPLAYERS + 1];

// ZR fires round_end for the team's win and then again for a draw: the podiums go out once per round
bool g_bPodiumsSent;
// the ranking was paused when the round ended (#753): its podiums and its scoreboard, sent after round_end, are of a
// round that counted nothing, even when the ranking has resumed by then
bool g_bRoundEndPaused;
// the round just won, not told yet (SendWonRound): its winning team (0 = none waits), its length, whether ZR called a
// draw after it, and per client the userid of who is still a winner, and the team they were on when they changed it
int g_iWonTeam;
int g_iWonDuration;
bool g_bDrawAfterWin;
int g_iWinner[MAXPLAYERS + 1];
bool g_bTeamChanged[MAXPLAYERS + 1];
int g_iTeamBefore[MAXPLAYERS + 1];
Handle g_hWonTimer;

// a round is being played: from round_start until a team wins it or it is a draw
bool g_bRoundLive;
// when this player last typed a suicide command (GetGameTime), 0 when they have not: their death right after it is one
float g_fKillTyped[MAXPLAYERS + 1];
// this round's Mother Zombies: their userid (0 = not one) and the id the daemon knows them by, for the one who leaves
int g_iMother[MAXPLAYERS + 1];
char g_sMotherId[MAXPLAYERS + 1][32];

// the victim's health just before the hit being dealt (OnTakeDamageAlive), read back by that hit's player_hurt
int g_iHealthBeforeHit[MAXPLAYERS + 1];

public void OnPluginStart()
{
	AutoExecConfig(true, "pulsestats_zombie");
	g_cvSuperInfectWindow = CreateConVar("sm_pulsestats_zombie_super_infect_window", "30.0",
		"Seconds after being infected during which infecting someone else credits the original infector too.", _, true, 0.0);

	HookEvent("player_death", Event_PlayerDeath);
	HookEvent("player_hurt", Event_PlayerHurt);
	HookEvent("round_start", Event_RoundStart);
	// Pre: the round's winners are the players on the winning side when it ended. zombiereloaded balances the
	// teams in its own (post) round_end hook (zr_roundend_balance_teams), and each move is a player_team: sent
	// after it, round_end gave the humans' win to the zombies it moved to their team.
	HookEvent("round_end", Event_RoundEnd, EventHookMode_Pre);
	HookEvent("player_team", Event_PlayerTeam, EventHookMode_Post);
	HookEvent("player_changename", Event_PlayerChangeName, EventHookMode_Post);
	HookEvent("player_disconnect", Event_PlayerDisconnect, EventHookMode_Pre);
	AddCommandListener(Command_Suicide, "kill");
	AddCommandListener(Command_Suicide, "explode");
	AddCommandListener(Command_Suicide, "killvector");
	AddCommandListener(Command_Suicide, "explodevector");
	PulseStats_HookChat();
	PulseStats_InitHits();
	CreateTimer(PulseStats_HitsInterval(), Timer_FlushHits);

	for (int client = 1; client <= MaxClients; client++)     // late load: they are in game already
	{
		if (IsClientInGame(client))
			OnClientPutInServer(client);
	}
}

public void OnClientPutInServer(int client)
{
	g_iHealthBeforeHit[client] = 0;
	g_fKillTyped[client] = 0.0;
	g_iMother[client] = 0;
	SDKHook(client, SDKHook_OnTakeDamageAlive, OnTakeDamageAlive);
}

/** Before the hit: player_hurt fires inside the same call, once the health is already gone. */
public Action OnTakeDamageAlive(int victim, int &attacker, int &inflictor, float &damage, int &damagetype)
{
	g_iHealthBeforeHit[victim] = GetClientHealth(victim);
	return Plugin_Continue;
}

/**
 * The damage a hit took off the victim. The game's dmg_health is the damage the hit CARRIED, however little health
 * was left: a map's point_hurt or trigger made to kill whatever touches it - 50,000,000 a hit, credited to the
 * human who pressed its button - put a hundred million in one player's damage on one map. A hit the victim survived
 * took all of it; the one that killed took the health they had left.
 */
int DamageTaken(Event event, int victim)
{
	int damage = event.GetInt("dmg_health");
	int before = g_iHealthBeforeHit[victim];
	g_iHealthBeforeHit[victim] = 0;
	if (event.GetInt("health") <= 0 && before > 0 && damage > before)
		return before;
	return damage;
}

/** A reload loses no hit: what is pending goes to the core's queue (when the core is still there to take it). */
public void OnPluginEnd()
{
	if (GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send") == FeatureStatus_Available)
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

public APLRes AskPluginLoad2(Handle myself, bool late, char[] error, int err_max)
{
	g_bLateLoad = late;
	MarkNativeAsOptional("TopDefenders_GetClientRank");
	MarkNativeAsOptional("TopInfectors_GetClientRank");
	return APLRes_Success;
}

public void OnMapStart()
{
	GetCurrentMap(g_sMap, sizeof(g_sMap));
	g_fRoundStartedAt = 0.0;                      // the game clock starts again with the map
	// SourceMod calls OnMapStart for a plugin loaded in the middle of a map too (a reload, an update): that is not
	// the start of a map. Pushed, map_start closed the map period that was running - its awards given out on half
	// a map - and opened a second one. The next map is a change.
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
}

public void OnMapEnd()
{
	// the map's damage belongs to the map period map_end closes (best_defender is a map award)
	FlushHits();
	SendWonRound();
	g_bRoundLive = false;                         // whoever does not come along to the next map left no round
	PulseStats_PushMapEvent("map_end", g_sMap);
}

public void OnClientDisconnect(int client)
{
	// a player who leaves: the damage they did or took goes before the core closes their session
	FlushHits(client);
	g_iWinner[client] = 0;
	g_bTeamChanged[client] = false;
	g_iInfectedBy[client] = 0;
	g_fInfectedAt[client] = 0.0;
}

public void ZR_OnClientInfected(int client, int attacker, bool motherInfect, bool respawnOverride, bool respawn)
{
	// nothing is being counted (#254): an infection is points. The chain is still followed - it is this
	// plugin's own bookkeeping of who infected whom, and the super-infect window must not jump the gap
	// between a server that was too empty to count and the same round once it is not.
	if (PulseStats_ShouldPushPoints("player_infect"))
		SendInfection(client, attacker, motherInfect, false);
	if (motherInfect && !IsFakeClient(client) && PulseStats_GetClientId(client, g_sMotherId[client], sizeof(g_sMotherId[])))
		g_iMother[client] = GetClientUserId(client);
	g_iInfectedBy[client] = (attacker > 0 && attacker != client) ? GetClientUserId(attacker) : 0;
	g_fInfectedAt[client] = GetGameTime();
}

/**
 * Push player_infect: 'client' infected by 'attacker' - or, with 'killed', KILLED by that zombie and not infected
 * (#791: zombiereloaded's immunity mode "kill", the Nemesis zombies, blocks the infection and kills the human
 * instead, who stays dead). The pack counts both as the zombie's infection and the human's death, and tells them
 * apart by 'killed'.
 */
void SendInfection(int client, int attacker, bool motherInfect, bool killed)
{
	// what this human did before they turned, before the infection that ends it
	FlushHits(client);
	PulseStatsEvent data = new PulseStatsEvent("player_infect");
	if (!data.SetClient("victim", client))
	{
		data.Cancel();
		return;
	}

	int superClient = 0;
	if (!motherInfect && attacker > 0 && attacker != client)
	{
		// a human killed is not carried on: only an infection makes a zombie who infects in turn (no 'super')
		PulseStats_MarkPlaying(attacker);           // infecting somebody is being there (PulseStats_MarkPlaying)
		data.SetClient("attacker", attacker);
		// g_iInfectedBy holds a userid (it survives a reconnect into another slot), so the chain is only
		// credited once that userid still resolves to somebody in the game
		int infectedBy = GetClientOfUserId(g_iInfectedBy[attacker]);
		// a bot is only named where the daemon counts events with bots in them (IncludeBotsInvoled): it drops the
		// WHOLE event that names one, so a chain started by a bot cost the human's infection and their victim's death
		// - most of the infections missing on a server with bots, against its logs
		if (!killed && infectedBy > 0 && PulseStats_IsCountedVictim(infectedBy)
			&& (GetGameTime() - g_fInfectedAt[attacker]) <= g_cvSuperInfectWindow.FloatValue)
			superClient = infectedBy;
	}
	data.SetBool("mother", motherInfect);
	if (killed)
		data.SetBool("killed", true);
	if (superClient > 0)
		data.SetClient("super", superClient);

	data.Send();
}

/** The command that kills whoever types it. zombiereloaded may block it: then no death follows, and nothing is sent. */
public Action Command_Suicide(int client, const char[] command, int args)
{
	if (client > 0 && client <= MaxClients && IsClientInGame(client) && IsPlayerAlive(client))
		g_fKillTyped[client] = GetGameTime();
	return Plugin_Continue;
}

/** player_suicide, when this death is the one the player just asked for: an admin's slay looks the same but typed nothing. */
void SendSuicide(int client)
{
	float typed = g_fKillTyped[client];
	g_fKillTyped[client] = 0.0;
	if (typed <= 0.0 || GetGameTime() - typed > 0.5 || !g_bRoundLive || IsFakeClient(client)
		|| !PulseStats_ShouldPushPoints("player_suicide"))
		return;
	PulseStatsEvent data = new PulseStatsEvent("player_suicide");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.Send();
}

/**
 * A Mother Zombie who leaves before the round ends. The core closes the session in its own hook of this event, which may
 * run first, so the player is named by the id they had when they turned, and found by their userid.
 */
public void Event_PlayerDisconnect(Event event, const char[] name, bool dontBroadcast)
{
	int userid = event.GetInt("userid");
	for (int client = 1; client <= MaxClients; client++)
	{
		if (userid <= 0 || g_iMother[client] != userid)
			continue;
		g_iMother[client] = 0;
		char reason[128];
		event.GetString("reason", reason, sizeof(reason));
		if (!g_bRoundLive || StrContains(reason, "by user", false) == -1
			|| !PulseStats_ShouldPushPoints("mother_zombie_left"))
			return;
		PulseStatsEvent data = new PulseStatsEvent("mother_zombie_left");
		data.SetString("player", g_sMotherId[client]);
		data.Send();
		return;
	}
}

public void Event_PlayerDeath(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (victim < 1 || victim > MaxClients)
		return;
	// dead right after the win, whatever killed them: the nuke that won it, a fall
	if (!IsPlayerAlive(victim))
		g_iWinner[victim] = 0;
	// a suicide - an admin's slay included, attacker == victim - is nobody's kill: pushed, it gave the slain
	// player the zombie kill's points for killing themselves
	if (attacker == victim)
	{
		SendSuicide(victim);
		return;
	}
	// the hits that killed the zombie, before the kill: player_hurt fires before player_death, so they are pending
	FlushHits(victim);
	// A living zombie's victim. zombiereloaded (srcdslab's zr/infect.inc, InfectHumanToZombie) infects in this
	// order: the human is marked a zombie, then it fires a player_death of its OWN - weapon
	// zr_infect_event_weapon, the victim still alive - and only after that forwards ZR_OnClientInfected, which
	// is what reports the infection (and the Mother Zombie's, which has no attacker and no such event). So a
	// victim still alive here is that infection: nothing to push.
	// A victim really dead is a human the zombie KILLED without infecting them (#791): immunity mode "kill"
	// (the Nemesis zombies) blocks the infection and raises the damage until the human dies, and they stay dead.
	// No forward comes for it, so it is pushed here, as the zombie's infection with 'killed'.
	// ZR answers "is a zombie" only for a living client and throws otherwise: the victim of a player_death is
	// dead, and so is the attacker of a suicide - an admin's slay is one, attacker == victim - which threw once
	// per slain player. A dead attacker is no zombie infecting anybody, and the victim's side is its team.
	if (attacker > 0 && attacker != victim && IsClientInGame(attacker) && IsPlayerAlive(attacker)
		&& ZR_IsClientZombie(attacker) && GetClientTeam(victim) > 1)
	{
		if (!IsPlayerAlive(victim) && GetClientTeam(victim) == TEAM_HUMANS
			&& PulseStats_ShouldPushPoints("player_infect"))       // #254
			SendInfection(victim, attacker, false, true);
		return;
	}

	// What's left: a suicide/fall death, or a human killing a zombie (attacker, when present, is a human: the
	// zombie-attacker case above was already filtered out).
	PulseStats_MarkPlaying(attacker);               // killing somebody is being there (PulseStats_MarkPlaying)
	// ...or a human killing a human: a map's point_hurt or explosion credited to whoever pressed its button, or
	// mp_friendlyfire 1. The pack's player_death is a zombie kill (points, a headshot, a weapon's kills), so it is
	// one only when the victim was a zombie. The team, not ZR_IsClientZombie: the victim is dead, and ZR throws.
	if (attacker > 0 && GetClientTeam(victim) != TEAM_ZOMBIES)
		return;
	if (!PulseStats_ShouldPushPoints("player_death"))       // #254
		return;
	PulseStatsEvent data = new PulseStatsEvent("player_death");
	if (!data.SetClient("victim", victim))
	{
		data.Cancel();
		return;
	}
	if (attacker > 0 && !data.SetClient("attacker", attacker))
	{
		data.Cancel();
		return;
	}
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	// the game's own headshot, for a human's kill of a zombie only: a death to the world is nobody's headshot
	if (attacker > 0)
		data.SetBool("headshot", event.GetBool("headshot"));

	data.Send();
}

public void Event_PlayerHurt(Event event, const char[] name, bool dontBroadcast)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	if (attacker < 1 || attacker > MaxClients || victim < 1 || victim > MaxClients || attacker == victim)
		return;
	// ZR answers only for a living client and throws otherwise (#359): a human's grenade can go off after they
	// died to the map or went to spectators, and its hits have a dead attacker. Nobody's hits: not counted.
	if (!IsClientInGame(attacker) || !IsPlayerAlive(attacker))
		return;
	// only what a human does to a zombie counts (a zombie's hit infects, it is player_infect)
	if (!ZR_IsClientHuman(attacker) || !ZR_IsClientZombie(victim))
		return;

	// a human holding +attack on one chokepoint changes neither a button nor an angle, so the core's input
	// check calls them AFK while they are shooting: hitting a zombie is what says otherwise
	PulseStats_MarkPlaying(attacker);
	// nothing is being counted (#254): not even added up, or the first line after the minimum is reached
	// would carry damage from before it
	if (!PulseStats_ShouldPushPoints("player_hurt"))
		return;
	char weapon[32];
	event.GetString("weapon", weapon, sizeof(weapon));
	// an unauthorized attacker or victim is not added (nothing to name them by)
	PulseStats_AddHit(attacker, victim, weapon, event.GetInt("hitgroup"), DamageTaken(event, victim));
}

/** One line of added-up hits as one player_hurt: `hits` of them, `damage` in all. */
void PushZombieHurt(PulseStatsHits hit, int humans, int zombies)
{
	PulseStatsEvent data = new PulseStatsEvent("player_hurt");
	data.SetString("victim", hit.victimId);
	data.SetString("attacker", hit.attackerId);
	data.SetString("weapon", hit.weapon);
	data.SetInt("damage", hit.damage);
	data.SetInt("hits", hit.hits);
	data.SetInt("hitgroup", hit.hitgroup);
	data.SetInt("humans_count", humans);
	data.SetInt("zombies_count", zombies);
	data.Send();
}

/** Push the pending hits: all of them (client 0), or the ones this client is the attacker or the victim of. */
void FlushHits(int client = 0)
{
	ArrayList hits = PulseStats_TakeHits(client);
	PulseStatsHits hit;
	// how many zombies there were to shoot at: what the damage is worth depends on it (games/css_ze.json)
	int humans = hits.Length > 0 ? CountPlayers(TEAM_HUMANS) : 0;
	int zombies = hits.Length > 0 ? CountPlayers(TEAM_ZOMBIES) : 0;
	for (int i = 0; i < hits.Length; i++)
	{
		hits.GetArray(i, hit);
		PushZombieHurt(hit, humans, zombies);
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

/**
 * The ranking was paused or resumed for an event (#753): the hits being added up are dropped, not sent - an event
 * begins with slays, respawns and godmode, and the last interval before the pause is on its side of it - and no
 * infection chain goes across the line, so a super infection is never credited to an infection of the other side.
 */
public void PulseStats_OnRankingPauseChanged(bool paused)
{
	delete PulseStats_TakeHits();
	// a round won on the other side of the line is not counted on this one; the teams it held back are still told
	DropWonRound();
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iInfectedBy[client] = 0;
		g_fInfectedAt[client] = 0.0;
	}
}

public void Event_RoundStart(Event event, const char[] name, bool dontBroadcast)
{
	// what was hit after round_end is not the next round's
	FlushHits();
	SendWonRound();
	g_bPodiumsSent = false;
	for (int client = 1; client <= MaxClients; client++)
	{
		g_iInfectedBy[client] = 0;
		g_fInfectedAt[client] = 0.0;
		g_iMother[client] = 0;
	}

	g_bRoundLive = true;
	g_fRoundStartedAt = GetGameTime();
	PulseStatsEvent data = new PulseStatsEvent("round_start");
	data.SetString("map", g_sMap);
	data.Send();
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

public Action Timer_PushScores(Handle timer, bool roundEndPaused)
{
	// a round that ended paused: once the ranking has resumed its scoreboard would arrive as counted. The next
	// round_start sends the scores again.
	if (!roundEndPaused || PulseStats_IsPausedNow())
		PushScores();
	return Plugin_Stop;
}

void PushTeamScore(int team)
{
	char teamStr[8];
	GetZombieTeamName(team, teamStr, sizeof(teamStr));

	PulseStatsEvent data = new PulseStatsEvent("team_score");
	data.SetString("team", teamStr);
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

public void Event_RoundEnd(Event event, const char[] name, bool dontBroadcast)
{
	// the round's damage belongs to the round period round_end closes
	FlushHits();
	g_bRoundLive = false;
	int winner = event.GetInt("winner");
	g_bRoundEndPaused = PulseStats_IsPausedNow();
	// how long the round lasted; not sent for a round whose start this plugin did not see (loaded mid-round)
	int duration = g_fRoundStartedAt > 0.0 ? RoundToFloor(GetGameTime() - g_fRoundStartedAt) : -1;
	if (winner == TEAM_HUMANS || winner == TEAM_ZOMBIES)
	{
		SendWonRound();
		HoldWonRound(winner, duration);
	}
	else if (g_iWonTeam != 0)
		g_bDrawAfterWin = true;                // told after the win it follows
	else
		PushRoundEnd(winner, duration);
	// after the round has been counted, not during it: see PushScores(). NO_MAPCHANGE so a round that ends the
	// map does not push the scores the next map has already reset.
	CreateTimer(1.0, Timer_PushScores, g_bRoundEndPaused, TIMER_FLAG_NO_MAPCHANGE);

	// a round a team won (TopDefenders and TopInfectors crown nobody on a draw), once: next frame, because each
	// of them ranks the round in its own round_end handler, and nothing says it runs before this one
	if ((winner == TEAM_HUMANS || winner == TEAM_ZOMBIES) && !g_bPodiumsSent)
	{
		g_bPodiumsSent = true;
		RequestFrame(Frame_PushPodiums, winner);
	}
}

/**
 * A round was won: its winners are the players of the team alive now who still are PS_WIN_SECONDS later, and only then
 * the daemon is told. The team they won it with is the one of now: zombiereloaded moves the players right after.
 */
void HoldWonRound(int team, int duration)
{
	g_iWonTeam = team;
	g_iWonDuration = duration;
	g_bDrawAfterWin = false;
	for (int client = 1; client <= MaxClients; client++)
	{
		g_bTeamChanged[client] = false;
		g_iWinner[client] = IsClientInGame(client) && GetClientTeam(client) == team && IsPlayerAlive(client)
			? GetClientUserId(client) : 0;
	}
	g_hWonTimer = CreateTimer(PS_WIN_SECONDS, Timer_SendWonRound, _, TIMER_FLAG_NO_MAPCHANGE);
}

public Action Timer_SendWonRound(Handle timer)
{
	g_hWonTimer = null;                       // it is ending: not to be deleted by SendWonRound
	SendWonRound();
	return Plugin_Stop;
}

/** Tell the round that waits, if one does: after a second, or before what must come after it (a round, a map end). */
void SendWonRound()
{
	if (g_iWonTeam == 0)
		return;
	int team = g_iWonTeam;
	g_iWonTeam = 0;
	delete g_hWonTimer;
	PushRoundEnd(team, g_iWonDuration);
	if (g_bDrawAfterWin)
		PushRoundEnd(0, g_iWonDuration);
	PushHeldTeams();
}

/** The round that waits is not told at all: the ranking was paused or resumed since it was won. */
void DropWonRound()
{
	if (g_iWonTeam == 0)
		return;
	g_iWonTeam = 0;
	delete g_hWonTimer;
	PushHeldTeams();
}

/** The team changes since the win, after it: the daemon gives a win to the side each player is on when it arrives. */
void PushHeldTeams()
{
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_bTeamChanged[client])
			PushClientTeam(client, _, g_iTeamBefore[client]);
		g_bTeamChanged[client] = false;
	}
}

void PushRoundEnd(int winner, int duration)
{
	PulseStatsEvent data = new PulseStatsEvent("round_end");
	data.SetString("map", g_sMap);
	if (duration >= 0)
		data.SetInt("duration", duration);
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
	if (winner == TEAM_HUMANS || winner == TEAM_ZOMBIES)
		SetAlivePlayers(data);
	data.Send();
}

/**
 * Who won the round alive, as their userids: ",12,15,". The daemon hears of a spawn or a death at once, while this event
 * waits in the queue: a dead human who respawned before it arrived was paid for the win.
 * "," is nobody; the daemon takes an empty field for a plugin that does not say. A field holds 255 characters at most,
 * so a full server's go on in a second one.
 */
void SetAlivePlayers(PulseStatsEvent data)
{
	char alive[2][PS_ALIVE_SIZE];
	char userid[16];
	int field = 0;
	alive[0] = ",";
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_iWinner[client] == 0 || !IsClientInGame(client) || !IsPlayerAlive(client))
			continue;
		FormatEx(userid, sizeof(userid), "%d,", g_iWinner[client]);
		if (field == 0 && strlen(alive[0]) + strlen(userid) >= PS_ALIVE_SIZE)
		{
			field = 1;
			alive[1] = ",";
		}
		StrCat(alive[field], PS_ALIVE_SIZE, userid);
	}
	data.SetString("alive", alive[0]);
	if (field == 1)
		data.SetString("alive_more", alive[1]);
}

/**
 * The round's podiums, as TopDefenders and TopInfectors just crowned them: one round_top_defender and one
 * round_top_infector per player on them, with their place.
 *
 * Nothing is counted here. The ranking is theirs (damage or kills, by their own cvar) and read through their
 * natives, and the podium is as deep as theirs: three defenders, four from sm_topdefenders_minimal_4 players
 * on, and sm_topinfectors_players infectors. What a place is worth is the pack's (server_config
 * *.top_defender_skill_points and the like).
 */
public void Frame_PushPodiums(int winner)
{
	if (g_bRoundEndPaused)      // a round of the pause: a resume in between does not make its podiums count (#753)
		return;
	// how many people the round was played with, dead or alive: being the best of 60 is not being the best of 4
	int humans = CountPlayers(TEAM_HUMANS), zombies = CountPlayers(TEAM_ZOMBIES);
	if (GetFeatureStatus(FeatureType_Native, "TopDefenders_GetClientRank") == FeatureStatus_Available
		&& PulseStats_ShouldPushPoints("round_top_defender"))
	{
		int players = GetTeamClientCount(TEAM_HUMANS) + GetTeamClientCount(TEAM_ZOMBIES);
		int size = players >= ConVarInt("sm_topdefenders_minimal_4", 60) ? 4 : 3;
		for (int client = 1; client <= MaxClients; client++)
		{
			if (!IsClientInGame(client))
				continue;
			int rank = TopDefenders_GetClientRank(client);
			if (rank >= 1 && rank <= size)
				PushPodiumPlace("round_top_defender", client, rank, "humans", humans, zombies, winner);
		}
	}

	if (GetFeatureStatus(FeatureType_Native, "TopInfectors_GetClientRank") == FeatureStatus_Available
		&& PulseStats_ShouldPushPoints("round_top_infector"))
	{
		int size = ConVarInt("sm_topinfectors_players", 3);
		for (int client = 1; client <= MaxClients; client++)
		{
			if (!IsClientInGame(client))
				continue;
			int rank = TopInfectors_GetClientRank(client);
			if (rank >= 1 && rank <= size)
				PushPodiumPlace("round_top_infector", client, rank, "zombies", humans, zombies, winner);
		}
	}
}

/** The players of a team, dead or alive, without the bots. */
int CountPlayers(int team)
{
	int count;
	for (int client = 1; client <= MaxClients; client++)
	{
		if (IsClientInGame(client) && !IsFakeClient(client) && GetClientTeam(client) == team)
			count++;
	}
	return count;
}

void PushPodiumPlace(const char[] name, int client, int rank, const char[] team, int humans, int zombies, int winner)
{
	PulseStatsEvent data = new PulseStatsEvent(name);
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.SetString("team", team);
	data.SetString("map", g_sMap);
	data.SetInt("rank", rank);
	// who won the round: a pack may pay the infectors of a round the zombies won more
	data.SetString("winner", winner == TEAM_ZOMBIES ? "zombies" : "humans");
	data.SetInt("humans_count", humans);
	data.SetInt("zombies_count", zombies);
	data.Send();
}

/** Another plugin's cvar, or `fallback` when it is not loaded. */
int ConVarInt(const char[] name, int fallback)
{
	ConVar cvar = FindConVar(name);
	return cvar != null ? cvar.IntValue : fallback;
}

public void Event_PlayerTeam(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	int oldteam = event.GetInt("oldteam");
	if (client < 1)
		return;
	// a round was just won and waits: its event goes first (PushHeldTeams)
	if (g_iWonTeam != 0)
	{
		if (!g_bTeamChanged[client])
			g_iTeamBefore[client] = oldteam;
		g_bTeamChanged[client] = true;
		return;
	}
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

	char teamStr[8], oldTeamStr[8];
	GetZombieTeamName(team, teamStr, sizeof(teamStr));
	GetZombieTeamName(oldteam, oldTeamStr, sizeof(oldTeamStr));
	data.SetString("team", teamStr);
	data.SetString("oldteam", oldTeamStr);
	data.Send();
}

void GetZombieTeamName(int team_id, char[] buff, int max_len)
{
	switch (team_id)
	{
		case TEAM_HUMANS:  strcopy(buff, max_len, "humans");
		case TEAM_ZOMBIES: strcopy(buff, max_len, "zombies");
		case 1:            strcopy(buff, max_len, "spec");
		default:           strcopy(buff, max_len, "none");
	}
}
