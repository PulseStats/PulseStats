#if defined _pulsestats_included
	#endinput
#endif
#define _pulsestats_included

/**
 * PulseStats core API, for game plugins (pulsestats_css, pulsestats_css_ze...).
 *
 * The core plugin (pulsestats_core) owns the connection to the PulseStats daemon: authentication, heartbeat,
 * reconnection, framing, request ids, and the player connect/disconnect/state pushes. A game plugin only:
 *   1. registers its schema in PulseStats_OnStart() (it is called after EVERY (re)connection; registering the same
 *      definition again costs nothing on the daemon side),
 *   2. pushes what happens with PulseStats_PushEvent().
 *
 * Every `request_data` is the JSON object of the request's own section, as documented in the README "Protocol":
 *   RequestManager.Register("{\"type\":\"stat\",\"stat\":{...}}")   ->  {"method":"register","register":{...}}
 */

/**
 * Called with the daemon's reply to a request.
 *
 * @param request_id   The id returned when the request was sent.
 * @param success      The daemon's "success" field (false too when the connection was lost before the reply).
 * @param response     The whole reply as JSON: {"request_id":..,"success":..,"data":{..}} or {..,"error":{"message":".."}}.
 * @param data         The value given when the request was sent.
 */
typedef PulseStats_RequestCallback = function void (int request_id, bool success, const char[] response, any data);

methodmap RequestManager
{
	/**
	 * Send a request. Returns its request id (> 0), or 0 when PulseStats is not connected or `request_data` is not
	 * a JSON object (an error is logged).
	 */
	public static native int Register(const char[] request_data, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
	public static native int Push(const char[] request_data, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
	public static native int Get(const char[] request_data, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
	public static native int Trigger(const char[] request_data, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
	public static native int Edit(const char[] request_data, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
	public static native int Ping(PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0);
}

/**
 * Called once for an event queued with a callback (PulseStats_PushEvent): with the daemon's report when it answered the
 * push that carried the event, or without it when the event could not be reported.
 *
 * @param name      The event's name.
 * @param success   True when the daemon processed the event ("status": "processed").
 * @param result    The event's result as JSON:
 *                    {"seq": 42, "status": "processed", "changes": [{"entity_type": "player", "target_name": "7656...",
 *                     "stat_key": "skill", "display_name": "Skill", "old": 1000, "new": 1005}, ...]}
 *                  `changes` has the stats asked for in `report` that moved, for every participant of the event (the
 *                  attacker and the victim of a kill...). Other statuses, with an empty `changes`:
 *                    "error"      the daemon refused the event ("error" says why);
 *                    "failed"     the connection was lost before the reply: the event is sent again after the
 *                                 reconnection, without its callback;
 *                    "duplicate"  the daemon had already processed it (its changes were in a reply that was lost);
 *                    "dropped"    the queue was full (sm_pulsestats_queue_size) before it could be sent.
 * @param data      The value given to PulseStats_PushEvent.
 */
typedef PulseStats_EventCallback = function void (const char[] name, bool success, const char[] result, any data);

/**
 * Queue an event for the daemon. Events get a sequence number and are sent in batches; after a reconnection the
 * ones the daemon has not processed are sent again (the daemon ignores duplicates). Works while disconnected too:
 * the queue keeps the most recent events (sm_pulsestats_queue_size).
 *
 * A batch carries many events under one request id, so a callback is given per event: the core remembers the seq of
 * each event that has one, and the daemon's reply has a report per event (matched by seq). The callback runs once the
 * daemon answered, a fraction of a second after the event (later when it was queued while disconnected).
 *
 * @param name         Event name, e.g. "player_death".
 * @param data_json    The event's data as a JSON object, e.g. {"attacker":"7656...","victim":"7656...","headshot":true}.
 * @param callback     Called with the event's result (see PulseStats_EventCallback). INVALID_FUNCTION = no result.
 * @param data         Passed to the callback.
 * @param report       With a callback, the stats whose changes the result lists, separated by commas or spaces:
 *                     "skill", "skill, infect_points", "player.kills" (one entity type: not the weapon's kills);
 *                     "*" = every leaderboard stat; "" = no change, only the status.
 * @return             False when the data is not a JSON object or is too long, or the report is invalid (an error is logged).
 */
native bool PulseStats_PushEvent(const char[] name, const char[] data_json = "{}", PulseStats_EventCallback callback = INVALID_FUNCTION, any data = 0, const char[] report = "");

/** True once the daemon accepted this server's token (and until the connection is lost). */
native bool PulseStats_IsReady();

/** This server's id in the daemon, or -1 when not connected. */
native int PulseStats_GetServerId();

/** The stat key used to rank players for this server, or an empty string when unset. */
native bool PulseStats_GetServerMainPlayerStat(char[] buffer, int maxlen);

/**
 * Connected and authenticated. Register your entity types / infos / stats / events here.
 * The core has already pushed every connected player and max_players when this is called. The map is up to the game
 * plugin: PulseStats_PushCurrentMap() (pulsestats_game.inc) sets the server's "current_map" info.
 */
forward void PulseStats_OnStart(int server_id);

/** The connection to the daemon was lost (the core reconnects by itself). Pending requests got success = false. */
forward void PulseStats_OnStop();

/**
 * Notifications of an event the daemon fired itself (period_start, period_end, award_given, player_connect...): no
 * event push waits for them, so the daemon sends them on their own.
 *
 * @param event_name   The daemon's event, e.g. "award_given".
 * @param result       {"event": "...", "notifications": [{"recipient": "player", "target_name": "7656...", "message": "..."}]},
 *                     what PulseStats_ShowConfiguredEvent (pulsestats_game.inc) reads.
 */
forward void PulseStats_OnNotify(const char[] event_name, const char[] result);

/**
 * The id the daemon knows a client by: the SteamID64 for a player, "BOT_<name>" for a bot.
 * Returns false when the client is not in game or not authorized yet.
 */
stock bool PulseStats_GetClientId(int client, char[] buffer, int maxlen)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return false;
	if (IsFakeClient(client))
	{
		char name[MAX_NAME_LENGTH];
		if (!GetClientName(client, name, sizeof(name)))
			return false;

		FormatEx(buffer, maxlen, "BOT_%s", name);
		return true;
	}
	return GetClientAuthId(client, AuthId_SteamID64, buffer, maxlen);
}

#if !defined PULSESTATS_CORE
public SharedPlugin __pl_pulsestats =
{
	name = "pulsestats",
	file = "pulsestats_core.smx",
#if defined REQUIRE_PLUGIN
	required = 1,
#else
	required = 0,
#endif
};

#if !defined REQUIRE_PLUGIN
public void __pl_pulsestats_SetNTVOptional()
{
	MarkNativeAsOptional("RequestManager.Register");
	MarkNativeAsOptional("RequestManager.Push");
	MarkNativeAsOptional("RequestManager.Get");
	MarkNativeAsOptional("RequestManager.Trigger");
	MarkNativeAsOptional("RequestManager.Edit");
	MarkNativeAsOptional("RequestManager.Ping");
	MarkNativeAsOptional("PulseStats_PushEvent");
	MarkNativeAsOptional("PulseStats_IsReady");
	MarkNativeAsOptional("PulseStats_GetServerId");
	MarkNativeAsOptional("PulseStats_GetServerMainPlayerStat");
}
#endif
#endif
