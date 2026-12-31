#if defined _pulsestats_included
	#endinput
#endif
#define _pulsestats_included

// The PulseStats version: the daemon, the website and these plugins share it (tools/version.py sets it).
#define PULSESTATS_VERSION "1.5.10"

/**
 * PulseStats core API, for game plugins (pulsestats_css, pulsestats_css_ze...).
 *
 * The core plugin (pulsestats_core) owns the connection to the PulseStats daemon: authentication, heartbeat,
 * reconnection, framing, request ids, and the player connect/disconnect/state pushes. A game plugin only:
 *   1. registers its schema in PulseStats_OnStart() (it is called after EVERY (re)connection; registering the same
 *      definition again costs nothing on the daemon side),
 *   2. pushes what happens with PulseStats_PushEvent().
 *
 * Every `request_data` is the JSON object of the request's own section, as documented in "Protocol":
 *   RequestManager.Register("{\"type\":\"stat\",\"stat\":{...}}")   ->  {"method":"register","register":{...}}
 * Built with PulseStatsJson, PulseStats_SendJson does the encoding (below): no plugin but the core needs sm-json.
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
 *                  `changes` has the stats that notifications have.
 *                    "error"      the daemon refused the event ("error" says why);
 *                    "failed"     the connection was lost before the reply: the event is sent again after the
 *                                 reconnection, without its callback;
 *                    "duplicate"  the daemon had already processed it (its changes were in a reply that was lost);
 *                    "dropped"    the queue was full (sm_pulsestats_queue_size) before it could be sent, or the
 *                                 ranking was paused and the daemon is too old for the pause: a paused event is
 *                                 then never queued, and its callback runs on the next frame. Also every event
 *                                 queued on a startup map that the server left within sm_pulsestats_start_hold
 *                                 seconds of starting: none of that map is sent, whichever plugin queued it.
 * @param data      The value given to PulseStats_PushEvent.
 */
typedef PulseStats_EventCallback = function void (const char[] name, bool success, const char[] result, any data);

/**
 * Queue an event for the daemon. Events get a sequence number and are sent in batches; after a reconnection the
 * ones the daemon has not processed are sent again (the daemon ignores duplicates). Works while disconnected too:
 * the queue keeps the most recent events (sm_pulsestats_queue_size). At a server start nothing is sent for
 * sm_pulsestats_start_hold seconds (10): the events keep their own time, and are dropped if the startup map ends
 * within them. The drop happens as the next map loads: an event queued from OnPluginStart by a plugin loaded at that
 * map change, or from an OnMapInit that runs before the core's, is dropped with them. Unloading or reloading
 * pulsestats_core during the hold loses what it held (as it loses events queued while disconnected).
 *
 * A batch carries many events under one request id, so a callback is given per event: the core remembers the seq of
 * each event that has one, and the daemon's reply has a report per event (matched by seq). The callback runs once the
 * daemon answered, a fraction of a second after the event (later when it was queued while disconnected
 * or during the start hold).
 *
 * @param name         Event name, e.g. "player_death".
 * @param data_json    The event's data as a JSON object, e.g. {"attacker":"7656...","victim":"7656...","headshot":true}.
 * @param callback     Called with the event's result (see PulseStats_EventCallback). INVALID_FUNCTION = no result.
 * @param data         Passed to the callback.
 * @param encoded      Not used any more: data_json is always parsed before it is queued. PulseStatsEvent needs no such
 *                     check, and is the cheaper way to send an event.
 * @return             False when the data is not a JSON object or is too long.
 */
native bool PulseStats_PushEvent(const char[] name, const char[] data_json = "{}", PulseStats_EventCallback callback = INVALID_FUNCTION, any data = 0, bool encoded = false);

/**
 * ------------------------------------------------------------------------------------------------
 * PulseStatsEvent: an event built without sm-json
 * ------------------------------------------------------------------------------------------------
 * How every plugin sends an event - PulseStats' own game plugins and others (BossHP, say): the core builds and
 * encodes the JSON, so `#include <pulsestats>` is all they need.
 *
 *   PulseStatsEvent event = new PulseStatsEvent("boss_dead");
 *   event.SetString("boss", name);
 *   event.SetInt("humans_count", humans);
 *   if (!event.SetClient("attacker", client))      // false for a client without a PulseStats id
 *   {
 *       event.Cancel();
 *       return;
 *   }
 *   event.Send();
 *
 * Every event that is created must be sent or cancelled: both free it, and using it after that is an error.
 * Whatever a plugin is still building when it is unloaded is freed with it. The data is limited to what
 * PulseStats_PushEvent takes (767 bytes encoded).
 *
 * Check the core is there before creating one: GetFeatureStatus(FeatureType_Native, "PulseStatsEvent.Send").
 */
methodmap PulseStatsEvent __nullable__
{
	/** Start an event called `name` (letters, digits and _, starting with a letter). */
	public native PulseStatsEvent(const char[] name);

	public native bool SetString(const char[] key, const char[] value);
	public native bool SetInt(const char[] key, int value);
	public native bool SetFloat(const char[] key, float value);
	public native bool SetBool(const char[] key, bool value);

	/** data[key] = the client's PulseStats id. False (nothing set) for world / an invalid or unauthorized client. */
	public native bool SetClient(const char[] key, int client);

	/**
	 * Queue the event (see PulseStats_PushEvent) and free it.
	 *
	 * @param notify   Show the notifications the daemon renders for it: they reach PulseStats_OnNotify, which
	 *                 the game plugin (pulsestats_css, pulsestats_zombie) prints.
	 * @return         False when its data is too long: nothing is sent.
	 */
	public native bool Send(bool notify = true);

	/** Free the event without sending it. */
	public native void Cancel();
}

/**
 * ------------------------------------------------------------------------------------------------
 * PulseStatsJson: JSON without sm-json
 * ------------------------------------------------------------------------------------------------
 * The core parses, builds and encodes JSON for the other plugins, so only pulsestats_core needs sm-json. A
 * request is built with it, a reply read with it:
 *
 *   PulseStatsJson get = new PulseStatsJson();
 *   get.SetString("type", "rank");
 *   get.SetString("target_name", id);
 *   PulseStats_SendJson("get", get, OnRank);          // encodes it, sends it and closes it
 *
 *   public void OnRank(int request_id, bool success, const char[] response, any data)
 *   {
 *       PulseStatsJson reply = PulseStatsJson.Parse(response);
 *       PulseStatsJson result = reply != null ? reply.GetObject("data") : null;
 *       int position = result != null ? result.GetInt("position", 0) : 0;
 *       PulseStatsJsonArray rows = PulseStats_GetJsonArray(result, "rows");
 *       for (int i = 0; rows != null && i < rows.Length; i++)
 *       {
 *           PulseStatsJson row = rows.GetObject(i);
 *           ...
 *       }
 *       if (reply != null)
 *           reply.Close();                               // the whole tree: result, rows and every row with it
 *   }
 *
 * A value is the core's, and the plugin holds its id. An object or an array the plugin CREATES (new,
 * Parse) is a root, which it closes with Close() (not delete: the handle is not the plugin's). One it GETS out of
 * another (GetObject, PulseStats_GetJsonArray) is a part of that root and is freed with it - closing a part does nothing. A root
 * given to SetObject / PushObject becomes a part of the tree it is put in. Whatever a plugin still holds when it
 * is unloaded is freed with it.
 *
 * Check the core is there before using it: GetFeatureStatus(FeatureType_Native, "PulseStatsJson.Parse").
 */
enum PulseStatsJsonType
{
	PulseStatsJson_Invalid = -1,          // no such key or index
	PulseStatsJson_String = 0,
	PulseStatsJson_Int,
	PulseStatsJson_Int64,                 // a number too large for an int: GetInt64
	PulseStatsJson_Float,
	PulseStatsJson_Bool,
	PulseStatsJson_Object                 // an object, an array (IsArray) or null (GetObject returns null)
}

methodmap PulseStatsJson __nullable__
{
	/** A new, empty object. */
	public native PulseStatsJson();

	/** Parse JSON text: the object or array it is, or null when it is not valid JSON. */
	public static native PulseStatsJson Parse(const char[] text);

	/** Free it with everything in it (a root). A part of another tree is freed with that tree: this does nothing. */
	public native void Close();

	/** How many keys an object has, how many elements an array has. */
	property int Length
	{
		public native get();
	}

	/** True for an array (view_as<PulseStatsJsonArray> it to read it by index). */
	property bool IsArray
	{
		public native get();
	}

	/** The key at this position, in the order they were set (or parsed). */
	public native bool GetKey(int index, char[] buffer, int maxlen);

	public native bool HasKey(const char[] key);
	public native PulseStatsJsonType GetType(const char[] key);
	public native bool GetString(const char[] key, char[] buffer, int maxlen);
	public native int GetInt(const char[] key, int defaultValue = -1);
	public native bool GetInt64(const char[] key, int value[2]);
	public native float GetFloat(const char[] key, float defaultValue = -1.0);
	public native bool GetBool(const char[] key, bool defaultValue = false);

	/** The object (or array) at "key", a part of this tree; null when there is none. */
	public native PulseStatsJson GetObject(const char[] key);

	public native bool SetString(const char[] key, const char[] value);
	public native bool SetInt(const char[] key, int value);
	public native bool SetFloat(const char[] key, float value);
	public native bool SetBool(const char[] key, bool value);

	/** data[key] = the client's PulseStats id. False (nothing set) for world / an invalid or unauthorized client. */
	public native bool SetClient(const char[] key, int client);

	/** Put a root (new PulseStatsJson / PulseStatsJsonArray) at "key": it is a part of this tree from now on. */
	public native bool SetObject(const char[] key, PulseStatsJson value);

	/** The size of the encoded text, without its terminating zero: a buffer of this + 1 fits it. */
	public native int EncodeSize();

	/** Encode it. False (and nothing written) when the buffer is too small for it. */
	public native bool Encode(char[] buffer, int maxlen);
}

methodmap PulseStatsJsonArray < PulseStatsJson
{
	/** A new, empty array. */
	public native PulseStatsJsonArray();

	public native PulseStatsJsonType GetType(int index);
	public native bool GetString(int index, char[] buffer, int maxlen);
	public native int GetInt(int index, int defaultValue = -1);
	public native bool GetInt64(int index, int value[2]);
	public native float GetFloat(int index, float defaultValue = -1.0);
	public native bool GetBool(int index, bool defaultValue = false);

	/** The object (or array) at "index", a part of this tree; null when there is none. */
	public native PulseStatsJson GetObject(int index);

	public native int PushString(const char[] value);
	public native int PushInt(int value);
	public native int PushFloat(float value);
	public native int PushBool(bool value);

	/** Append a root: it is a part of this tree from now on. Returns its index, -1 on failure. */
	public native int PushObject(PulseStatsJson value);
}

/** Close `json` when it is not null, and set it to null. */
stock void PulseStats_CloseJson(PulseStatsJson &json)
{
	if (json != null)
		json.Close();
	json = null;
}

/** The array at "key" of an object, a part of its tree; null when there is none or it is not an array. */
stock PulseStatsJsonArray PulseStats_GetJsonArray(PulseStatsJson json, const char[] key)
{
	PulseStatsJson value = json != null ? json.GetObject(key) : null;
	return value != null && value.IsArray ? view_as<PulseStatsJsonArray>(value) : null;
}

/**
 * Send a request built with PulseStatsJson and close it. "method" is the request's: "get", "push", "register",
 * "trigger" or "edit" (RequestManager). Returns the request id, 0 when it was not sent.
 */
stock int PulseStats_SendJson(const char[] method, PulseStatsJson request, PulseStats_RequestCallback callback = INVALID_FUNCTION, any data = 0)
{
	int size = request.EncodeSize() + 1;
	char[] encoded = new char[size];
	bool whole = request.Encode(encoded, size);
	request.Close();
	if (!whole)
		return 0;
	if (StrEqual(method, "get"))
		return RequestManager.Get(encoded, callback, data);
	if (StrEqual(method, "push"))
		return RequestManager.Push(encoded, callback, data);
	if (StrEqual(method, "register"))
		return RequestManager.Register(encoded, callback, data);
	if (StrEqual(method, "trigger"))
		return RequestManager.Trigger(encoded, callback, data);
	if (StrEqual(method, "edit"))
		return RequestManager.Edit(encoded, callback, data);
	return 0;
}

/** True once the daemon accepted this server's token (and until the connection is lost). */
native bool PulseStats_IsReady();

/** This server's id in the daemon, or -1 when not connected. */
native int PulseStats_GetServerId();

/** The stat key used to rank players for this server, or an empty string when unset. */
native bool PulseStats_GetServerMainPlayerStat(char[] buffer, int maxlen);

/**
 * ------------------------------------------------------------------------------------------------
 * MinPlayers: is anything being counted right now? (#254)
 * ------------------------------------------------------------------------------------------------
 * The daemon counts no stats while fewer than `MinPlayers` are on the server. It says so in the handshake and
 * again whenever the answer changes, so a game plugin can stop building the JSON and sending the request for
 * what would be dropped - a death, an infection, a batch of hits - instead of paying a frame and a round trip
 * for nothing.
 *
 * What a plugin holds back is its own decision, and the line to draw is **the events that are only worth
 * points**. The ones that carry STATE must keep going whatever the count is, because the daemon's info rules
 * run below MinPlayers and the periods still open and close: a map or round starting and ending, a team
 * change, the scoreboard, a chat line, a player connecting. `PulseStats_ShouldPushPoints` is the test, and it
 * already lets through what the daemon counts anyway (an event type with `ignore_min_players`, such as a boss
 * fight) - ask with the event's name rather than keeping a list of exceptions.
 */

/** True while the daemon is counting stats: at least `MinPlayers` are on the server. */
native bool PulseStats_AreStatsCounted();

/** `MinPlayers` of this server. 0 (the default) means nothing is ever held back. */
native int PulseStats_GetMinPlayers();

/**
 * How many players `MinPlayers` is compared with right now: the players who are playing (not AFK, not
 * spectating) while `MinPlayersActive` is on, the bots among them only when `MinPlayersBot` is.
 */
native int PulseStats_GetCountedPlayers();

/** `IncludeBotsPlayers`: whether a bot is a player with stats of its own. */
native bool PulseStats_BotsCountAsPlayers();

/** `IncludeBotsInvoled`: whether an event with a bot in it is processed at all. */
native bool PulseStats_BotsCountWhenInvolved();

/** True when the daemon counts this event however empty the server is (its type says `ignore_min_players`). */
native bool PulseStats_EventCountsWhenEmpty(const char[] name);

/**
 * False when the daemon said that no rule of this event has a notification (`notify_events`): the reply to its
 * push has no report, so a callback that only shows notifications (PulseStats_ShowConfiguredEvent) has nothing
 * to show and is better not attached. True until the daemon says, and always with an older daemon.
 */
native bool PulseStats_EventHasNotifications(const char[] name);

/** Count one event held back, for `sm_pulsestats_status`. Returns how many have been held back so far. */
native int PulseStats_NoteHeldEvent();

/**
 * True during the warmup at the start of a map (#384), set by `sm_pulsestats_warmup_mode`: -1 none, 0 the first
 * round (until the round_start after the first round_end; CS:S, CS:GO, TF2 and DoD:S only), N the first N seconds.
 * Nothing is worth points then, not even an `ignore_min_players` event: `PulseStats_ShouldPushPoints` already says no.
 */
native bool PulseStats_IsWarmup();

/**
 * ------------------------------------------------------------------------------------------------
 * The ranking pause of an event (#753)
 * ------------------------------------------------------------------------------------------------
 * While it is on, nothing played counts: no points, kills, deaths, playtime, streaks, awards, badges, records,
 * round or map counters and no rank announcement - and no award is ever worked out from it afterwards. The
 * plugins stay loaded and everything else works: sessions (who is online), `!rank` and `!top` reading the data
 * there is, these natives and forwards.
 *
 * There is ONE pause, set by `sm_pulsestats_paused`, `sm_pulsestats_pause [1|0]` and the native below alike: the
 * last writer wins. An admin can always end it by hand, whatever started it. A plugin that pauses for its own
 * reason and wants to leave a manual pause alone resumes only a pause it started (SetRankingPaused returned true).
 *
 * The events queued while it is on are flagged, and its start and end are items of the event queue: what was
 * queued before it counts, what was queued during it does not, resent after a reconnection or not.
 */

/** True while the ranking is paused. */
native bool PulseStats_IsRankingPaused();

/**
 * Pause (true) or resume (false) the ranking, at once: every event queued after the call is on the new side.
 *
 * Pausing while paused changes nothing - no second message, no forward - but RENEWS the pause for
 * `sm_pulsestats_pause_map_grace`: a pause carried into a new map ends that many minutes after it started unless
 * it was renewed on it. Resuming while not paused does nothing.
 *
 * @param paused     True to pause, false to resume.
 * @return           True when the state changed.
 */
native bool PulseStats_SetRankingPaused(bool paused);

/** Unix time the current pause began, 0 when the ranking is not paused (a reload of the core restarts it). */
native int PulseStats_GetRankingPausedSince();

/** PulseStats_IsRankingPaused(), or false with an older core that has no pause. */
stock bool PulseStats_IsPausedNow()
{
	return GetFeatureStatus(FeatureType_Native, "PulseStats_IsRankingPaused") == FeatureStatus_Available
		&& PulseStats_IsRankingPaused();
}

/**
 * Should this event be pushed at all? False when the daemon would count nothing of it.
 *
 * Use it for an event whose only purpose is points, and before building its data rather than after: the
 * saving is the JSON object and the request, not the call. An event counted whatever the count is
 * (`ignore_min_players`) always passes.
 *
 *   if (!PulseStats_ShouldPushPoints("player_death"))
 *       return;
 */
stock bool PulseStats_ShouldPushPoints(const char[] name)
{
	// the ranking pause of an event (#753): nothing at all, and nothing to count as held back by MinPlayers
	if (PulseStats_IsPausedNow())
		return false;
	// the warmup (#384) holds everything back; an older core has no such native and no warmup
	bool warmup = GetFeatureStatus(FeatureType_Native, "PulseStats_IsWarmup") == FeatureStatus_Available
		&& PulseStats_IsWarmup();
	if (!warmup && (PulseStats_AreStatsCounted() || PulseStats_EventCountsWhenEmpty(name)))
		return true;
	PulseStats_NoteHeldEvent();
	return false;
}

/**
 * ------------------------------------------------------------------------------------------------
 * AFK
 * ------------------------------------------------------------------------------------------------
 * The core tracks what every player is doing - "active", "afk" (no input for sm_pulsestats_afk_time) or
 * "spec" - because it is what it pushes to the daemon, and what a session's active/afk/spec seconds are added
 * up from. It is therefore the one place that has the answer, and these are how a game plugin asks for it
 * instead of timing input a second time with its own cvar, its own threshold and a different answer.
 */

/**
 * What this client is doing: "active", "afk" or "spec". False (and an empty buffer) for a client the daemon
 * has no session for yet - still loading, or not authorized.
 */
native bool PulseStats_GetClientState(int client, char[] buffer, int maxlen);

/** True while this client counts as AFK. Never true for a bot, and never for somebody still loading. */
native bool PulseStats_IsClientAfk(int client);

/**
 * Seconds since this client last did anything (moved, pressed a button, typed, used a menu).
 *
 * The raw number behind the state, for a plugin that wants its own threshold - "warn them at 60 seconds" on a
 * server that counts AFK at 120. 0.0 for a bot and for a client with no session yet.
 */
native float PulseStats_GetClientIdleTime(int client);

/**
 * Count this moment as activity for this client: they are not AFK, whatever their mouse has been doing.
 *
 * Input alone is not the whole of being there. The core already counts chat and client commands (menus and
 * votes among them); call this for whatever else your players do that the engine's buttons and view angles
 * never see - a plugin's own menu, a shop purchase, a vote your plugin runs itself.
 */
native bool PulseStats_MarkClientActive(int client);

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
 * event push waits for them, so the daemon sends them on their own. The messages a rule sends with
 * `player_manager.send_notification` come the same way, after the rules of their event (any event) have run.
 *
 * @param event_name   The daemon's event, e.g. "award_given", or the event whose rule sent the message.
 * @param result       {"event": "...", "notifications": [{"recipient": "player", "target_name": "7656...", "message": "..."}]},
 *                     what PulseStats_ShowConfiguredEvent (pulsestats_game.inc) reads.
 */
forward void PulseStats_OnNotify(const char[] event_name, const char[] result);

/**
 * A client started or stopped being AFK (or spectating): fired when the core's own check changes its mind,
 * just after it told the daemon.
 *
 * @param client     The client.
 * @param oldState   What they were: "active", "afk" or "spec".
 * @param newState   What they are now.
 */
forward void PulseStats_OnClientStateChanged(int client, const char[] oldState, const char[] newState);

/**
 * The daemon started or stopped counting stats (#254): fewer than `MinPlayers` are on the server, or enough
 * are again. Fired only when the answer itself moved, not on every join below the minimum.
 *
 * @param counted    Whether stats are counted now.
 * @param players    How many players the daemon is counting.
 * @param minPlayers The server's `MinPlayers`.
 */
forward void PulseStats_OnCountingChanged(bool counted, int players, int minPlayers);

/**
 * The warmup of a map began or ended (#384, `sm_pulsestats_warmup_mode`).
 *
 * @param warmup     True while the point events are held back.
 */
forward void PulseStats_OnWarmupChanged(bool warmup);

/**
 * The ranking was paused or resumed (#753), fired once the state moved: PulseStats_IsRankingPaused() already
 * says `paused`. Never on a renewal. A game plugin drops what it was adding up here (pending hits, shots, kill
 * streaks, an infection chain): it was not sent yet, and nothing pending when a pause starts may count.
 *
 * @param paused     True: the ranking stopped. False: it counts again.
 */
forward void PulseStats_OnRankingPauseChanged(bool paused);

/**
 * A client started or stopped being alive, fired just after the core told the daemon (#181).
 *
 * The core reads it a frame after `player_spawn` (IsPlayerAlive is still false during the event) and on
 * `player_death`, so no game plugin has to hook either one to know. A `player_death` the player survives (an infection
 * of Zombie:Reloaded) is not a death here. On the daemon's side the same flag is
 * `player.is_alive` on any player role of a rule, and `<role>.session.is_alive`.
 *
 * @param client     The client.
 * @param alive      Whether they are alive now.
 */
forward void PulseStats_OnClientAliveChanged(int client, bool alive);

/**
 * ------------------------------------------------------------------------------------------------
 * Who a client is, for the daemon (#737)
 * ------------------------------------------------------------------------------------------------
 * A human is named by the SteamID64 Steam validated. One Steam has not validated 10 seconds after joining is
 * whatever the server's `UnvalidatedPlayers` says (the daemon decides, the core asks): the player their address
 * belongs to, `ANON_<userid>` (no profile: the events count for the other players they name), the SteamID their
 * client gave, or nothing - and their own validated id as soon as Steam validates them.
 */
enum PulseStatsIdentity
{
	PulseStatsIdentity_None = 0,          // no id: not in game, SourceTV, or Steam has not validated them and the server ignores them
	PulseStatsIdentity_Steam,             // the SteamID64 Steam validated, or a bot's BOT_<name>
	PulseStatsIdentity_IpMatch,           // the player their address belongs to (UnvalidatedPlayers 1)
	PulseStatsIdentity_Anonymous,         // ANON_<userid>: no player, the events count for the others (UnvalidatedPlayers 2)
	PulseStatsIdentity_Unvalidated        // the SteamID64 their client gave, which Steam did not check (UnvalidatedPlayers 3)
};

/**
 * The id the daemon knows a client by, and how it knows it. PulseStats_GetClientId is what a plugin calls; this
 * says the how too.
 *
 * @return           PulseStatsIdentity_None (and an empty buffer) when the client has no id.
 */
native PulseStatsIdentity PulseStats_GetClientIdentity(int client, char[] buffer, int maxlen);

/**
 * The id the daemon knows a client by: the SteamID64 for a player, "BOT_<name>" for a bot, or what the server's
 * UnvalidatedPlayers made of somebody Steam has not validated (see PulseStatsIdentity) - the same id the core's
 * PulseStatsEvent.SetClient writes. Returns false when the client has none: not in game, or not authorized and
 * not counted. With an older core (no PulseStats_GetClientIdentity) it is the validated id, as it always was.
 */
stock bool PulseStats_GetClientId(int client, char[] buffer, int maxlen)
{
#if defined PULSESTATS_CORE
	return Core_GetClientIdentity(client, buffer, maxlen) != PulseStatsIdentity_None;
#else
	// asked once per burst of calls, not at every hit or shot: the answer is kept for the calls of the same game tick
	// AND the same millisecond of the system clock. The tick alone restarts at every map (a stale "available" after
	// the core was unloaded would call an unbound native); the pair repeats only after the system clock wraps
	// (49 days) on that very tick, and no plugin is unloaded and called again within one millisecond and one tick.
	static int checkedTick = -1;
	static int checkedMs = -1;
	static bool hasIdentity;
	int tick = GetGameTickCount();
	int ms = GetSysTickCount();
	if (tick != checkedTick || ms != checkedMs)
	{
		checkedTick = tick;
		checkedMs = ms;
		hasIdentity = GetFeatureStatus(FeatureType_Native, "PulseStats_GetClientIdentity") == FeatureStatus_Available;
	}
	if (hasIdentity)
		return PulseStats_GetClientIdentity(client, buffer, maxlen) != PulseStatsIdentity_None;
	return PulseStats_GetClientSteamId(client, buffer, maxlen);
#endif
}

/** The id as it was before #737: the SteamID64 Steam validated, or BOT_<name>; false for anybody else. */
stock bool PulseStats_GetClientSteamId(int client, char[] buffer, int maxlen)
{
	if (client < 1 || client > MaxClients || !IsClientInGame(client))
		return false;
	// SourceTV and Replay are fake clients that never play: they are not players (no id, no session, no stats)
	if (IsClientSourceTV(client) || IsClientReplay(client))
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
	MarkNativeAsOptional("PulseStats_AreStatsCounted");
	MarkNativeAsOptional("PulseStats_GetMinPlayers");
	MarkNativeAsOptional("PulseStats_GetCountedPlayers");
	MarkNativeAsOptional("PulseStats_BotsCountAsPlayers");
	MarkNativeAsOptional("PulseStats_BotsCountWhenInvolved");
	MarkNativeAsOptional("PulseStats_EventCountsWhenEmpty");
	MarkNativeAsOptional("PulseStats_EventHasNotifications");
	MarkNativeAsOptional("PulseStats_NoteHeldEvent");
	MarkNativeAsOptional("PulseStats_IsWarmup");
	MarkNativeAsOptional("PulseStats_IsRankingPaused");
	MarkNativeAsOptional("PulseStats_SetRankingPaused");
	MarkNativeAsOptional("PulseStats_GetRankingPausedSince");
	MarkNativeAsOptional("PulseStats_GetClientState");
	MarkNativeAsOptional("PulseStats_IsClientAfk");
	MarkNativeAsOptional("PulseStats_GetClientIdleTime");
	MarkNativeAsOptional("PulseStats_MarkClientActive");
	MarkNativeAsOptional("PulseStats_GetClientIdentity");
	MarkNativeAsOptional("PulseStatsEvent.PulseStatsEvent");
	MarkNativeAsOptional("PulseStatsEvent.SetString");
	MarkNativeAsOptional("PulseStatsEvent.SetInt");
	MarkNativeAsOptional("PulseStatsEvent.SetFloat");
	MarkNativeAsOptional("PulseStatsEvent.SetBool");
	MarkNativeAsOptional("PulseStatsEvent.SetClient");
	MarkNativeAsOptional("PulseStatsEvent.Send");
	MarkNativeAsOptional("PulseStatsEvent.Cancel");
	MarkNativeAsOptional("PulseStatsJson.PulseStatsJson");
	MarkNativeAsOptional("PulseStatsJson.Parse");
	MarkNativeAsOptional("PulseStatsJson.Close");
	MarkNativeAsOptional("PulseStatsJson.Length.get");
	MarkNativeAsOptional("PulseStatsJson.IsArray.get");
	MarkNativeAsOptional("PulseStatsJson.GetKey");
	MarkNativeAsOptional("PulseStatsJson.HasKey");
	MarkNativeAsOptional("PulseStatsJson.GetType");
	MarkNativeAsOptional("PulseStatsJson.GetString");
	MarkNativeAsOptional("PulseStatsJson.GetInt");
	MarkNativeAsOptional("PulseStatsJson.GetInt64");
	MarkNativeAsOptional("PulseStatsJson.GetFloat");
	MarkNativeAsOptional("PulseStatsJson.GetBool");
	MarkNativeAsOptional("PulseStatsJson.GetObject");
	MarkNativeAsOptional("PulseStatsJson.SetString");
	MarkNativeAsOptional("PulseStatsJson.SetInt");
	MarkNativeAsOptional("PulseStatsJson.SetFloat");
	MarkNativeAsOptional("PulseStatsJson.SetBool");
	MarkNativeAsOptional("PulseStatsJson.SetClient");
	MarkNativeAsOptional("PulseStatsJson.SetObject");
	MarkNativeAsOptional("PulseStatsJson.EncodeSize");
	MarkNativeAsOptional("PulseStatsJson.Encode");
	MarkNativeAsOptional("PulseStatsJsonArray.PulseStatsJsonArray");
	MarkNativeAsOptional("PulseStatsJsonArray.GetType");
	MarkNativeAsOptional("PulseStatsJsonArray.GetString");
	MarkNativeAsOptional("PulseStatsJsonArray.GetInt");
	MarkNativeAsOptional("PulseStatsJsonArray.GetInt64");
	MarkNativeAsOptional("PulseStatsJsonArray.GetFloat");
	MarkNativeAsOptional("PulseStatsJsonArray.GetBool");
	MarkNativeAsOptional("PulseStatsJsonArray.GetObject");
	MarkNativeAsOptional("PulseStatsJsonArray.PushString");
	MarkNativeAsOptional("PulseStatsJsonArray.PushInt");
	MarkNativeAsOptional("PulseStatsJsonArray.PushFloat");
	MarkNativeAsOptional("PulseStatsJsonArray.PushBool");
	MarkNativeAsOptional("PulseStatsJsonArray.PushObject");
}
#endif
#endif
