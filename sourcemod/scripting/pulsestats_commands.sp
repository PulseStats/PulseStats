/**
 * PulseStats (Commands)
 *
 * Player commands, for every game. Needs pulsestats_core.
 *   sm_stats [player] [category]       a player's stats (yours by default): their main stat, then a menu of the
 *                                      categories their stats are in (Combat, Weapons...); a category names one
 *   sm_rank [player]                   where they stand in the server's own ranking, and how big it is
 *   sm_badge [player]                  the badge they wear, and what the next one up the ladder takes
 *   sm_badges                          every badge of the server, how many wear each, and the best players who do
 *   sm_top [stat]                      the best players, by the server's main stat by default, in a menu
 *   sm_getstats <type> [target]        an entity leaderboard or that entity's stats, in a menu
 *   sm_getserver                       this server's stats and main player stat, in a menu
 *   sm_awards [player]                 the awards they have won, newest first, in a menu
 *   sm_session [player]                what they have done since they connected, and the places they moved
 *   sm_periods                         the periods running now, and what each would give out if it ended here
 *   sm_compare <player> [player...]    you and them side by side, or 2 to 4 players (a name online or a SteamID64):
 *                                      the website's Compare page - rank, playtime, awards, every stat with who
 *                                      leads it, and what they did to each other
 *   sm_clan [player]                   their clan (Steam group): its members, what they did together, its place
 *   sm_clans                           the best clans, by what their members did together in the main stat
 *   sm_country [player]                their country: its players, what they did together and per player, its place
 *   sm_countries                       the best countries, the same way
 *   sm_ps_help                         every command here, in a menu that runs the one picked
 *   sm_ps_status                       whether the stats are counted right now, and why not when they are paused
 *                                      (sm_statspaused is the same)
 *   sm_pointsinfo                      what each action gives now: on this map, with the players on
 *   sm_ps_settings                     manage your public rank and profile visibility
 *
 * The first five read all-time totals. The last three are the three things the daemon knew and never told
 * anybody in game: `!top` says who the best ten are, which answers nothing for the nine hundredth player;
 * an award is announced once and then never mentioned again, so somebody who was away never learns they won;
 * and the counters of the period being played are in the daemon's memory and nowhere else, so "what have I
 * done this map" had no answer at all.
 *
 * `!session` and `!periods` are two questions and now two answers (#209). A period is a map, a day or a week;
 * a visit is none of those, so somebody who joined halfway through a map and stayed for three had no period
 * that covered their visit - and `!session` answered with the map period, its awards and the other open
 * periods on top. It asks `get session` now: how long they have been here, every stat that moved with what it
 * moved from and by, and the places they have gained in the ranking. The period and what it would give out is
 * `!periods`, which is what that command is for.
 *
 * A clan and a country (any grouping sub-type, #319) open as what their page on the website shows, in sections:
 * the members (named after their own type, "Players"), what they did together and per member in the stats'
 * categories (#381), their favourites together, and the group's own infos and link. `sm_getstats country` is `!countries`, and
 * `sm_getstats <sub-type>` - `sm_getstats nemesis_maps` - ranks the entities its rule holds.
 *
 * Each command is one request to the daemon (a leaderboard also writes the unsaved stats first), so a player waits
 * sm_pulsestats_commands_cooldown seconds between two of them, and sm_pulsestats_commands_menu_cooldown between two
 * menu steps that ask again. Leaderboard entries open the entity detail menu.
 */

#pragma semicolon 1
#pragma newdecls required
// cells (512 KB). The core hands a whole reply to the callback with Call_PushString, which copies it onto THIS
// plugin's heap, and the callback decodes it there: a !clan reply with 100 members is 20-30 KB, more than the
// default (about 16 KB) held, so the request failed with "not enough space on the heap" and nobody was answered.
// The core forwards at most PS_FORWARD_MAX (256 KB): half of this heap, the other half is for decoding it.
#pragma dynamic 131072

#include <sourcemod>
#include <pulsestats>

#define PS_LINE_LENGTH 150
#define PS_MENU_ITEM_LENGTH 256
// A radio menu page (CS:S, DoD:S, HL2DM...) is one string of at most 511 bytes (SourceMod's display_pkt[512]): what
// is past it is cut, and what is last on a page is its Previous / Next / Exit. PS_MENU_CONTROLS is what those take,
// with room for a translation longer than the English ("Предыдущая" is 20 bytes).
#define PS_MENU_PAGE_BYTES 511
#define PS_MENU_CONTROLS 64
// The most a name (a clan, a member, a favourite) and a line to read take in a menu, so that two of them and the
// title always fit one page: a Steam group's name is 64 characters, 192 bytes in a 3-byte script, and seven
// clans of that were a 761-byte page.
#define PS_MENU_NAME_BYTES 64
#define PS_MENU_LINE_BYTES 96

// What !ps_help lists: a command without its "sm_", and what it is for. The aliases are not in it. Picking one runs it
// as it is, and one that needs a name says how to use it.
char g_sHelp[][][] =
{
	{ "stats", "your stats, rank and favourites" },
	{ "pointsinfo", "the points each action gives now" },
	{ "badge", "your badge and the next one" },
	{ "badges", "every badge and who wears it" },
	{ "session", "what you did since you joined" },
	{ "awards", "the awards you have won" },
	{ "top", "the best players" },
	{ "compare", "you and other players side by side" },
	{ "getsession", "another player's visit" },
	{ "periods", "this map, day, week and their awards" },
	{ "clan", "your clan and its players" },
	{ "clans", "the best clans" },
	{ "country", "your country and its players" },
	{ "countries", "the best countries" },
	{ "getstats", "any map, weapon, boss..." },
	{ "getserver", "this server's stats" },
	{ "ps_status", "are the stats counting now" },
	{ "ps_settings", "hide your rank or profile" }
};
// ...and what an admin who may use them sees after those
char g_sAdminHelp[][][] =
{
	{ "pulsestats_status", "the connection to the daemon" },
	{ "pulsestats_pause", "the ranking pause: 1 or 0 sets it" },
	{ "pulsestats_reconnect", "connect to the daemon again" }
};

public Plugin myinfo =
{
	name        = "PulseStats (Commands)",
	author      = "Dolly",
	description = "Menu-based PulseStats lookups and player privacy settings",
	version     = PULSESTATS_VERSION,
	url         = "https://github.com/PulseStats/PulseStats"
};

ConVar g_cvCooldown;
ConVar g_cvMenuCooldown;
ConVar g_cvTopCount;
float g_fNextCommand[MAXPLAYERS + 1];
float g_fNextMenuStep[MAXPLAYERS + 1];
// the menu of ours this client has open, null when none is (another plugin's menu is not in it): OnPluginEnd
Menu g_hOpenMenu[MAXPLAYERS + 1];

// The two `!stats` entries that are not a stat, sitting where an entity type code goes. A '#' starts no
// valid entity type code, so neither can ever collide with a real one.
#define PS_MENU_AWARDS "#awards"
#define PS_MENU_PERIOD "#period"
#define PS_MENU_SESSION "#session"
// a category (section) of an entity's stats: "#section\t<type>\t<target>\t<section key>" (an empty key: the list)
#define PS_MENU_SECTION "#section"
// a category of a !session menu, and the "Player info" category of !stats and !session (no pack's key starts with '#')
#define PS_MENU_SESSION_SECTION "#ssection"
#define PS_INFO_SECTION "#info"
// ...and "Favourites": the team, weapon, map... they play the most
#define PS_FAVOURITES_SECTION "#favourites"
// an entity to open from a stats menu (a favourite), "<this>\t<type>\t<target>"
#define PS_MENU_ENTITY "#entity"
// a !compare menu's "Every stat" / "Leading stats" switch: "#compare\t<1 every stat, 0 not>\t<id,id,...>"
#define PS_MENU_COMPARE "#compare"
// where Back goes from the players who wear a badge (the section of RequestGroupTop): the ladder it is on, in !badges
#define PS_MENU_BADGES "#badges"
// as many players as the daemon (and the website's Compare page) puts side by side
#define PS_COMPARE_MAX 4

public void OnPluginStart()
{
	LoadTranslations("common.phrases");          // FindTarget's messages

	g_cvCooldown = CreateConVar("sm_pulsestats_commands_cooldown", "3", "Seconds a player waits between two PulseStats commands.", _, true, 0.0);
	g_cvMenuCooldown = CreateConVar("sm_pulsestats_commands_menu_cooldown", "1", "Seconds a player waits between two menu steps that ask the daemon (an entry of a leaderboard, a stat of !stats).", _, true, 0.0);
	g_cvTopCount = CreateConVar("sm_pulsestats_top_count", "10", "Entries in !top and !getstats <type> menus.", _, true, 1.0, true, 50.0);
	AutoExecConfig(true, "pulsestats_commands");

	RegConsoleCmd("sm_stats", Command_Stats, "sm_stats [player] - a player's stats (yours by default)");
	// !rank and !points are !stats: the menu leads with their rank and badge (the Player info category)
	RegConsoleCmd("sm_rank", Command_Stats, "sm_rank [player] [category] - sm_stats");
	RegConsoleCmd("sm_points", Command_Stats, "sm_points [player] [category] - sm_stats");
	RegConsoleCmd("sm_badge", Command_Badge, "sm_badge [player] - the badge they wear and what the next one takes");
	RegConsoleCmd("sm_badges", Command_Badges, "sm_badges - every badge, how many players wear it, and who");
	RegConsoleCmd("sm_top", Command_Top, "sm_top [stat] - the best players (default: server main stat)");
	RegConsoleCmd("sm_getstats", Command_GetStats, "sm_getstats <type> [target] - an entity leaderboard or its stats");
	RegConsoleCmd("sm_getserver", Command_GetServer, "sm_getserver - this server's stats, infos and config");
	RegConsoleCmd("sm_awards", Command_Awards, "sm_awards [player] - the awards they have won");
	RegConsoleCmd("sm_session", Command_Session, "sm_session [player] [category] - what they have done since they connected");
	RegConsoleCmd("sm_getsession", Command_GetSession, "sm_getsession <player or SteamID> [category] - a player's visit, if they show their profile");
	RegConsoleCmd("sm_periods", Command_Periods, "sm_periods - the periods running now and what they would give");
	RegConsoleCmd("sm_compare", Command_Compare, "sm_compare <player> [player...] - you and them side by side, or 2 to 4 players");
	RegConsoleCmd("sm_clan", Command_Clan, "sm_clan [player] - their clan, its members and its place (yours by default)");
	RegConsoleCmd("sm_clans", Command_Clans, "sm_clans - the best clans");
	RegConsoleCmd("sm_country", Command_Country, "sm_country [player] - their country, what its players did together (yours by default)");
	RegConsoleCmd("sm_countries", Command_Countries, "sm_countries - the best countries");
	RegConsoleCmd("sm_ps_help", Command_Help, "sm_ps_help - every PulseStats command, in a menu");
	RegConsoleCmd("sm_pshelp", Command_Help, "sm_pshelp - sm_ps_help");
	RegConsoleCmd("sm_ps_status", Command_Counting, "sm_ps_status - whether the stats are counted right now, and why not");
	RegConsoleCmd("sm_statspaused", Command_Counting, "sm_statspaused - sm_ps_status");
	RegConsoleCmd("sm_pointsinfo", Command_PointsInfo, "sm_pointsinfo - the points each action gives now, on this map");
	RegConsoleCmd("sm_ps_settings", Command_PlayerSettings, "sm_ps_settings - manage your PulseStats visibility");
	// the same commands under a name no other plugin takes: !top, !rank and !stats are also GunGame's, HLstatsX's
	// and RankMe's, and on such a server the last menu drawn wins (on the GunGame server !top showed GunGame's)
	RegConsoleCmd("sm_psstats", Command_Stats, "sm_psstats [player] - sm_stats");
	RegConsoleCmd("sm_psrank", Command_Stats, "sm_psrank [player] - sm_stats");
	RegConsoleCmd("sm_pspoints", Command_Stats, "sm_pspoints [player] - sm_stats");
	RegConsoleCmd("sm_psgetsession", Command_GetSession, "sm_psgetsession <player or SteamID> - sm_getsession");
	RegConsoleCmd("sm_pspointsinfo", Command_PointsInfo, "sm_pspointsinfo - sm_pointsinfo");
	RegConsoleCmd("sm_psbadge", Command_Badge, "sm_psbadge [player] - sm_badge");
	RegConsoleCmd("sm_psbadges", Command_Badges, "sm_psbadges - sm_badges");
	RegConsoleCmd("sm_pstop", Command_Top, "sm_pstop [stat] - sm_top");
	RegConsoleCmd("sm_psawards", Command_Awards, "sm_psawards [player] - sm_awards");
	RegConsoleCmd("sm_pssession", Command_Session, "sm_pssession [player] - sm_session");
	// the way !ps_settings is written: a player who knows that one types !ps_session, and an unknown command is
	// only chat - nothing at all happened
	RegConsoleCmd("sm_ps_session", Command_Session, "sm_ps_session [player] - sm_session");
	RegConsoleCmd("sm_psperiods", Command_Periods, "sm_psperiods - sm_periods");
	RegConsoleCmd("sm_pscompare", Command_Compare, "sm_pscompare <player> [player...] - sm_compare");
	RegConsoleCmd("sm_psclan", Command_Clan, "sm_psclan [player] - sm_clan");
	RegConsoleCmd("sm_psclans", Command_Clans, "sm_psclans - sm_clans");
	RegConsoleCmd("sm_pscountry", Command_Country, "sm_pscountry [player] - sm_country");
	RegConsoleCmd("sm_pscountries", Command_Countries, "sm_pscountries - sm_countries");
}

/**
 * Unloaded with one of our menus open, SourceMod frees that menu while it is destroying the plugin and the game
 * server crashes: they are closed first. Only ours - another plugin's menu on the same screen stays.
 */
public void OnPluginEnd()
{
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_hOpenMenu[client] != null)
			g_hOpenMenu[client].Cancel();         // its handler frees it (MenuAction_End, FreePulseMenu)
	}
}

public void OnClientDisconnect(int client)
{
	g_fNextCommand[client] = 0.0;
	g_fNextMenuStep[client] = 0.0;
}

// ==================================================================================================
// Commands
// ==================================================================================================
public Action Command_Stats(int client, int args)
{
	int target;
	char section[64];
	if (!PlayerAndSection(client, args, target, section, sizeof(section), "sm_stats <player>"))
		return Plugin_Handled;
	char id[32];
	if (!PulseStats_GetClientId(target, id, sizeof(id)))
	{
		Reply(client, "%N is not authenticated yet.", target);
		return Plugin_Handled;
	}
	char name[MAX_NAME_LENGTH];
	GetClientName(target, name, sizeof(name));
	RequestEntity(client, "player", id, name, true, section);
	return Plugin_Handled;
}

/**
 * "!stats weapons", "!stats Bob", "!stats Bob weapons": a player, a category, or both - for !stats, !rank,
 * !points and !session. What matches a player online is a player; anything else is a category. False once it
 * has said why it cannot (the console names nobody).
 */
bool PlayerAndSection(int client, int args, int &target, char[] section, int sectionLength, const char[] usage)
{
	target = client;
	section[0] = '\0';
	if (args > 0)
	{
		char pattern[MAX_NAME_LENGTH];
		GetCmdArgString(pattern, sizeof(pattern));
		StripQuotes(pattern);
		TrimString(pattern);
		int found = MatchPlayer(client, pattern);
		if (found > 0)
			target = found;
		else if (args > 1)
		{
			char first[MAX_NAME_LENGTH];
			char rest[64];
			SplitFirstArg(first, sizeof(first), rest, sizeof(rest));
			found = MatchPlayer(client, first);
			if (found > 0)
			{
				target = found;
				strcopy(section, sectionLength, rest);
			}
			else
				strcopy(section, sectionLength, pattern);
		}
		else
			strcopy(section, sectionLength, pattern);
	}
	if (target == 0)
	{
		ReplyToCommand(client, "[PulseStats] Usage: %s", usage);
		return false;
	}
	return true;
}

/**
 * The command's first argument and what follows it, each without the quotes it was typed in: "Bob Smith" weapons.
 * Read off the whole line as it was typed: StripQuotes on that line only takes a pair around all of it.
 */
void SplitFirstArg(char[] first, int firstLength, char[] rest, int restLength)
{
	char line[256];
	GetCmdArgString(line, sizeof(line));
	rest[0] = '\0';
	int next = BreakString(line, first, firstLength);
	if (next == -1)
		return;
	strcopy(rest, restLength, line[next]);
	TrimString(rest);
	StripQuotes(rest);
	TrimString(rest);
}

/** The one player online `pattern` names (not a bot), 0 when none or several do - without saying so. */
int MatchPlayer(int client, const char[] pattern)
{
	int targets[2];
	char targetName[MAX_NAME_LENGTH];
	bool multilingual;
	int count = ProcessTargetString(pattern, client, targets, sizeof(targets),
		COMMAND_FILTER_NO_BOTS | COMMAND_FILTER_NO_IMMUNITY, targetName, sizeof(targetName), multilingual);
	return count == 1 ? targets[0] : 0;
}

/**
 * A player id from the command's arguments: theirs by default, FindTarget for a name.
 *
 * Returns false once it has already told the caller why it could not (the usage, FindTarget's own message, or
 * "not authenticated yet"), so every command that takes an optional player reads the same four lines.
 */
bool TargetId(int client, int args, char[] id, int maxlen, char[] name, int nameLength, const char[] usage)
{
	int target = client;
	if (args > 0)
	{
		char pattern[MAX_NAME_LENGTH];
		GetCmdArgString(pattern, sizeof(pattern));
		StripQuotes(pattern);
		TrimString(pattern);
		target = FindTarget(client, pattern, true, false);
		if (target == -1)
			return false;                     // FindTarget told why
	}
	if (target == 0)
	{
		ReplyToCommand(client, "[PulseStats] Usage: %s", usage);
		return false;
	}
	GetClientName(target, name, nameLength);
	if (!PulseStats_GetClientId(target, id, maxlen))
	{
		Reply(client, "%s is not authenticated yet.", name);
		return false;
	}
	return true;
}

/** sm_badge [player]: the badge they wear (badges are optional: a server without them says so). */
public Action Command_Badge(int client, int args)
{
	char id[32];
	char name[MAX_NAME_LENGTH];
	if (TargetId(client, args, id, sizeof(id), name, sizeof(name), "sm_badge <player>"))
		RequestBadge(client, id);
	return Plugin_Handled;
}

/** sm_badges: the ladders, the badges of one, the best players who wear one of them. */
public Action Command_Badges(int client, int args)
{
	RequestBadges(client, "");
	return Plugin_Handled;
}

public Action Command_Awards(int client, int args)
{
	char id[32];
	char name[MAX_NAME_LENGTH];
	if (!TargetId(client, args, id, sizeof(id), name, sizeof(name), "sm_awards <player>"))
		return Plugin_Handled;
	RequestAwards(client, id, name);
	return Plugin_Handled;
}

public Action Command_Session(int client, int args)
{
	int target;
	char section[64];
	if (!PlayerAndSection(client, args, target, section, sizeof(section), "sm_session <player>"))
		return Plugin_Handled;
	char id[32];
	char name[MAX_NAME_LENGTH];
	GetClientName(target, name, sizeof(name));
	if (!PulseStats_GetClientId(target, id, sizeof(id)))
	{
		Reply(client, "%s is not authenticated yet.", name);
		return Plugin_Handled;
	}
	RequestSession(client, id, name, true, section);
	return Plugin_Handled;
}

/**
 * sm_getsession <player or SteamID> [category]: somebody else's visit, by their name online or their id. The
 * daemon keeps their privacy: a hidden profile is refused, and a hidden rank shows no place, to anybody but them
 * and an admin. A visit is only ever of somebody connected now.
 */
public Action Command_GetSession(int client, int args)
{
	if (args < 1)
	{
		ReplyToCommand(client, "[PulseStats] Usage: sm_getsession <player or SteamID> [category]");
		return Plugin_Handled;
	}
	char who[MAX_NAME_LENGTH];
	char section[64];
	SplitFirstArg(who, sizeof(who), section, sizeof(section));
	char id[32];
	char name[MAX_NAME_LENGTH];
	int target = MatchPlayer(client, who);
	if (target > 0)
	{
		GetClientName(target, name, sizeof(name));
		if (!PulseStats_GetClientId(target, id, sizeof(id)))
		{
			Reply(client, "%s is not authenticated yet.", name);
			return Plugin_Handled;
		}
	}
	else
	{
		// not a name online: their id as typed (a SteamID64), which the daemon answers for or refuses
		strcopy(id, sizeof(id), who);
		strcopy(name, sizeof(name), who);
	}
	RequestSession(client, id, name, true, section);
	return Plugin_Handled;
}

/**
 * sm_compare <player> [player...]: the website's Compare page in game. One player is you and them; two to four
 * are those players (a name online, or a SteamID64 for somebody who is not). A name with spaces works quoted,
 * or alone: "!compare Bob Smith" is Bob Smith when one player online is called that.
 */
public Action Command_Compare(int client, int args)
{
	if (args < 1)
	{
		ReplyToCommand(client, "[PulseStats] Usage: sm_compare <player> [player...] - you and them, or 2 to %d players", PS_COMPARE_MAX);
		return Plugin_Handled;
	}
	char ids[PS_COMPARE_MAX][32];
	int count = 0;
	char whole[MAX_NAME_LENGTH * 2];
	GetCmdArgString(whole, sizeof(whole));
	StripQuotes(whole);
	TrimString(whole);
	int alone = args > 1 ? MatchPlayer(client, whole) : 0;     // one unquoted name with spaces in it
	if (args == 1 || alone > 0)
	{
		if (client == 0)
		{
			ReplyToCommand(client, "[PulseStats] Usage: sm_compare <player> <player> [player...] - name two players from the console");
			return Plugin_Handled;
		}
		if (!CompareClientId(client, client, ids[0], sizeof(ids[])))
			return Plugin_Handled;
		count = 1;
		if (alone > 0)
		{
			if (!CompareClientId(client, alone, ids[1], sizeof(ids[])))
				return Plugin_Handled;
		}
		else if (!CompareTargetId(client, whole, ids[1], sizeof(ids[])))
			return Plugin_Handled;
		count = 2;
		if (StrEqual(ids[0], ids[1]))
		{
			Reply(client, "That is you: name somebody to compare yourself with.");
			return Plugin_Handled;
		}
	}
	else
	{
		char who[MAX_NAME_LENGTH];
		for (int i = 1; i <= args && count < PS_COMPARE_MAX; i++)
		{
			GetCmdArg(i, who, sizeof(who));
			if (!CompareTargetId(client, who, ids[count], sizeof(ids[])))
				return Plugin_Handled;
			count++;
		}
		if (args > PS_COMPARE_MAX)
			Reply(client, "Up to %d players at once: comparing the first %d.", PS_COMPARE_MAX, PS_COMPARE_MAX);
	}
	char targets[PS_COMPARE_MAX * 33];
	ImplodeStrings(ids, count, ",", targets, sizeof(targets));
	RequestCompare(client, targets, false, true);
	return Plugin_Handled;
}

/** A player online's id for !compare, false once it has said they are not authenticated yet. */
bool CompareClientId(int client, int target, char[] id, int maxlen)
{
	if (PulseStats_GetClientId(target, id, maxlen))
		return true;
	Reply(client, "%N is not authenticated yet.", target);
	return false;
}

/** The id one !compare argument names: a player online, else a SteamID64 as typed; false once it said why not. */
bool CompareTargetId(int client, const char[] who, char[] id, int maxlen)
{
	int target = MatchPlayer(client, who);
	if (target > 0)
		return CompareClientId(client, target, id, maxlen);
	if (IsSteamId64(who))
	{
		strcopy(id, maxlen, who);
		return true;
	}
	Reply(client, "Nobody online is called \"%s\" (or several are): type more of the name, or their SteamID64.", who);
	return false;
}

/** sm_clan [player]: their clan, as a menu of what its members did together and per member (#304, #381). */
public Action Command_Clan(int client, int args)
{
	char id[32];
	char name[MAX_NAME_LENGTH];
	if (TargetId(client, args, id, sizeof(id), name, sizeof(name), "sm_clan <player>"))
		RequestGroup(client, "clan", id, "", name);
	return Plugin_Handled;
}

/** sm_clans: get groups, which answers in the shape of a leaderboard - so it is one, entries open the clan. */
public Action Command_Clans(int client, int args)
{
	RequestGroups(client, "clan");
	return Plugin_Handled;
}

/** sm_country [player]: their country, the same menu as a clan's (#381). */
public Action Command_Country(int client, int args)
{
	char id[32];
	char name[MAX_NAME_LENGTH];
	if (TargetId(client, args, id, sizeof(id), name, sizeof(name), "sm_country <player>"))
		RequestGroup(client, "country", id, "", name);
	return Plugin_Handled;
}

/** sm_countries: the best countries, by what their players did together in the main stat. */
public Action Command_Countries(int client, int args)
{
	RequestGroups(client, "country");
	return Plugin_Handled;
}

public Action Command_Periods(int client, int args)
{
	RequestPeriod(client, "", "", "");
	return Plugin_Handled;
}

/** sm_ps_help: the commands, in a menu; lines in the server console. It asks the daemon nothing, so it has no cooldown. */
public Action Command_Help(int client, int args)
{
	if (client == 0)
	{
		for (int i = 0; i < sizeof(g_sHelp); i++)
			ReplyToCommand(client, "sm_%s - %s", g_sHelp[i][0], g_sHelp[i][1]);
		for (int i = 0; i < sizeof(g_sAdminHelp); i++)
			ReplyToCommand(client, "sm_%s - %s", g_sAdminHelp[i][0], g_sAdminHelp[i][1]);
		return Plugin_Handled;
	}

	Menu menu = new Menu(MenuHandler_Help);
	MenuTitle(menu, "Commands", "Pick one to use it");
	char command[64];
	char line[PS_MENU_ITEM_LENGTH];
	for (int i = 0; i < sizeof(g_sHelp); i++)
	{
		FormatEx(command, sizeof(command), "sm_%s", g_sHelp[i][0]);
		FormatEx(line, sizeof(line), "!%s - %s", g_sHelp[i][0], g_sHelp[i][1]);
		menu.AddItem(command, line);
	}
	for (int i = 0; i < sizeof(g_sAdminHelp); i++)
	{
		FormatEx(command, sizeof(command), "sm_%s", g_sAdminHelp[i][0]);
		// the core's own flags, or what admin_overrides.cfg says; no access without the command (an older core)
		if (!CheckCommandAccess(client, command, ADMFLAG_ROOT))
			continue;
		FormatEx(line, sizeof(line), "!%s - %s", g_sAdminHelp[i][0], g_sAdminHelp[i][1]);
		// dropping the connection is not for a slip of the finger in a menu: it is typed
		menu.AddItem(command, line, StrEqual(command, "sm_pulsestats_reconnect") ? ITEMDRAW_DISABLED : ITEMDRAW_DEFAULT);
	}
	DisplayPulseMenu(client, menu);
	return Plugin_Handled;
}

public int MenuHandler_Help(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
		FreePulseMenu(menu);
	else if (action == MenuAction_Select)
	{
		char command[64];
		menu.GetItem(item, command, sizeof(command));
		// as typed in chat: one that answers in a line (!badge) says it there, not in the player's console
		ReplySource previous = SetCmdReplySource(SM_REPLY_TO_CHAT);
		FakeClientCommand(client, "%s", command);
		SetCmdReplySource(previous);
	}
	return 0;
}

/** sm_ps_status: get counting. The warmup is the plugin's to say: the daemon only hears of it with an event. */
public Action Command_Counting(int client, int args)
{
	if (!CanRun(client))
		return Plugin_Handled;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "counting");
	get.SetBool("warmup", GetFeatureStatus(FeatureType_Native, "PulseStats_IsWarmup") == FeatureStatus_Available && PulseStats_IsWarmup());
	Send(client, get, OnCounting, NewReply(client));
	return Plugin_Handled;
}

/** sm_pointsinfo: get points, what each action gives on this map with the players on (the pack's points_list). */
public Action Command_PointsInfo(int client, int args)
{
	if (!CanRun(client))
		return Plugin_Handled;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "points");
	Send(client, get, OnPointsInfo, NewReply(client));
	return Plugin_Handled;
}

public Action Command_Top(int client, int args)
{
	char stat[64];
	if (args > 0)
		GetCmdArg(1, stat, sizeof(stat));
	RequestLeaderboard(client, "player", stat);
	return Plugin_Handled;
}

public Action Command_GetStats(int client, int args)
{
	if (args < 1)
	{
		ReplyToCommand(client, "[PulseStats] Usage: sm_getstats <type> [target] - e.g. sm_getstats map, sm_getstats weapon ak47, sm_getstats country FR");
		return Plugin_Handled;
	}
	char line[256];
	char type[64];
	char target[128];
	GetCmdArgString(line, sizeof(line));
	int rest = BreakString(line, type, sizeof(type));
	if (rest != -1)
	{
		strcopy(target, sizeof(target), line[rest]);
		StripQuotes(target);
		TrimString(target);
	}

	if (target[0] == '\0')
	{
		if (StrEqual(type, "server"))
			RequestEntity(client, "server", "", "this server");     // a server only has its own entity
		else
			RequestLeaderboard(client, type, "");
		return Plugin_Handled;
	}

	// a player is a SteamID64 for the daemon: a name is looked up among the players online
	if (StrEqual(type, "player") && !IsSteamId64(target))
	{
		int player = FindTarget(client, target, true, false);
		if (player == -1)
			return Plugin_Handled;
		char name[MAX_NAME_LENGTH];
		GetClientName(player, name, sizeof(name));
		if (!PulseStats_GetClientId(player, target, sizeof(target)))
		{
			Reply(client, "%s is not authenticated yet.", name);
			return Plugin_Handled;
		}
		RequestEntity(client, "player", target, name);
		return Plugin_Handled;
	}
	RequestEntity(client, type, target, target);
	return Plugin_Handled;
}

public Action Command_GetServer(int client, int args)
{
	if (!CanRun(client))
		return Plugin_Handled;

	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "server");
	Send(client, get, OnServer, NewReply(client));
	return Plugin_Handled;
}

public Action Command_PlayerSettings(int client, int args)
{
	if (client < 1)
	{
		ReplyToCommand(client, "[PulseStats] This command is only available to players.");
		return Plugin_Handled;
	}
	if (!CanRun(client))
		return Plugin_Handled;

	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
	{
		Reply(client, "Your account is not authenticated yet.");
		return Plugin_Handled;
	}
	RequestPlayerSettings(client, id);
	return Plugin_Handled;
}

// ==================================================================================================
// Requests
// ==================================================================================================
/** get entity: {"type": "entity", "entity_type": type, "target_name": target}. `title` names its menu. */
void RequestEntity(int client, const char[] type, const char[] target, const char[] title, bool enforceCooldown = true,
	const char[] section = "")
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "entity");
	get.SetString("entity_type", type);
	if (target[0] != '\0')
		get.SetString("target_name", target);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(title);
	pack.WriteString(section);                // the category to open (sections), "" for the list of them
	Send(client, get, OnEntity, pack);
}

/** get leaderboard: {"type": "leaderboard", "entity_type": type, "stat_key": stat or the type's main stat, "limit": n}. */
void RequestLeaderboard(int client, const char[] type, const char[] stat, bool enforceCooldown = true, int limit = -1)
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "leaderboard");
	get.SetString("entity_type", type);
	if (stat[0] != '\0')
		get.SetString("stat_key", stat);
	get.SetInt("limit", limit > 0 ? limit : g_cvTopCount.IntValue);
	AddViewer(get, client);
	Send(client, get, OnLeaderboard, NewReply(client));
}

/**
 * get group: one clan or country (#304, #381), or a group of any type's entities (#319). `player` asks for that
 * player's own, `target` names one; the reply carries its members, what they did together, their favourites and
 * the group's infos. `player` is who the menu says it is of; `section` is the part of the menu to show ("" for
 * the menu of sections, see ShowGroup).
 */
void RequestGroup(int client, const char[] type, const char[] player, const char[] target, const char[] playerName,
	bool enforceCooldown = true, const char[] section = "")
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "group");
	get.SetString("entity_type", type);
	if (player[0] != '\0')
		get.SetString("player", player);
	if (target[0] != '\0')
		get.SetString("target_name", target);
	get.SetInt("members_limit", 100);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(playerName);
	pack.WriteString(section);
	Send(client, get, OnGroup, pack);
}

/**
 * get leaderboard with a group: the best of one clan's or country's members by one stat, whatever stat its page shows.
 * `section` is the part of the group's menu Back returns to.
 */
void RequestGroupTop(int client, const char[] type, const char[] target, const char[] stat, const char[] section)
{
	if (!CanRun(client, false))
		return;
	PulseStatsJson group = new PulseStatsJson();
	group.SetString("entity_type", type);
	group.SetString("target_name", target);
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "leaderboard");
	get.SetString("stat_key", stat);
	get.SetInt("limit", g_cvTopCount.IntValue);
	get.SetObject("group", group);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(section);
	Send(client, get, OnGroupTop, pack);
}

/** get groups: the best clans or countries, in the shape of a leaderboard (entries open the group). */
void RequestGroups(int client, const char[] type)
{
	if (!CanRun(client))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "groups");
	get.SetString("entity_type", type);
	get.SetInt("limit", g_cvTopCount.IntValue);
	Send(client, get, OnLeaderboard, NewReply(client));
}

/** get rank: {"type": "rank", "entity_type": "player", "target_name": id}. One number, answered in chat. */
/** get badge: {"type": "badge", "target_name": id}. The badge worn and the next one, answered in chat. */
void RequestBadge(int client, const char[] id)
{
	if (!CanRun(client))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "badge");
	get.SetString("target_name", id);
	AddViewer(get, client);
	Send(client, get, OnBadge, NewReply(client));
}

/** get badges: every ladder with its badges. `ladder` is the one to open (its type), "" for the list of them. */
void RequestBadges(int client, const char[] ladder, bool enforceCooldown = true)
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "badges");
	DataPack pack = NewReply(client);
	pack.WriteString(ladder);
	Send(client, get, OnBadges, pack);
}

/** get awards: {"type": "awards", "entity_type": "player", "target_name": id, "limit": n}. */
void RequestAwards(int client, const char[] id, const char[] name, bool enforceCooldown = true)
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "awards");
	get.SetString("entity_type", "player");
	get.SetString("target_name", id);
	get.SetInt("limit", g_cvTopCount.IntValue);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(name);
	Send(client, get, OnAwards, pack);
}

/**
 * get period: the period running now, from the daemon's memory.
 *
 * With `id` it also carries what that player has gained since it opened (`!session`); without one it is the
 * period itself and what it would give out (`!periods`). An empty `kind` is the finest open period, which on a
 * pack that has maps is the map - the period a player notices.
 */
void RequestPeriod(int client, const char[] kind, const char[] id, const char[] name, bool enforceCooldown = true)
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "period");
	if (kind[0] != '\0')
		get.SetString("kind", kind);
	if (id[0] != '\0')
	{
		get.SetString("entity_type", "player");
		get.SetString("target_name", id);
	}
	get.SetInt("limit", g_cvTopCount.IntValue);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(name);
	Send(client, get, OnPeriod, pack);
}

/**
 * get session: what one player has done since they connected, and nothing else (#209).
 *
 * Only ever about a player who is connected right now - the daemon answers from the session in its memory, so
 * somebody who has left is an error rather than an empty answer, which is the honest thing to print in chat.
 */
void RequestSession(int client, const char[] id, const char[] name, bool enforceCooldown = true,
	const char[] section = "")
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "session");
	get.SetString("entity_type", "player");
	get.SetString("target_name", id);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(name);
	pack.WriteString(section);                // the category to open, "" for the list of them
	Send(client, get, OnSession, pack);
}

/**
 * get compare: {"type": "compare", "targets": "id,id,...", "all_stats": every}. `every` false is the stats a
 * profile leads with (the main one, the leaderboard ones); the menu switches between the two.
 */
void RequestCompare(int client, const char[] targets, bool every, bool enforceCooldown = true)
{
	if (!CanRun(client, enforceCooldown))
		return;
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "compare");
	get.SetString("targets", targets);
	get.SetBool("all_stats", every);
	AddViewer(get, client);
	DataPack pack = NewReply(client);
	pack.WriteString(targets);
	Send(client, get, OnCompare, pack);
}

void AddViewer(PulseStatsJson get, int client)
{
	get.SetBool("admin", IsStatsAdmin(client));
	if (client < 1)
		return;
	char id[32];
	if (PulseStats_GetClientId(client, id, sizeof(id)))
		get.SetString("viewer_id", id);
}

void RequestPlayerSettings(int client, const char[] id)
{
	PulseStatsJson get = new PulseStatsJson();
	get.SetString("type", "entity");
	get.SetString("entity_type", "player");
	get.SetString("target_name", id);
	get.SetString("viewer_id", id);
	Send(client, get, OnPlayerSettings, NewReply(client));
}

void PushPlayerSettings(int client, const char[] hideRank, const char[] hideProfile)
{
	char id[32];
	if (!PulseStats_GetClientId(client, id, sizeof(id)))
	{
		Reply(client, "Your account is not authenticated yet.");
		return;
	}

	PulseStatsJson player = new PulseStatsJson();
	player.SetString("unique_id", id);
	player.SetBool("hide_rank", StringToInt(hideRank) != 0);
	player.SetBool("hide_profile", StringToInt(hideProfile) != 0);
	PulseStatsJson push = new PulseStatsJson();
	push.SetString("type", "player");
	push.SetString("action", "privacy");
	push.SetObject("player", player);
	SendPush(client, push, OnPlayerSettingsUpdated, NewReply(client));
}

/**
 * False (and a reply saying why) while the daemon is not reachable or the player sent a command a moment ago.
 *
 * `enforceCooldown` false is a menu step (an entry of a menu opening the next one): it is the same question, so
 * it does not charge the command's cooldown, but it has a shorter one of its own. Each step is a request too - a
 * leaderboard makes the daemon write the unsaved stats first - and a client-side alias alternating two menus
 * drove one per round trip, several a second per player, with the 3 s cooldown never in the way.
 */
bool CanRun(int client, bool enforceCooldown = true)
{
	if (!PulseStats_IsReady())
	{
		Reply(client, "The stats are not reachable right now, try again later.");
		return false;
	}
	if (client > 0)
	{
		float now = GetEngineTime();
		float next = enforceCooldown ? g_fNextCommand[client] : g_fNextMenuStep[client];
		if (now < next)
		{
			Reply(client, "Wait %.0f second(s) before the next stats command.", next - now + 0.5);
			return false;
		}
		if (enforceCooldown)
			g_fNextCommand[client] = now + g_cvCooldown.FloatValue;
		else
			g_fNextMenuStep[client] = now + g_cvMenuCooldown.FloatValue;
	}
	return true;
}

/** Send `get` (and free it). The callback gets `pack`; it is freed here when nothing could be sent. */
void Send(int client, PulseStatsJson get, PulseStats_RequestCallback callback, DataPack pack)
{
	int size = get.EncodeSize() + 1;
	char[] encoded = new char[size];
	get.Encode(encoded, size);
	PulseStats_CloseJson(get);
	if (RequestManager.Get(encoded, callback, pack) == 0)
	{
		delete pack;
		Reply(client, "The stats are not reachable right now, try again later.");
	}
}

void SendPush(int client, PulseStatsJson push, PulseStats_RequestCallback callback, DataPack pack)
{
	int size = push.EncodeSize() + 1;
	char[] encoded = new char[size];
	push.Encode(encoded, size);
	PulseStats_CloseJson(push);
	if (RequestManager.Push(encoded, callback, pack) == 0)
	{
		delete pack;
		Reply(client, "The stats are not reachable right now, try again later.");
	}
}

// ==================================================================================================
// Results and menus
// ==================================================================================================
public void OnEntity(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char title[MAX_NAME_LENGTH * 2];
	pack.ReadString(title, sizeof(title));
	char section[64];
	pack.ReadString(section, sizeof(section));
	delete pack;
	if (client == -1)
		return;                                  // the player left

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (IsGroup(result))
	{
		// `sm_getstats country FR`: a country is its people (#381)
		if (client == 0)
			PrintGroup(client, result, "");
		else
			ShowGroup(client, result, "", "");
	}
	else
	{
		PulseStatsJson names = result.GetObject("display_names");
		UseDisplayValues(result.GetObject("stats"), result.GetObject("display_values"), "stats");
		if (client > 0)
		{
			char entityName[MAX_NAME_LENGTH * 2];
			char entityType[64];
			if (result.GetString("name", entityName, sizeof(entityName)) && entityName[0] != '\0'
				&& result.GetString("entity_type", entityType, sizeof(entityType)))
				FormatEx(title, sizeof(title), "%s: %s", entityType, entityName);
			bool showInfos = IsStatsAdmin(client);
			// the ENTITY's target name, so the awards entry under the stats is the awards of whoever is being
			// read rather than of whoever is reading
			char entityTarget[64];
			if (!result.GetString("target_name", entityTarget, sizeof(entityTarget)))
				entityTarget[0] = '\0';
			// the categories of its stats (the daemon's entity/sections.py), when this daemon sends them
			PulseStatsJson rawSections = result.GetObject("sections");
			PulseStatsJsonArray sections = rawSections != null && rawSections.IsArray
				? view_as<PulseStatsJsonArray>(rawSections) : null;
			if (sections != null)
				ShowSectionedMenu(client, title, entityType, entityTarget, result, sections, section, showInfos);
			else
				ShowEntityMenu(client, title, entityType, entityTarget,
					result.GetObject("stats"), names != null ? names.GetObject("stats") : null,
					view_as<PulseStatsJsonArray>(result.GetObject("stat_order")),
					view_as<PulseStatsJsonArray>(result.GetObject("leaderboard_stats")),
					showInfos ? result.GetObject("infos") : null,
					showInfos && names != null ? names.GetObject("infos") : null,
					StrEqual(entityType, "player"));
		}
		else
		{
			Reply(client, "Stats of %s:", title);
			PrintPlayerInfo(client, result);
			AddFavourites(null, client, result, true);
			int shown = PrintValues(client, result.GetObject("stats"), names != null ? names.GetObject("stats") : null);
			shown += PrintValues(client, result.GetObject("infos"), names != null ? names.GetObject("infos") : null);
			if (shown == 0)
				Reply(client, "Nothing yet.");
		}
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** One line: counting, or what the stats are paused for. */
public void OnCounting(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	char reason[32];
	if (result == null || !result.HasKey("reason"))
		ReplyError(client, reply);
	else
	{
		result.GetString("reason", reason, sizeof(reason));
		int players = result.GetInt("players", 0);
		int needed = result.GetInt("min_players", 0);
		if (reason[0] == '\0')
		{
			if (needed > 0)
				Reply(client, "The stats are counting (%d players, it takes %d).", players, needed);
			else
				Reply(client, "The stats are counting.");
		}
		else if (StrEqual(reason, "event"))
			Reply(client, "The stats are PAUSED: the ranking is paused for an event.");
		else if (StrEqual(reason, "stat_pause"))
		{
			char name[128];
			GetJsonString(result, "pause_name", name, sizeof(name));
			Reply(client, "The stats are PAUSED: %s.", name);
		}
		else if (StrEqual(reason, "warmup"))
			Reply(client, "The stats are PAUSED: warmup. Points count when it ends.");
		else
			Reply(client, "The stats are PAUSED: %d of the %d %splayers it takes, %d more needed.", players, needed,
				result.GetBool("active_only", false) ? "active " : "", result.GetInt("needed", 0));
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

public void OnLeaderboard(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else
	{
		char type[64];
		char typeName[64];
		char stat[128];
		char name[MAX_NAME_LENGTH];
		char value[64];
		result.GetString("entity_type", type, sizeof(type));
		result.GetString("display_name", stat, sizeof(stat));
		// what was ranked ("The Nemesis maps", "Countries"), which is not always what each row is (a map)
		if (result.GetType("type_name") != PulseStatsJson_String || !result.GetString("type_name", typeName, sizeof(typeName))
			|| typeName[0] == '\0')
			strcopy(typeName, sizeof(typeName), type);
		PulseStatsJsonArray rows = view_as<PulseStatsJsonArray>(result.GetObject("rows"));
		if (client > 0)
		{
			ShowLeaderboardMenu(client, type, typeName, stat, rows, IsGroup(result));
		}
		else
		{
			Reply(client, "Best %s by %s:", typeName, stat);
			for (int i = 0; rows != null && i < rows.Length; i++)
			{
				PulseStatsJson row = rows.GetObject(i);
				if (row == null)
					continue;
				if (row.GetType("name") != PulseStatsJson_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
					row.GetString("target_name", name, sizeof(name));
				FormatValue(row, "value", value, sizeof(value));
				Reply(client, "%d. %s: %s", i + 1, name, value);
			}
			if (rows == null || rows.Length == 0)
				Reply(client, "Nobody is ranked yet.");
		}
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/**
 * A rank is one fact, so it goes in the chat rather than into a menu of one line.
 *
 * `position` is null for a player who hides their rank and for one whose stat has no value yet. Both mean
 * "there is no position", which is not 0th place, so neither gets a number invented for it.
 */
public void OnBadge(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else
	{
		char name[MAX_NAME_LENGTH];
		GetJsonString(result, "name", name, sizeof(name));
		// every ladder they climb (the badges, the playtime badges); a daemon from before them sends the one
		PulseStatsJson rawLadders = result.GetObject("ladders");
		PulseStatsJsonArray ladders = rawLadders != null && rawLadders.IsArray
			? view_as<PulseStatsJsonArray>(rawLadders) : null;
		if (ladders == null || ladders.Length == 0)
			ReplyBadgeLadder(client, name, result, "");
		else
		{
			char ladderName[64];
			for (int i = 0; i < ladders.Length; i++)
			{
				PulseStatsJson ladder = ladders.GetObject(i);
				if (ladder == null)
					continue;
				// one ladder reads as it always did; several say which one each line is about
				if (ladders.Length > 1)
					GetJsonString(ladder, "name", ladderName, sizeof(ladderName));
				else
					ladderName[0] = '\0';
				ReplyBadgeLadder(client, name, ladder, ladderName);
			}
		}
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/**
 * One ladder of !badge: the badge they wear on it and its place, then the next one up and what it takes.
 * `ladderName` ("Playtime badge") heads the lines when a server has several ladders, "" when it has one.
 */
void ReplyBadgeLadder(int client, const char[] name, PulseStatsJson ladder, const char[] ladderName)
{
	int badges = ladder.GetType("badges") == PulseStatsJson_Int ? ladder.GetInt("badges") : 0;
	PulseStatsJson worn = ladder.GetType("badge") == PulseStatsJson_Object ? ladder.GetObject("badge") : null;
	PulseStatsJson next = ladder.GetType("next") == PulseStatsJson_Object ? ladder.GetObject("next") : null;
	char badge[64];
	char head[80];
	head[0] = '\0';
	if (ladderName[0] != '\0')
		FormatEx(head, sizeof(head), "%s - ", ladderName);
	if (worn != null)
	{
		GetJsonString(worn, "name", badge, sizeof(badge));
		int place = worn.GetType("place") == PulseStatsJson_Int ? worn.GetInt("place") : 0;
		if (head[0] != '\0')
			Reply(client, "%s%s wears %s (%d of %d).", head, name, badge, place, badges);
		else
			Reply(client, "%s wears the %s badge (%d of %d).", name, badge, place, badges);
	}
	else if (head[0] != '\0')
		Reply(client, "%s%s has none yet.", head, name);
	else
		Reply(client, "%s has no badge yet.", name);
	if (next != null)
	{
		char stat[64];
		char needed[32];
		char have[32];
		GetJsonString(next, "name", badge, sizeof(badge));
		GetJsonString(next, "stat_name", stat, sizeof(stat));
		GetJsonString(next, "needed_text", needed, sizeof(needed));
		GetJsonString(next, "value_text", have, sizeof(have));
		Reply(client, "%sNext: %s at %s %s (now %s).", head, badge, needed, stat, have);
	}
	else if (worn != null)
		Reply(client, "%sThat is the highest one there is.", head);
}

/** !badges: the list of ladders, or the one asked for (the only one there is opens at once); lines in the console. */
public void OnBadges(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char wanted[64];
	pack.ReadString(wanted, sizeof(wanted));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	PulseStatsJsonArray ladders = result != null ? view_as<PulseStatsJsonArray>(result.GetObject("ladders")) : null;
	if (ladders == null || ladders.Length == 0)
		ReplyError(client, reply);
	else
	{
		char type[64];
		int open = ladders.Length == 1 ? 0 : -1;
		for (int i = 0; i < ladders.Length; i++)
		{
			PulseStatsJson ladder = ladders.GetObject(i);
			if (ladder == null)
				continue;
			GetJsonString(ladder, "entity_type", type, sizeof(type));
			if (client == 0)
				PrintBadges(client, ladder);
			else if (StrEqual(type, wanted))
				open = i;
		}
		if (client > 0 && open != -1)
			ShowBadges(client, ladders.GetObject(open), ladders.Length > 1);
		else if (client > 0)
			ShowBadgeLadders(client, ladders);
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** "Playtime badges — 9 badges, 24 players" for each ladder. */
void ShowBadgeLadders(int client, PulseStatsJsonArray ladders)
{
	char type[64];
	char name[128];
	char line[PS_MENU_ITEM_LENGTH];
	Menu menu = new Menu(MenuHandler_Badges);
	MenuTitle(menu, "Badges", "A player wears one of each kind");
	for (int i = 0; i < ladders.Length; i++)
	{
		PulseStatsJson ladder = ladders.GetObject(i);
		if (ladder == null)
			continue;
		GetJsonString(ladder, "entity_type", type, sizeof(type));
		GetJsonString(ladder, "name", name, sizeof(name));
		FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
		PulseStatsJson badges = ladder.GetObject("badges");
		int players = ladder.GetInt("players");
		FormatEx(line, sizeof(line), "%s — %d badges, %d player%s", name, badges != null ? badges.Length : 0, players,
			players == 1 ? "" : "s");
		menu.AddItem(type, line);
	}
	DisplayPulseMenu(client, menu);
}

/** The badges of one ladder, the highest first: one that somebody wears opens the best players who do. */
void ShowBadges(int client, PulseStatsJson ladder, bool several)
{
	char type[64];
	char name[128];
	char target[128];
	char stat[64];
	char line[PS_MENU_ITEM_LENGTH];
	char info[PS_MENU_ITEM_LENGTH];
	GetJsonString(ladder, "entity_type", type, sizeof(type));
	GetJsonString(ladder, "name", name, sizeof(name));
	FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
	Menu menu = new Menu(MenuHandler_Badges);
	menu.ExitBackButton = several;
	MenuTitle(menu, name, "Pick a badge to see who wears it");
	PulseStatsJsonArray badges = view_as<PulseStatsJsonArray>(ladder.GetObject("badges"));
	for (int i = badges != null ? badges.Length - 1 : -1; i >= 0; i--)
	{
		PulseStatsJson badge = badges.GetObject(i);
		if (badge == null)
			continue;
		BadgeLine(badge, line, sizeof(line));
		if (badge.GetInt("players") < 1)
		{
			MenuLine(menu, line);
			continue;
		}
		GetJsonString(badge, "target_name", target, sizeof(target));
		GetJsonString(badge, "rank_stat", stat, sizeof(stat));
		FitText(line, sizeof(line), PS_MENU_LINE_BYTES);
		FormatEx(info, sizeof(info), "%s\t%s\t%s", type, target, stat);
		menu.AddItem(info, line);
	}
	DisplayPulseMenu(client, menu);
}

/** The server console: one ladder, a line for each badge. */
void PrintBadges(int client, PulseStatsJson ladder)
{
	char line[PS_MENU_ITEM_LENGTH];
	GetJsonString(ladder, "name", line, sizeof(line));
	Reply(client, "%s:", line);
	PulseStatsJsonArray badges = view_as<PulseStatsJsonArray>(ladder.GetObject("badges"));
	for (int i = badges != null ? badges.Length - 1 : -1; i >= 0; i--)
	{
		PulseStatsJson badge = badges.GetObject(i);
		if (badge == null)
			continue;
		BadgeLine(badge, line, sizeof(line));
		Reply(client, "  %s", line);
	}
}

/** "Elite — 10 players  (3000 Skill)", "Recruit — 5 players  (everyone)", "Legend — nobody yet  (30000 Skill)". */
void BadgeLine(PulseStatsJson badge, char[] buffer, int maxlen)
{
	char name[128];
	char needed[96];
	char stat[64];
	char worn[32];
	GetJsonString(badge, "name", name, sizeof(name));
	GetJsonString(badge, "needed_text", needed, sizeof(needed));
	GetJsonString(badge, "stat_name", stat, sizeof(stat));
	FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
	if (StrEqual(needed, "0") || StrEqual(needed, "0s"))
		strcopy(needed, sizeof(needed), "everyone");
	else
		Format(needed, sizeof(needed), "%s %s", needed, stat);
	int players = badge.GetInt("players");
	if (players < 1)
		strcopy(worn, sizeof(worn), "nobody yet");
	else
		FormatEx(worn, sizeof(worn), "%d player%s", players, players == 1 ? "" : "s");
	FormatEx(buffer, maxlen, "%s — %s  (%s)", name, worn, needed);
}

/** A ladder ("<type>") opens its badges, a badge ("<type>\t<badge>\t<stat>") the best players who wear it. */
public int MenuHandler_Badges(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action == MenuAction_Cancel && item == MenuCancel_ExitBack && client > 0)
	{
		RequestBadges(client, "", false);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;
	char info[PS_MENU_ITEM_LENGTH];
	char parts[3][128];
	int style;
	menu.GetItem(item, info, sizeof(info), style);
	if (style == ITEMDRAW_DISABLED || info[0] == '\0')
		return 0;
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) == 3)
		RequestGroupTop(client, parts[0], parts[1], parts[2], PS_MENU_BADGES);
	else
		RequestBadges(client, parts[0], false);
	return 0;
}

/** One clan or country (#381): a menu of its members' stats together and per member; lines in the console. */
public void OnGroup(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char player[MAX_NAME_LENGTH];
	char section[32];
	pack.ReadString(player, sizeof(player));
	pack.ReadString(section, sizeof(section));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (client == 0)
		PrintGroup(client, result, player);
	else
		ShowGroup(client, result, player, section);
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** The best members of a clan or a country by one stat; one opens them, Back is the category the stat is in. */
public void OnGroupTop(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char section[32];
	pack.ReadString(section, sizeof(section));
	delete pack;
	if (client < 1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	PulseStatsJson group = result != null ? result.GetObject("members_of") : null;
	if (group == null)
		ReplyError(client, reply);
	else
	{
		char type[64];
		char target[128];
		char name[MAX_NAME_LENGTH * 2];
		char memberType[64];
		char members[64];
		char stat[128];
		char title[PS_MENU_ITEM_LENGTH];
		char line[PS_MENU_ITEM_LENGTH];
		char info[PS_MENU_ITEM_LENGTH];
		GetJsonString(group, "entity_type", type, sizeof(type));
		GetJsonString(group, "target_name", target, sizeof(target));
		GetJsonString(group, "name", name, sizeof(name));
		GetJsonString(result, "entity_type", memberType, sizeof(memberType));
		GetJsonString(result, "type_name", members, sizeof(members));
		GetJsonString(result, "display_name", stat, sizeof(stat));
		FitText(name, sizeof(name), PS_MENU_NAME_BYTES);

		Menu menu = new Menu(MenuHandler_Group);
		FormatEx(info, sizeof(info), "back\t%s\t%s\t%s", section, type, target);
		menu.AddItem(info, "", ITEMDRAW_IGNORE);
		menu.ExitBackButton = true;
		FormatEx(title, sizeof(title), StrEqual(section, PS_MENU_BADGES) ? "Top %s wearing %s" : "Top %s of %s", members, name);
		FormatEx(line, sizeof(line), "Ranked by %s", stat);
		MenuTitle(menu, title, line);
		AddMembersToMenu(menu, memberType, view_as<PulseStatsJsonArray>(result.GetObject("rows")));
		DisplayPulseMenu(client, menu);
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** "#1  Alice — 1,234" for each member, a choice that opens them. */
void AddMembersToMenu(Menu menu, const char[] type, PulseStatsJsonArray rows)
{
	char name[MAX_NAME_LENGTH];
	char target[128];
	char value[64];
	char info[PS_MENU_ITEM_LENGTH];
	char line[PS_MENU_ITEM_LENGTH];
	for (int i = 0; rows != null && i < rows.Length; i++)
	{
		PulseStatsJson row = rows.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "name", name, sizeof(name));
		GetJsonString(row, "target_name", target, sizeof(target));
		GetJsonString(row, "text", value, sizeof(value));
		FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
		FormatEx(info, sizeof(info), "%s\t%s", type, target);
		FormatEx(line, sizeof(line), "#%d  %s — %s", i + 1, name[0] != '\0' ? name : target, value);
		menu.AddItem(info, line);
	}
	if (rows == null || rows.Length == 0)
		MenuLine(menu, "Nobody is ranked yet.");
}

/** A `get group` / `get groups` reply: its entries are groups of players, not entities with stats of their own. */
bool IsGroup(PulseStatsJson result)
{
	return result.GetType("group") == PulseStatsJson_Bool && result.GetBool("group");
}

/** "#2 of 14 clans by Points" - its place, or nothing when it has none. */
void GroupPlace(PulseStatsJson result, char[] buffer, int maxlen)
{
	char stat[128];
	char typeName[64];
	GetJsonString(result, "display_name", stat, sizeof(stat));
	GetJsonString(result, "type_name", typeName, sizeof(typeName));
	int position = result.GetType("position") == PulseStatsJson_Int ? result.GetInt("position") : 0;
	int total = result.GetType("total") == PulseStatsJson_Int ? result.GetInt("total") : 0;
	if (position > 0 && total > 0)
		FormatEx(buffer, maxlen, "#%d of %d %s by %s", position, total, typeName, stat);
	else
		buffer[0] = '\0';
}

/** "Kills: 1234  (56.5 each)" - a total, and what it is for one member when it adds up (a sum). */
void GroupStatLine(PulseStatsJson row, char[] buffer, int maxlen)
{
	char label[128];
	char text[64];
	char average[64];
	GetJsonString(row, "display_name", label, sizeof(label));
	GetJsonString(row, "text", text, sizeof(text));
	if (row.GetType("average_text") == PulseStatsJson_String && row.GetString("average_text", average, sizeof(average))
		&& average[0] != '\0')
		FormatEx(buffer, maxlen, "%s: %s  (%s each)", label, text, average);
	else
		FormatEx(buffer, maxlen, "%s: %s", label, text);
}

/** "Players" - what the members are, as their own type names itself (a group of any type's entities, #319). */
void GroupMembersName(PulseStatsJson result, char[] buffer, int maxlen)
{
	PulseStatsJson type = result.GetObject("members_type");
	if (type == null || !type.GetString("display_name", buffer, maxlen) || buffer[0] == '\0')
		strcopy(buffer, maxlen, "Members");
}

/** A stat's section in the group's stats: the pack's category of it ("Weapon", "Team"), "Other" without one. */
void GroupStatCategory(PulseStatsJson row, char[] buffer, int maxlen)
{
	if (row.GetType("category") != PulseStatsJson_String || !row.GetString("category", buffer, maxlen) || buffer[0] == '\0')
		strcopy(buffer, maxlen, "Other");
}

/** The categories of the group's stats, in the order their first stat comes (the server's main stat first). */
ArrayList GroupCategories(PulseStatsJsonArray stats)
{
	ArrayList categories = new ArrayList(ByteCountToCells(64));
	char category[64];
	for (int i = 0; stats != null && i < stats.Length; i++)
	{
		PulseStatsJson row = stats.GetObject(i);
		if (row == null)
			continue;
		GroupStatCategory(row, category, sizeof(category));
		if (categories.FindString(category) == -1)
			categories.PushString(category);
	}
	return categories;
}

/**
 * The group's menus (#381, and everything the website shows of it since): a menu of sections, and each section a
 * menu of its own with Back. Every line is an item, so a long list pages instead of overflowing the one page a
 * menu of raw lines has - which is what left a country of forty stats showing nothing at all.
 *
 *   ""            Members (N) / Their stats / Favourites / About
 *   "members"     the members, best first by their own main stat; one opens them
 *   "stats"       the stats' categories (straight to the lines when there is one); "stats:N" one category, each
 *                 stat a choice: the best of the members by it ("top:N:<stat>", RequestGroupTop)
 *   "favourites"  their favourite team, weapon, map... together; one opens it
 *   "about"       its place, how many members, its link, its infos
 *
 * The item of each section carries "<section>\t<type>\t<target>", and every sub-menu keeps its way back in a
 * hidden first item, so nothing is stored per client: a choice asks the daemon again (the menu step cooldown).
 */
void ShowGroup(int client, PulseStatsJson result, const char[] player, const char[] section)
{
	char type[64];
	char target[128];
	char name[MAX_NAME_LENGTH * 2];
	char place[192];
	char members[64];
	char title[PS_MENU_ITEM_LENGTH];
	char line[PS_MENU_ITEM_LENGTH];
	char info[PS_MENU_ITEM_LENGTH];
	char fullName[MAX_NAME_LENGTH * 2];
	GetJsonString(result, "entity_type", type, sizeof(type));
	GetJsonString(result, "target_name", target, sizeof(target));
	GetJsonString(result, "name", fullName, sizeof(fullName));
	strcopy(name, sizeof(name), fullName);
	FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
	GroupPlace(result, place, sizeof(place));
	GroupMembersName(result, members, sizeof(members));
	int count = result.GetType("members") == PulseStatsJson_Int ? result.GetInt("members") : 0;
	PulseStatsJsonArray stats = view_as<PulseStatsJsonArray>(result.GetObject("stats"));
	PulseStatsJsonArray favourites = view_as<PulseStatsJsonArray>(result.GetObject("favourites"));

	if (player[0] != '\0')
		FormatEx(title, sizeof(title), "%s  (%s)", name, player);
	else
		strcopy(title, sizeof(title), name);

	Menu menu = new Menu(MenuHandler_Group);
	if (section[0] == '\0')
	{
		MenuTitle(menu, title, place);
		FormatEx(info, sizeof(info), "members\t%s\t%s", type, target);
		FormatEx(line, sizeof(line), "%s  (%d)", members, count);
		menu.AddItem(info, line);
		FormatEx(info, sizeof(info), "stats\t%s\t%s", type, target);
		menu.AddItem(info, "Their stats");
		if (favourites != null && favourites.Length > 0)
		{
			FormatEx(info, sizeof(info), "favourites\t%s\t%s", type, target);
			FormatEx(line, sizeof(line), "Favourites  (%d)", favourites.Length);
			menu.AddItem(info, line);
		}
		FormatEx(info, sizeof(info), "about\t%s\t%s", type, target);
		menu.AddItem(info, "About");
		DisplayPulseMenu(client, menu);
		return;
	}

	// the way back: a hidden first item, read when Back is pressed
	bool inCategory = StrContains(section, "stats:") == 0;
	FormatEx(info, sizeof(info), "back\t%s\t%s\t%s", inCategory ? "stats" : "", type, target);
	menu.AddItem(info, "", ITEMDRAW_IGNORE);
	menu.ExitBackButton = true;

	if (StrEqual(section, "members"))
	{
		char statName[128];
		PulseStatsJson stat = result.GetObject("members_stat");
		if (stat != null)
			stat.GetString("display_name", statName, sizeof(statName));
		FormatEx(line, sizeof(line), "%s of %s", members, name);
		if (statName[0] != '\0')
			Format(statName, sizeof(statName), "by %s", statName);
		MenuTitle(menu, line, statName);
		PulseStatsJson memberType = result.GetObject("members_type");
		char code[64] = "player";
		if (memberType != null)
			memberType.GetString("code", code, sizeof(code));
		PulseStatsJsonArray listed = view_as<PulseStatsJsonArray>(result.GetObject("members_list"));
		AddMembersToMenu(menu, code, listed);
		int hidden = count - (listed != null ? listed.Length : 0);
		if (listed != null && listed.Length > 0 && hidden > 0)
		{
			FormatEx(line, sizeof(line), "…and %d more", hidden);
			MenuLine(menu, line);
		}
	}
	else if (StrEqual(section, "stats") || inCategory)
	{
		ArrayList categories = GroupCategories(stats);
		int chosen = inCategory ? StringToInt(section[6]) : (categories.Length == 1 ? 0 : -1);
		char category[64];
		if (chosen < 0 || chosen >= categories.Length)
		{
			FormatEx(line, sizeof(line), "Their stats  (%d %s)", count, members);
			MenuTitle(menu, title, line);
			for (int i = 0; i < categories.Length; i++)
			{
				categories.GetString(i, category, sizeof(category));
				FormatEx(info, sizeof(info), "stats:%d\t%s\t%s", i, type, target);
				menu.AddItem(info, category);
			}
			if (categories.Length == 0)
				MenuLine(menu, "Nothing yet.");
		}
		else
		{
			categories.GetString(chosen, category, sizeof(category));
			FormatEx(line, sizeof(line), "Their stats » %s", category);
			MenuTitle(menu, title, line);
			char rowCategory[64];
			char statKey[64];
			char text[PS_MENU_ITEM_LENGTH];
			for (int i = 0; stats != null && i < stats.Length; i++)
			{
				PulseStatsJson row = stats.GetObject(i);
				if (row == null)
					continue;
				GroupStatCategory(row, rowCategory, sizeof(rowCategory));
				if (!StrEqual(rowCategory, category))
					continue;
				GroupStatLine(row, text, sizeof(text));
				// a stat its members can be ranked by is a choice: who of them is the best at it
				if (row.GetType("rankable") == PulseStatsJson_Bool && row.GetBool("rankable")
					&& row.GetString("stat_key", statKey, sizeof(statKey)))
				{
					FitText(text, sizeof(text), PS_MENU_LINE_BYTES - 4);
					StrCat(text, sizeof(text), "  »");
					FormatEx(info, sizeof(info), "top:%d:%s\t%s\t%s", chosen, statKey, type, target);
					menu.AddItem(info, text);
				}
				else
					MenuLine(menu, text);
			}
		}
		delete categories;
	}
	else if (StrEqual(section, "favourites"))
	{
		MenuTitle(menu, title, "Favourites  (of them all)");
		char label[128];
		char favourite[128];
		char favType[64];
		char favTarget[128];
		for (int i = 0; favourites != null && i < favourites.Length; i++)
		{
			PulseStatsJson row = favourites.GetObject(i);
			if (row == null)
				continue;
			GetJsonString(row, "label", label, sizeof(label));
			GetJsonString(row, "name", favourite, sizeof(favourite));
			GetJsonString(row, "entity_type", favType, sizeof(favType));
			GetJsonString(row, "target_name", favTarget, sizeof(favTarget));
			FitText(favourite, sizeof(favourite), PS_MENU_NAME_BYTES);
			FormatEx(info, sizeof(info), "%s\t%s", favType, favTarget);
			FormatEx(line, sizeof(line), "%s:  %s", label, favourite);
			menu.AddItem(info, line);
		}
	}
	else
	{
		MenuTitle(menu, title, "About");
		char url[192];
		if (place[0] != '\0')
			MenuLine(menu, place);
		FormatEx(line, sizeof(line), "%s:  %d", members, count);
		MenuLine(menu, line);
		if (result.GetType("url") == PulseStatsJson_String && result.GetString("url", url, sizeof(url)) && url[0] != '\0')
			MenuLine(menu, url);
		PulseStatsJsonArray infos = view_as<PulseStatsJsonArray>(result.GetObject("infos"));
		char label[128];
		// as long as the name can be: a 64-character name in a 3-byte script did not fit 192 bytes, so it was
		// not seen to be the name and was listed again, cut
		char text[MAX_NAME_LENGTH * 2];
		for (int i = 0; infos != null && i < infos.Length; i++)
		{
			PulseStatsJson row = infos.GetObject(i);
			if (row == null)
				continue;
			GetJsonString(row, "display_name", label, sizeof(label));
			GetJsonString(row, "text", text, sizeof(text));
			if (StrEqual(text, url) || StrEqual(text, fullName))
				continue;                            // already the link, or the title
			FormatEx(line, sizeof(line), "%s:  %s", label, text);
			MenuLine(menu, line);
		}
	}
	DisplayPulseMenu(client, menu);
}

/** The server console: every section of the group, one line each. */
void PrintGroup(int client, PulseStatsJson result, const char[] player)
{
	char name[MAX_NAME_LENGTH * 2];
	char place[192];
	char members[64];
	char url[192];
	char line[PS_MENU_ITEM_LENGTH];
	GetJsonString(result, "name", name, sizeof(name));
	GroupPlace(result, place, sizeof(place));
	GroupMembersName(result, members, sizeof(members));
	int count = result.GetType("members") == PulseStatsJson_Int ? result.GetInt("members") : 0;
	if (player[0] != '\0')
		Reply(client, "%s (of %s): %d %s%s%s", name, player, count, members, place[0] != '\0' ? " - " : "", place);
	else
		Reply(client, "%s: %d %s%s%s", name, count, members, place[0] != '\0' ? " - " : "", place);
	if (result.GetType("url") == PulseStatsJson_String && result.GetString("url", url, sizeof(url)) && url[0] != '\0')
		Reply(client, "%s", url);

	PulseStatsJsonArray listed = view_as<PulseStatsJsonArray>(result.GetObject("members_list"));
	char memberName[MAX_NAME_LENGTH];
	char value[64];
	if (listed != null && listed.Length > 0)
		Reply(client, "%s:", members);
	for (int i = 0; listed != null && i < listed.Length; i++)
	{
		PulseStatsJson row = listed.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "name", memberName, sizeof(memberName));
		GetJsonString(row, "text", value, sizeof(value));
		Reply(client, "  #%d %s - %s", i + 1, memberName, value);
	}

	PulseStatsJsonArray stats = view_as<PulseStatsJsonArray>(result.GetObject("stats"));
	ArrayList categories = GroupCategories(stats);
	char category[64];
	char rowCategory[64];
	for (int c = 0; c < categories.Length; c++)
	{
		categories.GetString(c, category, sizeof(category));
		Reply(client, "Their stats - %s:", category);
		for (int i = 0; stats != null && i < stats.Length; i++)
		{
			PulseStatsJson row = stats.GetObject(i);
			if (row == null)
				continue;
			GroupStatCategory(row, rowCategory, sizeof(rowCategory));
			if (!StrEqual(rowCategory, category))
				continue;
			GroupStatLine(row, line, sizeof(line));
			Reply(client, "  %s", line);
		}
	}
	delete categories;

	PulseStatsJsonArray favourites = view_as<PulseStatsJsonArray>(result.GetObject("favourites"));
	char label[128];
	char favourite[128];
	for (int i = 0; favourites != null && i < favourites.Length; i++)
	{
		PulseStatsJson row = favourites.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "label", label, sizeof(label));
		GetJsonString(row, "name", favourite, sizeof(favourite));
		Reply(client, "%s: %s", label, favourite);
	}
	PulseStatsJsonArray infos = view_as<PulseStatsJsonArray>(result.GetObject("infos"));
	char text[192];
	for (int i = 0; infos != null && i < infos.Length; i++)
	{
		PulseStatsJson row = infos.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "display_name", label, sizeof(label));
		GetJsonString(row, "text", text, sizeof(text));
		Reply(client, "%s: %s", label, text);
	}
}

/**
 * A choice in a group's menus: a section ("<section>\t<type>\t<target>") asks for the group again and shows that
 * section; anything else is an entity ("<type>\t<target>": a member, a favourite) and opens it. Back reads the
 * hidden first item ("back\t<section>\t<type>\t<target>").
 */
public int MenuHandler_Group(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	char info[PS_MENU_ITEM_LENGTH];
	char title[PS_MENU_ITEM_LENGTH];
	char parts[4][128];
	int style;
	if (action == MenuAction_Cancel && item == MenuCancel_ExitBack && client > 0)
	{
		menu.GetItem(0, info, sizeof(info), style);
		if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) == 4 && StrEqual(parts[0], "back"))
		{
			if (StrEqual(parts[1], PS_MENU_BADGES))
				RequestBadges(client, parts[2], false);
			else
				RequestGroup(client, parts[2], "", parts[3], "", false, parts[1]);
		}
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;
	menu.GetItem(item, info, sizeof(info), style, title, sizeof(title));
	if (style == ITEMDRAW_DISABLED || info[0] == '\0')
		return 0;
	int found = ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[]));
	if (found == 3 && StrContains(parts[0], "top:") == 0)
	{
		char pieces[3][64];                                // "top", the category's number, the stat
		char section[32];
		if (ExplodeString(parts[0], ":", pieces, sizeof(pieces), sizeof(pieces[])) != 3)
			return 0;
		FormatEx(section, sizeof(section), "stats:%s", pieces[1]);
		RequestGroupTop(client, parts[1], parts[2], pieces[2], section);
	}
	else if (found == 3)
		RequestGroup(client, parts[1], "", parts[2], "", false, parts[0]);
	else if (found == 2)
		RequestEntity(client, parts[0], parts[1], title, false);
	return 0;
}

public void OnAwards(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char title[MAX_NAME_LENGTH * 2];
	pack.ReadString(title, sizeof(title));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else
	{
		char name[MAX_NAME_LENGTH];
		GetJsonString(result, "name", name, sizeof(name));
		if (name[0] != '\0' && !StrEqual(name, "-"))
			strcopy(title, sizeof(title), name);
		PulseStatsJsonArray rows = view_as<PulseStatsJsonArray>(result.GetObject("rows"));
		int total = result.GetType("total") == PulseStatsJson_Int ? result.GetInt("total") : 0;
		if (client > 0)
			ShowAwardsMenu(client, title, rows, total);
		else
			PrintAwards(client, title, rows, total);
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

public void OnPeriod(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char title[MAX_NAME_LENGTH * 2];
	pack.ReadString(title, sizeof(title));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (client > 0)
		ShowPeriodMenu(client, title, result);
	else
		PrintPeriod(client, title, result);
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

public void OnSession(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char title[MAX_NAME_LENGTH * 2];
	pack.ReadString(title, sizeof(title));
	char section[64];
	pack.ReadString(section, sizeof(section));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (client > 0)
		ShowSessionMenu(client, title, result, section);
	else
		PrintSession(client, title, result);
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** !compare: a menu of the players side by side; lines in the console. */
public void OnCompare(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	char targets[PS_COMPARE_MAX * 33];
	pack.ReadString(targets, sizeof(targets));
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (client > 0)
		ShowCompareMenu(client, targets, result);
	else
		PrintCompare(client, result);
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** "Alice vs Bob vs Carl": the compared players' names, in their order. */
void CompareNames(PulseStatsJson result, char[] buffer, int maxlen)
{
	buffer[0] = '\0';
	PulseStatsJsonArray players = view_as<PulseStatsJsonArray>(result.GetObject("players"));
	char name[MAX_NAME_LENGTH];
	for (int i = 0; players != null && i < players.Length; i++)
	{
		PulseStatsJson player = players.GetObject(i);
		GetJsonString(player, "name", name, sizeof(name));
		Format(buffer, maxlen, "%s%s%s", buffer, i > 0 ? " vs " : "", name);
	}
}

/** One compared player's name, by their index in the comparison. */
void ComparedName(PulseStatsJson result, int index, char[] buffer, int maxlen)
{
	PulseStatsJsonArray players = view_as<PulseStatsJsonArray>(result.GetObject("players"));
	PulseStatsJson player = players != null && index >= 0 && index < players.Length ? players.GetObject(index) : null;
	GetJsonString(player, "name", buffer, maxlen);
}

bool ArrayContainsInt(PulseStatsJsonArray values, int wanted)
{
	for (int i = 0; values != null && i < values.Length; i++)
	{
		if (values.GetInt(i) == wanted)
			return true;
	}
	return false;
}

/** "Kills: 120* | 98": a row's values in the players' order, its leaders marked (`best`, their indexes). */
void CompareRow(PulseStatsJson row, const char[] labelKey, char[] buffer, int maxlen)
{
	char label[128];
	GetJsonString(row, labelKey, label, sizeof(label));
	PulseStatsJsonArray texts = view_as<PulseStatsJsonArray>(row.GetObject("texts"));
	PulseStatsJsonArray best = view_as<PulseStatsJsonArray>(row.GetObject("best"));
	FormatEx(buffer, maxlen, "%s:", label);
	char text[64];
	for (int i = 0; texts != null && i < texts.Length; i++)
	{
		if (!texts.GetString(i, text, sizeof(text)) || text[0] == '\0')
			strcopy(text, sizeof(text), "-");
		Format(buffer, maxlen, "%s%s%s%s", buffer, i > 0 ? " |" : "", " ", text);
		if (ArrayContainsInt(best, i))
			StrCat(buffer, maxlen, "*");
	}
}

/** "Rows led: 5* | 3": how many of the shown stats each one leads, the most of them marked. */
void CompareRowsLed(PulseStatsJson result, char[] buffer, int maxlen)
{
	PulseStatsJsonArray led = view_as<PulseStatsJsonArray>(result.GetObject("rows_led"));
	strcopy(buffer, maxlen, "Rows led:");
	int top = -1;
	bool tied = true;
	for (int i = 0; led != null && i < led.Length; i++)
	{
		int count = led.GetInt(i, 0);
		if (i > 0 && count != top)
			tied = false;
		if (count > top)
			top = count;
	}
	for (int i = 0; led != null && i < led.Length; i++)
	{
		int count = led.GetInt(i, 0);
		Format(buffer, maxlen, "%s%s %d%s", buffer, i > 0 ? " |" : "", count, !tied && count == top ? "*" : "");
	}
}

int CompareTimes(PulseStatsJsonArray counts, int attacker, int victim)
{
	for (int i = 0; counts != null && i < counts.Length; i++)
	{
		PulseStatsJson count = counts.GetObject(i);
		if (count != null && count.GetInt("attacker") == attacker && count.GetInt("victim") == victim)
			return count.GetInt("times", 0);
	}
	return 0;
}

/**
 * What they did to each other, a line per event and pair: "Kills: Alice 12 – 8 Bob" (each pair of three or four
 * players that met has its own). Returns how many lines it gave `AddLine`-style: to the menu, or printed.
 */
int CompareDuels(int client, Menu menu, PulseStatsJson result)
{
	PulseStatsJson duels = result.GetObject("head_to_head");
	PulseStatsJsonArray events = duels != null ? view_as<PulseStatsJsonArray>(duels.GetObject("events")) : null;
	PulseStatsJsonArray players = view_as<PulseStatsJsonArray>(result.GetObject("players"));
	int playerCount = players != null ? players.Length : 0;
	char eventName[64];
	char left[MAX_NAME_LENGTH];
	char right[MAX_NAME_LENGTH];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int e = 0; events != null && e < events.Length; e++)
	{
		PulseStatsJson event = events.GetObject(e);
		if (event == null)
			continue;
		GetJsonString(event, "display_name", eventName, sizeof(eventName));
		PulseStatsJsonArray counts = view_as<PulseStatsJsonArray>(event.GetObject("counts"));
		for (int a = 0; a < playerCount; a++)
		{
			for (int b = a + 1; b < playerCount; b++)
			{
				int ours = CompareTimes(counts, a, b);
				int theirs = CompareTimes(counts, b, a);
				if (ours + theirs == 0)
					continue;
				ComparedName(result, a, left, sizeof(left));
				ComparedName(result, b, right, sizeof(right));
				FormatEx(line, sizeof(line), "%s: %s %d – %d %s", eventName, left, ours, theirs, right);
				if (menu != null)
					MenuLine(menu, line);
				else
					Reply(client, "%s", line);
				shown++;
			}
		}
	}
	return shown;
}

void ShowCompareMenu(int client, const char[] targets, PulseStatsJson result)
{
	Menu menu = new Menu(MenuHandler_Compare);
	char names[PS_MENU_ITEM_LENGTH];
	CompareNames(result, names, sizeof(names));
	FitText(names, sizeof(names), PS_MENU_LINE_BYTES);
	MenuTitle(menu, "Compare", names);

	char item[192];
	char line[PS_MENU_ITEM_LENGTH];
	// the switch between the stats a profile leads with and every one of them, first: it is the one slot to pick
	bool every = result.GetBool("all_stats");
	int statCount = result.GetInt("stat_count", 0);
	PulseStatsJsonArray stats = view_as<PulseStatsJsonArray>(result.GetObject("stats"));
	int shownStats = stats != null ? stats.Length : 0;
	int leading = 0;
	for (int i = 0; i < shownStats; i++)
	{
		PulseStatsJson stat = stats.GetObject(i);
		if (stat != null && stat.GetBool("leading"))
			leading++;
	}
	if (!every && statCount > shownStats)
	{
		FormatEx(item, sizeof(item), "%s\t1\t%s", PS_MENU_COMPARE, targets);
		FormatEx(line, sizeof(line), "Every stat (%d)  »", statCount);
		menu.AddItem(item, line);
	}
	else if (every && leading > 0 && leading < shownStats)
	{
		FormatEx(item, sizeof(item), "%s\t0\t%s", PS_MENU_COMPARE, targets);
		FormatEx(line, sizeof(line), "Leading stats only (%d)  »", leading);
		menu.AddItem(item, line);
	}

	MenuSection(menu, "Who they are");
	PulseStatsJsonArray facts = view_as<PulseStatsJsonArray>(result.GetObject("facts"));
	for (int i = 0; facts != null && i < facts.Length; i++)
	{
		PulseStatsJson fact = facts.GetObject(i);
		if (fact == null)
			continue;
		CompareRow(fact, "name", line, sizeof(line));
		MenuLine(menu, line);
	}

	MenuSection(menu, every ? "Every stat" : "Stats");
	for (int i = 0; i < shownStats; i++)
	{
		PulseStatsJson stat = stats.GetObject(i);
		if (stat == null)
			continue;
		CompareRow(stat, "display_name", line, sizeof(line));
		MenuLine(menu, line);
	}
	if (shownStats == 0)
		MenuLine(menu, "No stats to compare yet.");
	else
	{
		CompareRowsLed(result, line, sizeof(line));
		MenuLine(menu, line);
	}

	MenuSection(menu, "Head to head");
	if (CompareDuels(client, menu, result) == 0)
		MenuLine(menu, "They have not met yet.");
	MenuLine(menu, "* leads the row: the highest value");
	DisplayPulseMenu(client, menu);
}

void PrintCompare(int client, PulseStatsJson result)
{
	char line[PS_MENU_ITEM_LENGTH];
	CompareNames(result, line, sizeof(line));
	Reply(client, "Compare: %s", line);
	PulseStatsJsonArray facts = view_as<PulseStatsJsonArray>(result.GetObject("facts"));
	for (int i = 0; facts != null && i < facts.Length; i++)
	{
		PulseStatsJson fact = facts.GetObject(i);
		if (fact == null)
			continue;
		CompareRow(fact, "name", line, sizeof(line));
		Reply(client, "%s", line);
	}
	PulseStatsJsonArray stats = view_as<PulseStatsJsonArray>(result.GetObject("stats"));
	for (int i = 0; stats != null && i < stats.Length; i++)
	{
		PulseStatsJson stat = stats.GetObject(i);
		if (stat == null)
			continue;
		CompareRow(stat, "display_name", line, sizeof(line));
		Reply(client, "%s", line);
	}
	CompareRowsLed(result, line, sizeof(line));
	Reply(client, "%s", line);
	if (CompareDuels(client, null, result) == 0)
		Reply(client, "Head to head: they have not met yet.");
	Reply(client, "* leads the row: the highest value");
}

/** The "Every stat" / "Leading stats only" switch: the same comparison again, the other way. */
public int MenuHandler_Compare(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;
	char info[192];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED || StrContains(info, PS_MENU_COMPARE) != 0)
		return 0;
	char parts[3][PS_COMPARE_MAX * 33];
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) < 3)
		return 0;
	RequestCompare(client, parts[2], StringToInt(parts[1]) != 0, false);
	return 0;
}

public void OnServer(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	if (result == null)
		ReplyError(client, reply);
	else if (client > 0)
		ShowServerMenu(client, result, IsStatsAdmin(client));
	else
	{
		char name[PS_MENU_ITEM_LENGTH];
		char shortName[PS_MENU_ITEM_LENGTH];
		char mainStat[PS_MENU_ITEM_LENGTH];
		GetJsonString(result, "name", name, sizeof(name));
		GetJsonString(result, "short_name", shortName, sizeof(shortName));
		GetJsonString(result, "main_player_stat", mainStat, sizeof(mainStat));
		Reply(client, "Server: %s (%s)", name, shortName);
		Reply(client, "Players: %d / %d | Main player stat: %s", result.GetInt("players"),
			result.GetInt("max_players"), mainStat);
		PrintValues(client, result.GetObject("stats"), null);
		PrintValues(client, result.GetObject("infos"), null);
		PrintValues(client, result.GetObject("config"), null);
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

/** The groups of the pack's list under their headings: a menu, or lines in the console. */
public void OnPointsInfo(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client == -1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	PulseStatsJsonArray groups = result != null ? view_as<PulseStatsJsonArray>(result.GetObject("groups")) : null;
	if (result == null)
		ReplyError(client, reply);
	else if (groups == null || groups.Length == 0)
		Reply(client, "This server does not say what its actions give.");
	else
	{
		char mapName[PS_MENU_NAME_BYTES + 1];
		if (!result.GetString("map_name", mapName, sizeof(mapName)))
			mapName[0] = '\0';                // the daemon does not know the map yet
		char head[PS_MENU_ITEM_LENGTH];
		FormatEx(head, sizeof(head), "%s%s%d playing", mapName, mapName[0] != '\0' ? "  ·  " : "", result.GetInt("players"));
		Menu menu = null;
		if (client > 0)
		{
			menu = new Menu(MenuHandler_ReadOnly);
			MenuTitle(menu, "Points", head);
		}
		else
			Reply(client, "Points: %s", head);
		char label[PS_MENU_ITEM_LENGTH];
		char value[PS_MENU_ITEM_LENGTH];
		char line[PS_MENU_ITEM_LENGTH];
		for (int i = 0; i < groups.Length; i++)
		{
			PulseStatsJson group = groups.GetObject(i);
			PulseStatsJsonArray lines = group != null ? view_as<PulseStatsJsonArray>(group.GetObject("lines")) : null;
			if (lines == null)
				continue;
			GetJsonString(group, "name", label, sizeof(label));
			if (menu != null)
				MenuSection(menu, label);
			else
				Reply(client, "%s", label);
			for (int j = 0; j < lines.Length; j++)
			{
				PulseStatsJson row = lines.GetObject(j);
				if (row == null)
					continue;
				GetJsonString(row, "label", label, sizeof(label));
				GetJsonString(row, "value", value, sizeof(value));
				FormatEx(line, sizeof(line), "%s:  %s", label, value);
				if (menu != null)
					MenuLine(menu, line);
				else
					Reply(client, "  %s", line);
			}
		}
		if (menu != null)
			DisplayPulseMenu(client, menu);
	}
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

public void OnPlayerSettings(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client < 1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	PulseStatsJson privacy = result != null ? result.GetObject("privacy") : null;
	if (privacy == null)
		ReplyError(client, reply);
	else
		ShowPrivacyMenu(client, privacy.GetBool("hide_rank"), privacy.GetBool("hide_profile"));
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

public void OnPlayerSettingsUpdated(int request_id, bool success, const char[] response, any data)
{
	DataPack pack = view_as<DataPack>(data);
	ReplySource source;
	int client = ReadReplyTarget(pack, source);
	delete pack;
	if (client < 1)
		return;

	ReplySource previous = SetCmdReplySource(source);
	PulseStatsJson reply = PulseStatsJson.Parse(response);
	PulseStatsJson result = success && reply != null ? reply.GetObject("data") : null;
	PulseStatsJson privacy = result != null ? result.GetObject("privacy") : null;
	if (privacy == null)
		ReplyError(client, reply);
	else
		ShowPrivacyMenu(client, privacy.GetBool("hide_rank"), privacy.GetBool("hide_profile"));
	if (reply != null)
		PulseStats_CloseJson(reply);
	SetCmdReplySource(previous);
}

void ShowPrivacyMenu(int client, bool hideRank, bool hideProfile)
{
	Menu menu = new Menu(MenuHandler_Privacy);
	MenuTitle(menu, "Privacy", "Choose what others can see");
	char info[16];
	char item[PS_MENU_ITEM_LENGTH];
	FormatEx(info, sizeof(info), "%d\t%d", !hideRank, hideProfile);
	FormatEx(item, sizeof(item), "My leaderboard rank:  %s", hideRank ? "[Hidden]" : "[Shown]");
	menu.AddItem(info, item);
	FormatEx(info, sizeof(info), "%d\t%d", hideRank, !hideProfile);
	FormatEx(item, sizeof(item), "My profile details:  %s", hideProfile ? "[Hidden]" : "[Shown]");
	menu.AddItem(info, item);
	MenuSpacer(menu);
	MenuLine(menu, "You can always see your own stats.");
	MenuLine(menu, "Admins can see hidden profiles.");
	DisplayPulseMenu(client, menu);
}

/**
 * The awards somebody has won, newest first, with the period each was won in.
 *
 * A rank is part of the fact: second place in "best killer" is not "best killer". The scope is the other half
 * - which map it was won on - because a map award means something different on every map.
 */
void ShowAwardsMenu(int client, const char[] title, PulseStatsJsonArray rows, int total)
{
	Menu menu = new Menu(MenuHandler_ReadOnly);
	MenuTitle(menu, "Awards", title);
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; rows != null && i < rows.Length; i++)
	{
		PulseStatsJson row = rows.GetObject(i);
		if (row == null)
			continue;
		AwardLine(row, line, sizeof(line));
		MenuLine(menu, line);
		shown++;
	}
	if (shown == 0)
		MenuLine(menu, "No award yet.");
	else if (total > shown)
	{
		FormatEx(line, sizeof(line), "...and %d more", total - shown);
		MenuLine(menu, line);
	}
	DisplayPulseMenu(client, menu);
}

/** "Best killer (2nd) | ze_mako | 14" - the award, the rank when it is not first, where, and the value. */
void AwardLine(PulseStatsJson row, char[] buffer, int maxlen)
{
	char award[128];
	char scope[128];
	char value[64];
	GetJsonString(row, "display_name", award, sizeof(award));
	FormatValue(row, "value", value, sizeof(value));
	int rank = row.GetType("rank_position") == PulseStatsJson_Int ? row.GetInt("rank_position") : 1;
	if (row.GetType("scope_target") != PulseStatsJson_String || !row.GetString("scope_target", scope, sizeof(scope)))
		scope[0] = '\0';
	if (rank > 1)
	{
		char place[8];
		RankSuffix(rank, place, sizeof(place));
		Format(award, sizeof(award), "%s (%s)", award, place);
	}
	if (scope[0] != '\0')
		FormatEx(buffer, maxlen, "%s — %s  (%s)", award, value, scope);
	else
		FormatEx(buffer, maxlen, "%s — %s", award, value);
}

/**
 * The period running now: what the player has gained in it, and what it would give out if it ended here.
 *
 * Those are the two halves of "how is this map going". The gains come first because they are about whoever
 * asked; the awards are what is at stake. Every other open period is an entry that opens the same menu for it
 * - "this map" and "today" are the same question of a different window.
 */
void ShowPeriodMenu(int client, const char[] title, PulseStatsJson result)
{
	char kind[128];
	char scope[128];
	GetJsonString(result, "display_name", kind, sizeof(kind));
	if (result.GetType("scope_target") != PulseStatsJson_String || !result.GetString("scope_target", scope, sizeof(scope)))
		scope[0] = '\0';

	Menu menu = new Menu(MenuHandler_Period);
	char line[PS_MENU_ITEM_LENGTH];
	// how long and how many is the period itself, so it stands in the title on every page
	if (scope[0] != '\0')
		FormatEx(line, sizeof(line), "%s\nRunning for %d min · %d player(s)", scope,
			result.GetInt("seconds") / 60, result.GetInt("players"));
	else
		FormatEx(line, sizeof(line), "Running for %d min · %d player(s)",
			result.GetInt("seconds") / 60, result.GetInt("players"));
	MenuTitle(menu, kind, line);

	PulseStatsJsonArray gained = view_as<PulseStatsJsonArray>(result.GetObject("gained"));
	if (gained != null && gained.Length > 0)
	{
		if (title[0] != '\0')
			FormatEx(line, sizeof(line), "Gained by %s", title);
		else
			strcopy(line, sizeof(line), "Gained this period");
		MenuSection(menu, line);
		char stat[128];
		char value[64];
		for (int i = 0; i < gained.Length; i++)
		{
			PulseStatsJson entry = gained.GetObject(i);
			if (entry == null)
				continue;
			GetJsonString(entry, "display_name", stat, sizeof(stat));
			FormatValue(entry, "value", value, sizeof(value));
			FormatEx(line, sizeof(line), "%s: %s", stat, value);
			MenuLine(menu, line);
		}
	}
	else if (title[0] != '\0')
		MenuLine(menu, "Nothing gained in this period yet.");

	PulseStatsJsonArray awards = view_as<PulseStatsJsonArray>(result.GetObject("awards"));
	if (awards != null && awards.Length > 0)
	{
		MenuSection(menu, "Would win, if it ended now");
		AddPeriodAwards(menu, awards);
	}

	// the other windows that are open: today, this week. The same question of a wider period.
	PulseStatsJsonArray others = view_as<PulseStatsJsonArray>(result.GetObject("open_kinds"));
	char current[64];
	GetJsonString(result, "kind", current, sizeof(current));
	char target[96];                                          // who this menu is about: nobody for !periods
	if (result.GetType("target_name") != PulseStatsJson_String || !result.GetString("target_name", target, sizeof(target)))
		target[0] = '\0';
	char item[160];
	int offered = 0;
	for (int i = 0; others != null && i < others.Length; i++)
	{
		PulseStatsJson entry = others.GetObject(i);
		char other[64];
		char otherName[128];
		if (entry == null || !entry.GetString("kind", other, sizeof(other)) || StrEqual(other, current))
			continue;
		if (offered++ == 0)
			MenuSection(menu, "Also running");
		GetJsonString(entry, "display_name", otherName, sizeof(otherName));
		FormatEx(line, sizeof(line), "%s  »", otherName);
		FormatEx(item, sizeof(item), "%s\t%s", other, target);
		menu.AddItem(item, line);
	}
	menu.ExitButton = true;
	DisplayPulseMenu(client, menu);
}

void AddPeriodAwards(Menu menu, PulseStatsJsonArray awards)
{
	char award[128];
	char name[MAX_NAME_LENGTH];
	char value[64];
	char line[PS_MENU_ITEM_LENGTH];
	for (int i = 0; i < awards.Length; i++)
	{
		PulseStatsJson entry = awards.GetObject(i);
		if (entry == null)
			continue;
		GetJsonString(entry, "display_name", award, sizeof(award));
		PulseStatsJsonArray rows = view_as<PulseStatsJsonArray>(entry.GetObject("rows"));
		for (int r = 0; rows != null && r < rows.Length; r++)
		{
			PulseStatsJson row = rows.GetObject(r);
			if (row == null)
				continue;
			if (row.GetType("name") != PulseStatsJson_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
				GetJsonString(row, "target_name", name, sizeof(name));
			FormatValue(row, "value", value, sizeof(value));
			int rank = row.GetType("rank") == PulseStatsJson_Int ? row.GetInt("rank") : 1;
			if (rank > 1)
				FormatEx(line, sizeof(line), "      #%d  %s — %s", rank, name, value);
			else
				FormatEx(line, sizeof(line), "%s:  %s — %s", award, name, value);
			MenuLine(menu, line);
		}
	}
}

/** The console has no menus: the same two halves as lines. */
void PrintAwards(int client, const char[] title, PulseStatsJsonArray rows, int total)
{
	Reply(client, "Awards of %s (%d):", title, total);
	char line[PS_MENU_ITEM_LENGTH];
	for (int i = 0; rows != null && i < rows.Length; i++)
	{
		PulseStatsJson row = rows.GetObject(i);
		if (row == null)
			continue;
		AwardLine(row, line, sizeof(line));
		Reply(client, "%s", line);
	}
	if (rows == null || rows.Length == 0)
		Reply(client, "No award yet.");
}

/**
 * `!session`: this visit, as a menu (#209).
 *
 * Three things, in the order a player asks them: how long they have been here, where they stand in the
 * ranking and how far they have moved this visit, and what moved to get them there. No awards and no other
 * periods - that is `!periods`.
 *
 * A gain carries its own printed form (`display_gain`), so a duration reads "1m 54s" and not "114"; the
 * sign is written out, because a stat that went down shown as "Deaths +4" is worse than no number at all.
 */
/**
 * !session: who, how long and where they stand head every page; under them the categories their stats moved in
 * (as !stats has them), each opening what moved in it, biggest first, and "Player info". With one category of
 * changes and no info it is opened straight away.
 */
void ShowSessionMenu(int client, const char[] title, PulseStatsJson result, const char[] section)
{
	Menu menu = new Menu(MenuHandler_Session);

	char name[MAX_NAME_LENGTH * 2];
	GetJsonString(result, "name", name, sizeof(name));
	char target[64];
	GetJsonString(result, "target_name", target, sizeof(target));
	char head[PS_MENU_ITEM_LENGTH];
	char line[PS_MENU_ITEM_LENGTH];
	SessionTimeLine(result, line, sizeof(line));
	FormatEx(head, sizeof(head), "%s\n%s", StrEqual(name, "-") ? title : name, line);
	if (SessionRankLine(result, line, sizeof(line)))
		Format(head, sizeof(head), "%s\n%s", head, line);
	MenuTitle(menu, "This visit", head);

	PulseStatsJsonArray changes = view_as<PulseStatsJsonArray>(result.GetObject("changes"));
	PulseStatsJson rawSections = result.GetObject("sections");
	PulseStatsJsonArray sections = rawSections != null && rawSections.IsArray
		? view_as<PulseStatsJsonArray>(rawSections) : null;
	int infoCount = PlayerInfoCount(result);
	char item[192];

	if (changes == null || changes.Length == 0)
		MenuLine(menu, "Nothing has moved yet this visit.");
	if (sections == null)
	{
		// a daemon that sends no categories: every change, as before
		for (int i = 0; changes != null && i < changes.Length; i++)
		{
			PulseStatsJson entry = changes.GetObject(i);
			if (entry == null)
				continue;
			SessionChangeLine(entry, line, sizeof(line));
			MenuLine(menu, line);
		}
		AddPlayerInfoLines(menu, result);
		DisplayPulseMenu(client, menu);
		return;
	}

	int picked = -1;
	bool infoPicked = false;
	if (section[0] != '\0')
	{
		infoPicked = IsInfoSection(section) && infoCount > 0;
		picked = infoPicked ? -1 : FindSection(sections, section);
		if (!infoPicked && picked == -1)
			Reply(client, "No category \"%s\" - pick one from the list.", section);
	}
	else if (sections.Length == 1 && infoCount == 0)
		picked = 0;

	int listed = sections.Length + (infoCount > 0 ? 1 : 0);
	if (infoPicked || picked != -1)
	{
		if (listed > 1)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t", PS_MENU_SESSION_SECTION, target);
			menu.AddItem(item, "« All categories");
		}
		if (infoPicked)
		{
			MenuSection(menu, "Player info");
			AddPlayerInfoLines(menu, result);
		}
		else
		{
			PulseStatsJson chosen = sections.GetObject(picked);
			char sectionName[64];
			chosen.GetString("name", sectionName, sizeof(sectionName));
			MenuSection(menu, sectionName);
			PulseStatsJsonArray keys = view_as<PulseStatsJsonArray>(chosen.GetObject("stats"));
			AddSessionChanges(menu, changes, keys);
		}
	}
	else if (listed > 0)
	{
		MenuSection(menu, "Categories");
		if (infoCount > 0)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t%s", PS_MENU_SESSION_SECTION, target, PS_INFO_SECTION);
			menu.AddItem(item, "Player info  »");
		}
		char sectionKey[64];
		char sectionName[64];
		for (int i = 0; i < sections.Length; i++)
		{
			PulseStatsJson row = sections.GetObject(i);
			if (row == null)
				continue;
			row.GetString("key", sectionKey, sizeof(sectionKey));
			row.GetString("name", sectionName, sizeof(sectionName));
			PulseStatsJson keys = row.GetObject("stats");
			FormatEx(item, sizeof(item), "%s\t%s\t%s", PS_MENU_SESSION_SECTION, target, sectionKey);
			FormatEx(line, sizeof(line), "%s (%d)  »", sectionName, keys != null ? keys.Length : 0);
			menu.AddItem(item, line);
		}
	}
	DisplayPulseMenu(client, menu);
}

/** The changes whose stat is one of `keys`, in the order of `changes` (biggest first). */
void AddSessionChanges(Menu menu, PulseStatsJsonArray changes, PulseStatsJsonArray keys)
{
	char key[64];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; changes != null && i < changes.Length; i++)
	{
		PulseStatsJson entry = changes.GetObject(i);
		if (entry == null || !entry.GetString("stat_key", key, sizeof(key)) || !ArrayContainsString(keys, key))
			continue;
		SessionChangeLine(entry, line, sizeof(line));
		MenuLine(menu, line);
		shown++;
	}
	if (shown == 0)
		MenuLine(menu, "Nothing has moved in this category yet.");
}

/** A category of the visit: the same player's visit again, that category open (or the list, for an empty key). */
public int MenuHandler_Session(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;
	char info[192];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED || StrContains(info, PS_MENU_SESSION_SECTION) != 0)
		return 0;
	char parts[3][96];
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) < 2)
		return 0;
	RequestSession(client, parts[1], "", false, parts[2]);
	return 0;
}

/** How many "Player info" lines the reply has (their rank, badge, clan, country), 0 from a daemon that sends none. */
int PlayerInfoCount(PulseStatsJson result)
{
	PulseStatsJson lines = result.GetObject("player_info");
	return lines != null && lines.IsArray ? lines.Length : 0;
}

/** "Rank (Skill):  #12 of 300", "Badge:  Elite", "Clan:  ...": the "Player info" lines. Returns how many. */
int AddPlayerInfoLines(Menu menu, PulseStatsJson result)
{
	PulseStatsJson raw = result.GetObject("player_info");
	if (raw == null || !raw.IsArray)
		return 0;
	PulseStatsJsonArray lines = view_as<PulseStatsJsonArray>(raw);
	char label[128];
	char value[128];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; i < lines.Length; i++)
	{
		PulseStatsJson row = lines.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "name", label, sizeof(label));
		GetJsonString(row, "value", value, sizeof(value));
		FormatEx(line, sizeof(line), "%s:  %s", label, value);
		MenuLine(menu, line);
		shown++;
	}
	return shown;
}

/** The console's "Player info" lines. */
void PrintPlayerInfo(int client, PulseStatsJson result)
{
	PulseStatsJson raw = result.GetObject("player_info");
	if (raw == null || !raw.IsArray)
		return;
	PulseStatsJsonArray lines = view_as<PulseStatsJsonArray>(raw);
	char label[128];
	char value[128];
	for (int i = 0; i < lines.Length; i++)
	{
		PulseStatsJson row = lines.GetObject(i);
		if (row == null)
			continue;
		GetJsonString(row, "name", label, sizeof(label));
		GetJsonString(row, "value", value, sizeof(value));
		Reply(client, "%s: %s", label, value);
	}
}

/** "info", "player info" or the menu's own key, whatever the case: the Player info category, asked for by name. */
bool IsInfoSection(const char[] section)
{
	return StrEqual(section, PS_INFO_SECTION) || StrEqual(section, "info", false)
		|| StrEqual(section, "player info", false) || StrEqual(section, "playerinfo", false);
}

/** "favourites", "favorites" or the start of one, or the menu's own key: the Favourites category, asked for by name. */
bool IsFavouritesSection(const char[] section)
{
	return StrEqual(section, PS_FAVOURITES_SECTION)
		|| (strlen(section) >= 3 && (StrContains("favourites", section, false) == 0 || StrContains("favorites", section, false) == 0));
}

/**
 * "Weapons:  AK-47  »" for each thing the player has a favourite of (`favourites`): in the menu, each a choice that
 * opens it; in the console with `print`; only counted without either. Returns how many there are.
 */
int AddFavourites(Menu menu, int client, PulseStatsJson result, bool print = false)
{
	PulseStatsJson favourites = result.GetObject("favourites");
	char group[64];
	char label[128];
	char name[128];
	char type[64];
	char target[96];
	char info[192];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; favourites != null && i < favourites.Length; i++)
	{
		if (!favourites.GetKey(i, group, sizeof(group)))
			continue;
		PulseStatsJson row = favourites.GetObject(group);
		// no target yet: they have played none of them
		if (row == null || row.GetType("target_name") != PulseStatsJson_String
			|| !row.GetString("target_name", target, sizeof(target)) || target[0] == '\0')
			continue;
		shown++;
		if (menu == null && !print)
			continue;
		if (row.GetType("label") != PulseStatsJson_String || !row.GetString("label", label, sizeof(label)))
			strcopy(label, sizeof(label), group);            // an older daemon
		if (row.GetType("name") != PulseStatsJson_String || !row.GetString("name", name, sizeof(name)))
			strcopy(name, sizeof(name), target);
		if (print)
		{
			Reply(client, "Favourite - %s: %s", label, name);
			continue;
		}
		GetJsonString(row, "entity_type", type, sizeof(type));
		FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
		FormatEx(info, sizeof(info), "%s\t%s\t%s", PS_MENU_ENTITY, type, target);
		FormatEx(line, sizeof(line), "%s:  %s  »", label, name);
		menu.AddItem(info, line);
	}
	return shown;
}

void PrintSession(int client, const char[] title, PulseStatsJson result)
{
	char line[PS_MENU_ITEM_LENGTH];
	SessionTimeLine(result, line, sizeof(line));
	Reply(client, "%s: %s", title[0] != '\0' ? title : "This visit", line);
	if (SessionRankLine(result, line, sizeof(line)))
		Reply(client, "%s", line);
	PrintPlayerInfo(client, result);
	PulseStatsJsonArray changes = view_as<PulseStatsJsonArray>(result.GetObject("changes"));
	for (int i = 0; changes != null && i < changes.Length; i++)
	{
		PulseStatsJson entry = changes.GetObject(i);
		if (entry == null)
			continue;
		SessionChangeLine(entry, line, sizeof(line));
		Reply(client, "%s", line);
	}
	if (changes == null || changes.Length == 0)
		Reply(client, "Nothing has moved yet this visit.");
}

/** "Here for 1h 12m, 48 minute(s) playing" - and what it counts from, when that is not their connect. */
void SessionTimeLine(PulseStatsJson result, char[] buffer, int maxlen)
{
	char printed[64];
	GetJsonString(result, "display_seconds", printed, sizeof(printed));
	PulseStatsJson seconds = result.GetObject("seconds");
	int active = seconds != null ? seconds.GetInt("active") : 0;
	char from[32];
	GetJsonString(result, "counted_from", from, sizeof(from));
	// a session the daemon picked up again mid-visit counts from there: "this visit" would overstate it
	FormatEx(buffer, maxlen, "%s for %s, %d minute(s) playing",
		StrEqual(from, "resume") ? "Counted" : "Here", printed[0] != '\0' ? printed : "a moment", active / 60);
}

/**
 * "Skill 1204 (+35)  ·  #42 of 1200 (up 3)": the stat the server ranks by, what this visit did to it, and their place.
 * Somebody with no place to report (not ranked yet, or a rank they hide) keeps the first half. False with no value.
 */
bool SessionRankLine(PulseStatsJson result, char[] buffer, int maxlen)
{
	PulseStatsJson rank = result.GetObject("rank");
	PulseStatsJsonType type = rank != null ? rank.GetType("value") : PulseStatsJson_Invalid;
	if (type != PulseStatsJson_Int && type != PulseStatsJson_Int64 && type != PulseStatsJson_Float)
		return false;
	char stat[128];
	GetJsonString(rank, "display_name", stat, sizeof(stat));
	char value[64];
	FormatValue(rank, "value", value, sizeof(value));
	FormatEx(buffer, maxlen, "%s %s", stat, value);
	// absent from an older daemon
	if (SignedGain(rank, value, sizeof(value)))
		Format(buffer, maxlen, "%s (%s)", buffer, value);
	if (rank.GetType("position") != PulseStatsJson_Int)
	{
		if (rank.GetBool("hidden"))
			Format(buffer, maxlen, "%s  ·  rank hidden", buffer);
		return true;
	}
	Format(buffer, maxlen, "%s  ·  #%d of %d", buffer, rank.GetInt("position"), rank.GetInt("total"));
	int moved = rank.GetType("moved") == PulseStatsJson_Int ? rank.GetInt("moved") : 0;
	// positive is places GAINED: a rank improves as its number falls, and "up 3" is what a player means
	if (moved != 0)
		Format(buffer, maxlen, "%s (%s %d)", buffer, moved > 0 ? "up" : "down", moved > 0 ? moved : -moved);
	return true;
}

/** "+35", "-12", "+0", "+1m 54s": a row's `gain`, as it is printed. False when it has none (it is no number). */
bool SignedGain(PulseStatsJson row, char[] buffer, int maxlen)
{
	// A gain is only a number when the stat is one: the daemon sends null for a bool or a string that
	// changed, and this JSON library has no null type - a key it cannot type reads as Invalid - so the
	// test is for the types a gain CAN have, the way every other reply is read here.
	PulseStatsJsonType type = row.GetType("gain");
	if (type != PulseStatsJson_Int && type != PulseStatsJson_Int64 && type != PulseStatsJson_Float)
		return false;
	char printed[64];
	// a duration has its own printed form, which the daemon writes
	if (row.GetType("display_gain") != PulseStatsJson_String
		|| !row.GetString("display_gain", printed, sizeof(printed)) || printed[0] == '\0')
		FormatValue(row, "gain", printed, sizeof(printed));
	FormatEx(buffer, maxlen, "%s%s", printed[0] == '-' ? "" : "+", printed);
	return true;
}

/** "Kills:  +7  (now 1204)", with the gain printed the way the stat is meant to read. */
void SessionChangeLine(PulseStatsJson change, char[] buffer, int maxlen)
{
	char stat[128];
	GetJsonString(change, "display_name", stat, sizeof(stat));
	char printed[64];
	char now[64];
	FormatValue(change, "new", now, sizeof(now));
	if (SignedGain(change, printed, sizeof(printed)))
		FormatEx(buffer, maxlen, "%s:  %s  (now %s)", stat, printed, now);
	else
		FormatEx(buffer, maxlen, "%s:  %s", stat, now);           // not a number: then the new value IS the answer
}

void PrintPeriod(int client, const char[] title, PulseStatsJson result)
{
	char kind[128];
	char scope[128];
	GetJsonString(result, "display_name", kind, sizeof(kind));
	GetJsonString(result, "scope_target", scope, sizeof(scope));
	Reply(client, "%s (%s): %d minute(s), %d player(s)", kind, scope,
		result.GetInt("seconds") / 60, result.GetInt("players"));
	PulseStatsJsonArray gained = view_as<PulseStatsJsonArray>(result.GetObject("gained"));
	char stat[128];
	char value[64];
	for (int i = 0; gained != null && i < gained.Length; i++)
	{
		PulseStatsJson entry = gained.GetObject(i);
		if (entry == null)
			continue;
		GetJsonString(entry, "display_name", stat, sizeof(stat));
		FormatValue(entry, "value", value, sizeof(value));
		Reply(client, "%s gained %s: %s", title, stat, value);
	}
	PulseStatsJsonArray awards = view_as<PulseStatsJsonArray>(result.GetObject("awards"));
	char award[128];
	char name[MAX_NAME_LENGTH];
	for (int i = 0; awards != null && i < awards.Length; i++)
	{
		PulseStatsJson entry = awards.GetObject(i);
		if (entry == null)
			continue;
		GetJsonString(entry, "display_name", award, sizeof(award));
		PulseStatsJsonArray rows = view_as<PulseStatsJsonArray>(entry.GetObject("rows"));
		PulseStatsJson first = rows != null && rows.Length > 0 ? rows.GetObject(0) : null;
		if (first == null)
			continue;
		GetJsonString(first, "name", name, sizeof(name));
		FormatValue(first, "value", value, sizeof(value));
		Reply(client, "Would win %s: %s (%s)", award, name, value);
	}
}

/**
 * One entity's stats, with the two things an all-time total does not say.
 *
 * `!stats` used to be the totals and nothing else, which is the slowest-moving fact there is: the same list
 * tomorrow as today. Underneath them now sit the two questions somebody asks next - what have they won, and
 * how is the map going for them - as entries that open the very menus `!awards` and `!session` open. Only for
 * a player, because a map wins nothing and plays no session.
 *
 * `target` is the ENTITY's target name, not the client's, so reading somebody else's stats and selecting
 * their awards shows theirs. The menu step does not charge the command's cooldown: it is the same question.
 */
void ShowEntityMenu(int client, const char[] title, const char[] type, const char[] target,
	PulseStatsJson stats, PulseStatsJson statNames, PulseStatsJsonArray statOrder, PulseStatsJsonArray leaderboardStats,
	PulseStatsJson infos, PulseStatsJson infoNames, bool isPlayer)
{
	Menu menu = new Menu(MenuHandler_Stats);
	MenuTitle(menu, title, "Pick a stat » to see its top 10");
	if (statOrder != null)
	{
		MenuSection(menu, "Stats");
		AddStatsToMenu(menu, type, stats, statNames, statOrder, leaderboardStats);
	}
	else
		AddValuesToMenu(menu, "Stats", stats, statNames);

	if (infos != null && infos.Length > 0)
		AddValuesToMenu(menu, "Info (admin)", infos, infoNames);
	if ((stats == null || stats.Length == 0) && (infos == null || infos.Length == 0))
		MenuLine(menu, "No visible stats or infos.");

	if (isPlayer && target[0] != '\0')
	{
		char item[192];
		MenuSection(menu, "More");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_AWARDS, target);
		menu.AddItem(item, "Awards won  »");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_SESSION, target);
		menu.AddItem(item, "This visit  »");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_PERIOD, target);
		menu.AddItem(item, "This period & its awards  »");
	}
	DisplayPulseMenu(client, menu);
}

/**
 * An entity's stats by category (`sections`): its main stat first, in no category, then
 *   - with `section` empty and more than one category: the categories, each a choice that opens it;
 *   - else the one category asked for (`!stats weapons`, or picked from the list), or the only one there is.
 * A category is matched by its key or its name, or the start of either ("weap"), whatever the case.
 */
void ShowSectionedMenu(int client, const char[] title, const char[] type, const char[] target, PulseStatsJson result,
	PulseStatsJsonArray sections, const char[] section, bool showInfos)
{
	PulseStatsJson stats = result.GetObject("stats");
	PulseStatsJson names = result.GetObject("display_names");
	PulseStatsJson statNames = names != null ? names.GetObject("stats") : null;
	PulseStatsJson infos = showInfos ? result.GetObject("infos") : null;
	PulseStatsJson infoNames = showInfos && names != null ? names.GetObject("infos") : null;
	PulseStatsJsonArray leaderboardStats = view_as<PulseStatsJsonArray>(result.GetObject("leaderboard_stats"));
	bool isPlayer = StrEqual(type, "player");

	// a player's "Player info" (their rank, badge, clan, country): a category of its own, for every reader
	int infoCount = isPlayer ? PlayerInfoCount(result) : 0;
	// ...and their "Favourites": their team, weapon, map..., as many as they have one of
	int favouriteCount = isPlayer ? AddFavourites(null, 0, result) : 0;
	bool infoPicked = false;
	bool favouritesPicked = false;
	int picked = -1;
	if (section[0] != '\0')
	{
		picked = section[0] == '#' ? -1 : FindSection(sections, section);
		infoPicked = picked == -1 && infoCount > 0 && IsInfoSection(section);
		favouritesPicked = picked == -1 && favouriteCount > 0 && IsFavouritesSection(section);
		if (picked == -1 && !infoPicked && !favouritesPicked)
			Reply(client, "No category \"%s\" - pick one from the list.", section);
	}
	else if (CountShownSections(sections, showInfos) == 1 && infoCount == 0 && favouriteCount == 0)
		picked = FirstShownSection(sections, showInfos);
	int categories = CountShownSections(sections, showInfos) + (infoCount > 0 ? 1 : 0) + (favouriteCount > 0 ? 1 : 0);
	bool extraPicked = infoPicked || favouritesPicked;

	char item[192];
	char sectionName[64];
	char sectionKey[64];
	Menu menu = new Menu(MenuHandler_Stats);
	if (extraPicked)
		MenuTitle(menu, title, infoPicked ? "Player info" : "Favourites");
	else if (picked != -1)
	{
		PulseStatsJson chosen = sections.GetObject(picked);
		chosen.GetString("name", sectionName, sizeof(sectionName));
		chosen.GetString("key", sectionKey, sizeof(sectionKey));
		MenuTitle(menu, title, sectionName);
	}
	else
		MenuTitle(menu, title, "Pick a category »");

	// the main stat (a player's skill) heads it, in no category
	PulseStatsJson main = result.GetObject("main_stat");
	char mainKey[64];
	// on the list of categories, or when there is only one (no list to show it on)
	bool listed = (picked == -1 && !extraPicked) || categories <= 1;
	if (listed && main != null && main.GetString("key", mainKey, sizeof(mainKey)) && stats != null
		&& stats.GetType(mainKey) != PulseStatsJson_Invalid)
	{
		PulseStatsJsonArray one = new PulseStatsJsonArray();
		one.PushString(mainKey);
		AddStatsToMenu(menu, type, stats, statNames, one, leaderboardStats);
		one.Close();
	}

	if (extraPicked)
	{
		if (categories > 1)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t%s\t", PS_MENU_SECTION, type, target);
			menu.AddItem(item, "« All categories");
		}
		if (infoPicked)
			AddPlayerInfoLines(menu, result);
		else
			AddFavourites(menu, 0, result);
	}
	else if (picked == -1)
	{
		MenuSection(menu, "Categories");
		if (infoCount > 0)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t%s\t%s", PS_MENU_SECTION, type, target, PS_INFO_SECTION);
			menu.AddItem(item, "Player info  »");
		}
		if (favouriteCount > 0)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t%s\t%s", PS_MENU_SECTION, type, target, PS_FAVOURITES_SECTION);
			menu.AddItem(item, "Favourites  »");
		}
		for (int i = 0; i < sections.Length; i++)
		{
			PulseStatsJson row = sections.GetObject(i);
			int count = SectionCount(row, showInfos);
			if (row == null || count == 0)
				continue;
			row.GetString("key", sectionKey, sizeof(sectionKey));
			row.GetString("name", sectionName, sizeof(sectionName));
			FormatEx(item, sizeof(item), "%s\t%s\t%s\t%s", PS_MENU_SECTION, type, target, sectionKey);
			char label[PS_MENU_ITEM_LENGTH];
			FormatEx(label, sizeof(label), "%s (%d)  »", sectionName, count);
			menu.AddItem(item, label);
		}
	}
	else
	{
		PulseStatsJson chosen = sections.GetObject(picked);
		if (categories > 1)
		{
			FormatEx(item, sizeof(item), "%s\t%s\t%s\t", PS_MENU_SECTION, type, target);
			menu.AddItem(item, "« All categories");
		}
		PulseStatsJsonArray keys = view_as<PulseStatsJsonArray>(chosen.GetObject("stats"));
		int shown = 0;
		if (keys != null && keys.Length > 0)
			shown += AddStatsToMenu(menu, type, stats, statNames, keys, leaderboardStats);
		PulseStatsJsonArray infoKeys = view_as<PulseStatsJsonArray>(chosen.GetObject("infos"));
		if (infos != null && infoKeys != null && infoKeys.Length > 0)
		{
			MenuSection(menu, "Info (admin)");
			shown += AddKeyedValuesToMenu(menu, infos, infoNames, infoKeys);
		}
		if (shown == 0)
			MenuLine(menu, "Nothing in this category yet.");
	}

	if (isPlayer && target[0] != '\0' && picked == -1 && !extraPicked)
	{
		MenuSection(menu, "More");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_AWARDS, target);
		menu.AddItem(item, "Awards won  »");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_SESSION, target);
		menu.AddItem(item, "This visit  »");
		FormatEx(item, sizeof(item), "%s\t%s", PS_MENU_PERIOD, target);
		menu.AddItem(item, "This period & its awards  »");
	}
	DisplayPulseMenu(client, menu);
}

/** How many of a category's stats (and infos, for an admin) a menu shows. */
int SectionCount(PulseStatsJson row, bool showInfos)
{
	if (row == null)
		return 0;
	PulseStatsJson keys = row.GetObject("stats");
	int count = keys != null ? keys.Length : 0;
	if (showInfos)
	{
		PulseStatsJson infoKeys = row.GetObject("infos");
		count += infoKeys != null ? infoKeys.Length : 0;
	}
	return count;
}

int CountShownSections(PulseStatsJsonArray sections, bool showInfos)
{
	int count = 0;
	for (int i = 0; i < sections.Length; i++)
	{
		if (SectionCount(sections.GetObject(i), showInfos) > 0)
			count++;
	}
	return count;
}

int FirstShownSection(PulseStatsJsonArray sections, bool showInfos)
{
	for (int i = 0; i < sections.Length; i++)
	{
		if (SectionCount(sections.GetObject(i), showInfos) > 0)
			return i;
	}
	return -1;
}

/** The category `wanted` names: its key or its name, whole first, then the start of either. -1 when none. */
int FindSection(PulseStatsJsonArray sections, const char[] wanted)
{
	char key[64];
	char name[64];
	for (int pass = 0; pass < 2; pass++)
	{
		for (int i = 0; i < sections.Length; i++)
		{
			PulseStatsJson row = sections.GetObject(i);
			if (row == null || !row.GetString("key", key, sizeof(key)) || !row.GetString("name", name, sizeof(name)))
				continue;
			if (pass == 0 && (StrEqual(key, wanted, false) || StrEqual(name, wanted, false)))
				return i;
			if (pass == 1 && (StrContains(key, wanted, false) == 0 || StrContains(name, wanted, false) == 0))
				return i;
		}
	}
	return -1;
}

/** "Label: value" lines for the keys listed in `keys`, in that order. */
int AddKeyedValuesToMenu(Menu menu, PulseStatsJson values, PulseStatsJson labels, PulseStatsJsonArray keys)
{
	char key[64];
	char label[128];
	char value[256];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; i < keys.Length; i++)
	{
		if (!keys.GetString(i, key, sizeof(key)) || values.GetType(key) == PulseStatsJson_Invalid)
			continue;
		if (labels == null || !labels.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(values, key, value, sizeof(value));
		FormatEx(line, sizeof(line), "%s:  %s", label, value);
		MenuLine(menu, line);
		shown++;
	}
	return shown;
}

int AddStatsToMenu(Menu menu, const char[] type, PulseStatsJson stats,
	PulseStatsJson names, PulseStatsJsonArray order, PulseStatsJsonArray leaderboardStats)
{
	if (stats == null || order == null)
		return 0;
	char key[64];
	char label[128];
	char value[128];
	char line[PS_MENU_ITEM_LENGTH];
	char itemInfo[160];
	int shown = 0;
	for (int i = 0; i < order.Length; i++)
	{
		if (!order.GetString(i, key, sizeof(key)) || stats.GetType(key) == PulseStatsJson_Invalid)
			continue;
		if (names == null || !names.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(stats, key, value, sizeof(value));
		bool rankable = ArrayContainsString(leaderboardStats, key);
		FormatEx(itemInfo, sizeof(itemInfo), "%s\t%s", type, key);
		// a ranked stat is a choice (its top 10), so it gets a number; the rest are lines to read
		if (rankable)
		{
			FormatEx(line, sizeof(line), "%s:  %s  »", label, value);
			menu.AddItem(itemInfo, line);
		}
		else
		{
			FormatEx(line, sizeof(line), "%s:  %s", label, value);
			MenuLine(menu, line);
		}
		shown++;
	}
	return shown;
}

bool ArrayContainsString(PulseStatsJsonArray values, const char[] wanted)
{
	char item[64];
	for (int i = 0; values != null && i < values.Length; i++)
	{
		if (values.GetString(i, item, sizeof(item)) && StrEqual(item, wanted))
			return true;
	}
	return false;
}

/**
 * `type` is what each row opens as (a map, a country); `typeName` what was ranked (The Nemesis maps). A group's
 * rows are marked with a '@' before the type - no type code starts with one - so they open as a group.
 */
void ShowLeaderboardMenu(int client, const char[] type, const char[] typeName, const char[] stat, PulseStatsJsonArray rows,
	bool isGroup)
{
	Menu menu = new Menu(MenuHandler_Leaderboard);
	char subtitle[PS_MENU_ITEM_LENGTH];
	FormatEx(subtitle, sizeof(subtitle), "Ranked by %s", stat);
	char heading[PS_MENU_ITEM_LENGTH];
	FormatEx(heading, sizeof(heading), "Top %s", typeName);
	MenuTitle(menu, heading, subtitle);
	char identity[PS_MENU_ITEM_LENGTH];
	char label[PS_MENU_ITEM_LENGTH];
	char name[MAX_NAME_LENGTH];
	char value[64];
	for (int i = 0; rows != null && i < rows.Length; i++)
	{
		PulseStatsJson row = rows.GetObject(i);
		if (row == null)
			continue;
		if (row.GetType("name") != PulseStatsJson_String || !row.GetString("name", name, sizeof(name)) || name[0] == '\0')
			row.GetString("target_name", name, sizeof(name));
		FitText(name, sizeof(name), PS_MENU_NAME_BYTES);
		FormatValue(row, "value", value, sizeof(value));
		char target[128];
		GetJsonString(row, "target_name", target, sizeof(target));
		FormatEx(identity, sizeof(identity), "%s%s\t%s", isGroup ? "@" : "", type, target);
		FormatEx(label, sizeof(label), "#%d  %s — %s", i + 1, name, value);
		menu.AddItem(identity, label);
	}
	if (rows == null || rows.Length == 0)
		MenuLine(menu, "Nobody is ranked yet.");
	DisplayPulseMenu(client, menu);
}

void ShowServerMenu(int client, PulseStatsJson result, bool isAdmin)
{
	Menu menu = new Menu(MenuHandler_ReadOnly);
	char name[PS_MENU_ITEM_LENGTH];
	GetJsonString(result, "name", name, sizeof(name));
	char line[PS_MENU_ITEM_LENGTH];
	char mainStat[PS_MENU_ITEM_LENGTH];
	GetJsonString(result, "main_player_stat", mainStat, sizeof(mainStat));
	FormatEx(line, sizeof(line), "%s\nPlayers:  %d / %d  ·  ranked by %s", name, result.GetInt("players"),
		result.GetInt("max_players"), mainStat);
	MenuTitle(menu, "Server", line);
	AddValuesToMenu(menu, "Stats", result.GetObject("stats"), null);
	if (isAdmin)
	{
		AddValuesToMenu(menu, "Info (admin)", result.GetObject("infos"), null);
		AddValuesToMenu(menu, "Config (admin)", result.GetObject("config"), null);
	}
	DisplayPulseMenu(client, menu);
}

int AddValuesToMenu(Menu menu, const char[] section, PulseStatsJson values, PulseStatsJson labels)
{
	if (values == null || values.Length == 0)
		return 0;
	if (section[0] != '\0')
		MenuSection(menu, section);

	char key[64];
	char label[128];
	char value[256];
	char line[PS_MENU_ITEM_LENGTH];
	int shown = 0;
	for (int i = 0; i < values.Length; i++)
	{
		if (!values.GetKey(i, key, sizeof(key)))
			continue;
		if (labels == null || !labels.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(values, key, value, sizeof(value));
		FormatEx(line, sizeof(line), "%s:  %s", label, value);
		MenuLine(menu, line);
		shown++;
	}
	return shown;
}

// ---- how every menu looks -------------------------------------------------------------------------------
// A choice is "->1." and a line to read is a plain, greyed "1." that cannot be picked (ITEMDRAW_DISABLED).
// A line to read is NOT a raw line (ITEMDRAW_RAWLINE): SourceMod's RenderMenu draws only slot items, so a raw
// line added to a Menu is skipped without a word - it is a Panel's thing. That left !session (every line of it
// a raw line) showing its title and nothing else, and every read-only line of !awards, !periods, !getserver
// and !stats missing. What heads every page (who, how long) goes in the title instead.

/** "PulseStats » Awards", then what it is about on its own line, and a rule under both. */
void MenuTitle(Menu menu, const char[] section, const char[] subtitle)
{
	if (subtitle[0] != '\0')
		menu.SetTitle("PulseStats » %s\n%s\n———————————————", section, subtitle);
	else
		menu.SetTitle("PulseStats » %s\n———————————————", section);
}

/** A heading inside the menu: "» Stats", a line that cannot be picked. */
void MenuSection(Menu menu, const char[] text)
{
	char line[PS_MENU_ITEM_LENGTH];
	FormatEx(line, sizeof(line), "» %s", text);
	menu.AddItem("", line, ITEMDRAW_DISABLED);
}

/** A line to read, not to select (PS_MENU_LINE_BYTES at most, see FitPages). */
void MenuLine(Menu menu, const char[] text)
{
	char line[PS_MENU_ITEM_LENGTH];
	strcopy(line, sizeof(line), text);
	FitText(line, sizeof(line), PS_MENU_LINE_BYTES);
	menu.AddItem("", line, ITEMDRAW_DISABLED);
}

/** Cuts `text` to `maxBytes` between two characters, ending it with "…" when it had to. */
void FitText(char[] text, int maxlen, int maxBytes)
{
	if (strlen(text) <= maxBytes)
		return;
	int cut = maxBytes - 3;                   // "…" is three bytes
	while (cut > 0 && (text[cut] & 0xC0) == 0x80)
		cut--;                                // a continuation byte: back to where its character starts
	strcopy(text[cut], maxlen - cut, "…");
}

/** A blank line (it takes a slot, as every line a Menu draws does). */
void MenuSpacer(Menu menu)
{
	menu.AddItem("", " ", ITEMDRAW_SPACER);
}

/**
 * Shows a menu. SourceMod draws only the slot items, and a menu with none fails to render, so a menu with
 * nothing in it gets one blank slot to stand on. A menu that cannot be shown all the same is still ended by
 * SourceMod (MenuAction_End), and its handler frees it: deleting it here too freed it twice ("Handle is invalid").
 */
void DisplayPulseMenu(int client, Menu menu)
{
	if (!HasSlotItem(menu))
		menu.AddItem("", " ", ITEMDRAW_SPACER);
	FitPages(menu);
	// the menu it replaces ends inside Display, so this one is remembered after it
	if (menu.Display(client, MENU_TIME_FOREVER))
		g_hOpenMenu[client] = menu;
}

/** Every handler's MenuAction_End: the menu is over, for whatever reason (picked, closed, replaced, the player left). */
void FreePulseMenu(Menu menu)
{
	for (int client = 1; client <= MaxClients; client++)
	{
		if (g_hOpenMenu[client] == menu)
			g_hOpenMenu[client] = null;
	}
	delete menu;
}

/**
 * Fewer items a page when a page of the longest of them would not fit the 511 bytes a radio menu page is.
 *
 * Seven lines like "Arctic Warfare Magnum (Police) headshots: 7  (1.17 each)" under a clan's long name came to
 * 520-550 bytes, and SourceMod cut the end: the page showed no Exit, Next or Previous, or half of one. The title
 * is on every page and every item is counted as long as the longest, so each page fits whatever it holds.
 */
void FitPages(Menu menu)
{
	char title[PS_MENU_PAGE_BYTES + 1];
	menu.GetTitle(title, sizeof(title));
	char info[4];
	char display[PS_MENU_ITEM_LENGTH];
	int style;
	int longest = 0;
	for (int i = 0; i < menu.ItemCount; i++)
	{
		menu.GetItem(i, info, sizeof(info), style, display, sizeof(display));
		if ((style & ITEMDRAW_IGNORE) == ITEMDRAW_IGNORE)
			continue;
		int bytes = strlen(display) + 6;          // "->7. " before it, a newline after it
		if (bytes > longest)
			longest = bytes;
	}
	if (longest == 0)
		return;
	int perPage = menu.Pagination;
	// a page that is not full is padded with blank lines up to the seventh slot, two bytes each
	while (perPage > 2 && strlen(title) + 1 + perPage * longest + 2 * (7 - perPage) + PS_MENU_CONTROLS > PS_MENU_PAGE_BYTES)
		perPage--;
	if (perPage < menu.Pagination)
		menu.Pagination = perPage;
}

bool HasSlotItem(Menu menu)
{
	char info[4];
	int style;
	for (int i = 0; i < menu.ItemCount; i++)
	{
		menu.GetItem(i, info, sizeof(info), style);
		if (!(style & ITEMDRAW_RAWLINE) && (style & ITEMDRAW_IGNORE) != ITEMDRAW_IGNORE)
			return true;
	}
	return false;
}

public int MenuHandler_ReadOnly(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
		FreePulseMenu(menu);
	return 0;
}

public int MenuHandler_Stats(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char info[160];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	// a category of the stats: the same entity again, that category open (or the list of them, for an empty key)
	if (StrContains(info, PS_MENU_SECTION) == 0)
	{
		char sectionParts[4][96];
		if (ExplodeString(info, "\t", sectionParts, sizeof(sectionParts), sizeof(sectionParts[])) < 3)
			return 0;
		RequestEntity(client, sectionParts[1], sectionParts[2], sectionParts[2], false, sectionParts[3]);
		return 0;
	}
	// a favourite: that weapon, map, team
	if (StrContains(info, PS_MENU_ENTITY) == 0)
	{
		char entityParts[3][96];
		if (ExplodeString(info, "\t", entityParts, sizeof(entityParts), sizeof(entityParts[])) == 3)
			RequestEntity(client, entityParts[1], entityParts[2], entityParts[2], false);
		return 0;
	}
	char parts[2][96];
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) != 2)
		return 0;
	// the three entries that are not a stat: their awards, their visit, and the period being played now
	if (StrEqual(parts[0], PS_MENU_AWARDS))
		RequestAwards(client, parts[1], "", false);
	else if (StrEqual(parts[0], PS_MENU_SESSION))
		RequestSession(client, parts[1], "", false);
	else if (StrEqual(parts[0], PS_MENU_PERIOD))
		RequestPeriod(client, "", parts[1], "", false);
	else
		RequestLeaderboard(client, parts[0], parts[1], false, 10);
	return 0;
}

/** Selecting another open period opens the same menu for it, about the same player; a menu step charges only the menu step cooldown. */
public int MenuHandler_Period(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char info[160];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	char parts[2][96];                                        // the period's kind, and who the menu is about
	if (ExplodeString(info, "\t", parts, sizeof(parts), sizeof(parts[])) != 2)
		return 0;
	RequestPeriod(client, parts[0], parts[1], "", false);
	return 0;
}

public int MenuHandler_Privacy(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char info[32];
	char label[PS_MENU_ITEM_LENGTH];
	int style;
	menu.GetItem(item, info, sizeof(info), style, label, sizeof(label));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	char values[2][8];
	if (ExplodeString(info, "\t", values, sizeof(values), sizeof(values[])) != 2)
		return 0;
	// each choice is a request and a write in the daemon: the same cooldown as every other menu step. The menu is over
	// once something is picked, so it is shown again as it was (its first line is the rank, turned over)
	if (!CanRun(client, false))
	{
		menu.GetItem(0, info, sizeof(info));
		if (ExplodeString(info, "\t", values, sizeof(values), sizeof(values[])) == 2)
			ShowPrivacyMenu(client, StringToInt(values[0]) == 0, StringToInt(values[1]) != 0);
		return 0;
	}
	PushPlayerSettings(client, values[0], values[1]);
	return 0;
}

public int MenuHandler_Leaderboard(Menu menu, MenuAction action, int client, int item)
{
	if (action == MenuAction_End)
	{
		FreePulseMenu(menu);
		return 0;
	}
	if (action != MenuAction_Select || client < 1)
		return 0;

	char identity[PS_MENU_ITEM_LENGTH];
	char title[PS_MENU_ITEM_LENGTH];
	char type[64];
	char target[128];
	int style;
	menu.GetItem(item, identity, sizeof(identity), style, title, sizeof(title));
	if (style == ITEMDRAW_DISABLED)
		return 0;
	int separator = FindCharInString(identity, '\t');
	if (separator <= 0)
		return 0;
	identity[separator] = '\0';
	strcopy(type, sizeof(type), identity);
	strcopy(target, sizeof(target), identity[separator + 1]);
	if (type[0] == '@')
		RequestGroup(client, type[1], "", target, "", false);
	else
		RequestEntity(client, type, target, title, false);
	return 0;
}

void GetJsonString(PulseStatsJson source, const char[] key, char[] value, int maxlen)
{
	if (source == null || !source.GetString(key, value, maxlen) || value[0] == '\0')
		strcopy(value, maxlen, "-");
}

/**
 * "Label: value" for each key of `values`, several per line. `labels` gives the display names (the key without it).
 * Returns how many values were shown.
 */
int PrintValues(int client, PulseStatsJson values, PulseStatsJson labels)
{
	if (values == null)
		return 0;
	char key[64];
	char label[128];
	char value[64];
	char line[PS_LINE_LENGTH + 128];
	line[0] = '\0';
	int shown = 0;
	for (int i = 0; i < values.Length; i++)
	{
		if (!values.GetKey(i, key, sizeof(key)))
			continue;
		if (labels == null || !labels.GetString(key, label, sizeof(label)))
			strcopy(label, sizeof(label), key);
		FormatValue(values, key, value, sizeof(value));
		if (line[0] != '\0' && strlen(line) + strlen(label) + strlen(value) + 4 > PS_LINE_LENGTH)
		{
			Reply(client, "%s", line);
			line[0] = '\0';
		}
		Format(line, sizeof(line), "%s%s%s: %s", line, line[0] != '\0' ? " | " : "", label, value);
		shown++;
	}
	if (line[0] != '\0')
		Reply(client, "%s", line);
	return shown;
}

/** A JSON value as text: 1005, 0.75, yes / no, a string, the target name of an entity, "-" for null. */
/**
 * The daemon prints the durations and points in time itself ("2h 06m", "5m 10s ago"), next to the numbers:
 * `display_values.<section>` for an entity's stats. Put those strings in place of the numbers, so every menu and
 * chat line shows them without knowing which stat is which type. Without this, "Play time | 7" was seven seconds.
 */
void UseDisplayValues(PulseStatsJson values, PulseStatsJson displayValues, const char[] section)
{
	PulseStatsJson shown = values != null && displayValues != null ? displayValues.GetObject(section) : null;
	if (shown == null)
		return;
	char key[64];
	char text[64];
	for (int i = 0; i < shown.Length; i++)
	{
		shown.GetKey(i, key, sizeof(key));
		if (values.HasKey(key) && shown.GetString(key, text, sizeof(text)))
			values.SetString(key, text);
	}
}

void FormatValue(PulseStatsJson source, const char[] key, char[] buffer, int maxlen)
{
	// a row's printed value (`display`: a duration or a point in time), when the daemon gave one
	if (StrEqual(key, "value") && source.GetType("display") == PulseStatsJson_String
		&& source.GetString("display", buffer, maxlen) && buffer[0] != '\0')
		return;
	switch (source.GetType(key))
	{
		case PulseStatsJson_Int:
			IntToString(source.GetInt(key), buffer, maxlen);
		case PulseStatsJson_Int64:
		{
			int value[2];
			source.GetInt64(key, value);
			Int64ToString(value, buffer, maxlen);
		}
		case PulseStatsJson_Float:
		{
			// an award's value is a float even when it counts kills: "18", not "18.00"
			float value = source.GetFloat(key);
			if (value == float(RoundToFloor(value)) && FloatAbs(value) < 2000000000.0)
				IntToString(RoundToFloor(value), buffer, maxlen);
			else
				FormatEx(buffer, maxlen, "%.2f", value);
		}
		case PulseStatsJson_Bool:
			strcopy(buffer, maxlen, source.GetBool(key) ? "yes" : "no");
		case PulseStatsJson_String:
		{
			source.GetString(key, buffer, maxlen);
			if (buffer[0] == '\0')
				strcopy(buffer, maxlen, "-");
		}
		case PulseStatsJson_Object:
		{
			// an entity info whose entity is in the daemon's memory: {"target_name": "de_dust2", "stats": {...}, ...}
			PulseStatsJson entity = source.GetObject(key);
			if (entity == null || !entity.GetString("target_name", buffer, maxlen) || buffer[0] == '\0')
				strcopy(buffer, maxlen, "-");
		}
		default:
			strcopy(buffer, maxlen, "-");
	}
}

void ReplyError(int client, PulseStatsJson reply)
{
	char error[256] = "no reply";
	PulseStatsJson details = reply != null ? reply.GetObject("error") : null;
	if (details != null)
		details.GetString("message", error, sizeof(error));
	Reply(client, "%s", error);
}

// ==================================================================================================
// Helpers
// ==================================================================================================
/** Who asked, and where (chat or console): the reply arrives later, when the command's reply source is gone. */
DataPack NewReply(int client)
{
	DataPack pack = new DataPack();
	pack.WriteCell(client > 0 ? GetClientUserId(client) : 0);
	pack.WriteCell(GetCmdReplySource());
	return pack;
}

/**
 * Reads what NewReply wrote: the client to answer (0 = the server console), or -1 when the player left. Or is loading
 * the next map: PrintToChat throws for a client who is not in game, and the callback stopped there.
 */
int ReadReplyTarget(DataPack pack, ReplySource &source)
{
	pack.Reset();
	int userid = pack.ReadCell();
	source = view_as<ReplySource>(pack.ReadCell());
	if (userid == 0)
		return 0;
	int client = GetClientOfUserId(userid);
	return client > 0 && IsClientInGame(client) ? client : -1;
}

/** The console, generic admins and root admins (testing the bit of the generic flag would miss a root-only admin). */
bool IsStatsAdmin(int client)
{
	return client == 0 || CheckCommandAccess(client, "sm_pulsestats_admin", ADMFLAG_GENERIC, true);
}

/** "[PulseStats] ..." in the chat or the console, wherever the command was typed. */
void Reply(int client, const char[] format, any ...)
{
	char buffer[256];
	VFormat(buffer, sizeof(buffer), format, 3);
	if (client > 0 && GetCmdReplySource() == SM_REPLY_TO_CHAT)
		PrintToChat(client, "\x04[PulseStats]\x01 %s", buffer);
	else
		ReplyToCommand(client, "[PulseStats] %s", buffer);
}

/** "1st", "2nd", "3rd", "4th": a rank reads as a place, not as a number in brackets. */
void RankSuffix(int rank, char[] buffer, int maxlen)
{
	int last = rank % 100;
	if (last >= 11 && last <= 13)                             // 11th, 12th, 13th, not 11st
	{
		FormatEx(buffer, maxlen, "%dth", rank);
		return;
	}
	switch (rank % 10)
	{
		case 1:  FormatEx(buffer, maxlen, "%dst", rank);
		case 2:  FormatEx(buffer, maxlen, "%dnd", rank);
		case 3:  FormatEx(buffer, maxlen, "%drd", rank);
		default: FormatEx(buffer, maxlen, "%dth", rank);
	}
}

bool IsSteamId64(const char[] text)
{
	int length = strlen(text);
	if (length != 17)
		return false;
	for (int i = 0; i < length; i++)
	{
		if (!IsCharNumeric(text[i]))
			return false;
	}
	return true;
}
