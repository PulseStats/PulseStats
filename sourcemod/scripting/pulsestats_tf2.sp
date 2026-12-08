/**
 * PulseStats (Team Fortress 2)
 *
 * Team Fortress 2 events for PulseStats. Needs pulsestats_core. What every Source game has - kills, hits, shots,
 * kill streaks, rounds, teams (red, blue), the scoreboard, the map, the chat - is pulsestats_source/stream.sp;
 * this adds what TF2 has of its own:
 *   player_class   the class a player plays (their current_class info, and the lives per class)
 *   kills          the weapon is the game's log name (weapon_logclassname: "sniperrifle", "obj_sentrygun3"...), a
 *                  headshot is the game's own, and a spy's Dead Ringer is no death at all
 *   actions        kill assists (as a medic or not), backstabs, first blood, critical kills, a charged medic
 *                  killed, dominations and revenges, flags, control points (and the team's capture), blocked
 *                  captures, buildings built and destroyed, sappers placed and removed, ubercharges, the round's
 *                  three MVPs, stolen sandviches, stuns, jarate, extinguished teammates, teleporters used, medics
 *                  defended, banners and the cart
 *   weapon_fire    TF2 has no weapon_fire event: each attack is counted from TF2_CalcIsAttackCritical
 *
 * Schema: games/tf2.json (load it into the server from the panel).
 */

#pragma semicolon 1
#pragma newdecls required

#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <tf2>
#include <tf2_stocks>
#include <multicolors>
#include <pulsestats>
#include <pulsestats_game>

#define PS_GAME_CONFIG "pulsestats_tf2"
#define PS_GAME_START
#define PS_GAME_SPAWN
#define PS_GAME_IGNORE_DEATH
#define PS_GAME_DEATH
#define PS_GAME_DEATH_WEAPON
#define PS_GAME_HEADSHOT

#include "pulsestats_source/stream.sp"

// player_death's death_flags (the game's TF_DEATHFLAG_*)
#define TF_DEATH_KILLER_DOMINATION   (1 << 0)
#define TF_DEATH_KILLER_REVENGE      (1 << 2)
#define TF_DEATH_FIRST_BLOOD         (1 << 4)
#define TF_DEATH_DEAD_RINGER         (1 << 5)
// player_death's crit_type: 2 is a full critical hit
#define TF_CRIT_FULL                 2

public Plugin myinfo =
{
	name        = "PulseStats (Team Fortress 2)",
	author      = "Dolly",
	description = "Team Fortress 2 events for PulseStats",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

void Game_OnPluginStart()
{
	HookEvent("player_changeclass", Event_ChangeClass);
	HookEvent("teamplay_flag_event", Event_FlagEvent);
	HookEvent("teamplay_point_captured", Event_PointCaptured);
	HookEvent("teamplay_capture_blocked", Event_CaptureBlocked);
	HookEvent("player_builtobject", Event_BuiltObject);
	HookEvent("object_destroyed", Event_ObjectDestroyed);
	HookEvent("player_sapped_object", Event_SappedObject);
	HookEvent("player_chargedeployed", Event_ChargeDeployed);
	HookEvent("teamplay_win_panel", Event_WinPanel);
	HookEventEx("player_stealsandvich", Event_StealSandvich);
	HookEventEx("player_stunned", Event_Stunned);
	HookEventEx("player_extinguished", Event_Extinguished);
	HookEventEx("player_teleported", Event_Teleported);
	HookEventEx("medic_defended", Event_MedicDefended);
	HookEventEx("deploy_buff_banner", Event_BuffBanner);
	HookEventEx("player_escort_score", Event_EscortScore);
	// player_jarated is an event of the client: the server only sends it this message
	UserMsg jarated = GetUserMessageId("PlayerJarated");
	if (jarated != INVALID_MESSAGE_ID)
		HookUserMessage(jarated, Msg_Jarated);
}

/** Every attack of a weapon that can crit, which is every weapon: TF2's shots (it has no weapon_fire). */
public Action TF2_CalcIsAttackCritical(int client, int weapon, char[] weaponname, bool &result)
{
	Stream_AddShot(client);
	return Plugin_Continue;
}

// --------------------------------------------------------------------------------------------------
// Classes
// --------------------------------------------------------------------------------------------------
void Game_OnPlayerSpawn(Event event, int client)
{
	PushClass(client, view_as<TFClassType>(event.GetInt("class")), true);
}

public void Event_ChangeClass(Event event, const char[] name, bool dontBroadcast)
{
	PushClass(GetClientOfUserId(event.GetInt("userid")), view_as<TFClassType>(event.GetInt("class")), false);
}

/** The class a player plays: state (their current_class info), so it is sent whatever the player count is. */
void PushClass(int client, TFClassType class, bool spawned)
{
	char class_name[16];
	if (client < 1 || !ClassName(class, class_name, sizeof(class_name)))
		return;

	PulseStatsEvent data = new PulseStatsEvent("player_class");
	if (!data.SetClient("player", client))
	{
		data.Cancel();
		return;
	}
	data.SetString("class_name", class_name);
	data.SetBool("spawned", spawned);
	data.Send();
}

bool ClassName(TFClassType class, char[] buffer, int maxlen)
{
	switch (class)
	{
		case TFClass_Scout:    strcopy(buffer, maxlen, "scout");
		case TFClass_Soldier:  strcopy(buffer, maxlen, "soldier");
		case TFClass_Pyro:     strcopy(buffer, maxlen, "pyro");
		case TFClass_DemoMan:  strcopy(buffer, maxlen, "demoman");
		case TFClass_Heavy:    strcopy(buffer, maxlen, "heavy");
		case TFClass_Engineer: strcopy(buffer, maxlen, "engineer");
		case TFClass_Medic:    strcopy(buffer, maxlen, "medic");
		case TFClass_Sniper:   strcopy(buffer, maxlen, "sniper");
		case TFClass_Spy:      strcopy(buffer, maxlen, "spy");
		default:               return false;
	}
	return true;
}

// --------------------------------------------------------------------------------------------------
// Kills
// --------------------------------------------------------------------------------------------------
bool Game_IgnoreDeath(Event event)
{
	return (event.GetInt("death_flags") & TF_DEATH_DEAD_RINGER) != 0;
}

void Game_DeathWeapon(Event event, char[] weapon, int maxlen)
{
	// the log name tells the weapons apart ("tf_projectile_rocket", "obj_sentrygun3", "sword"), "weapon" does not
	event.GetString("weapon_logclassname", weapon, maxlen);
	if (weapon[0] == '\0')
		event.GetString("weapon", weapon, maxlen);
}

bool Game_IsHeadshot(Event event, int victim)
{
	#pragma unused victim
	int custom = event.GetInt("customkill");
	return custom == TF_CUSTOM_HEADSHOT || custom == TF_CUSTOM_HEADSHOT_DECAPITATION || custom == TF_CUSTOM_PENETRATE_HEADSHOT;
}

void Game_OnPlayerDeath(Event event, int attacker, int victim)
{
	if (attacker < 1 || attacker == victim || victim < 1)
		return;

	int flags = event.GetInt("death_flags");
	if (flags & TF_DEATH_KILLER_DOMINATION)
		Stream_PushPlayerAction("domination", attacker, victim);
	if (flags & TF_DEATH_KILLER_REVENGE)
		Stream_PushPlayerAction("revenge", attacker, victim);
	if (flags & TF_DEATH_FIRST_BLOOD)
		Stream_PushPlayerAction("first_blood", attacker, victim);
	if (event.GetInt("customkill") == TF_CUSTOM_BACKSTAB)
		Stream_PushPlayerAction("backstab", attacker, victim);
	if (event.GetInt("crit_type") == TF_CRIT_FULL)
		Stream_PushPlayerAction("crit_kill", attacker, victim);
	if (IsClientInGame(victim) && TF2_GetPlayerClass(victim) == TFClass_Medic && MedigunCharge(victim) >= 1.0)
		Stream_PushPlayerAction("killed_charged_medic", attacker, victim);

	int assister = GetClientOfUserId(event.GetInt("assister"));
	if (assister > 0 && assister != attacker && IsClientInGame(assister))
		Stream_PushPlayerAction(TF2_GetPlayerClass(assister) == TFClass_Medic ? "kill_assist_medic" : "kill_assist", assister, victim);
}

/** How full a medic's ubercharge is, 0.0 to 1.0 (0.0 without a medigun). */
float MedigunCharge(int client)
{
	int medigun = GetPlayerWeaponSlot(client, TFWeaponSlot_Secondary);
	if (medigun <= MaxClients || !IsValidEntity(medigun) || !HasEntProp(medigun, Prop_Send, "m_flChargeLevel"))
		return 0.0;
	return GetEntPropFloat(medigun, Prop_Send, "m_flChargeLevel");
}

// --------------------------------------------------------------------------------------------------
// Objectives
// --------------------------------------------------------------------------------------------------
public void Event_FlagEvent(Event event, const char[] name, bool dontBroadcast)
{
	int client = event.GetInt("player");
	if (!IsPlayer(client))
		return;
	switch (event.GetInt("eventtype"))
	{
		case TF_FLAGEVENT_PICKEDUP: Stream_PushAction("flag_picked_up", client);
		case TF_FLAGEVENT_CAPTURED: Stream_PushAction("flag_captured", client);
		case TF_FLAGEVENT_DEFENDED: Stream_PushAction("flag_defended", client);
		case TF_FLAGEVENT_DROPPED:
		{
			// the flag a carrier drops by dying is the kill's, not something they did
			if (IsPlayerAlive(client))
				Stream_PushAction("flag_dropped", client);
		}
	}
}

public void Event_PointCaptured(Event event, const char[] name, bool dontBroadcast)
{
	// every capper is one character of the string: its client index
	char cappers[MAXPLAYERS + 1];
	event.GetString("cappers", cappers, sizeof(cappers));
	int length = strlen(cappers);
	for (int i = 0; i < length; i++)
	{
		int client = cappers[i];
		if (IsPlayer(client))
			Stream_PushAction("point_captured", client);
	}
	Stream_PushTeamReward("team_point_captured", event.GetInt("team"));
}

public void Event_CaptureBlocked(Event event, const char[] name, bool dontBroadcast)
{
	int blocker = event.GetInt("blocker");
	int victim = event.GetInt("victim");
	if (!IsPlayer(blocker))
		return;
	// a block by a kill names the capper who was killed, one by standing on the point names nobody
	if (IsPlayer(victim))
		Stream_PushPlayerAction("capture_blocked", blocker, victim);
	else
		Stream_PushAction("capture_blocked", blocker);
}

public void Event_BuiltObject(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	// a building carried somewhere else and put down again is not a new one
	if (client < 1 || IsRedeployed(event.GetInt("index")))
		return;
	switch (view_as<TFObjectType>(event.GetInt("object")))
	{
		case TFObject_Sentry:     Stream_PushAction(IsMiniBuilding(event.GetInt("index")) ? "built_minisentry" : "built_sentrygun", client);
		case TFObject_Dispenser:  Stream_PushAction("built_dispenser", client);
		case TFObject_Teleporter: Stream_PushAction("built_teleporter", client);
	}
}

public void Event_ObjectDestroyed(Event event, const char[] name, bool dontBroadcast)
{
	int owner = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	// an engineer who takes down their own building with the PDA destroyed nothing
	if (attacker < 1 || owner < 1 || attacker == owner)
		return;
	switch (view_as<TFObjectType>(event.GetInt("objecttype")))
	{
		case TFObject_Sentry:     Stream_PushPlayerAction(IsMiniBuilding(event.GetInt("index")) ? "destroyed_minisentry" : "destroyed_sentrygun", attacker, owner);
		case TFObject_Dispenser:  Stream_PushPlayerAction("destroyed_dispenser", attacker, owner);
		case TFObject_Teleporter: Stream_PushPlayerAction("destroyed_teleporter", attacker, owner);
		case TFObject_Sapper:     Stream_PushAction("sapper_removed", attacker);
	}
}

public void Event_SappedObject(Event event, const char[] name, bool dontBroadcast)
{
	int spy = GetClientOfUserId(event.GetInt("userid"));
	int owner = GetClientOfUserId(event.GetInt("ownerid"));
	if (spy > 0 && owner > 0)
		Stream_PushPlayerAction("sapper_placed", spy, owner);
}

bool IsRedeployed(int entity)
{
	return entity > MaxClients && IsValidEntity(entity) && HasEntProp(entity, Prop_Send, "m_bCarryDeploy")
		&& GetEntProp(entity, Prop_Send, "m_bCarryDeploy") != 0;
}

bool IsMiniBuilding(int entity)
{
	return entity > MaxClients && IsValidEntity(entity) && HasEntProp(entity, Prop_Send, "m_bMiniBuilding")
		&& GetEntProp(entity, Prop_Send, "m_bMiniBuilding") != 0;
}

public void Event_ChargeDeployed(Event event, const char[] name, bool dontBroadcast)
{
	int medic = GetClientOfUserId(event.GetInt("userid"));
	if (medic > 0)
		Stream_PushAction("charge_deployed", medic);
}

/** The round's three best players, as the game's own end-of-round panel shows them. */
public void Event_WinPanel(Event event, const char[] name, bool dontBroadcast)
{
	int first = event.GetInt("player_1"), second = event.GetInt("player_2"), third = event.GetInt("player_3");
	if (IsPlayer(first))
		Stream_PushAction("mvp_1", first);
	if (IsPlayer(second))
		Stream_PushAction("mvp_2", second);
	if (IsPlayer(third))
		Stream_PushAction("mvp_3", third);
}

public void Event_EscortScore(Event event, const char[] name, bool dontBroadcast)
{
	int client = event.GetInt("player");
	if (!IsPlayer(client))
		return;
	int points = event.GetInt("points");
	for (int i = 0; i < points && i < 10; i++)
		Stream_PushAction("escort_score", client);
}

// --------------------------------------------------------------------------------------------------
// What players do to each other
// --------------------------------------------------------------------------------------------------
public void Event_StealSandvich(Event event, const char[] name, bool dontBroadcast)
{
	int thief = GetClientOfUserId(event.GetInt("target"));
	int heavy = GetClientOfUserId(event.GetInt("owner"));
	if (thief > 0 && heavy > 0 && thief != heavy)
		Stream_PushPlayerAction("sandvich_stolen", thief, heavy);
}

public void Event_Stunned(Event event, const char[] name, bool dontBroadcast)
{
	int stunner = GetClientOfUserId(event.GetInt("stunner"));
	int victim = GetClientOfUserId(event.GetInt("victim"));
	if (stunner > 0 && victim > 0 && stunner != victim)
		Stream_PushPlayerAction("stun", stunner, victim);
}

/** Who threw a jar and who it covered, as client indexes: Jarate, but Mad Milk and the Gas Passer too. */
public Action Msg_Jarated(UserMsg msg_id, BfRead msg, const int[] players, int playersNum, bool reliable, bool init)
{
	int thrower = msg.ReadByte();
	int victim = msg.ReadByte();
	if (!IsPlayer(thrower) || !IsPlayer(victim) || thrower == victim || !TF2_IsPlayerInCondition(victim, TFCond_Jarated))
		return Plugin_Continue;
	DataPack pack = new DataPack();
	pack.WriteCell(GetClientUserId(thrower));
	pack.WriteCell(GetClientUserId(victim));
	RequestFrame(Frame_Jarated, pack);       // nothing is sent from inside a message hook
	return Plugin_Continue;
}

public void Frame_Jarated(DataPack pack)
{
	pack.Reset();
	int thrower = GetClientOfUserId(pack.ReadCell());
	int victim = GetClientOfUserId(pack.ReadCell());
	delete pack;
	if (thrower > 0 && victim > 0)
		Stream_PushPlayerAction("jarate", thrower, victim);
}

public void Event_Extinguished(Event event, const char[] name, bool dontBroadcast)
{
	int healer = event.GetInt("healer");
	int victim = event.GetInt("victim");
	if (IsPlayer(healer) && IsPlayer(victim) && healer != victim)
		Stream_PushPlayerAction("extinguished_teammate", healer, victim);
}

public void Event_Teleported(Event event, const char[] name, bool dontBroadcast)
{
	int user = GetClientOfUserId(event.GetInt("userid"));
	int builder = GetClientOfUserId(event.GetInt("builderid"));
	// an engineer using their own teleporter helped nobody
	if (user > 0 && builder > 0 && user != builder)
		Stream_PushPlayerAction("teleporter_used", builder, user);
}

public void Event_MedicDefended(Event event, const char[] name, bool dontBroadcast)
{
	int defender = GetClientOfUserId(event.GetInt("userid"));
	int medic = GetClientOfUserId(event.GetInt("medic"));
	if (defender > 0 && medic > 0 && defender != medic)
		Stream_PushPlayerAction("defended_medic", defender, medic);
}

public void Event_BuffBanner(Event event, const char[] name, bool dontBroadcast)
{
	int owner = GetClientOfUserId(event.GetInt("buff_owner"));
	if (owner > 0)
		Stream_PushAction("buff_deployed", owner);
}

/** A client index an event gives as is (not a userid), in game. */
bool IsPlayer(int client)
{
	return client > 0 && client <= MaxClients && IsClientInGame(client);
}
