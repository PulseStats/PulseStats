#if defined _pulsestats_game_included
	#endinput
#endif
#define _pulsestats_game_included

/**
 * Helpers shared by the game plugins (pulsestats_css, pulsestats_css_ze): register the schema, build event data.
 * Needs <json> and <pulsestats>.
 */

/**
 * Register the schema when the core connects (call it from PulseStats_OnStart).
 *
 * With addons/sourcemod/configs/pulsestats/<pack_file> (a copy of games/<game>.json from the PulseStats repository),
 * the whole pack is registered as a bundle and its "server_config" values as config defaults. The daemon then has
 * the stats, so a fresh server counts everything without cloning defaults in the database.
 *
 * Without the file, only `fallback_bundle` is registered (the entity types and events the plugin pushes): the events
 * are logged, and the stats come from the database (tools/clone_defaults.sql).
 *
 * Sending the same definitions again on every connection is expected: the daemon writes nothing when they did not change.
 */
stock void PulseStats_RegisterSchema(const char[] pack_file, const char[] fallback_bundle)
{
	char path[PLATFORM_MAX_PATH];
	BuildPath(Path_SM, path, sizeof(path), "configs/pulsestats/%s", pack_file);
	JSON_Object pack = FileExists(path) ? json_read_from_file(path) : null;
	if (pack == null)
	{
		if (FileExists(path))
			LogError("%s is not valid JSON, registering only the built-in events", path);
		PulseStats_RegisterBundle(fallback_bundle);
		return;
	}

	int size = pack.EncodeSize() + 1;
	char[] encoded = new char[size];
	pack.Encode(encoded, size);
	PulseStats_RegisterBundle(encoded);

	JSON_Object config = pack.GetObject("server_config");
	if (config != null && config.Length > 0)
		PulseStats_RegisterConfig(config);
	json_cleanup_and_delete(pack);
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

/** Encode `data`, queue the event, and free `data`. `callback`, `cbdata` and `report`: see PulseStats_PushEvent. */
stock bool PulseStats_PushJsonEvent(const char[] name, JSON_Object &data, PulseStats_EventCallback callback = INVALID_FUNCTION, any cbdata = 0, const char[] report = "")
{
	char encoded[768];
	data.Encode(encoded, sizeof(encoded));
	json_cleanup_and_delete(data);
	return PulseStats_PushEvent(name, encoded, callback, cbdata, report);
}

/**
 * Queue an event and show the players in chat how the stats in `report` changed. For the server's main player stat
 * (pulsestats_servers.main_player_stat, e.g. skill), when the event has an attacker and a victim, both see one line with
 * the two sides:
 *   "[PulseStats] Alice (1005) got +5 Skill for killing Bob (997, -3)"    ("Bob (1000)" when the victim lost nothing)
 * Any other change is shown to its own player: "[PulseStats] Infection points: 4 (+2)".
 * Without `report` the event is only queued.
 */
stock bool PulseStats_PushJsonEventShown(const char[] name, JSON_Object &data, const char[] report)
{
	if (report[0] == '\0')
		return PulseStats_PushJsonEvent(name, data);
	return PulseStats_PushJsonEvent(name, data, PulseStats_ShowChanges, 0, report);
}

/** Event callback (PulseStats_EventCallback) of PulseStats_PushJsonEventShown: show the players their changes. */
stock void PulseStats_ShowChanges(const char[] name, bool success, const char[] result, any data)
{
	if (!success)
		return;
	JSON_Object parsed = json_decode(result);
	if (parsed == null)
		return;
	JSON_Array changes = view_as<JSON_Array>(parsed.GetObject("changes"));
	JSON_Array values = view_as<JSON_Array>(parsed.GetObject("values"));
	int count = changes != null ? changes.Length : 0;
	bool[] shown = new bool[count + 1];
	char main[64];
	char key[64];
	if (parsed.GetType("main_player_stat") != JSON_Type_String || !parsed.GetString("main_player_stat", main, sizeof(main)))
		main[0] = '\0';

	// the attacker's change of the main player stat, with the victim's value (and its change when it moved): one line
	// with both sides, shown to both
	for (int i = 0; main[0] != '\0' && i < count; i++)
	{
		JSON_Object attacker = changes.GetObject(i);
		if (!PulseStats_IsPlayerEntry(attacker, "attacker") || !attacker.GetString("stat_key", key, sizeof(key)) || !StrEqual(key, main))
			continue;
		int victim = PulseStats_FindPlayerEntry(values, "victim", key);
		if (victim == -1)
			continue;                                   // no victim (a mother zombie, the world...)
		int victimChange = PulseStats_FindPlayerEntry(changes, "victim", key);
		if (PulseStats_ShowBothSides(name, attacker, values.GetObject(victim), victimChange != -1 ? changes.GetObject(victimChange) : null))
		{
			shown[i] = true;
			if (victimChange != -1)
				shown[victimChange] = true;
		}
	}

	// every other change of a player: to that player
	char label[128];
	char value[64];
	char diff[32];
	for (int i = 0; i < count; i++)
	{
		JSON_Object change = changes.GetObject(i);
		if (shown[i] || !PulseStats_IsPlayerEntry(change, ""))
			continue;
		int client = PulseStats_FindEntryClient(change);
		if (client == 0 || IsFakeClient(client))
			continue;
		change.GetString("display_name", label, sizeof(label));
		PulseStats_FormatChange(change, value, sizeof(value), diff, sizeof(diff));
		if (diff[0] != '\0')
			PrintToChat(client, "\x04[PulseStats]\x01 %s: %s (%s)", label, value, diff);
		else
			PrintToChat(client, "\x04[PulseStats]\x01 %s: %s", label, value);
	}
	json_cleanup_and_delete(parsed);
}

/**
 * "Alice (1005) got +5 Skill for killing Bob (997, -3)" to the attacker and the victim, or "... Bob (1000)" when the
 * victim's value did not move (`victim_change` null). A player who left is "someone". False, and nothing shown, when
 * the stat is not a number.
 */
stock bool PulseStats_ShowBothSides(const char[] event_name, JSON_Object attacker, JSON_Object victim, JSON_Object victim_change)
{
	char attackerValue[64];
	char attackerDiff[32];
	char victimValue[64];
	char victimDiff[32];
	PulseStats_FormatChange(attacker, attackerValue, sizeof(attackerValue), attackerDiff, sizeof(attackerDiff));
	if (attackerDiff[0] == '\0')
		return false;
	PulseStats_FormatValue(victim, "value", victimValue, sizeof(victimValue));
	if (victim_change != null)
		PulseStats_FormatChange(victim_change, victimValue, sizeof(victimValue), victimDiff, sizeof(victimDiff));

	int attackerClient = PulseStats_FindEntryClient(attacker);
	int victimClient = PulseStats_FindEntryClient(victim);
	char attackerName[MAX_NAME_LENGTH] = "someone";
	char victimName[MAX_NAME_LENGTH] = "someone";
	if (attackerClient != 0)
		GetClientName(attackerClient, attackerName, sizeof(attackerName));
	if (victimClient != 0)
		GetClientName(victimClient, victimName, sizeof(victimName));
	char label[128];
	attacker.GetString("display_name", label, sizeof(label));

	char victimSide[96];
	if (victimDiff[0] != '\0')
		FormatEx(victimSide, sizeof(victimSide), "%s, %s", victimValue, victimDiff);
	else
		strcopy(victimSide, sizeof(victimSide), victimValue);
	char message[256];
	FormatEx(message, sizeof(message), "\x04[PulseStats]\x01 %s (%s) got %s %s for %s %s (%s)",
		attackerName, attackerValue, attackerDiff, label, StrEqual(event_name, "player_infect") ? "infecting" : "killing",
		victimName, victimSide);
	if (attackerClient != 0 && !IsFakeClient(attackerClient))
		PrintToChat(attackerClient, "%s", message);
	if (victimClient != 0 && victimClient != attackerClient && !IsFakeClient(victimClient))
		PrintToChat(victimClient, "%s", message);
	return true;
}

/** True when `entry` (of "changes" or "values") is about a player, in `role` ("attacker", "victim"; "" = any role). */
stock bool PulseStats_IsPlayerEntry(JSON_Object entry, const char[] role)
{
	if (entry == null)
		return false;
	char text[32];
	if (!entry.GetString("entity_type", text, sizeof(text)) || !StrEqual(text, "player"))
		return false;
	if (role[0] == '\0')
		return true;
	return entry.GetType("role") == JSON_Type_String && entry.GetString("role", text, sizeof(text)) && StrEqual(text, role);
}

/** The index of the entry of `list` ("changes" or "values") about the player in `role` and `stat_key`, or -1. */
stock int PulseStats_FindPlayerEntry(JSON_Array list, const char[] role, const char[] stat_key)
{
	char key[64];
	for (int i = 0; list != null && i < list.Length; i++)
	{
		JSON_Object entry = list.GetObject(i);
		if (PulseStats_IsPlayerEntry(entry, role) && entry.GetString("stat_key", key, sizeof(key)) && StrEqual(key, stat_key))
			return i;
	}
	return -1;
}

/** The client an entry is about (its target_name), or 0 when that player is not in game. */
stock int PulseStats_FindEntryClient(JSON_Object entry)
{
	char target[32];
	if (!entry.GetString("target_name", target, sizeof(target)))
		return 0;
	return PulseStats_FindClient(target);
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

/**
 * The new value of a change ("1005", "0.75", "yes", "ze_mako_reactor") and how it moved ("+5", "-0.25"; empty when the
 * value is not a number).
 */
stock void PulseStats_FormatChange(JSON_Object change, char[] value, int value_size, char[] diff, int diff_size)
{
	PulseStats_FormatValue(change, "new", value, value_size);
	diff[0] = '\0';
	switch (change.GetType("new"))
	{
		case JSON_Type_Int:
		{
			int moved = change.GetInt("new") - (change.GetType("old") == JSON_Type_Int ? change.GetInt("old") : 0);
			FormatEx(diff, diff_size, "%s%d", moved >= 0 ? "+" : "", moved);
		}
		case JSON_Type_Float:
		{
			float old = change.GetType("old") == JSON_Type_Float ? change.GetFloat("old") : float(change.GetInt("old"));
			float moved = change.GetFloat("new") - old;
			FormatEx(diff, diff_size, "%s%.2f", moved >= 0.0 ? "+" : "", moved);
		}
	}
}

/** source[key] as text: "1005", "0.75", "yes", "ze_mako_reactor", "-" for null. */
stock void PulseStats_FormatValue(JSON_Object source, const char[] key, char[] buffer, int maxlen)
{
	switch (source.GetType(key))
	{
		case JSON_Type_Int:
			IntToString(source.GetInt(key), buffer, maxlen);
#if SM_INT64_SUPPORTED
		case JSON_Type_Int64:             // beyond 32 bits
		{
			int value[2];
			source.GetInt64(key, value);
			Int64ToString(value, buffer, maxlen);
		}
#endif
		case JSON_Type_Float:
			FormatEx(buffer, maxlen, "%.2f", source.GetFloat(key));
		case JSON_Type_Bool:
			strcopy(buffer, maxlen, source.GetBool(key) ? "yes" : "no");
		case JSON_Type_String:
			source.GetString(key, buffer, maxlen);
		default:
			strcopy(buffer, maxlen, "-");
	}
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
stock void PulseStats_PushDeath(Event event, const char[] report = "")
{
	int victim = GetClientOfUserId(event.GetInt("userid"));
	int attacker = GetClientOfUserId(event.GetInt("attacker"));
	JSON_Object data = new JSON_Object();
	if (!PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return;
	}
	PulseStats_SetClient(data, "attacker", attacker);
	char weapon[64];
	event.GetString("weapon", weapon, sizeof(weapon));
	if (weapon[0] != '\0')
		data.SetString("weapon", weapon);
	data.SetBool("headshot", event.GetBool("headshot"));
	PulseStats_PushJsonEventShown("player_death", data, report);
}

/** player_hurt with the damage dealt to health. */
stock void PulseStats_PushHurt(int attacker, int victim, int damage)
{
	JSON_Object data = new JSON_Object();
	if (damage <= 0 || !PulseStats_SetClient(data, "attacker", attacker) || !PulseStats_SetClient(data, "victim", victim))
	{
		json_cleanup_and_delete(data);
		return;
	}
	data.SetInt("damage", damage);
	PulseStats_PushJsonEvent("player_hurt", data);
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
