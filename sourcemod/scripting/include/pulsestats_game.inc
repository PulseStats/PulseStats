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

/** Encode `data`, queue the event, and free `data`. */
stock bool PulseStats_PushJsonEvent(const char[] name, JSON_Object &data)
{
	char encoded[768];
	data.Encode(encoded, sizeof(encoded));
	json_cleanup_and_delete(data);
	return PulseStats_PushEvent(name, encoded);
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

/** player_death from the game event: attacker (absent for the world), victim, weapon, headshot. */
stock void PulseStats_PushDeath(Event event)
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
	PulseStats_PushJsonEvent("player_death", data);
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
