/**
 * The shapes the web API answers with (pulsestats/api/web/serializers.py).
 *
 * Only what the panel actually reads is typed: the API adds fields over time and an unknown one must never break
 * a page, so these are deliberately not exhaustive.
 */

export interface Me {
  authenticated: boolean;
  id: number | null;
  username: string;
  display_name: string;
  email: string | null;
  steam_id: string | null;
  role: string;
  granted: string[];
  permissions: string[];
}

export interface ServerSummary {
  id: number;
  game_id: number;
  game_short_name: string;
  name: string;
  short_name: string;
  ip: string;
  port: number;
  address: string;
  hidden: boolean;
  disabled: boolean;
  /** Whether `name` follows the game server's `hostname`, and what that is (null until its plugin said it). */
  name_from_hostname?: boolean;
  hostname?: string | null;
  is_online: boolean;
  /** Since when it has been online. Null while it is offline, and after a daemon restart until it reconnects. */
  connected_since: string | null;
  /**
   * How long it has been online, in seconds **as of this response** (#236). The panel ticks it from there
   * rather than polling once a second; null means there is nothing to count, not zero seconds of uptime.
   */
  uptime_seconds: number | null;
  players_online: number;
  max_players: number;
  main_player_stat: string | null;
  current_map: string | null;
  /** The entity type the map is one of, for a link to its page. Null: plain text. */
  current_map_type?: string | null;
  /** A path or a URL the panel renders: `image` is the banner, `thumbnail` the small icon. */
  image: string | null;
  thumbnail: string | null;
}

/** `Thumb`'s `fit`: see `image_fit` on an entity type. */
export type ImageFit = "contain" | "cover";

export interface Game {
  id: number;
  name: string;
  short_name: string;
  hidden: boolean;
  image: string | null;
  thumbnail: string | null;
  servers_count: number;
  servers_online: number;
  players_online: number;
  /** short_name of the only visible server: the panel links straight to it instead of listing one server. */
  single_server: string | null;
  servers?: ServerSummary[];
}

export interface StatDefinition {
  id: number;
  stat_key: string;
  display_name: string;
  description: string | null;
  /** `duration` is seconds that add up, `time` a unix timestamp: both format through formatTypedValue(). */
  type: "int" | "float" | "string" | "bool" | "duration" | "time";
  initial: unknown;
  is_main: boolean;
  is_leaderboard: boolean;
  is_hidden: boolean;
  is_derived: boolean;
  formula: string | null;
  /** What this stat is ABOUT, when the pack said so: the entity of another type it counts for. */
  category: StatCategory | null;
  /**
   * `value_config.period_tracked`: whether the periods keep what this stat gains. Null is the default - kept when
   * it is a main or ranked stat - and a stat an award reads is kept whatever this says.
   */
  period_tracked: boolean | null;
  /** Its `value_config.scoreboard`: true or a column number when the online scoreboard shows it, else null. */
  scoreboard?: boolean | number | null;
  /** The whole rule. What the editor edits and a PUT sends back. */
  value_config: ValueConfig;
  /** The category (section) it is shown in: `value_config.section` when its type has it, else "general". */
  section: string;
}

/** A category of a type's stats and infos (the daemon's entity/sections.py): a tab on its pages. */
export interface Section {
  key: string;
  name: string;
  order: number;
}

export interface InfoDefinition {
  id: number;
  info_key: string;
  display_name: string;
  description: string | null;
  type: string;
  entity_type_code: string | null;
  default: unknown;
  is_hidden: boolean;
  /** Its `value_config.scoreboard`: true or a column number when the online scoreboard shows it, else null. */
  scoreboard?: boolean | number | null;
  /** Its `value_config.ranking` (#274): true or a column number when the type's ranking and listing show it. */
  ranking?: boolean | number | null;
  value_config: ValueConfig;
  /** The category (section) it is shown in. */
  section: string;
}

export interface EntityTypeSummary {
  id: number;
  code: string;
  display_name: string;
  /** The raw `data` object. The flags below are the named view of it; an editor sends both. */
  data: Record<string, unknown>;
  auto_create: boolean;
  keep_in_memory: boolean;
  hidden: boolean;
  /** Staff only: seen by a role with `entities.view_restricted` (or `hidden.view`), never by the public pages. */
  restricted: boolean;
  /**
   * The default image of this type's **entities** (an entity's own `image` wins). Null when the stored one is
   * a pattern naming the entity (`{target_name}`): that is a picture per entity, not one for the type.
   */
  image: string | null;
  /** What is stored, pattern included: the value the type's editor edits. */
  image_setting?: string | null;
  /**
   * The picture of the **type itself**: the icon beside "Weapons" in a listing, in the sidebar and at the top
   * of its page. Its own setting, because the two are not the same picture - a pattern that draws every weapon
   * draws nothing for the type, and an icon for "Weapons" is not a weapon. Falls back to `image` when that one
   * is a single picture, so a type that only ever set a default keeps the icon it had.
   */
  type_image: string | null;
  /** What is stored for the type's own icon: the value its editor edits. */
  type_image_setting?: string | null;
  /**
   * How its entities' pictures sit in the box the panel draws them in (`data.image_fit`, #196).
   *
   * `contain` letterboxes - right for a drawing whose edges are the picture, so a 2.67:1 weapon silhouette
   * stays a silhouette at 22px and a flag is not cropped into another country's. `cover` fills the box and
   * crops to the middle, which is the only sensible thing for a **screenshot**: a map's 16:9 picture
   * letterboxed into a square avatar is a thin band with empty space above and below it.
   */
  image_fit?: ImageFit;
  is_player: boolean;
  /** The server's own type. One entity, which is the server being looked at: not something to browse. */
  is_server: boolean;
  /**
   * A log — chat messages, a kill feed — rather than a collection of things: a row *is* the record, its target
   * name is a synthetic id, and no single row has a page worth opening. The daemon decides (`EntityType.is_log`,
   * which a pack can set with `{"is_log": true}`), because the panel never sees the hidden definitions.
   */
  is_log: boolean;
  /** Its entities are the badges of one ladder: listed together on the Badges page. */
  is_badge_ladder?: boolean;
  stats_count: number;
  infos_count: number;
  cached_entities: number;
  entities_count: number | null;
  /** The stat this type's leaderboard actually opens on, resolved the way the daemon resolves it. */
  main_stat: string | null;
  main_stat_display_name: string | null;
  /** The key somebody *chose* (`data.main_stat`), or null when the ranking is only a fallback. */
  main_stat_choice: string | null;
  /**
   * A country or a clan: the player stat it is ranked by, all of its players together - the server's own main
   * player stat (#318). Null for any other type.
   */
  players_main_stat?: string | null;
  players_main_stat_display_name?: string | null;
  /** The categories its stats and infos are shown in, in order, General among them (entity/sections.py). */
  sections?: Section[];
  /** ...as what one member holds on average (the default) or all of them added up (`data.group_ranking`). */
  players_ranking_how?: "average" | "total" | null;
  /** The admin's choice of how the groups are ranked, or null for the default. */
  group_ranking?: { stat?: string | null; how?: "average" | "total" } | null;
  /** A group ranked by how many members it has, or by a number of its own (what a badge needs), not by a stat. */
  ranked_by_players?: boolean;
  ranked_by_info?: { info_key: string; display_name: string; type: string } | null;
  /** What this type is a part of, by its `data.subtype` rule (#319), or null. */
  subtype?: Subtype | null;
}

/**
 * A type that is a part of another one (#319). `groups`: each of its entities is a group of the other type's
 * entities (a country of players), the ones whose `info_key` holds its target name. Otherwise it is one filter of
 * them: the ones whose `info_key` holds `value` (the Nemesis maps).
 */
export interface Subtype {
  of: string;
  rule: string;
  info_key: string;
  value: string | null;
  groups: boolean;
  /** "stat" when a stat of the members decides it (#329): `info_key` is then the stat, compared by `op`. */
  source?: "info" | "stat";
  op?: string;
}

export interface EntityTypeDetail extends EntityTypeSummary {
  stats: StatDefinition[];
  infos: InfoDefinition[];
  default_leaderboard_stat: string | null;
}

export interface EventType {
  id: number;
  event_name: string;
  display_name: string;
  description: string | null;
  is_active: boolean;
  /** It is processed as usual but no row is written to the event log (issue #253). */
  dont_save: boolean;
  /** Its stats count however empty the server is: `MinPlayers` does not apply to it (issue #254). */
  ignore_min_players: boolean;
  builtin: boolean;
  override_name: string | null;
  overridden: boolean;
  scope_entity_type?: string | null;
  roles: Record<string, string>;
  fields: Record<string, unknown>;
  /** Exactly what `PUT /event-types/{name}` takes: the panel's JSON view shows it and edits round-trip it. */
  definition: {
    event_name: string;
    event_displayname: string;
    event_entity_type: string | null;
    event_data: Record<string, unknown>;
    event_override_name: string | null;
    description: string | null;
    dont_save: boolean;
    ignore_min_players: boolean;
    is_active: boolean;
    roles: Record<string, string>;
    /** What the event does on its own, without a stat (#497): see Event listeners in the docs. */
    listeners: Record<string, unknown>[];
  };
}

export interface OpenPeriod {
  id: number;
  kind: string;
  display_name: string;
  started_at: string;
  scope_type: string | null;
  scope_target_name: string | null;
  players_count: number;
  counters_count: number;
  /** A window of days (1: a day, 7: a week); null for a period an event opens and closes (a map, a round). */
  interval_days?: number | null;
  is_open: boolean;
}

/** One ladder of badges, as its editor reads it (GET .../badge-ladders). */
export interface BadgeLadderDetail {
  code: string;
  info_key: string;
  display_name: string;
  badge_name: string;
  /** the stat it climbs; null when its badges are about several */
  stat: string | null;
  stat_name: string | null;
  stat_type: string | null;
  from_pack: boolean;
  announced: boolean;
  badges: {
    target_name: string;
    name: string;
    image: string | null;
    stat: string;
    needed: number;
    order: number;
    players: number;
  }[];
}

export interface BadgeLadders {
  items: BadgeLadderDetail[];
  /** the stats a ladder can be about */
  stats: { stat_key: string; display_name: string; type: string }[];
}

export interface ServerDetail extends ServerSummary {
  /** The server's own entity — a server is an entity with stats like anything else, when the pack defines one. */
  entity?: EntityDetail;
  /** The overview's ladder of badges: shown or not (ShowBadgesOnOverview), and the player stats the badges are about. */
  badges?: {
    on_overview: boolean;
    stats: Record<string, { display_name: string; type: string }>;
    /** Every ladder a player climbs - the badges, the playtime badges -, each one a section of the overview. */
    ladders?: { entity_type: string; display_name: string; info_key?: string }[];
  };
  last_seq: number;
  buffered_events: number;
  cached_entities: number;
  entity_types: EntityTypeSummary[];
  open_periods: OpenPeriod[];
  period_types: { kind: string; display_name: string; is_open: boolean; is_active: boolean; level: number | null }[];
  event_types: EventType[];
  totals: Record<string, number>;
}

/**
 * What a stat is ABOUT: the entity of another type it counts for (`value_config.category`, the daemon's
 * `entity/stat/stat.py` StatCategory).
 *
 * `group` is what the stat is comparable WITHIN and defaults to `entity_type`; `weight` scales it inside that
 * group. A favourite is the biggest total in a group, so only a numeric stat can carry one.
 */
export interface StatCategory {
  entity_type: string;
  target_name: string;
  /**
   * Optional when writing one: the daemon defaults an **absent** group to `entity_type`, and refuses an empty
   * string. A payload read back always carries the resolved group.
   */
  group?: string;
  weight: number;
}

export interface StatValue {
  stat_key: string;
  display_name: string;
  type: string;
  value: unknown;
  is_leaderboard: boolean;
  is_main: boolean;
  is_derived: boolean;
  /** What it is ABOUT, when the pack tagged it (the favourites). */
  category: StatCategory | null;
  /** The category (section) the page shows it in: a tab each. */
  section?: string;
  updated_at: string | null;
}

/**
 * One answer to "which <type> does this entity prefer?", from the stats a pack tagged with
 * `value_config.category` (see the daemon's entity/stat/stat.py StatCategory).
 *
 * `group` is what the stats were comparable within - the category's entity type unless the pack named one, so
 * a zombie pack can ask "which team by time played" and "which team by kills" and get two rows. `target_name`
 * is null when every total is zero: nothing has been played yet, which is not the same as the first team.
 */
export interface Favourite {
  /** The favourite's name: a key of the pack's `data.favourites`, or the category group / breakdown type without one. */
  group: string;
  /** The pack's own title for it ("Favourite team"), null when it gave none. */
  display_name: string | null;
  /** What decides it: a category group of the player's stats, or the breakdown a type keeps (the maps). */
  source: { group?: string; breakdown?: string };
  /** The weight of each stat (or breakdown column) in the score. */
  score: Record<string, number>;
  entity_type: string;
  entity_type_display_name: string | null;
  target_name: string | null;
  name: string | null;
  image: string | null;
  /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
  image_fit?: ImageFit;
  value: number | null;
  /** The stats that added up to it, for a tooltip saying where the answer came from. */
  stat_keys: string[];
  ranking: FavouriteRanked[];
}

/** One entity of a favourite's ranking. `stats` only on the favourite's own page: what its score was made of. */
export interface FavouriteRanked {
  target_name: string;
  name: string | null;
  image: string | null;
  value: number;
  /** The unit of a score that is one stat counted once; null for a sum. */
  type?: string | null;
  /** `factor`: one that multiplies the score, and by how much ("nominated 3 times: × 3"). */
  stats?: { stat_key: string; display_name: string; type: string; value: number; weight: number; factor?: number }[];
}

/** One favourite in full: GET /players/{id}/favourites/{group}, or /entities/{code}/{name}/favourites/{group}. */
export interface FavouriteDetail extends Favourite {
  /** Whose it is: a player, a map, a country. */
  owner: { type: string; target_name: string; name: string; image: string | null };
  /** The columns of the score, in the pack's order, with their labels: what the ranking table shows. */
  score_columns: { stat_key: string; display_name: string; type: string; weight: number; multiplies?: boolean }[];
  /** Every favourite its owner has, for the links between their pages. */
  others: { group: string; display_name: string | null; entity_type_display_name: string | null }[];
}

/** One player another player's stat was counted against: GET .../players/{name}/opponents. */
export interface Opponent {
  /** Null, as `target_name`, for a player who hid their profile: `name` says "Hidden player". */
  entity_id: number | null;
  target_name: string | null;
  name: string;
  /** Their picture, resolved like every player's: their own avatar or the player type's default. */
  image: string | null;
  /** Position among the stat's opponents, 1 for the one it happened most against. */
  rank: number;
  count: number;
  /** Their part of the stat's total, 0..1. */
  share: number;
  /** Their value in the stat this server ranks players by (skill by default). */
  main_stat_value: number | string | boolean | null;
}

/** One stat's opponents: the stat itself, its total over the counted events, and its biggest counterparts. */
export interface OpponentSection {
  stat_key: string;
  display_name: string;
  description: string | null;
  total: number;
  /** How many distinct opponents the stat has; `opponents` may name only the first few unless `all` was asked. */
  opponents_count: number;
  opponents: Opponent[];
}

/** Who a player's kills, deaths and other two-sided stats were against. */
/** A stat the Opponents tab can list. `default` false: a variant (kills_ak47) the admin adds to show it. */
export interface OpponentStatChoice {
  stat_key: string;
  display_name: string;
  default?: boolean;
  /** A variant's group (weapon, team_kills...), null for an ordinary stat. */
  group?: string | null;
}

export interface PlayerOpponents {
  sections: OpponentSection[];
  /** The stat this server ranks players by (skill by default), or null when it has none. */
  main_stat: { stat_key: string; display_name: string; type: string } | null;
  /** True when the player had more participant events than `scan_max`, so only the newest were counted. */
  capped: boolean;
  scan_max: number;
  /** True when an admin switched the tab off (the player type's data.opponents): no sections then. */
  hidden?: boolean;
  /** The admin's choice: the tab shown or not, and its stats in order (null: every stat in `available`). */
  settings?: { show: boolean; stats: string[] | null };
  /** Every stat the pack's rules give a counterpart, which the admin's editor picks from. */
  available?: OpponentStatChoice[];
}

export interface EntityDetail {
  /** Its tiles' bars: each tile takes the bar its column has in the ranking tables (data.ranking_bars). */
  bars?: Record<string, BarStyle>;
  tile_bars?: Record<string, number | null>;
  /** A group (#319): the type its members are of, and their info that names it. */
  group_of?: string;
  group_info_key?: string;
  id: number;
  type: string;
  type_display_name: string;
  target_name: string;
  name: string;
  /** Its own `data.image`, or the one its type sets for all of them. */
  image: string | null;
  /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
  image_fit?: ImageFit;
  data: Record<string, unknown>;
  cached: boolean;
  online: boolean;
  stats: StatValue[];
  infos: {
    info_key: string;
    display_name: string;
    type: string;
    value: unknown;
    /** An info pointing at another entity (a clan, a country): the type it points at, and that entity's name. */
    entity_type?: string;
    display?: string | null;
    /** ...and that entity's picture (a player's badge) */
    image?: string | null;
    /** The category (section) the page shows it in. */
    section?: string;
  }[];
  /** Its type's categories, in order: the stats and infos are shown in one tab each. */
  sections?: Section[];
  /** The stat its type is ranked by (a player's skill): in no category, shown above them. */
  main_stat?: string | null;
  /** The tiles its page leads with, in order: an admin's choice (data.overview_tiles, #545) or the defaults. */
  tiles?: { kind: "stat" | "info" | "builtin"; key: string }[];
  /** The kinds of period about one of its type (a map's maps, its rounds), the widest first. */
  scope_kinds?: { kind: string; display_name: string }[];
  /** The rankings it links to ("Most FN P90 kills", data.links): each is a tab of its page. */
  links?: EntityLinkSummary[];
  /** Every ranking its type gives it, with whether this entity hides it (`data.hidden_links`): the editor's list. */
  type_links?: (EntityLinkSummary & { hidden: boolean })[];
  /** What its categorised stats add up to: its favourite team, its favourite weapon. One row per group. */
  /** Players: the badge they wear on each ladder (the skill one, the playtime one, an admin's own). */
  badges?: { entity_type: string; label: string; target_name: string; name: string; image: string | null }[];
  favourites: Favourite[];
  /**
   * How many players are from here. Countries only: a country counts no stat of its own - nothing in a game
   * increments one - so its people are its content, and this is how many of them there are.
   */
  players_count?: number;
  /** Countries only: every stat of its players that adds up, for all of them together. See CombinedStat. */
  players_stats?: CombinedStat[];
  /** ...the categories those stats are in, and which one the members are ranked by. */
  players_sections?: Section[];
  players_main_stat?: string | null;
  /** The members' main stats, in the order their own ranking list shows them (#330): the head of the page. */
  players_main?: string[];
  /** How long its players played, all of them together, in seconds (#330). Groups of players only. */
  players_playtime?: number;
  rank?: {
    stat_key: string;
    display_name: string;
    position: number | null;
    value: unknown;
    /** left out by the server's ranking rules (a bot, not seen for RankingInactiveDays): no position */
    not_ranked?: boolean;
  };
  profile?: PlayerProfile;
  playtime?: Record<string, number>;
  /** How active the player is (#339): the listing's bar, 0-100, and on how many of the last activity_days. */
  activity?: number;
  active_days?: number;
  activity_days?: number;
  names?: { changed_value: string; times_used: number; last_seen: string }[];
  ips?: { changed_value: string; times_used: number; last_seen: string }[];
  sessions?: { connected_at: string; disconnected_at: string | null; state: string; seconds: Record<string, number> }[];
  /**
   * The session they are in **right now**, from the daemon's own memory: null when they are not online.
   *
   * `playtime` already includes it (it used to count only the sessions that had ended, so a profile read while
   * somebody was playing was hours out of date and then jumped when they left). This is here so the page knows
   * what is still running and can keep counting it on screen.
   */
  session?: { state: string; is_alive?: boolean; seconds: Record<string, number>; connected_at: string | null } | null;
  awards?: Award[];
  awards_total?: number;
  /** The server's period kinds, finest first: what their trophies are grouped by. Players only. */
  period_kinds?: PeriodKind[];
  /** The types that keep a per-player breakdown (their maps): one section of the profile each. Players only. */
  breakdowns?: BreakdownType[];
  /** The logs that are ABOUT this player - their chat history: one section each (#202). Players only. */
  logs?: LogType[];
  /** False when an admin switched the profiles' Opponents tab off (the player type's data.opponents). Players only. */
  opponents_tab?: boolean;
  /** Set when this entity is what a breakdown is kept per (a map): its page lists its players. */
  /** `period` is null for a breakdown kept by event (a boss, #776): `events` is true then. */
  breakdown?: { period: string | null; events?: boolean } | null;
  /**
   * What their signature draws when nothing is picked, and how many columns it has room for (#245).
   *
   * The defaults lead with the stat *this server* ranks by, which no browser can work out from a stats array,
   * so the share card's picker starts from these instead of guessing: picking a fifth stat then really is
   * "the four defaults plus one" and the picture does not change under the reader's hands.
   */
  signature?: {
    stats: string[];
    max_stats: number;
    /** What the card draws when its link does not say: a manager's choice (the player type's data.signature). */
    defaults?: { theme: string; bars: boolean; activity: boolean; activity_days: number; favourites?: boolean };
    /** How many favourites (team, weapon, map...) the card has to draw beside the stats. */
    favourites?: number;
    /** The website's themes the card can be drawn in. */
    themes?: { value: string; label: string }[];
    /** The ranking's own columns a card can show besides the stats ("@activity"...). */
    builtins?: { key: string; label: string }[];
    /** The columns that have a bar in the Players ranking (data.ranking_bars). */
    bars?: string[];
  };
  server?: { id: number; short_name: string; name: string };
}

/**
 * A log type whose rows are about a player: the chat messages they sent (#202).
 *
 * A log is an entity type whose rows *are* the record (`data.is_log`) - a chat line has no stats, only infos -
 * and `info_key` is the info of it that names the player. The section is the type's own listing narrowed to
 * them: `?info=<info_key>&info_value=<their target name>`.
 */
export interface LogType {
  entity_type: string;
  display_name: string;
  info_key: string;
  image: string | null;
}

/**
 * A type that keeps a breakdown of its players' stats (`data.breakdown` in the pack): every time one of its
 * `period` periods closes, what each player gained in it is added to their totals on that entity - their stats
 * on each map, kept for as long as the map exists.
 */
export interface BreakdownType {
  entity_type: string;
  display_name: string;
  /** null for a breakdown kept by event (a boss, #776): `events` is true then, and it has no times played. */
  period: string | null;
  events?: boolean;
}

/** A column of a breakdown: its own `periods` (times played) and `seconds` (time played), then every stat that adds up. */
export interface BreakdownColumn {
  /** Ranked by, and not one of a kind per weapon. */
  is_headline?: boolean;
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  is_leaderboard: boolean;
}

/** One player's row per map: GET /players/{id}/breakdowns/{type}. */
export interface PlayerBreakdown {
  entity_type: string;
  display_name: string;
  period: string | null;
  /** Kept by event (a boss, #776): no times or time played, what they did against each one. */
  events?: boolean;
  target_name: string;
  columns: BreakdownColumn[];
  items: {
    target_name: string;
    name: string;
    image: string | null;
    /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
    image_fit?: ImageFit;
    periods: number;
    seconds: number;
    last_at: string | null;
    /** Every column they have a total for; a stat they never moved there is absent, which reads as 0. */
    values: Record<string, number>;
  }[];
  favourite: Favourite;
}

/** One map's players, ranked by a column: GET /entities/{type}/{name}/players. */
export interface ScopePlayers extends Page<{
  position: number;
  target_name: string;
  name: string;
  /** Their picture: their Steam avatar, or the player type's default. */
  image?: string | null;
  online: boolean;
  value: number;
  periods: number;
  seconds: number;
  last_at: string | null;
  values: Record<string, number>;
}> {
  entity_type: string;
  target_name: string;
  sort: string;
  order: "asc" | "desc";
  columns: BreakdownColumn[];
  /** Kept by event (a boss, #776): no times played, and `sort` is the column it fell back to. */
  events?: boolean;
}

/**
 * One ranking an entity's page shows (`data.links`, the daemon's entity/links.py): "Most FN P90 kills" on the P90,
 * the players ranked by a stat about this entity, or - on a map - by what they did on it (its breakdown).
 */
export interface EntityLinkSummary {
  key: string;
  display_name: string;
  /** `stat`: the ranked type's leaderboard by that stat; `breakdown`: the map's own players by one of its columns. */
  source: "stat" | "breakdown";
  /** The type it ranks (players, most of the time). */
  entity_type: string;
  entity_type_display_name: string;
  is_player: boolean;
  image_fit?: "contain" | "cover";
  stat_key: string;
  stat: { display_name: string; type: string };
  order: "asc" | "desc";
  /** Declared on this entity itself rather than on its type. */
  owned: boolean;
  /** Only the ranked entities whose info of this key names this entity (#777): the bosses of a map. */
  info?: string | null;
}

/** One row of a ranking an entity links to. */
export interface EntityLinkRow {
  position: number;
  target_name: string;
  name: string;
  image?: string | null;
  online: boolean;
  value: number | null;
}

/** A block of an entity's Overview: the link with its first rows. */
export interface EntityLink extends EntityLinkSummary {
  limit: number;
  /** Whether "See all" has more to show than these rows. */
  more: boolean;
  items: EntityLinkRow[];
}

/** One ranking whole, paged - the entity page's tab for it: GET /entities/{type}/{name}/links/{key}. */
export type EntityLinkPage = Page<EntityLinkRow> & EntityLinkSummary & { target_name: string; name: string };

/** GET /entities/{type}/{name}/links: every ranking its page shows, in the pack's order. */
export interface EntityLinks {
  entity_type: string;
  target_name: string;
  name: string;
  items: EntityLink[];
}

/** The same Steam account in the spellings people paste elsewhere. Null for a bot, which has no SteamID. */
export interface SteamIds {
  steam64: string;
  /** `STEAM_X:Y:Z`, X as the servers of the game write it (0 on CS:S) — what a SourceMod config wants. */
  steam32: string;
  /** `[U:1:N]` — what most plugins and APIs want. */
  steam3: string;
  account_id: string;
}

/** Where one person found by the global search plays: one entry per server (GET /api/players/search). */
export interface PlayerSearchServer {
  server_id: number;
  server: string;
  server_name: string;
  game: string;
  game_name: string;
  last_seen: string | null;
  online: boolean;
  /** Their value of the stat that server ranks its players by, when the viewer may see it. */
  main_stat: { stat_key: string; display_name: string; type: string; value: unknown } | null;
  /** Only for `players.view_sensitive`: they hid their profile on that server. */
  hide_profile?: boolean;
}

/** One person of the global search: the same SteamID on several servers is ONE of these. */
export interface PlayerSearchHit {
  target_name: string;
  name: string;
  image: string | null;
  steam_ids: SteamIds | null;
  /** How well they matched: the SteamID or the whole name, the start of it, or somewhere inside it. */
  match: "exact" | "prefix" | "contains";
  /** What found them (#778): their current name, a name they used before, an address they have or had, or the SteamID. */
  matched_on: "name" | "old_name" | "ip" | "steam_id" | null;
  /** The old name or the address that matched (with `matched_on` "old_name" or "ip"). */
  matched_value: string | null;
  online: boolean;
  last_seen: string | null;
  servers: PlayerSearchServer[];
}

export interface PlayerSearchResult {
  query: string;
  matched_by: "steam_id" | "name";
  /** The text was (the start of) an IP address and the viewer may search addresses: they were searched too (#778). */
  searched_ips?: boolean;
  steam64: string | null;
  min_length: number;
  limit: number;
  items: PlayerSearchHit[];
  /** More people matched than were sent: a longer name narrows it. */
  more: boolean;
  servers_searched: number;
}

export interface PlayerProfile {
  target_name: string;
  name: string;
  steam_ids?: SteamIds | null;
  first_joined: string | null;
  /** The how-manieth player of the server they are, by order of arrival (#302), and of how many. */
  player_number?: number;
  players_total?: number;
  last_seen: string | null;
  hide_rank: boolean;
  hide_profile: boolean;
  ip: string | null;
}

/**
 * How a listing measured the movement beside each of its values.
 *
 * The window is not the same for everything, so it is not something the browser may assume. A player is
 * measured over their **last session** — one sitting, the question a ranking is actually asked — and anything
 * without sessions (a map, a weapon, a team) over `days`. `period_kind` is the single period kind that was
 * counted: the kinds of a server overlap, so only one of them can be summed without counting a change twice.
 */
export interface TrendMeta {
  basis: "session" | "days" | "none";
  period_kind: string | null;
  days: number | null;
}

/**
 * One stat of a listing row: its value, and which way it has been going.
 *
 * `trend` is how much the stat moved over the window the payload's `trend` describes, summed from the period
 * counters. `null` is "no period recorded a change", which the panel shows as no arrow at all - very different
 * from a zero, which is "they played and gained nothing".
 */
export interface ListedStat {
  stat_key: string;
  display_name: string;
  type: string;
  value: unknown;
  is_main: boolean;
  is_leaderboard: boolean;
  is_derived: boolean;
  trend: number | null;
}

/**
 * One info of a listing row. `entity_type` is set when the info points at another entity (a chat message's
 * `player` is an `entity_player`), so the panel knows whose page to link the value to.
 */
export interface ListedInfo {
  /** An info that names another entity: that entity's picture (a player's badge, a country's flag), or null. */
  image?: string | null;
  info_key: string;
  display_name: string;
  type: string;
  entity_type: string | null;
  /** The stored value — a target name for an entity info, which for a player is their SteamID. */
  value: unknown;
  /**
   * The name to *print* for an entity info: the player's current name, resolved by the API. Null for a plain
   * value, where `value` is already the thing to show. The split matters because a chat log needs the name on
   * screen and the SteamID in the link.
   */
  display: string | null;
}

/** The columns a listing's `infos` fill, in the order the pack defined them. */
export interface InfoColumn {
  info_key: string;
  display_name: string;
  type: string;
  entity_type: string | null;
}

/** One favourite the pack declares and how many players have what as theirs (GET .../players/favourites). */
export interface FavouriteHolders {
  /** the favourite's key in the pack ("weapon"), what ?favourite=<group>:<target name> starts with */
  group: string;
  display_name: string | null;
  entity_type: string;
  entity_type_display_name: string | null;
  image_fit?: ImageFit;
  /** how many players have a favourite of this kind at all */
  players: number;
  /** the ones somebody prefers, the most preferred first */
  entities: { target_name: string; name: string; image: string | null; players: number }[];
}

/** The columns a listing's `stats` fill, in order: the ranked stat first. */
/**
 * One stat of a country's players, for all of them together (#162).
 *
 * `aggregate` says how: `sum` for a counter or an amount (kills, playtime), `max` for a point in time (the latest
 * one), `formula` for a derived stat, which is its formula over the totals — a K/D of the whole country, never
 * the players' ratios added up. `average` is the total per player, and only a sum has one.
 */
export interface CombinedStat {
  stat_key: string;
  display_name: string;
  description: string | null;
  type: string;
  value: unknown;
  average: number | null;
  aggregate: "sum" | "max" | "formula";
  is_main: boolean;
  is_leaderboard: boolean;
  is_derived: boolean;
  /** the category of the members' type it is shown in (`players_sections`) */
  section?: string;
}

/** The best of a group in every stat (`GET .../entities/{type}/{name}/best`): who holds each, and the two behind. */
export interface GroupBest {
  entity: { type: string; target_name: string; name: string };
  members_type: { code: string; display_name: string; is_player: boolean; image_fit?: ImageFit };
  sections: Section[];
  main_stat: string | null;
  items: GroupBestStat[];
  /** Who is first in how many stats, the most first. */
  leaders: { target_name: string; name: string; image: string | null; count: number }[];
}

export interface GroupBestStat {
  stat_key: string;
  display_name: string;
  description: string | null;
  type: string;
  is_main: boolean;
  is_leaderboard: boolean;
  is_derived: boolean;
  section: string;
  holders: { target_name: string; name: string; image: string | null; value: number }[];
}

export interface StatColumn {
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  is_derived: boolean;
}

/**
 * How a column's bar is drawn (`payload.bars`, data.ranking_bars): how it is counted, whether the value is printed
 * beside it, and the percentages under which it turns yellow (`high`) and red (`low`). Each row's `bars` holds
 * its percentage, null when it could not be counted for that row.
 */
export interface BarStyle {
  mode: "ratio" | "active_playtime" | "formula";
  show_value: boolean;
  high: number;
  low: number;
  days?: number;
}

/** A bar as an admin writes it (data.ranking_bars): an operand is anything a value_config takes. */
export interface BarSpec {
  mode: "ratio" | "active_playtime" | "formula";
  max?: unknown;
  min?: unknown;
  target?: unknown;
  value?: unknown;
  days?: number;
  show_value?: boolean;
  high?: number;
  low?: number;
}

export interface PlayerRow {
  /** false: the server's ranking leaves them out (a bot, not seen for RankingInactiveDays); a search lists them */
  ranked?: boolean;
  /** column -> its bar's percentage (data.ranking_bars) */
  bars?: Record<string, number | null>;
  id: number;
  target_name: string;
  name: string;
  /** Their picture: their Steam avatar once the daemon has one, or whatever an admin set. */
  image: string | null;
  first_joined: string | null;
  last_seen: string | null;
  hide_rank: boolean;
  hide_profile: boolean;
  sessions_count: number;
  is_online: boolean;
  /** Seconds played, the sitting they are in included (#296). */
  playtime?: number;
  /** Of those, the seconds they were playing: not AFK, not spectating. */
  active_playtime?: number;
  /** The infos an admin put in the players' ranking table (data.ranking_columns). */
  infos?: ListedInfo[];
  /** On how many of the last `activity_days` days they connected, and that as a percentage (#296). */
  active_days?: number;
  activity?: number;
  ip?: string;
  stats?: ListedStat[];
}

/** One player of `GET .../players/compare`: who they are and the numbers that are not stats. */
export interface ComparedPlayer {
  target_name: string;
  entity_id: number;
  name: string;
  image: string | null;
  online: boolean;
  first_joined: string | null;
  last_seen: string | null;
  /** Seconds, the sitting they are in included: `total`, `active`, ... as on a profile. */
  playtime: Record<string, number>;
  /** Their position by the stat the server ranks by; `position` is null for a hidden rank. */
  rank: { stat_key: string; display_name: string; value: unknown; position: number | null } | null;
  awards_total: number;
  /** The awards they won outright (rank 1). */
  awards_first: number;
}

/** One stat of a comparison: a value per player, in the order of `players`, and who leads it. */
export interface ComparedStat {
  stat_key: string;
  display_name: string;
  type: string;
  is_main: boolean;
  is_leaderboard: boolean;
  is_derived: boolean;
  values: unknown[];
  /** The target names with the highest value; empty when nothing tells them apart. */
  best: string[];
}

/** What the compared players did to each other, per event type with an attacker and a victim. */
export interface HeadToHead {
  events: {
    event_name: string;
    display_name: string;
    counts: { attacker: string; victim: string; times: number }[];
  }[];
  /** A player had more than `scan_max` events kept: the counts are of their newest ones. */
  capped: boolean;
  scan_max: number;
}

/** `GET /api/servers/{ref}/players/compare?players=a,b`: two to four players side by side. */
export interface PlayerComparison {
  server: { id: number; short_name: string; name: string };
  players: ComparedPlayer[];
  stats: ComparedStat[];
  ranked_by: { stat_key: string; display_name: string } | null;
  head_to_head: HeadToHead;
}

/**
 * The team a player is on right now, as `GET .../players/online` resolves it.
 *
 * `color` is whatever the pack wrote into the team's `color` info, which for a CS:S pack is a MultiColors name
 * ("olive") rather than a hex code, because the same value colours the in-game chat. `teamColor()` in
 * components/ui turns either into something a browser understands.
 *
 * `score` is the team's `current_score` info: a number once a pack counts one, null while none defines it.
 *
 * `order` is the team's `order` info: which side of the scoreboard it is. The sides are drawn as one row of
 * equal blocks, in that order; a team with 0 (the spectators, and every team of a pack that sets none) follows
 * them in the order the pack declared them.
 */
export interface OnlineTeam {
  entity_type: string;
  entity_id: number | null;
  target_name: string;
  display_name: string;
  color: string | null;
  score: number | null;
  /** Its `order` info: 1 is the first side of the game, 2 the second; 0 is not a side (the spectators). */
  order: number;
}

export interface OnlinePlayer {
  /** Null for a player who hides their profile: there is nothing to open. */
  target_name: string | null;
  userid?: number | null;
  name: string;
  /** They hide their rank or profile, and this viewer sees none of their stats and infos. */
  hidden?: boolean;
  state: string;
  /** Alive in the round right now, from what the game plugin pushes. Absent on an offline server's last sessions. */
  is_alive?: boolean;
  seconds?: Record<string, number>;
  connected_at?: string;
  is_bot?: boolean;
  ip?: string;
  /** Their own picture (a Steam avatar, when the daemon has a Steam Web API key), or the type's default. */
  image?: string | null;
  /** The stat this server ranks players by, with their live value: what the online list shows beside a name. */
  main_stat?: StatValue | null;
  /** Their `current_score` info — the score the game's own scoreboard shows. Null without a pack that counts one. */
  score?: number | null;
  /** Their `current_deaths` info — the other half of that scoreboard line, pushed with the score. */
  deaths?: number | null;
  /** Null on a pack without teams, and for anybody who is on none. */
  team?: OnlineTeam | null;
  /** Where they are from, looked up from their address on the connect. Null for anybody unplaced — a bot, a LAN address. */
  country?: OnlineCountry | null;
  /** The clan (Steam group) they wear the tag of (#304). Null for anybody in none. */
  clan?: OnlineClan | null;
  /** Their value for each column of the payload's `scoreboard`, keyed by the column's `key`. Empty offline. */
  scoreboard?: Record<string, unknown>;
}

/**
 * One column of the online scoreboard: a player stat or info the pack flagged with `value_config.scoreboard`,
 * or — when it flags none — the score, the deaths and the ranked stat every server showed before.
 *
 * `type` is the value type, so a duration reads `3h 12m` (formatTypedValue) and a `bool` is drawn as a badge
 * beside the name rather than as a column of "yes" and "no". An `entity` info's value is the entity's name.
 */
export interface ScoreboardColumn {
  /** `stats.<key>` or `infos.<key>`, what each row's `scoreboard` is keyed by. */
  key: string;
  source: "stat" | "info";
  name: string;
  display_name: string;
  description: string | null;
  type: string;
}

/** A player's clan (#304): its Steam group's SteamID64, its name, its Steam group link and its picture. */
export interface OnlineClan {
  entity_type: string;
  entity_id: number | null;
  target_name: string;
  name: string;
  url: string | null;
  /** The tag its members wear in game (ΣỚĐ |), from its Steam group; null until Steam has said. */
  tag?: string | null;
  image: string | null;
}

/** A player's country: the code, the full name to label it with, and the flag picture. */
export interface OnlineCountry {
  entity_type: string;
  entity_id: number | null;
  code: string;
  name: string;
  /** The country's picture (the country type's flags pattern, resolved). Null when nothing gives one. */
  image?: string | null;
}

export interface LeaderboardRow {
  /** column -> its bar's percentage (data.ranking_bars); the ranked stat's is "@value" */
  bars?: Record<string, number | null>;
  rank: number;
  target_name: string;
  name: string;
  image: string | null;
  value: unknown;
  last_seen: string | null;
  /** The row's dates, for the "First seen" / "Last change" columns an admin can add. */
  created_at?: string | null;
  updated_at?: string | null;
  online: boolean;
  /** The ranked stat's own movement over the window the payload's `trend` describes. */
  trend: number | null;
  stats?: ListedStat[];
  /** The infos the pack put in the ranking (`value_config.ranking`, #274), the payload's `infos` columns. */
  infos?: ListedInfo[];
}

export interface EntityRow {
  /** column -> its bar's percentage (data.ranking_bars) */
  bars?: Record<string, number | null>;
  /** Countries only: how many players are from here. See EntityDetail.players_count. */
  players_count?: number;
  /** Countries only: its players' main stats, all of them together — the listing's `players_stats` columns. */
  players_stats?: CombinedStat[];
  id: number;
  target_name: string;
  name: string;
  image: string | null;
  /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
  image_fit?: ImageFit;
  data: Record<string, unknown>;
  /** The type's infos, when the listing asked for them: a type whose content is its infos needs these. */
  infos?: ListedInfo[];
  created_at: string | null;
  updated_at: string | null;
  last_seen: string | null;
  cached: boolean;
  value?: unknown;
  stats?: ListedStat[];
}

/* ======================================================================================
 * Charts (pulsestats/api/web/routes/charts.py)
 * ==================================================================================== */

/** A period kind a chart can be drawn over, finest first: a map, then a day, then a week. */
export interface PeriodKind {
  kind: string;
  display_name: string;
  level: number | null;
  is_active: boolean;
  /** What its periods are about — a `map` role makes each period the map that was played. Null: about nothing. */
  scope_role?: string | null;
}

/** One period of a server: how many players were in it. */
export interface PeriodPoint {
  period_id: number;
  label: string;
  started_at: string | null;
  ended_at: string | null;
  is_open: boolean;
  players: number;
  duration_seconds?: number | null;
}

export interface PlayersChart {
  server: { short_name: string; name: string };
  kind: string;
  /** Which players each point counts (#774): everyone who played in it, or the ones on at its start or its end. */
  mode?: "all" | "start" | "end";
  kinds: PeriodKind[];
  points: PeriodPoint[];
}

/** One hour of the new-players series. Every hour of the window is present, including the empty ones. */
export interface HourPoint {
  hour: string;
  players: number;
}

export interface NewPlayersChart {
  server?: { short_name: string; name: string };
  hours: number;
  /** Set when the points are per day (#298); each point's hour is then the start of its day. */
  days?: number | null;
  total: number;
  points: HourPoint[];
}

/** One period of an entity's history: what the stat gained, and what it stood at when the period closed. */
export interface HistoryPoint {
  period_id: number;
  label: string;
  started_at: string | null;
  ended_at: string | null;
  gained: number;
  total: number | null;
}

export interface EntityHistory {
  entity: { type: string; target_name: string };
  kind: string;
  /** Every kind the server defines, each with how many rows THIS entity has under it. */
  kinds: (PeriodKind & { rows?: number })[];
  /** The kinds that would actually draw something for this entity, finest first. */
  available_kinds?: string[];
  series: {
    stat_key: string;
    display_name: string;
    type: string;
    is_main: boolean;
    points: HistoryPoint[];
  }[];
}

/**
 * A period type as the editor reads it: the window itself, plus the two things only the running server knows.
 *
 * `is_open` is why a type cannot be deleted yet (close its period first, so the counters it holds are
 * written), and `unknown_events` are the events it names that no plugin has registered. The second is a note,
 * not an error: a pack is installed before the game server ever connects.
 */
export interface PeriodTypeDefinition {
  kind: string;
  display_name: string;
  /** Null together with `close_event` on a fixed window, which opens on nothing. */
  open_event: string | null;
  close_event: string | null;
  /** The role of `open_event` whose entity each period is about — 'map' makes a period the map played. */
  scope_role: string | null;
  /** Null on an event-driven type; 1 is a day, 7 a week. */
  interval_days: number | null;
  /** The nesting: higher is wider, and a period opens inside the nearest higher level. Null = not nested. */
  level: number | null;
  /**
   * Stacked on another kind (#255): it opens periods only while a period of that kind is open, and closing
   * that one closes them. A different question from the nesting above — this is whether it runs at all.
   */
  requires_kind: string | null;
  /** Why it is not opening anything right now, in words. Null when it is not stacked, or its kind is open. */
  requirement_problem?: string | null;
  /** The narrower kinds that only run while this one does: they stop with it. */
  required_by?: string[];
  is_active: boolean;
  is_open?: boolean;
  open_period_id?: number | null;
  unknown_events?: string[];
  /** How many award definitions a period of this kind gives out — all of them go if the type does. */
  awards?: number;
}

/**
 * An award definition as stored: what a closing period ranks by, and how many entities it names.
 *
 * `value_expression` and `value_config` are the one-line and the full form of the same thing, and exactly one
 * of the two is ever sent. `usable` says whether the daemon has it compiled right now — an award naming a stat
 * nothing has registered is saved, reported in `problem`, and resolved again the moment that stat arrives.
 */
export interface AwardDefinition {
  period_kind: string;
  award_key: string;
  display_name: string;
  description: string | null;
  entity_type: string;
  value_expression: string | null;
  value_config: { value?: unknown; variables?: Record<string, unknown> } | null;
  image: string | null;
  sort_order: "asc" | "desc";
  min_value: number;
  top_n: number;
  /** '' applies to every period of the kind; a target name replaces it for that scope alone. */
  scope_target: string;
  is_active: boolean;
  usable?: boolean;
  /** Why it is not firing, in the daemon's own words. */
  problem?: string | null;
}

/**
 * What one entity gained day by day, read off the daily period's counters.
 *
 * `daily_kind` is the period kind that is one day long (a pack says so with an interval of one day, not by
 * calling the kind "day"), and `kind` is the one actually read — the same thing unless another was asked for.
 * Both are null on a server whose pack declares no daily window, and then `days` is empty: the rows do not
 * exist rather than being empty.
 *
 * `stats` are the columns: every stat that moved at least once in the window, in the type's own order. Derived
 * stats are never among them — nothing increments a formula, so no period recorded a change to one.
 */
export interface DailyStats {
  entity: { type: string; target_name: string; name: string; entity_id: number };
  kind: PeriodKind | null;
  daily_kind: PeriodKind | null;
  /** Every kind the server defines, so a reader can ask for a map or a week instead. */
  kinds: PeriodKind[];
  stats: { stat_key: string; display_name: string; type: string; is_main: boolean; is_headline?: boolean }[];
  /** Every stat a day can say the gain of: what a reader can choose as a column. */
  available: DailyStats["stats"];
  /** The stat a day is summed up by, and the type these are the stats of (a clan's days are its players'). */
  main_stat: string | null;
  stats_type: string;
  days: {
    period_id: number;
    /** `YYYY-MM-DD` of the day the window opened on, which for a daily window IS the day. */
    day: string | null;
    started_at: string | null;
    ended_at: string | null;
    is_open: boolean;
    duration_seconds?: number | null;
    /** How long they were playing that day (on a map's own page, how long it ran); null when that is not known. */
    seconds: number | null;
    /** The maps of the day, and on a map's own page (where it is empty) how many times it was played. */
    played: { entity_type: string; target_name: string; name: string; plays: number }[];
    plays: number;
    /** stat_key -> what it gained that day, and what it stood at when the day closed. */
    stats: Record<string, { gained: number; total: number | null }>;
  }[];
  /** stat_key -> what the whole window came to. */
  totals: Record<string, number>;
}

/**
 * The players of one day, ranked by what they gained in it (`GET .../players/daily`).
 *
 * `days` are the dates there is a daily period for, newest first, from today back 28 days: the only days a
 * reader can pick. `day` is the one ranked — the newest by default — and is null when there is none at all.
 * `value` is what the ranked stat (`stat`) gained that day; each of `stats` is another main stat's gain.
 * `daily_kind` is null on a server whose pack declares no daily window, and then everything is empty.
 */
export interface DailyRanking extends Page<DailyRankingRow> {
  daily_kind: PeriodKind | null;
  day: string | null;
  days: { day: string; is_open: boolean; period_ids: number[] }[];
  ranked_by: string | null;
  stat: { stat_key: string; display_name: string } | null;
  /** The all-time table's stat columns (the admin's ranking columns or the defaults), each a gain that day. */
  stats: StatColumn[];
  /** The infos of those columns, and the order of every column, as the all-time listing sends them. */
  infos?: InfoColumn[];
  columns?: { kind: "stat" | "info" | "builtin" | "member" | "member_avg"; key: string }[];
  /** The columns with a bar (data.ranking_bars) and how each is drawn. */
  bars?: Record<string, BarStyle>;
  /** The country it was narrowed to, echoed back, or null for the whole server (#231). */
  country: string | null;
}

/**
 * A row of the day ranking: the all-time listing's row, with that day's numbers - each stat what it gained,
 * `playtime` / `active_playtime` / `sessions_count` that day's (a sitting across midnight split by its share).
 */
export interface DailyRankingRow extends PlayerRow {
  rank: number;
  /** what the ranked stat gained that day */
  value: number;
  stats: ListedStat[];
}

/** The dashboard's graphs: every server's attendance and its new players, in one request. */
export interface OverviewCharts {
  kind: string | null;
  hours: number;
  servers: {
    short_name: string;
    name: string;
    is_online: boolean;
    players_online: number;
    thumbnail: string | null;
    image: string | null;
    kind: string | null;
    kinds: PeriodKind[];
    points: PeriodPoint[];
    new_players: NewPlayersChart;
  }[];
}

export interface Period {
  id: number;
  kind: string;
  display_name: string;
  parent_id?: number | null;
  scope_target_name: string | null;
  started_at: string;
  ended_at: string | null;
  is_open: boolean;
  duration_seconds: number | null;
  players_count: number;
  awards_count: number;
  aborted: boolean;
  /** How many sub-periods it has: what tells the page there is something to expand. */
  children_count?: number;
  /** What it was about (a map), to draw it; null for a day or a week. */
  scope?: PeriodScope | null;
}

export interface PeriodScope {
  /** Null when its page is not for this viewer: no link then. */
  entity_type: string | null;
  target_name: string;
  name: string;
  image: string | null;
  image_fit?: ImageFit;
}

/** Everybody who played in a period, by what they gained in it: GET /periods/{id}/scoreboard. */
export interface PeriodScoreboard {
  columns: { stat_key: string; display_name: string; type: string }[];
  items: {
    target_name: string;
    name: string;
    image: string | null;
    /** How long they were playing; null where that is not counted. */
    seconds: number | null;
    values: Record<string, number>;
  }[];
  total: number;
  sort: string | null;
  order: "asc" | "desc";
  /** The most of each column among the rows. */
  best: Record<string, number>;
}

/** One time a player played a map: GET /players/{id}/breakdowns/{type}/{name}/periods. */
export interface PlayerScopePeriod {
  id: number;
  started_at: string;
  ended_at: string | null;
  is_open: boolean;
  /** How long the map was on. */
  duration_seconds: number;
  /** In the columns of the breakdown; `seconds` is null when it is not known. */
  values: Record<string, number | null>;
}

/** One award's current holders: the podium of the last period that gave it (`/awards/showcase`). */
/** One step of a podium: who placed there and with what. */
export interface AwardWinner {
  rank: number;
  target_name: string | null;
  name: string | null;
  image: string | null;
  /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
  image_fit?: ImageFit;
  value: number;
  /** The type of the stat it was won by (a duration), null when the value is worked out. */
  value_type?: string | null;
  entity_type: string | null;
}

/** One period that gave an award, with its podium. `GET .../awards/showcase?history=` returns a list of these. */
export interface AwardPeriodPodium {
  period_id: number | null;
  kind: string | null;
  scope_target_name: string | null;
  started_at: string | null;
  ended_at: string | null;
  winners: AwardWinner[];
}

/** One award as it was given in one period: the trophy, and the podium it produced. */
export interface AwardGiven {
  award_key: string;
  display_name: string;
  description: string | null;
  /** The award's own picture (a trophy), not a winner's. */
  image: string | null;
  winners: AwardWinner[];
}

/**
 * One period that gave awards, with everything it gave: `GET .../awards/periods?kind=` returns these, newest
 * first.
 *
 * This is the wall read the way awards are actually given. "Who holds best killer" is twenty maps collapsed
 * into one name on a busy night; this says what each of those maps handed out, named by the map itself.
 */
export interface AwardPeriodEntry {
  period_id: number;
  kind: string | null;
  started_at: string | null;
  ended_at: string | null;
  /** What the period was scoped to — the map it was played on. Null for a kind that is not scoped (a day). */
  scope_target_name: string | null;
  scope_name: string | null;
  scope_entity_type: string | null;
  /** ...and its picture. */
  scope?: PeriodScope | null;
  /** Placings, not awards: five awards with a podium of three each is fifteen. */
  awards_count: number;
  awards: AwardGiven[];
}

/** A server on one sheet: `GET .../summary`, of all time or of what one period counted. */
export interface ServerSummarySheet {
  server: ServerSummary;
  period: Period | null;
  generated_at: string;
  numbers: { stat_key: string; display_name: string; type: string; value: number }[];
  sections: {
    entity_type: string;
    display_name: string;
    ranked_by: string;
    total: number;
    /** The best by one stat each, for the players, the maps and the bosses. */
    charts?: { stat_key: string; display_name: string; type: string; items: { target_name: string; name: string; value: number }[] }[];
    stats: { stat_key: string; display_name: string; type: string }[];
    items: { rank: number; target_name: string; name: string; stats: Record<string, unknown> }[];
  }[];
}

/** A piece of an activity's sentence: a text, or an entity to link to. */
export interface ActivityPart {
  text: string;
  entity_type?: string;
  target_name?: string;
  image?: string | null;
}

/** What "View more" opens under an activity: `GET .../activity-log/{id}`. */
export interface ActivityDetails {
  id: number;
  facts: { label: string; parts: ActivityPart[] }[];
  list: ActivityPart[][];
  /** The map or the round it began or ended. */
  period:
    | (Period & {
        numbers: { stat_key: string; display_name: string; type: string; value: number }[];
        stat: { stat_key: string; display_name: string; type: string } | null;
        top: { player: ActivityPart; value: number }[];
      })
    | null;
}

/** One thing that happened on a server, as a sentence: `GET .../activity-log`. A part with a target is an entity to link to. */
export interface ActivityItem {
  id: number;
  event: string;
  group: string;
  at: string;
  parts: ActivityPart[];
  /** Drawn as a banner over what it began: the pack's `activity_banners`. */
  banner?: boolean;
  /** It has details: `ActivityDetails`. */
  more?: boolean;
}

export interface ActivityPage {
  items: ActivityItem[];
  groups: string[];
  /** The groups' names and icons, in the game pack's order (`activity_groups`). */
  group_tabs: { group: string; name: string; icon: string }[];
  events?: { event: string; display_name: string; group: string }[];
  /** Whether the overview notifies of any event (the pack's `activity_notify`). */
  notifies?: boolean;
  has_more: boolean;
}

/** The last period of every kind that gave awards, finest first: `GET .../awards/latest`. */
export interface LatestAwardsPayload {
  items: (AwardPeriodEntry & { kind_name: string })[];
}

export interface AwardPeriodsPayload {
  kind: string | null;
  period_kinds: PeriodKind[];
  limit: number;
  /** True when `items` is the last period of each scope — what every map gave out last — instead of the last periods. */
  latest_per_scope?: boolean;
  items: AwardPeriodEntry[];
}

/**
 * One award's own page: `GET .../awards/{award_key}/history`.
 *
 * The other three award endpoints are each a list of something else — a page of awards, a page of periods, a
 * flat log. This is the page of a *trophy*: what it is, whose it is, and every time it has been handed out.
 */
export interface AwardHistoryPayload extends Page<AwardHistoryEntry> {
  award: AwardIdentity;
  /** Who owns it: every entity that has ever placed, most firsts first. */
  holders: AwardHolder[];
  period_kinds: PeriodKind[];
}

/** What an award is, without a podium — the page has its own answer for that. */
export interface AwardIdentity {
  award_key: string;
  display_name: string;
  description: string | null;
  /** The award's own picture — a trophy, a medal. */
  image: string | null;
  period_kind: string | null;
  entity_type: string | null;
  top_n: number | null;
  scope_target: string | null;
  sort_order: "asc" | "desc" | null;
  is_active: boolean;
  /** False for an award whose definition was deleted: its winners are still history. */
  defined: boolean;
  times_awarded: number;
}

/** One entity's record in an award: the firsts it has taken, and everything it has placed in. */
export interface AwardHolder {
  entity_id: number;
  target_name: string | null;
  name: string | null;
  image: string | null;
  entity_type: string | null;
  /** Firsts taken. */
  won: number;
  /** Every placing, firsts included: second every week is a different story from never placing. */
  podiums: number;
  last_won: string | null;
  /** The best value it has ever *won* with. Null for somebody who has only ever placed. */
  best_value: number | null;
}

/** One time an award was given: the period that gave it, what that period was about, and the podium. */
export interface AwardHistoryEntry {
  period_id: number;
  kind: string | null;
  started_at: string | null;
  /** When it was given: a period hands its awards out as it closes. */
  ended_at: string | null;
  scope_target_name: string | null;
  scope_name: string | null;
  scope_entity_type: string | null;
  winners: AwardWinner[];
}

export interface AwardShowcase {
  award_key: string;
  display_name: string;
  description: string | null;
  /** The award's own picture — a trophy, a medal (`pulsestats_award_definitions.image`). */
  image: string | null;
  period_kind: string | null;
  entity_type: string | null;
  top_n: number;
  scope_target: string | null;
  is_active: boolean;
  /** False when the definition is gone but its winners are still history. */
  defined: boolean;
  times_awarded: number;
  period: { id: number | null; kind: string | null; scope_target_name: string | null; ended_at: string | null } | null;
  /** The current holder's podium. Always the same as `history[0].winners`. */
  winners: AwardWinner[];
  /** The last `?history=` periods that gave it, newest first. One entry unless history was asked for. */
  history: AwardPeriodPodium[];
}

export interface PeriodDetail extends Period {
  /** The period it ran inside (the day of a map). */
  parent?: Period | null;
  counters: {
    entity_id: number;
    entity_type: string | null;
    target_name: string | null;
    name: string | null;
    stat_key: string | null;
    stat_name?: string | null;
    /** One of the stats its type is ranked by, and not one of a kind per weapon. */
    is_headline?: boolean;
    /** With `per_stat`: how many moved this stat, and what they came to together. */
    stat_count?: number;
    stat_total?: number;
    /** The name of the type the stat is of: two types can have a stat of the same key. */
    entity_type_name?: string | null;
    /** The type of the stat (a duration), to format its value. */
    value_type?: string | null;
    /** What it GAINED in the period: the sum of the changes. */
    value: number;
    /** Where it stood before the first change and after the last one. Null for a stat with no stored value. */
    start_value?: unknown;
    end_value?: unknown;
    /** The entity's picture (a player's Steam avatar, a weapon's icon), or its type's default (#213). */
    image?: string | null;
    /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
    image_fit?: ImageFit;
  }[];
  awards: Award[];
  pending_awards?: {
    award_key: string;
    display_name?: string;
    description?: string | null;
    /** The award's own picture, as on a stored award. */
    award_image?: string | null;
    entity_type?: string | null;
    rank: number;
    value: number;
    /** The type of the stat it was won by (a duration), null when the value is worked out. */
    value_type?: string | null;
    target_name: string | null;
    name?: string | null;
    /** The winner's picture, as on a stored award (#200). */
    image?: string | null;
    image_fit?: ImageFit;
  }[];
}

export interface Award {
  award_key: string;
  display_name: string;
  rank: number;
  value: number;
  /** The type of the stat it was won by (a duration), null when the value is worked out. */
  value_type?: string | null;
  target_name: string | null;
  name: string | null;
  description: string | null;
  /** The winner's type code. Not every award is won by a player: a pack can rank maps, teams or bosses. */
  entity_type: string | null;
  /** The **winner's** picture (a player's avatar, a map's screenshot). */
  image: string | null;
  /** How to fit that picture in its box: see `image_fit` on an entity type (#196). */
  image_fit?: ImageFit;
  /** The **award's** own picture — a trophy, a medal. A profile wants this one; a wall wants `image`. */
  award_image: string | null;
  period_id: number | null;
  period_kind: string | null;
  period_started_at: string | null;
  period_ended_at: string | null;
  period_scope_target_name: string | null;
}

/** What `GET .../awards` can be narrowed by, and what there is to narrow it by. */
export interface AwardsPage extends Page<Award> {
  definitions: AwardDefinitionSummary[];
  /** Only the kinds that define an award, finest period first: a filter that can only return nothing is noise. */
  period_kinds: PeriodKind[];
  /** The scopes awards have actually been won on — the maps — most first. */
  scopes: { target_name: string; awards: number }[];
  /** The kinds of thing an award is won by on this server — players, maps, weapons — for the "won by" filter. */
  entity_types: { code: string; display_name: string }[];
  /** With `?period_id=`, the period whose awards these are, so a page opened from a link can name it. */
  period?: AwardSearchPeriod | null;
}

export interface AwardSearchPeriod {
  id: number;
  kind: string;
  display_name: string;
  scope_target_name: string | null;
  started_at: string | null;
  ended_at: string | null;
}

/** One row of the medal table (`GET .../awards/leaders`): a winner and their medals. */
export interface AwardLeader {
  position: number;
  entity_id: number;
  entity_type: string | null;
  target_name: string | null;
  name: string | null;
  image: string | null;
  image_fit?: ImageFit;
  golds: number;
  silvers: number;
  bronzes: number;
  /** Every placing, the golds included. */
  podiums: number;
  last_won: string | null;
}

/** Who has the most awards, and what there is to narrow it by (the log's own controls). */
export interface AwardLeadersPage extends Page<AwardLeader> {
  definitions: AwardDefinitionSummary[];
  period_kinds: PeriodKind[];
  scopes: { target_name: string; awards: number }[];
  entity_types: { code: string; display_name: string }[];
  period?: AwardSearchPeriod | null;
  /** True when the players who hid their rank or profile are left out, as on the leaderboard. */
  hidden_players_excluded: boolean;
}

export interface AwardDefinitionSummary {
  award_key: string;
  display_name: string;
  period_kind: string;
  entity_type: string;
  top_n: number;
  scope_target?: string;
}

export interface EventRow {
  id: number;
  event_name: string;
  display_name: string;
  server_seq: number | null;
  data: Record<string, unknown>;
  participants: Record<string, { target_name: string; name: string }>;
  occurred_at: string;
}

/**
 * What a countdown is counting down to (#232).
 *
 * `ends_at`, `started_at`, `seconds_left` and `state` are not stored: the API resolves them on every read from
 * whatever the countdown points at - a schedule's next run, the end of the open period of a kind, or the date
 * somebody typed. `set_for` is that typed date BEFORE `repeat_hours` rolls it forward, which is what the form
 * edits; `ends_at` is the occurrence a reader is waiting for.
 */
export interface Countdown {
  id: number;
  /** The operator's handle for it, unique per server. */
  name: string;
  /** What a reader sees. */
  title: string;
  description: string | null;
  source: CountdownSource;
  /** What to call the thing it reads: the schedule's name, the period type's display name. */
  source_name: string | null;
  schedule_id: number | null;
  period_kind: string | null;
  /** The OPEN period a `period` countdown is reading, so the card can link to it. Null when nothing is open. */
  period_id: number | null;
  repeat_hours: number | null;
  entity_type: string | null;
  target_name: string | null;
  /** The entity it is about, named and pictured, when it names one and that entity still exists. */
  target: {
    type: string;
    type_display_name: string;
    target_name: string;
    name: string;
    image: string | null;
    image_fit: ImageFit;
  } | null;
  show_on_overview: boolean;
  is_active: boolean;
  created_at: string | null;
  /** The stored date of a `manual` countdown, before `repeat_hours` rolls it forward. */
  set_for: string | null;
  ends_at: string | null;
  started_at: string | null;
  seconds_left: number | null;
  state: CountdownState;
}

export type CountdownSource = "manual" | "schedule" | "period";

/**
 * Where a server's closed periods are announced: a Discord channel, or any URL that takes JSON.
 *
 * The URL itself never comes back from the API — a Discord webhook URL is the key to post in that channel — so
 * the panel shows `url_masked` (its host and last four characters) and replaces it by typing a new one.
 */
export interface Webhook {
  id: number;
  name: string;
  url_masked: string;
  format: WebhookFormat;
  /** The period kinds it announces; empty is every kind. */
  period_kinds: string[];
  is_active: boolean;
  /** The last post, a real announcement or a test. Null when it never sent anything. */
  last_sent_at: string | null;
  last_ok: boolean | null;
  /** Why the last post did not work (Discord's own words when it gave some). */
  last_error: string | null;
  created_at: string | null;
}

export type WebhookFormat = "discord" | "json";

/** A stat pause: no stat counts while a period it matches is open (the Stat pauses page). */
export interface StatPause {
  id: number;
  name: string;
  period_kind: string;
  period_name: string;
  /** Only the periods about this entity (a map's name). Null: any. */
  scope_target: string | null;
  /** Only the periods that start (a day or a week: that overlap) from this day... (YYYY-MM-DD, UTC) */
  from_date: string | null;
  /** ...until this day, included. */
  to_date: string | null;
  is_active: boolean;
  /** Only the events this expression is true for (as a stat rule reads them). Null: every event of the periods. */
  condition: string | null;
  created_at: string | null;
  /** A period it matches is open right now: nothing counts (with a condition: nothing it is true for). */
  in_effect: boolean;
  open_period: { id: number; kind: string; scope: string | null; started_at: string | null } | null;
  /** Why it can never hold anything (its period type is gone or off), in words. */
  problem: string | null;
}

export interface StatPauseList {
  items: StatPause[];
  /** The pause holding the server now, and the period it holds it for. */
  holding: { id: number; name: string; period_kind: string; period_id: number; scope: string | null } | null;
  ranking_paused: boolean;
}

/**
 * counting - there is a future moment: show a clock.
 * due      - the moment passed and the thing still happens (a schedule waiting for the next check).
 * ended    - a one-off date that passed. It stays up until an operator takes it down.
 * open     - no deadline to show, but it started: count up from `started_at` (a map, a round).
 * unknown  - nothing to read: the schedule was deleted, or the kind has no open period.
 */
export type CountdownState = "counting" | "due" | "ended" | "open" | "unknown";

export interface Schedule {
  id: number;
  name: string;
  entity_type: string;
  action: "delete_entities" | "reset_stats" | "reset_breakdowns";
  target_name: string | null;
  stat_keys: string[] | null;
  older_than_days: number;
  interval_hours: number;
  is_active: boolean;
  last_run_at: string | null;
}

export interface Setting {
  key: string;
  value: unknown;
  effective_value: unknown;
  default: unknown;
  description: string | null;
  updated_at: string | null;
  from_environment: boolean;
  restart_required: boolean;
}

/** A page whose sections an operator arranges (Website page), and one section of it as stored. */
export type SectionPage = "dashboard" | "server";
export type SectionMode = "shown" | "folded" | "hidden";
export interface SectionSetting {
  id: string;
  mode: SectionMode;
}

/** `GET /api/website`: what the site calls itself and how it looks. Public, so a visitor gets it too. */
export interface WebsiteSettings {
  title: string;
  tagline: string;
  /** The logo beside the name; empty shows the PulseStats logo. */
  logo: string;
  /** The browser tab's icon; empty keeps the built-in one. */
  icon: string;
  /** `system` (Dark or Light, as the device prefers), a theme id from site/themes.ts, or an imported one. */
  theme: string;
  /** Everyone gets `theme`: the visitor's picker is hidden and their stored choice ignored (#217). */
  theme_forced: boolean;
  /** A hex colour that replaces the built-in accent; empty keeps it. */
  accent: string;
  message: string;
  message_tone: "info" | "warn" | "danger";
  show_games: boolean;
  show_charts: boolean;
  /** The sections of the dashboard and of a server page, in order, each shown, folded or hidden; {} = defaults. */
  page_sections: Partial<Record<SectionPage, SectionSetting[]>>;
  /** The games page: each game's servers behind "Show servers" (off: every server listed, as always). */
  fold_game_servers: boolean;
  /** The players' Activity bar (#315): the days its tooltip counts, its grace days, what it loses a day after them. */
  activity_days: number;
  activity_grace_days: number;
  activity_decay_per_day: number;
}

/** A theme an operator imported on the Website page (#229), as every visitor is told about it. */
export interface CustomThemeInfo {
  /** `custom-<name>`: what `data-theme` and `theme` hold. */
  id: string;
  label: string;
  /** The built-in theme every variable the file does not set comes from. */
  base: string;
  description: string;
}

/** `GET /api/website/themes/{id}`: the same, with the file itself (settings.view). */
export interface CustomThemeSource extends CustomThemeInfo {
  css: string;
  updated_at: string | null;
}

/** `GET /api/website` as it comes: the form's fields, and the imported themes, which have their own editor. */
export interface WebsitePayload extends WebsiteSettings {
  custom_themes: CustomThemeInfo[];
  /** Changes whenever an imported theme does; "" when there is none. */
  custom_themes_version: string;
}

export interface ConfigRow {
  key: string;
  value: unknown;
  source: "group" | "override" | "default" | "game" | "plugin";
  override: unknown;
  default: unknown;
  /** What the key is for: its game's pack, the plugin that registered it, or the daemon's own (#499). */
  description: string | null;
  /** The config group that sets it right now (source "group"), and the value the server goes back to after. */
  group?: string;
  base?: unknown;
  /** Whether rules read the key, so it may hold a formula (#294), and whether its value (its base) is one. */
  takes_formula: boolean;
  is_formula: boolean;
  base_is_formula?: boolean;
  /** The key is a formula: listed and edited on the Formulas page under this name, not on the Configuration page. */
  formula_name?: string | null;
}

/** Config values that are only in force some of the time (`pulsestats_config_groups`): Christmas, a happy hour. */
export interface ConfigGroup {
  id: number;
  name: string;
  description: string | null;
  config_values: Record<string, string | number | boolean>;
  mode: "schedule" | "on" | "off";
  /** UTC. With `yearly`, only the month, day and time count. */
  starts_at: string | null;
  ends_at: string | null;
  yearly: boolean;
  /** Monday = 0 */
  weekdays: number[] | null;
  daily_from: string | null;
  daily_until: string | null;
  priority: number;
  /** On right now */
  active: boolean;
  created_at: string | null;
}

export interface User {
  id: number;
  username: string;
  display_name: string;
  email: string | null;
  steam_id: string | null;
  is_active: boolean;
  role: string;
  role_id: number;
  last_login_at: string | null;
  created_at: string | null;
}

export interface Role {
  id: number;
  name: string;
  description: string | null;
  permissions: string[];
  effective_permissions: string[];
  is_system: boolean;
  users_count: number | null;
}

export interface PermissionCatalog {
  groups: Record<string, { label: string; permissions: Record<string, string> }>;
  all: string[];
  wildcard?: string;
}

export interface AuditEntry {
  id: number;
  username: string;
  action: string;
  target: string;
  detail: unknown;
  ip: string;
  created_at: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

/** One stat a pack puts on the dashboard (#341, the player type's data.dashboard): gained in the last 24 hours. */
export interface DashboardHighlight {
  stat_key: string;
  display_name: string;
  type: string;
  value: number;
}

export interface Overview {
  games: Game[];
  servers: ServerSummary[];
  /** Numbers, and (#341) the stats a pack puts on the dashboard, gained over the last day on every server. */
  totals: Record<string, number> & { highlights_24h?: DashboardHighlight[] };
  daemon: Record<string, unknown>;
}

/* ======================================================================================
 * The schema editor
 * ==================================================================================== */

/**
 * A stat's or an info's `value_config`: the whole rule, exactly as the daemon stores and validates it.
 *
 * It is typed loosely on purpose. `ValueResolver` is the only definition of what a rule may say, and a stricter
 * type here would be a second one that lags behind it — the editor would start refusing shapes the daemon
 * accepts. `events` is what the form edits; anything else in the object is carried through untouched.
 */
export interface ValueConfig {
  type: string;
  initial: unknown;
  /** Clamps, for an int/float stat. A number or an expression (`config.css_zescape.points_max`). */
  min?: unknown;
  max?: unknown;
  /** A derived stat: computed from the others on every read, and then it may not have `events`. */
  formula?: string;
  /** event name -> one rule block, or a list of them. */
  events?: Record<string, unknown>;
  /** A stat only: whether the periods keep it (absent = the default, main and rankable stats). */
  period_tracked?: boolean;
  [key: string]: unknown;
}

/** One `if` / `elif` / `else` branch of an operation. Exactly one of the three keys is set. */
export interface ConditionRow {
  if?: string | boolean;
  elif?: string | boolean;
  elseif?: string | boolean;
  else?: unknown;
  then?: unknown;
  /** What the case is called where the value is shown in Normal mode. */
  label?: string;
}

/** One rule block: what a stat does for one event. */
export interface EventRule {
  role?: string;
  variables?: Record<string, unknown>;
  notification?: Record<string, unknown>;
  increment?: unknown;
  decrement?: unknown;
  absolute?: unknown;
  [key: string]: unknown;
}

/** `GET /api/servers/{ref}/rule-reference`: everything a rule on this server may name. */
export interface RuleReference {
  operations: string[];
  stat_types: string[];
  info_types: string[];
  functions: string[];
  color_tags: string[];
  trusted_prefixes: string[];
  reserved_names: string[];
  context: { name: string; description: string }[];
  change_variables: { name: string; description: string }[];
  events: {
    event_name: string;
    display_name: string;
    builtin: boolean;
    is_active: boolean;
    overridden: boolean;
    roles: Record<string, string>;
    player_roles: string[];
    fields: Record<string, { type?: string; required?: boolean; default?: unknown }>;
  }[];
  entity_types: {
    code: string;
    display_name: string;
    is_player: boolean;
    stats: { stat_key: string; display_name: string; type: string; is_derived: boolean }[];
    infos: { info_key: string; display_name: string; type: string }[];
  }[];
  config_keys: string[];
  notification_recipients: Record<string, string>;
}

/** `POST /api/servers/{ref}/rule-check`: the real validator's answer, without saving anything. */
export interface RuleCheck {
  valid: boolean;
  error?: string;
  events?: string[];
  /** Events the rule names that this server does not have — a warning, not an error. */
  unknown_events?: string[];
  is_derived?: boolean;
}

/**
 * `GET /api/health` — public, and the only thing the footer needs.
 *
 * `version` is the daemon's own version (`pulsestats.__version__`) and `repository` is where that source lives,
 * so a fork changes one Python line and the footer follows. The rest is the liveness a monitor reads.
 */
export interface UpdateStatus {
  current: string;
  repository: string;
  latest: { version: string; tag: string; url: string; notes: string; published_at: string | null } | null;
  update_available: boolean;
  can_install: boolean;
  error: string | null;
  running_release: string | null;
}

export interface Health {
  status: string;
  version: string;
  repository: string;
  protocol: number;
  servers: number;
  servers_online: number;
  players_online: number;
  authenticated: boolean;
}

/** What reads a formula (the Formulas page): a stat's or an info's rule on one event, an event's listeners, a formula. */
export interface FormulaReader {
  kind: "stat" | "info" | "listener" | "formula";
  entity_type?: string;
  key?: string;
  name?: string;
  event?: string | null;
}

/** A config key that is a formula: the value the rules score with, its name, its category and what reads it. */
export interface FormulaItem {
  key: string;
  display_name: string;
  category: string;
  description: string | null;
  /** A number, an expression, or if / elif / else branches ([{"if": ..., "then": ...}, ..., {"else": ...}]). */
  value: string | number | boolean | Array<Record<string, unknown>>;
  /** Worked out on each event (an expression or branches); a number or a boolean is the value itself. */
  is_expression: boolean;
  /** Its value is if / elif / else branches. */
  is_branches: boolean;
  /** "formula", or "notification" for a chat message of the Notifications page. */
  kind?: "formula" | "notification";
  /** This server's own value, null when it reads the pack's (or nothing of its own). */
  own: unknown;
  /** The pack's value of a pack formula. */
  pack: unknown;
  is_pack: boolean;
  /** A pack formula this server changed: Reset takes the pack's value back. */
  modified: boolean;
  used_by: FormulaReader[];
  /** A config group that is on sets it now; `base` is what it goes back to. */
  group?: string;
  base?: unknown;
}

export interface FormulaListing {
  items: FormulaItem[];
  categories: string[];
}
