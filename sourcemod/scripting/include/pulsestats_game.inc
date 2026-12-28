#if defined _pulsestats_game_included
	#endinput
#endif
#define _pulsestats_game_included

// cells (512 KB). The core hands the daemon's frames to the game plugins with Call_PushString - a notify to
// PulseStats_OnNotify, a report to an event callback, a reply to a request callback - which copies the string
// onto the plugin's own heap, where it is then decoded. #83 took away the 1 MB this include gave (the pack is no
// longer loaded by the plugins), and the default of about 16 KB is less than a notify of a full server's awards:
// "not enough space on the heap", and nothing was shown. The core forwards at most PS_FORWARD_MAX (256 KB).
#pragma dynamic 131072

/**
 * Helpers shared by the game plugins (pulsestats_css, pulsestats_zombie): register the schema, send events, show
 * what the daemon answers. Needs <pulsestats> and <multicolors>, and not sm-json: events are PulseStatsEvent and
 * the rest PulseStatsJson, both built by pulsestats_core.
 */

/** register {"type": "bundle", "bundle": <bundle>} */
stock void PulseStats_RegisterBundle(const char[] bundle)
{
	int size = strlen(bundle) + 48;
	char[] request = new char[size];
	FormatEx(request, size, "{\"type\":\"bundle\",\"bundle\":%s}", bundle);
	RequestManager.Register(request, PulseStats_OnRegistered);
}

/**
 * register {"type": "config", "config": [{"key": "css_zescape.human_damage_points", "default": 1}, ...]}: one item
 * per key of `values`, its value the default. `values` stays the caller's.
 */
stock void PulseStats_RegisterConfig(PulseStatsJson values)
{
	PulseStatsJsonArray items = new PulseStatsJsonArray();
	char key[128];
	char text[256];
	for (int i = 0; i < values.Length; i++)
	{
		values.GetKey(i, key, sizeof(key));
		PulseStatsJson item = new PulseStatsJson();
		item.SetString("key", key);
		switch (values.GetType(key))
		{
			case PulseStatsJson_Int:   item.SetInt("default", values.GetInt(key));
			case PulseStatsJson_Float: item.SetFloat("default", values.GetFloat(key));
			case PulseStatsJson_Bool:  item.SetBool("default", values.GetBool(key));
			case PulseStatsJson_String:
			{
				values.GetString(key, text, sizeof(text));
				item.SetString("default", text);
			}
			default:
			{
				item.Close();
				continue;
			}
		}
		items.PushObject(item);
	}

	PulseStatsJson request = new PulseStatsJson();
	request.SetString("type", "config");
	request.SetObject("config", items);
	PulseStats_SendJson("register", request, PulseStats_OnRegistered);
}

stock void PulseStats_OnRegistered(int request_id, bool success, const char[] response, any data)
{
	if (!success)
		LogError("PulseStats refused a registration: %s", response);
}

/** Report the event's newname after the game's player_changename event. */
stock void PulseStats_PushClientName(int client, const char[] name)
{
	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
		return;

	PulseStatsJson player = new PulseStatsJson();
	player.SetString("unique_id", id);
	player.SetString("name", name);
	PulseStatsJson push = new PulseStatsJson();
	push.SetString("type", "player");
	push.SetString("action", "name");
	push.SetObject("player", player);
	PulseStats_SendJson("push", push);
}

/**
 * Events are PulseStatsEvent (pulsestats.inc): built and encoded by the core, and queued with Send(). Send(true)
 * shows the notifications the daemon renders for the event - but only when it has any
 * (PulseStats_EventHasNotifications): they reach PulseStats_OnNotify, which the game plugin hands to
 * PulseStats_ShowConfiguredEvent. Send(false) never shows any.
 *
 *   PulseStatsEvent event = new PulseStatsEvent("player_death");
 *   if (!event.SetClient("victim", victim))
 *   {
 *       event.Cancel();
 *       return;
 *   }
 *   event.SetString("weapon", weapon);
 *   event.Send();
 */

/**
 * Team kills: a player killed by somebody on their own side is not a kill worth anything, it is a team kill
 * worth a penalty. The game plugins send it as `team_kill` INSTEAD of `player_death`, so no rule of a kill can
 * reward it - the skill, the kills, the weapon's kills, the headshot, the streaks - and the pack's `team_kill`
 * rules take the points away.
 *
 * Teams 0 and 1 are nobody's side (unassigned, spectators): a free-for-all puts everybody in 0, so nothing is a
 * team kill there. A game mode that puts every player on ONE real team and lets them fight sets
 * `sm_pulsestats_teamkills 0` (pulsestats_core). A game that plays team 1 says so with firstTeam.
 */
stock bool PulseStats_IsTeamKill(int attacker, int victim, int firstTeam = 2)
{
	if (attacker < 1 || victim < 1 || attacker == victim || attacker > MaxClients || victim > MaxClients)
		return false;
	if (!IsClientInGame(attacker) || !IsClientInGame(victim))
		return false;
	static ConVar cvTeamKills;
	if (cvTeamKills == null)
		cvTeamKills = FindConVar("sm_pulsestats_teamkills");
	if (cvTeamKills != null && !cvTeamKills.BoolValue)
		return false;
	int team = GetClientTeam(attacker);
	return team >= firstTeam && team == GetClientTeam(victim);
}

/**
 * Whether the daemon counts a kill of this victim: an event that names a bot is dropped unless the server includes
 * them (IncludeBotsInvoled). A headshot or a kill streak names the killer alone, so it would count without its kill.
 */
stock bool PulseStats_IsCountedVictim(int victim)
{
	return victim > 0 && victim <= MaxClients && IsClientInGame(victim)
		&& (!IsFakeClient(victim) || PulseStats_BotsCountWhenInvolved());
}

/** A team kill (see PulseStats_IsTeamKill): attacker, victim, the weapon and the map. Only worth points (#254). */
stock bool PulseStats_PushTeamKill(int attacker, int victim, const char[] weapon, const char[] map)
{
	if (!PulseStats_ShouldPushPoints("team_kill"))
		return false;
	PulseStatsEvent data = new PulseStatsEvent("team_kill");
	if (!data.SetClient("attacker", attacker) || !data.SetClient("victim", victim))
	{
		data.Cancel();
		return false;
	}
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetString("map", map);
	return data.Send();
}

/** Whether an event may have notifications to show. An older core cannot tell: then every event may. */
stock bool PulseStats_EventShowsSomething(const char[] name)
{
	return GetFeatureStatus(FeatureType_Native, "PulseStats_EventHasNotifications") != FeatureStatus_Available
		|| PulseStats_EventHasNotifications(name);
}

/**
 * Show only the recipient/broadcast templates rendered by the daemon: `result` is an event's report or a notify
 * ({"notifications": [{"recipient": "player" | "broadcast", "target_name": .., "message": ..}]}).
 */
stock void PulseStats_ShowConfiguredEvent(const char[] name, bool success, const char[] result, any data)
{
	#pragma unused name
	#pragma unused data
	if (!success)
		return;

	PulseStatsJson parsed = PulseStatsJson.Parse(result);
	if (parsed == null)
		return;
	// the whole report is freed whatever it holds: returning early once leaked it and its "changes" on every
	// event - ~2,100 handles a minute with 30 bots, until SourceMod ran out of them
	PulseStatsJsonArray notifications = PulseStats_GetJsonArray(parsed, "notifications");
	char recipient[64];
	char target[64];
	char message[1024];
	for (int i = 0; notifications != null && i < notifications.Length; i++)
	{
		PulseStatsJson notification = notifications.GetObject(i);
		if (notification == null
			|| !notification.GetString("recipient", recipient, sizeof(recipient))
			|| !notification.GetString("message", message, sizeof(message)))
			continue;
		if (StrEqual(recipient, "broadcast"))
		{
			CPrintToChatAll("%s", message);
			continue;
		}
		if (!notification.GetString("target_name", target, sizeof(target)))
			continue;
		int client = PulseStats_FindClient(target);
		if (client > 0 && IsClientInGame(client) && !IsFakeClient(client))
			CPrintToChat(client, "%s", message);
	}
	parsed.Close();
}

/** The client whose PulseStats id (PulseStats_GetClientId) is `id`, or 0. */
/**
 * Playing is being there: this client is not AFK, because the game just told you they did something.
 *
 * The core notices input by watching the buttons and the view angles CHANGE (pulsestats_core's
 * OnPlayerRunCmdPost). A player holding +attack at a steady angle changes neither - a sniper watching one
 * chokepoint, somebody being carried by a moving platform - so after sm_pulsestats_afk_time they were marked
 * AFK while they were in the middle of playing, and their session stopped counting that time as active. A
 * game plugin is the one being told that they hit somebody, so it is the one that can say otherwise.
 *
 * Call it for whatever in YOUR game proves a player is playing. Bots and clients who are not in game are
 * ignored, so a handler does not have to check.
 */
stock void PulseStats_MarkPlaying(int client)
{
	if (client >= 1 && client <= MaxClients && IsClientInGame(client) && !IsFakeClient(client))
		PulseStats_MarkClientActive(client);
}

stock int PulseStats_FindClient(const char[] id)
{
	char other[32];
	for (int client = 1; client <= MaxClients; client++)
	{
		if (PulseStats_GetClientId(client, other, sizeof(other)) && StrEqual(other, id))
			return client;
	}
	return 0;
}

/**
 * Set an info of this server's own entity: push {"type": "info", "entity_type": "server", "info_key": .., "value": ..}.
 * The info must exist (in the pack or the fallback bundle). Does nothing while PulseStats is not connected.
 */
stock void PulseStats_SetServerInfo(const char[] info_key, const char[] value)
{
	PulseStats_SetEntityInfo("server", "", info_key, value);
}

/** Push an info value for any entity identified by type and target name. */
stock void PulseStats_SetEntityInfo(const char[] entity_type, const char[] target_name, const char[] info_key, const char[] value)
{
	if (!PulseStats_IsReady())
		return;
	PulseStatsJson push = new PulseStatsJson();
	push.SetString("type", "info");
	push.SetString("entity_type", entity_type);
	if (target_name[0] != '\0')
		push.SetString("target_name", target_name);
	push.SetString("info_key", info_key);
	push.SetString("value", value);
	PulseStats_SendJson("push", push);
}

/** Push an info value for a player using the id known by PulseStats. */
stock void PulseStats_SetClientInfo(int client, const char[] info_key, const char[] value)
{
	char target_name[32];
	if (!PulseStats_GetClientId(client, target_name, sizeof(target_name)))
		return;
	PulseStats_SetEntityInfo("player", target_name, info_key, value);
}

/**
 * The current map as the server's "current_map" info (an entity_map info: rules read server.infos.current_map).
 * Call it on map start and from PulseStats_OnStart, after the schema is registered.
 */
stock void PulseStats_PushCurrentMap()
{
	char map[PLATFORM_MAX_PATH];
	GetCurrentMap(map, sizeof(map));
	PulseStats_SetServerInfo("current_map", map);
}

/** map_start / map_end with the map as the "map" role (the "map" period of the pack opens and closes on them). */
stock void PulseStats_PushMapEvent(const char[] name, const char[] map)
{
	// the lines still waiting were typed on the map that ends
	if (StrEqual(name, "map_end"))
		PulseStats_FlushChatBuffer();
	PulseStatsEvent event = new PulseStatsEvent(name);
	event.SetString("map", map);
	event.Send();
}

/**
 * Chat ("chat_message", entity type "chat", pack: games/css_default.json, games/css_default.json). Buffered locally and
 * pushed in one batch every sm_pulsestats_chat_batch_interval seconds (default 5) instead of one push per line, so
 * a chat flood cannot spike the event rate. Call PulseStats_HookChat() once from OnPluginStart to enable it.
 * sm_pulsestats_chat 0 sends no chat at all: for a community that does not want its chat kept anywhere.
 */
enum struct PulseStatsChatMessage
{
	char playerId[32];        // the id as it was when the line was typed: who left since still said it
	char text[192];
}

ArrayList g_alPulseStatsChatBuffer;
ConVar g_cvPulseStatsChatBatchInterval;
ConVar g_cvPulseStatsChat;
int g_iPulseStatsChatCounter;

stock void PulseStats_HookChat()
{
	g_alPulseStatsChatBuffer = new ArrayList(sizeof(PulseStatsChatMessage));
	g_cvPulseStatsChatBatchInterval = CreateConVar("sm_pulsestats_chat_batch_interval", "5.0",
		"Seconds between chat-message batches sent to PulseStats.", _, true, 1.0);
	g_cvPulseStatsChat = CreateConVar("sm_pulsestats_chat", "1",
		"Send the chat to PulseStats (chat_message). 0 sends none: nothing of the chat leaves the server.", _, true, 0.0, true, 1.0);
	HookEvent("player_say", PulseStats_Event_PlayerSay);
	CreateTimer(g_cvPulseStatsChatBatchInterval.FloatValue, PulseStats_Timer_FlushChat);
}

public void PulseStats_Event_PlayerSay(Event event, const char[] name, bool dontBroadcast)
{
	if (!g_cvPulseStatsChat.BoolValue)
		return;

	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return;

	char text[192];
	event.GetString("text", text, sizeof(text));
	if (text[0] == '\0')
		return;

	PulseStatsChatMessage message;
	if (!PulseStats_GetClientId(client, message.playerId, sizeof(PulseStatsChatMessage::playerId)))
		return;
	strcopy(message.text, sizeof(message.text), text);
	g_alPulseStatsChatBuffer.PushArray(message);
}

public Action PulseStats_Timer_FlushChat(Handle timer)
{
	PulseStats_FlushChatBuffer();
	// re-read every tick: a changed sm_pulsestats_chat_batch_interval takes effect on the next flush
	CreateTimer(g_cvPulseStatsChatBatchInterval.FloatValue, PulseStats_Timer_FlushChat);
	return Plugin_Stop;
}

stock void PulseStats_FlushChatBuffer()
{
	// null: a plugin that sends no chat (PulseStats_HookChat was not called)
	int count = g_alPulseStatsChatBuffer != null ? g_alPulseStatsChatBuffer.Length : 0;
	if (count <= 0)
		return;
	// turned off with lines still waiting: they go nowhere
	if (!g_cvPulseStatsChat.BoolValue)
	{
		g_alPulseStatsChatBuffer.Clear();
		return;
	}

	PulseStatsChatMessage message;
	for (int i = 0; i < count; i++)
	{
		g_alPulseStatsChatBuffer.GetArray(i, message);
		PulseStats_PushChatMessage(message.playerId, message.text);
	}
	g_alPulseStatsChatBuffer.Clear();
}

/** One buffered line: {"player": .., "chat": "<generated id>", "text": ..}. No notification: chat isn't shown back. */
stock bool PulseStats_PushChatMessage(const char[] playerId, const char[] text)
{
	PulseStatsEvent event = new PulseStatsEvent("chat_message");
	event.SetString("player", playerId);
	char id[32];
	FormatEx(id, sizeof(id), "%d.%d", GetTime(), g_iPulseStatsChatCounter++);
	event.SetString("chat", id);
	event.SetString("text", text);
	return event.Send();
}

/**
 * Hits ("player_hurt"), added up before they are sent (issue #161).
 *
 * A player emptying a P90 into a zombie is ten player_hurt a second, and each one used to be an event of its own:
 * a seq in the core's queue, a row in pulsestats_events, a pass of every player_hurt rule in the daemon. A game
 * plugin keeps them here instead, one line per attacker, victim, weapon and hitgroup that adds up the hits and the
 * damage, and sends each line as ONE player_hurt carrying `hits` and the summed `damage`. The packs count a hit with
 * `event.hits` and damage with `event.damage` (games/css_default.json, games/css_ze.json), so a line of 12 hits
 * ends in exactly the totals 12 events would have: the line keeps the hitgroup and the weapon, which are what
 * the rules tell hits apart by.
 *
 * Use: PulseStats_InitHits() once from OnPluginStart, PulseStats_AddHit() from the game's player_hurt, and push
 * the lines PulseStats_TakeHits() hands back - every sm_pulsestats_hits_interval seconds, and before anything whose
 * rules should see that damage first (a death, a round or a map that ends, a player who leaves).
 */
enum struct PulseStatsHits
{
	int attacker;             // userid, 0 for the world: what a flush for one client matches
	int victim;               // userid
	char attackerId[32];      // the ids as they were when the line started, so a player who leaves keeps their
	char victimId[32];        // damage; "" for the world
	char weapon[32];          // "" when the game plugin does not send one
	int hitgroup;
	int hits;
	int damage;
}

ArrayList g_alPulseStatsHits;
StringMap g_smPulseStatsHits;     // PulseStats_HitKey() -> the line's index in g_alPulseStatsHits
ConVar g_cvPulseStatsHitsInterval;

stock void PulseStats_InitHits()
{
	g_alPulseStatsHits = new ArrayList(sizeof(PulseStatsHits));
	g_smPulseStatsHits = new StringMap();
	g_cvPulseStatsHitsInterval = CreateConVar("sm_pulsestats_hits_interval", "1.0",
		"Seconds hits are added up per attacker, victim, weapon and hitgroup before they are sent as one player_hurt.",
		_, true, 0.1, true, 10.0);
}

/** How long until the next flush: the game plugin's timer re-reads it every time, like the chat batch. */
stock float PulseStats_HitsInterval()
{
	return g_cvPulseStatsHitsInterval.FloatValue;
}

stock void PulseStats_HitKey(int attacker, int victim, int hitgroup, const char[] weapon, char[] key, int maxlen)
{
	FormatEx(key, maxlen, "%d:%d:%d:%s", attacker, victim, hitgroup, weapon);
}

/**
 * Add one hit to its line. `attacker` 0 is the world (a fall); `weapon` "" sends no weapon.
 * False (nothing added) for negative damage, a player hurting themselves (their own grenade: no
 * hit on anybody, and it counted as one in the attacker's hits, damage and accuracy), or a victim or a player
 * attacker who has no PulseStats id.
 */
stock bool PulseStats_AddHit(int attacker, int victim, const char[] weapon, int hitgroup, int damage)
{
	if (damage < 0 || victim < 1 || victim > MaxClients || !IsClientInGame(victim) || attacker == victim
		|| attacker < 0 || attacker > MaxClients || (attacker > 0 && !IsClientInGame(attacker)))
		return false;

	int attackerUserid = attacker > 0 ? GetClientUserId(attacker) : 0;
	int victimUserid = GetClientUserId(victim);
	char key[96];
	PulseStats_HitKey(attackerUserid, victimUserid, hitgroup, weapon, key, sizeof(key));

	PulseStatsHits hit;
	int index;
	if (g_smPulseStatsHits.GetValue(key, index))
	{
		g_alPulseStatsHits.GetArray(index, hit);
		hit.hits++;
		hit.damage += damage;
		g_alPulseStatsHits.SetArray(index, hit);
		return true;
	}

	// the ids are only read for a new line: the other hits of the second are an int compare and an add
	if (!PulseStats_GetClientId(victim, hit.victimId, sizeof(PulseStatsHits::victimId))
		|| (attacker > 0 && !PulseStats_GetClientId(attacker, hit.attackerId, sizeof(PulseStatsHits::attackerId))))
		return false;

	hit.attacker = attackerUserid;
	hit.victim = victimUserid;
	strcopy(hit.weapon, sizeof(PulseStatsHits::weapon), weapon);
	hit.hitgroup = hitgroup;
	hit.hits = 1;
	hit.damage = damage;
	g_smPulseStatsHits.SetValue(key, g_alPulseStatsHits.PushArray(hit));
	return true;
}

/**
 * Take the lines to send out of the store, in the order they started: every line (client 0), or only the ones this
 * client is the attacker or the victim of. The caller pushes each one and deletes the list.
 */
stock ArrayList PulseStats_TakeHits(int client = 0)
{
	ArrayList taken;
	if (client == 0)
	{
		taken = g_alPulseStatsHits;
		g_alPulseStatsHits = new ArrayList(sizeof(PulseStatsHits));
		g_smPulseStatsHits.Clear();
		return taken;
	}

	taken = new ArrayList(sizeof(PulseStatsHits));
	if (client < 1 || client > MaxClients || !IsClientConnected(client) || g_alPulseStatsHits.Length == 0)
		return taken;

	int userid = GetClientUserId(client);
	ArrayList kept = new ArrayList(sizeof(PulseStatsHits));
	PulseStatsHits hit;
	char key[96];
	g_smPulseStatsHits.Clear();
	for (int i = 0; i < g_alPulseStatsHits.Length; i++)
	{
		g_alPulseStatsHits.GetArray(i, hit);
		if (hit.attacker == userid || hit.victim == userid)
		{
			taken.PushArray(hit);
			continue;
		}
		// the lines that stay move up: their index in the map moves with them
		PulseStats_HitKey(hit.attacker, hit.victim, hit.hitgroup, hit.weapon, key, sizeof(key));
		g_smPulseStatsHits.SetValue(key, kept.PushArray(hit));
	}
	delete g_alPulseStatsHits;
	g_alPulseStatsHits = kept;
	return taken;
}
