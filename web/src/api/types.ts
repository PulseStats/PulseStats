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
  is_online: boolean;
  players_online: number;
  max_players: number;
  main_player_stat: string | null;
  current_map: string | null;
  /** A path or a URL the panel renders: `image` is the banner, `thumbnail` the small icon. */
  image: string | null;
  thumbnail: string | null;
}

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
  type: "int" | "float" | "string" | "bool";
  initial: unknown;
  is_main: boolean;
  is_leaderboard: boolean;
  is_hidden: boolean;
  is_derived: boolean;
  formula: string | null;
  /** The whole rule. What the editor edits and a PUT sends back. */
  value_config: ValueConfig;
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
  value_config: ValueConfig;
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
  /** The default image of this type's entities (an entity's own `image` wins). */
  image: string | null;
  is_player: boolean;
  stats_count: number;
  infos_count: number;
  cached_entities: number;
  entities_count: number | null;
  main_stat: string | null;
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
    is_active: boolean;
    roles: Record<string, string>;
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
  is_open: boolean;
}

export interface ServerDetail extends ServerSummary {
  last_seq: number;
  buffered_events: number;
  cached_entities: number;
  entity_types: EntityTypeSummary[];
  open_periods: OpenPeriod[];
  period_types: { kind: string; display_name: string; is_open: boolean; is_active: boolean; level: number | null }[];
  event_types: EventType[];
  totals: Record<string, number>;
}

export interface StatValue {
  stat_key: string;
  display_name: string;
  type: string;
  value: unknown;
  is_leaderboard: boolean;
  is_main: boolean;
  is_derived: boolean;
  updated_at: string | null;
}

export interface EntityDetail {
  id: number;
  type: string;
  type_display_name: string;
  target_name: string;
  name: string;
  /** Its own `data.image`, or the one its type sets for all of them. */
  image: string | null;
  data: Record<string, unknown>;
  cached: boolean;
  online: boolean;
  stats: StatValue[];
  infos: { info_key: string; display_name: string; type: string; value: unknown }[];
  rank?: { stat_key: string; display_name: string; position: number | null; value: unknown };
  profile?: PlayerProfile;
  playtime?: Record<string, number>;
  names?: { changed_value: string; times_used: number; last_seen: string }[];
  ips?: { changed_value: string; times_used: number; last_seen: string }[];
  sessions?: { connected_at: string; disconnected_at: string | null; state: string; seconds: Record<string, number> }[];
  awards?: Award[];
  awards_total?: number;
  server?: { id: number; short_name: string; name: string };
}

export interface PlayerProfile {
  target_name: string;
  name: string;
  first_joined: string | null;
  last_seen: string | null;
  hide_rank: boolean;
  hide_profile: boolean;
  ip: string | null;
}

export interface PlayerRow {
  id: number;
  target_name: string;
  name: string;
  first_joined: string | null;
  last_seen: string | null;
  hide_rank: boolean;
  hide_profile: boolean;
  sessions_count: number;
  is_online: boolean;
  ip?: string;
}

export interface OnlinePlayer {
  target_name: string;
  name: string;
  state: string;
  seconds?: Record<string, number>;
  connected_at?: string;
  is_bot?: boolean;
  ip?: string;
}

export interface LeaderboardRow {
  rank: number;
  target_name: string;
  name: string;
  value: unknown;
  last_seen: string | null;
  online: boolean;
}

export interface EntityRow {
  id: number;
  target_name: string;
  name: string;
  image: string | null;
  data: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
  last_seen: string | null;
  cached: boolean;
  value?: unknown;
}

export interface Period {
  id: number;
  kind: string;
  display_name: string;
  scope_target_name: string | null;
  started_at: string;
  ended_at: string | null;
  is_open: boolean;
  duration_seconds: number | null;
  players_count: number;
  awards_count: number;
  aborted: boolean;
}

export interface PeriodDetail extends Period {
  counters: {
    entity_id: number;
    entity_type: string | null;
    target_name: string | null;
    name: string | null;
    stat_key: string | null;
    value: number;
  }[];
  awards: Award[];
  pending_awards?: {
    award_key: string;
    display_name?: string;
    entity_type?: string | null;
    rank: number;
    value: number;
    target_name: string | null;
    name?: string | null;
  }[];
}

export interface Award {
  award_key: string;
  display_name: string;
  rank: number;
  value: number;
  target_name: string | null;
  name: string | null;
  period_id: number | null;
  period_kind: string | null;
  period_ended_at: string | null;
  period_scope_target_name: string | null;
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

export interface Schedule {
  id: number;
  name: string;
  entity_type: string;
  action: "delete_entities" | "reset_stats";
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

export interface ConfigRow {
  key: string;
  value: unknown;
  source: "override" | "default" | "plugin";
  override: unknown;
  default: unknown;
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

export interface Overview {
  games: Game[];
  servers: ServerSummary[];
  totals: Record<string, number>;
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
  [key: string]: unknown;
}

/** One `if` / `elif` / `else` branch of an operation. Exactly one of the three keys is set. */
export interface ConditionRow {
  if?: string | boolean;
  elif?: string | boolean;
  elseif?: string | boolean;
  else?: unknown;
  then?: unknown;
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

/** `GET /api/servers/{ref}/schema`: the whole schema, in the shape of a game pack file. */
export interface SchemaExport {
  server: { short_name: string; name: string; game: string };
  entity_types: {
    code: string;
    display_name: string;
    data: Record<string, unknown>;
    stats: Record<string, unknown>[];
    infos: Record<string, unknown>[];
  }[];
  event_types: Record<string, unknown>[];
}
