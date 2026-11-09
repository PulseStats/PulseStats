#if defined _pulsestats_game_included
	#endinput
#endif
#define _pulsestats_game_included

// cells (1 MB). The default is about 16 KB, and PulseStats_RegisterSchema() puts the whole pack on the heap: the file in
// json_read_from_file(), then the encoded bundle twice. A heap too small stops PulseStats_OnStart with a runtime error.
#pragma dynamic 262144

/**
 * Helpers shared by the game plugins (pulsestats_css, pulsestats_css_ze): register the schema, build event data.
 * Needs <json> and <pulsestats>.
 */
enum ChangeDiffResult
{
	CHANGE_DIFF_POSITIVE = 0,
	CHANGE_DIFF_NEGATIVE = 1,
	CHANGE_DIFF_ZERO = 2
};

StringMap g_smNotificationEvents;

/**
 * Register the schema when the core connects (call it from PulseStats_OnStart).
 *
 * With addons/sourcemod/configs/pulsestats/<pack_file> (a copy of games/<game>.json from the PulseStats repository),
 * the whole pack is registered as a bundle and its "server_config" values as config defaults. The daemon then has
 * the stats, so a fresh server counts everything without cloning defaults in the database.
 *
 * When a fallback bundle is supplied, it is registered if the pack is missing or invalid. Without one, a missing or
 * invalid pack is logged and nothing is registered.
 *
 * Sending the same definitions again on every connection is expected: the daemon writes nothing when they did not change.
 */
stock void PulseStats_RegisterSchema(const char[] pack_file, const char[] fallback_bundle = "")
{
	if (g_smNotificationEvents == null)
		g_smNotificationEvents = new StringMap();
	g_smNotificationEvents.Clear();

	char path[PLATFORM_MAX_PATH];
	BuildPath(Path_SM, path, sizeof(path), "configs/pulsestats/%s", pack_file);
	JSON_Object pack = FileExists(path) ? json_read_from_file(path) : null;
	if (pack == null)
	{
		if (fallback_bundle[0] != '\0')
		{
			if (FileExists(path))
				LogError("%s is not valid JSON, registering only the built-in events", path);
			else
				LogError("%s does not exist, registering only the built-in events", path);
			PulseStats_RegisterBundle(fallback_bundle);
			JSON_Object fallback = json_decode(fallback_bundle);
			PulseStats_LoadNotificationEvents(fallback);
			if (fallback != null)
				json_cleanup_and_delete(fallback);
		}
		else if (FileExists(path))
			LogError("%s is not valid JSON; no schema was registered", path);
		else
			LogError("%s does not exist; no schema was registered", path);
		return;
	}

	int size = pack.EncodeSize() + 1;
	char[] encoded = new char[size];
	pack.Encode(encoded, size);
	PulseStats_RegisterBundle(encoded);

	JSON_Object config = pack.GetObject("server_config");
	if (config != null && config.Length > 0)
		PulseStats_RegisterConfig(config);

	PulseStats_LoadNotificationEvents(pack);
	json_cleanup_and_delete(pack);
}

stock void PulseStats_LoadNotificationEvents(JSON_Object pack)
{
	if (pack == null)
		return;
	JSON_Array stats = view_as<JSON_Array>(pack.GetObject("stats"));
	for (int i = 0; stats != null && i < stats.Length; i++)
	{
		JSON_Object stat = stats.GetObject(i);
		JSON_Object valueConfig = stat != null ? stat.GetObject("value_config") : null;
		JSON_Object eventRules = valueConfig != null ? valueConfig.GetObject("events") : null;
		for (int keyIndex = 0; eventRules != null && keyIndex < eventRules.Length; keyIndex++)
		{
			char eventName[64];
			if (!eventRules.GetKey(keyIndex, eventName, sizeof(eventName)))
				continue;
			JSON_Object eventSpec = eventRules.GetObject(eventName);
			if (eventSpec == null)
				continue;
			if (eventSpec.IsArray)
			{
				JSON_Array rules = view_as<JSON_Array>(eventSpec);
				for (int ruleIndex = 0; ruleIndex < eventSpec.Length; ruleIndex++)
				{
					if (PulseStats_RuleHasNotification(rules.GetObject(ruleIndex)))
						g_smNotificationEvents.SetValue(eventName, true);
				}
			}
			else if (PulseStats_RuleHasNotification(eventSpec))
				g_smNotificationEvents.SetValue(eventName, true);
		}
	}
}

stock bool PulseStats_RuleHasNotification(JSON_Object rule)
{
	JSON_Object notification = rule != null ? rule.GetObject("notification") : null;
	return notification != null && notification.Length > 0;
}

/** register {"type": "bundle", "bundle": <bundle>} */
stock void PulseStats_RegisterBundle(const char[] bundle)
{
	int size = strlen(bundle) + 48;
	char[] request = new char[size];
	FormatEx(request, size, "{\"type\":\"bundle\",\"bundle\":%s}", bundle);
	RequestManager.Register(request, PulseStats_OnRegistered);
}

/** Register the shared CS:S team entity and the player -> team entity info. */
stock void PulseStats_RegisterTeamSchema()
{
	JSON_Object bundle = new JSON_Object();
	JSON_Array entityTypes = new JSON_Array();
	JSON_Object team = new JSON_Object();
	team.SetString("code", "team");
	team.SetString("display_name", "Teams");
	JSON_Object teamData = new JSON_Object();
	teamData.SetBool("auto_create", true);
	team.SetObject("data", teamData);
	entityTypes.PushObject(team);
	bundle.SetObject("entity_types", entityTypes);

	JSON_Array infos = new JSON_Array();
	JSON_Object currentTeam = new JSON_Object();
	currentTeam.SetString("entity_type", "player");
	currentTeam.SetString("info_key", "current_team");
	currentTeam.SetString("display_name", "Current team");
	currentTeam.SetString("description", "The team the player is currently on");
	currentTeam.SetString("value_type", "entity_team");
	currentTeam.SetString("default_value", "");
	infos.PushObject(currentTeam);

	JSON_Object teamName = new JSON_Object();
	teamName.SetString("entity_type", "team");
	teamName.SetString("info_key", "name");
	teamName.SetString("display_name", "Team name");
	teamName.SetString("description", "The display name of this team");
	teamName.SetString("value_type", "string");
	teamName.SetString("default_value", "");
	infos.PushObject(teamName);
	bundle.SetObject("infos", infos);

	int size = bundle.EncodeSize() + 1;
	char[] encoded = new char[size];
	bundle.Encode(encoded, size);
	json_cleanup_and_delete(bundle);
	PulseStats_RegisterBundle(encoded);
}

/** register {"type": "config", "config": [{"key": "css_zescape.human_damage_points", "default": 1}, ...]} */
stock void PulseStats_RegisterConfig(JSON_Object values)
{
	JSON_Array items = new JSON_Array();
	char key[128];
	char text[256];
	for (int i = 0; i < values.Length; i++)
	{
		values.GetKey(i, key, sizeof(key));
		JSON_Object item = new JSON_Object();
		item.SetString("key", key);
		switch (values.GetType(key))
		{
			case JSON_Type_Int:   item.SetInt("default", values.GetInt(key));
			case JSON_Type_Float: item.SetFloat("default", values.GetFloat(key));
			case JSON_Type_Bool:  item.SetBool("default", values.GetBool(key));
			case JSON_Type_String:
			{
				values.GetString(key, text, sizeof(text));
				item.SetString("default", text);
			}
			default:
			{
				json_cleanup_and_delete(item);
				continue;
			}
		}
		items.PushObject(item);
	}

	JSON_Object request = new JSON_Object();
	request.SetString("type", "config");
	request.SetObject("config", items);
	int size = request.EncodeSize() + 1;
	char[] encoded = new char[size];
	request.Encode(encoded, size);
	json_cleanup_and_delete(request);
	RequestManager.Register(encoded, PulseStats_OnRegistered);
}

stock void PulseStats_OnRegistered(int request_id, bool success, const char[] response, any data)
{
	if (!success)
		LogError("PulseStats refused a registration: %s", response);
}

/** data[key] = the client's PulseStats id. False (nothing set) for world / an invalid or unauthorized client. */
stock bool PulseStats_SetClient(JSON_Object data, const char[] key, int client)
{
	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
		return false;
	return data.SetString(key, id);
}

/** Report the event's newname after the game's player_changename event. */
stock void PulseStats_PushClientName(int client, const char[] name)
{
	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
		return;

	JSON_Object player = new JSON_Object();
	player.SetString("unique_id", id);
	player.SetString("name", name);
	JSON_Object push = new JSON_Object();
	push.SetString("type", "player");
	push.SetString("action", "name");
	push.SetObject("player", player);
	char request[512];
	push.Encode(request, sizeof(request));
	json_cleanup_and_delete(push);
	RequestManager.Push(request);
}

/** Encode `data`, queue the event, and free `data`. `callback`, `cbdata` and `report`: see PulseStats_PushEvent. */
stock bool PulseStats_PushJsonEvent(const char[] name, JSON_Object &data, PulseStats_EventCallback callback = INVALID_FUNCTION, any cbdata = 0, const char[] report = "")
{
	char encoded[768];
	data.Encode(encoded, sizeof(encoded));
	json_cleanup_and_delete(data);
	bool hasNotification;
	if (callback == INVALID_FUNCTION && g_smNotificationEvents != null
		&& g_smNotificationEvents.GetValue(name, hasNotification) && hasNotification)
	{
		callback = PulseStats_ShowConfiguredEvent;
		cbdata = 0;
	}
	return PulseStats_PushEvent(name, encoded, callback, cbdata, report);
}

/** Ensure an event report includes the server's main stat without changing a wildcard report. */
stock bool PulseStats_AddReportStat(char[] report, int maxlen, const char[] stat)
{
	if (stat[0] == '\0' || StrEqual(report, "*"))
		return true;
	int length = strlen(report);
	int needed = strlen(stat) + (length > 0 ? 3 : 1);
	if (length + needed >= maxlen)
	{
		LogError("Cannot add main stat '%s' to the PulseStats report; report is too long", stat);
		return false;
	}
	if (length > 0)
		Format(report[length], maxlen - length, ", %s", stat);
	else
		strcopy(report, maxlen, stat);
	return true;
}

/** Queue an event and show each player the changes of their own stats. */
stock bool PulseStats_PushJsonEventShown(const char[] name, JSON_Object &data, const char[] report)
{
	if (report[0] == '\0')
		return PulseStats_PushJsonEvent(name, data);
	return PulseStats_PushJsonEvent(name, data, PulseStats_ShowChanges, 0, report);
}

/** Event callback (PulseStats_EventCallback): show each player the changes of their own stats. */
stock void PulseStats_ShowChanges(const char[] name, bool success, const char[] result, any data)
{
	if (!success)
		return;
	JSON_Object parsed = json_decode(result);
	if (parsed == null)
		return;
	JSON_Array changes = view_as<JSON_Array>(parsed.GetObject("changes"));
	char type[32];
	char target[32];
	char label[128];
	char value[64];
	for (int i = 0; changes != null && i < changes.Length; i++)
	{
		JSON_Object change = changes.GetObject(i);
		if (change == null)
			continue;
		change.GetString("entity_type", type, sizeof(type));
		change.GetString("target_name", target, sizeof(target));
		int client = StrEqual(type, "player") ? PulseStats_FindClient(target) : 0;
		if (client == 0 || IsFakeClient(client))
			continue;
		change.GetString("display_name", label, sizeof(label));
		PulseStats_FormatChange(change, value, sizeof(value));
		PrintToChat(client, "\x04[PulseStats]\x01 %s: %s", label, value);
	}
	json_cleanup_and_delete(parsed);
}

/** Show only the recipient/broadcast templates rendered by the daemon. */
stock void PulseStats_ShowConfiguredEvent(const char[] name, bool success, const char[] result, any data)
{
	if (!success)
		return;
	JSON_Object parsed = json_decode(result);
	if (parsed == null)
		return;
	JSON_Array notifications = view_as<JSON_Array>(parsed.GetObject("notifications"));
	char recipient[64];
	char target[64];
	char message[1024];
	for (int i = 0; notifications != null && i < notifications.Length; i++)
	{
		JSON_Object notification = notifications.GetObject(i);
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
	json_cleanup_and_delete(parsed);
}

/** The client whose PulseStats id (PulseStats_GetClientId) is `id`, or 0. */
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

/** The new value of a change and how it moved: "1005 (+5)", "0.75 (-0.25)", "yes", "ze_mako_reactor". */
stock void PulseStats_FormatChange(JSON_Object change, char[] buffer, int maxlen)
{
	switch (change.GetType("new"))
	{
		case JSON_Type_Int:
		{
			int value = change.GetInt("new");
			int diff = value - (change.GetType("old") == JSON_Type_Int ? change.GetInt("old") : 0);
			FormatEx(buffer, maxlen, "%d (%s%d)", value, diff >= 0 ? "+" : "", diff);
		}
#if SM_INT64_SUPPORTED
		case JSON_Type_Int64:
		{
			int value[2];
			change.GetInt64("new", value);
			Int64ToString(value, buffer, maxlen);
		}
#endif
		case JSON_Type_Float:
		{
			float value = change.GetFloat("new");
			float old = change.GetType("old") == JSON_Type_Float ? change.GetFloat("old") : float(change.GetInt("old"));
			FormatEx(buffer, maxlen, "%.2f (%s%.2f)", value, value >= old ? "+" : "", value - old);
		}
		case JSON_Type_Bool:
			strcopy(buffer, maxlen, change.GetBool("new") ? "yes" : "no");
		case JSON_Type_String:
			change.GetString("new", buffer, maxlen);
		default:
			strcopy(buffer, maxlen, "-");
	}
}

/* Get the new and old values of Integer/Float stats */
stock bool PulseStats_GetChange(JSON_Object change, any& new_val, any& old_val)
{
	switch (change.GetType("new"))
	{
		case JSON_Type_Int:
		{
			new_val = change.GetInt("new");
			old_val = change.GetType("old") == JSON_Type_Int ? change.GetInt("old") : 0;
		}
		case JSON_Type_Float:
		{
			new_val = change.GetFloat("new");
			old_val = change.GetType("old") == JSON_Type_Float ? change.GetFloat("old") : float(change.GetInt("old"));
		}
		default:
			return false;
	}
	return true;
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
	JSON_Object push = new JSON_Object();
	push.SetString("type", "info");
	push.SetString("entity_type", entity_type);
	if (target_name[0] != '\0')
		push.SetString("target_name", target_name);
	push.SetString("info_key", info_key);
	push.SetString("value", value);
	int size = push.EncodeSize() + 1;
	char[] encoded = new char[size];
	push.Encode(encoded, size);
	json_cleanup_and_delete(push);
	RequestManager.Push(encoded);
}

/** Push an info value for a player using the id known by PulseStats. */
stock void PulseStats_SetClientInfo(int client, const char[] info_key, const char[] value)
{
	char target_name[32];
	if (!PulseStats_GetClientId(client, target_name, sizeof(target_name)))
		return;
	PulseStats_SetEntityInfo("player", target_name, info_key, value);
}

/** Upsert the stable team entities and their game-specific display names. */
stock void PulseStats_SetTeamNames(const char[] ct_name, const char[] t_name, const char[] spec_name)
{
	PulseStats_SetEntityInfo("team", "ct", "name", ct_name);
	PulseStats_SetEntityInfo("team", "t", "name", t_name);
	PulseStats_SetEntityInfo("team", "spec", "name", spec_name);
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
	JSON_Object data = new JSON_Object();
	data.SetString("map", map);
	PulseStats_PushJsonEvent(name, data);
}

/**
 * player_death from the game event: attacker (absent for the world), victim, weapon, headshot. The players see in chat
 * how the stats in `report` changed (PulseStats_PushJsonEventShown), e.g. "skill".
 */
stock bool PulseStats_PushDeath(Event event, const char[] report = "",
	PulseStats_EventCallback callback = INVALID_FUNCTION, any callbackData = 0)
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	bool attackerPresent = attacker > 0 && PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	data.SetBool("attacker_present", attackerPresent);
	if (callback != INVALID_FUNCTION)
		return PulseStats_PushJsonEvent("player_death", data, callback, callbackData, report);
	PulseStats_PushJsonEventShown("player_death", data, report);
	return true;
}

/** player_hurt with the damage dealt to health. */
stock bool PulseStats_PushHurt(int attacker, int victim, int damage,
	PulseStats_EventCallback callback = INVALID_FUNCTION, any callbackData = 0, const char[] report = "")
{
	JSON_Object data = new JSON_Object();
	if (damage <= 0 || !PulseStats_SetClient(data, "attacker", attacker) || !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return false;
	}
	data.SetInt("damage", damage);
	return PulseStats_PushJsonEvent("player_hurt", data, callback, callbackData, report);
}

/** round_end with a winner label (the pack's round_end has a "srv" role: the daemon fills it with this server). */
stock void PulseStats_PushRoundEnd(const char[] winner, const char[] team = "")
{
	JSON_Object data = new JSON_Object();
	data.SetString("winner", winner);
	if (team[0] != '\0')
		data.SetString("team", team);
	PulseStats_PushJsonEvent("round_end", data);
}
