"""
api/web/schemas.py

The request bodies of the panel (pydantic). Responses are plain dicts built by api/web/serializers.py: the daemon
decides their shape, and a model per response would only duplicate it.

`None` means "do not change this field" in every `*Update` model, so a PATCH-style request can send one key.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from pulsestats.api.web.dependencies import NAIVE_UTC
from pulsestats.utils.webhooks import check_webhook_url


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")      # a typo in a field name is an error, not a silently ignored key


# ---- auth -------------------------------------------------------------------------------------------
class LoginBody(Body):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = True


class PasswordChangeBody(Body):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)
    logout_other_sessions: bool = True


# ---- import from HLstats ----------------------------------------------------------------------------
class HLstatsConnectionBody(Body):
    """Where the HLstats database is. Used for this request only: nothing of it is stored."""
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(3306, ge=1, le=65535)
    user: str = Field(min_length=1, max_length=128)
    password: str = Field("", max_length=256)
    database: str = Field(min_length=1, max_length=64)
    prefix: str = Field("hlstats", min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")


class HLstatsImportBody(HLstatsConnectionBody):
    hlstats_server_id: int = Field(ge=1, description="hlstats_Servers.serverId of the server being moved")
    server: str | int = Field(description="The PulseStats server to import into: its id or short name")
    existing: str = Field("skip", pattern="^(skip|add|replace)$")
    player_scope: str = Field("game", pattern="^(game|server)$")
    with_ips: bool = False
    with_events: bool = True
    dry_run: bool = False


# ---- badge ladders ---------------------------------------------------------------------------------
class BadgeStepBody(Body):
    target_name: str | None = Field(None, max_length=128, description="The badge there is; none for a new one")
    name: str = Field(min_length=1, max_length=64)
    needed: float = Field(ge=0, le=1e15, allow_inf_nan=False, description="How much of the stat it takes (a time: seconds)")
    image: str | None = Field(None, max_length=256)


class BadgeLadderBody(Body):
    name: str = Field(min_length=1, max_length=64, description="Kill badges")
    stat: str = Field(min_length=1, max_length=64, description="The player stat it climbs")
    announce: bool = Field(True, description="Tell everybody in chat when a player earns one")
    badges: list[BadgeStepBody] = Field(min_length=1, max_length=40)


# ---- users and roles --------------------------------------------------------------------------------
class UserCreateBody(Body):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=8, max_length=256)
    role: str | int = Field(description="Role name or id")
    display_name: str = Field("", max_length=128)
    email: str | None = Field(None, max_length=190)
    steam_id: str | None = Field(None, max_length=32)
    is_active: bool = True


class UserUpdateBody(Body):
    username: str | None = Field(None, min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str | None = Field(None, min_length=8, max_length=256)
    role: str | int | None = None
    display_name: str | None = Field(None, max_length=128)
    email: str | None = Field(None, max_length=190)
    steam_id: str | None = Field(None, max_length=32)
    is_active: bool | None = None


class RoleCreateBody(Body):
    name: str = Field(min_length=2, max_length=64)
    description: str | None = Field(None, max_length=256)
    permissions: list[str] = Field(default_factory=list)


class RoleUpdateBody(Body):
    name: str | None = Field(None, min_length=2, max_length=64)
    description: str | None = Field(None, max_length=256)
    permissions: list[str] | None = None


# ---- games and servers ------------------------------------------------------------------------------
class GameCreateBody(Body):
    name: str = Field(min_length=1, max_length=64)
    short_name: str = Field(min_length=1, max_length=16, pattern=r"^[A-Za-z0-9_]+$")
    hidden: bool = False
    # paths or URLs the website renders; the daemon only stores them
    image: str | None = Field(None, max_length=128, description="The large artwork")
    thumbnail: str | None = Field(None, max_length=128, description="The small logo")


class GameUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=64)
    short_name: str | None = Field(None, min_length=1, max_length=16, pattern=r"^[A-Za-z0-9_]+$")
    hidden: bool | None = None
    image: str | None = Field(None, max_length=128)
    thumbnail: str | None = Field(None, max_length=128)


class ServerCreateBody(Body):
    game: str | int = Field(description="Game short_name or id")
    name: str | None = Field(None, min_length=1, max_length=128,
                             description="Its fixed name. Not needed with name_from_hostname: the short name stands in "
                                         "until the game server connects")
    name_from_hostname: bool = Field(False, description="Take the name from the game server's hostname, and follow it")
    short_name: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ip: str = Field(min_length=1, max_length=45)
    port: int = Field(ge=1, le=65535)
    hidden: bool = False
    disabled: bool = False
    main_player_stat: str | None = Field(None, max_length=64)
    image: str | None = Field(None, max_length=128, description="The server's banner")
    thumbnail: str | None = Field(None, max_length=128, description="The server's small icon")
    pack: str | None = Field(None, min_length=1, max_length=128,
                             description="A game pack to load into the new server (a file name from games/, e.g. "
                                         "tf2.json): what Load a pack does, at creation (#489). Needs definitions.manage")


class ServerUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=128,
                             description="A fixed name; ignored while the name follows the hostname")
    name_from_hostname: bool | None = None
    short_name: str | None = Field(None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ip: str | None = Field(None, min_length=1, max_length=45)
    port: int | None = Field(None, ge=1, le=65535)
    hidden: bool | None = None
    disabled: bool | None = None
    main_player_stat: str | None = Field(None, max_length=64)
    image: str | None = Field(None, max_length=128)
    thumbnail: str | None = Field(None, max_length=128)


# ---- settings and server config ---------------------------------------------------------------------
class SettingsUpdateBody(Body):
    values: dict[str, Any] = Field(description="Dotted setting key -> new value, e.g. {\"PulseStats.port\": 27132}")


class SettingCreateBody(Body):
    """
    A row for a setting that has none yet: a known key the daemon has not seeded (it was added in a newer
    version), or a new `ServerConfig_Default.*` knob a rule reads as `config.<name>`.
    """
    key: str = Field(min_length=1, max_length=128, description="Dotted key, e.g. ServerConfig_Default.boss_points")
    value: Any = Field(description="Its value, with the type it is to keep (a number, a boolean, a list…)")
    description: str | None = Field(None, max_length=255, description="What it is for, shown in the panel")


class PeriodTypeBody(Body):
    """
    A period type: a window of time this server counts in. Which events open and close it is data, which is
    what lets the daemon have a "map" period without knowing what a map is.

    A type is either **event-driven** (`open_event` / `close_event`, and `scope_role` names the role of the
    open event whose entity the period is about - the map that was played) or a **fixed window**
    (`interval_days`: 1 is a day, 7 a week). One of the two is required, because a type that is neither never
    opens and would sit in the list doing nothing.

    `level` is the nesting: higher is wider (round 5 < map 10 < event 20 < day 30 < week 40), and a period opens inside
    the open period of the nearest higher level. No level means not nested.

    `requires_kind` **stacks** it on another kind: it opens periods only while a period of that kind is open,
    and closing that one closes them (a `round` that is only counted during an `event`). That is a different
    question from the nesting: `level` says which period a period is inside, this says whether it runs at all.
    """
    kind: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z][A-Za-z0-9_]*$",
                      description="Its key, the one awards point at ('map', 'day')")
    display_name: str = Field(min_length=1, max_length=128)
    open_event: str | None = Field(None, max_length=64, description="The event that opens it ('map_start')")
    close_event: str | None = Field(None, max_length=64, description="The event that closes it ('map_end')")
    scope_role: str | None = Field(None, max_length=64,
                                   description="Role of the open event whose entity the period is about ('map')")
    interval_days: int | None = Field(None, ge=1, le=366, description="A fixed window instead: 1 = a day, 7 = a week")
    level: int | None = Field(None, ge=0, le=1000, description="Nesting; higher is wider. None = not nested")
    requires_kind: str | None = Field(None, max_length=32, pattern=r"^[A-Za-z][A-Za-z0-9_]*$",
                                      description="Only run while a period of that kind is open ('event')")
    is_active: bool = True

    @model_validator(mode="after")
    def _opens_somehow(self) -> "PeriodTypeBody":
        if self.interval_days is None and not (self.open_event and self.close_event):
            raise ValueError("a period type needs either open_event and close_event, or interval_days")
        if self.interval_days is not None and (self.open_event or self.close_event):
            raise ValueError("a fixed window (interval_days) is not opened by events: send one or the other")
        if self.scope_role and not self.open_event:
            raise ValueError("scope_role names a role of open_event, so it needs one")
        if self.requires_kind == self.kind:
            raise ValueError("a period type cannot require itself")
        return self


class AwardDefinitionBody(Body):
    """
    An award: what a closing period ranks its entities by, and how many of them it names.

    The value is an expression over the period's own counters - what each entity GAINED while the period was
    open, by stat key (`kills + headshots`). `value_config` is the full form, the same if/elif/else shape a
    stat rule takes, with `variables` evaluated in order before it; `value_expression` is the short form and
    means `{"value": <that>}`. Exactly one of the two.

    `scope_target` is how a map gets its own awards: "" applies to every period of the kind, and a target name
    replaces the award of the same key for that scope alone.
    """
    period_kind: str = Field(min_length=1, max_length=32, description="The period type whose closing gives it")
    award_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    display_name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=256)
    entity_type: str = Field(min_length=1, max_length=64, description="What it ranks: 'player', 'map', 'weapon'…")
    value_expression: str | None = Field(None, max_length=512, description="The short form of value_config")
    value_config: dict[str, Any] | None = Field(None, description='{"value": …, "variables": {…}}')
    image: str | None = Field(None, max_length=256, description="A path or a URL the website draws")
    sort_order: str = Field("desc", pattern="^(asc|desc)$", description="desc = the highest value wins")
    min_value: float = Field(1, description="Needs at least this value to be awarded at all")
    top_n: int = Field(1, ge=1, le=64, description="How many ranks it names")
    scope_target: str = Field("", max_length=128, description="'' = every period of the kind; a target name = only there")
    is_active: bool = True

    @model_validator(mode="after")
    def _one_value(self) -> "AwardDefinitionBody":
        if (self.value_expression is None) == (self.value_config is None):
            raise ValueError("send exactly one of value_expression and value_config")
        return self


class AwardPresentationBody(Body):
    """
    How an award *looks*: its picture, its name, its description.

    Not what it ranks. That is an expression the period manager compiles against the stat definitions, and a
    PATCH that changed it would have to re-resolve it and report which stats it can no longer read - a real
    editor rather than a column write. A pack still owns the ranking; this is the panel being able to put a
    trophy beside it. `scope_target` picks the per-map variant of an award ("" is the global one).
    """
    image: str | None = Field(None, max_length=256, description="A path or a URL; empty clears it")
    display_name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=256)
    scope_target: str = Field("", max_length=128,
                              description="The scope this award variant belongs to ('' = the global one)")


# The panel's themes (#217), by the id the panel puts in `data-theme`. The panel has the same list with their
# names (web/src/site/themes.ts) and one block of CSS variables per theme (web/src/styles.css); this copy is
# what an operator's choice is checked against, so a typo cannot leave every visitor on a theme that does not
# exist. tests/test_panel_styles.py fails when the three disagree. "system" is not a theme: it is "Dark or
# Light, whichever the visitor's device prefers".
WEBSITE_THEMES: tuple[str, ...] = ("pulse", "aurora", "dark", "light", "nebula", "sandstone", "armory", "horizon")
SYSTEM_THEME = "system"


class WebsiteSettingsBody(Body):
    """What `PUT /api/website` takes. Every field is optional: one sent is one changed."""
    title: str | None = Field(None, max_length=64)
    tagline: str | None = Field(None, max_length=160)
    logo: str | None = Field(None, max_length=256, description="A path or a URL; empty uses the PulseStats logo")
    icon: str | None = Field(None, max_length=256, description="The browser tab icon; empty uses the built-in one")
    # the pattern is only the shape of an id: whether it is a theme (built in, or imported on the Website page,
    # #229) is checked by the route, which knows the imported ones
    theme: str | None = Field(None, pattern=r"^[a-z][a-z0-9-]{0,47}$",
                              description="system, one of the panel's themes, or an imported one (custom-...)")
    theme_forced: bool | None = Field(None, description="Every visitor gets `theme`; their own choice is ignored")
    accent: str | None = Field(None, max_length=32, description="A hex colour (#4c8dff); empty keeps the built-in one")
    message: str | None = Field(None, max_length=1000, description="A notice on the dashboard; empty for none")
    message_tone: str | None = Field(None, pattern="^(info|warn|danger)$")
    show_games: bool | None = None
    show_charts: bool | None = None
    fold_game_servers: bool | None = Field(None, description="The games page: each game's servers behind Show servers")
    activity_days: int | None = Field(None, ge=1, le=365,
                                      description="The players' Activity bar: the days it counts the ones they played of")
    activity_grace_days: int | None = Field(None, ge=0, le=365,
                                            description="The Activity bar stays full this many days after they were here")
    activity_decay_per_day: int | None = Field(None, ge=0, le=100,
                                               description="What the Activity bar loses, in percent, every day after that")
    page_sections: dict[str, list[dict[str, str]]] | None = Field(
        None, description='The sections of the dashboard and a server page, in order: {"dashboard": [{"id": '
                          '"servers", "mode": "shown" | "folded" | "hidden"}, ...], "server": [...]}. {} is the default')


class CustomThemeBody(Body):
    """
    A theme imported on the Website page (#229): its name, the built-in theme it starts from, and the CSS. What
    the CSS may say is checked by api/web/themes.py, which answers with the line of the first problem.
    """
    label: str = Field(min_length=1, max_length=40)
    base: str = Field("dark", pattern=f"^({'|'.join(WEBSITE_THEMES)})$",
                      description="The built-in theme every variable the CSS does not set comes from")
    description: str = Field("", max_length=160)
    css: str = Field(min_length=1, max_length=64 * 1024)


class CustomThemePreviewBody(Body):
    css: str = Field(min_length=1, max_length=64 * 1024)


class ServerConfigUpdateBody(Body):
    values: dict[str, Any] = Field(default_factory=dict,
                                   description="Config key -> value; a null value removes the override")
    descriptions: dict[str, str | None] = Field(
        default_factory=dict,
        description="Config key -> what it is for (at most 255 characters; empty or null clears it). Only a key "
                    "this server has its own value for, set before or in the same request")


# ---- the schema editor (entity types, stat/info definitions, event types) ---------------------------
# These bodies are deliberately thin: `value_config` and `event_data` are handed to the daemon's own validators
# (EntityStatDefinition._compile, ValueResolver.resolve, Event.FIELDS), which are the only definition of what a
# rule may say. Duplicating that here as pydantic models would be a second, lagging source of truth - and the
# panel's rule builder composes exactly the object its JSON editor shows.
IDENTIFIER = r"^[A-Za-z0-9_]+$"


class EntityTypeCreateBody(Body):
    code: str = Field(min_length=1, max_length=64, pattern=IDENTIFIER)
    display_name: str = Field(min_length=1, max_length=128)
    # The flags of EntityType.data, named: a panel user should not have to know they are JSON keys.
    auto_create: bool = Field(False, description="Unknown target names seen in events create an entity")
    keep_in_memory: bool = Field(True, description="False for write-once types (chat messages): not cached")
    hidden: bool = Field(False, description="Only visible to a viewer with 'hidden.view'")
    restricted: bool = Field(False, description="Staff only: visible to a viewer with 'entities.view_restricted' "
                                                "(or 'hidden.view')")
    image: str | None = Field(None, max_length=256, description="Default image of the type's entities")
    type_image: str | None = Field(None, max_length=256,
                                   description="The TYPE's own icon, separate from its entities' default")
    main_stat: str | None = Field(None, max_length=64,
                                  description="Stat this type is ranked by by default ('' clears it)")
    image_fit: str | None = Field(None, max_length=16, description="How its entities' pictures sit in their box: contain (letterboxed) or cover (filled and cropped, for screenshots)")
    subtype: dict[str, Any] | None = Field(None, description='What the type is a part of (#319): {"of": "<type>", '
                                                      '"rule": "infos.<key> == entity.target_name"}; null clears it')
    data: dict[str, Any] | None = Field(None, description="The raw `data` object; the fields above win over it")


class EntityTypeUpdateBody(Body):
    display_name: str | None = Field(None, min_length=1, max_length=128)
    ranking_columns: list[str] | None = Field(
        None, max_length=24, description='The columns of its ranking tables, in order: stat keys, "info:<key>", and for '
                                         'players "@playtime" / "@activity" / "@last_seen". [] goes back to the defaults')
    ranking_bars: dict[str, dict[str, Any]] | None = Field(
        None, description='Bars in its ranking tables, by column ("kills", "@activity", "member_avg:skill"): '
                          '{"mode": "ratio", "max": <operand>, "min"?: <operand>} (value / max * 100), '
                          '{"mode": "active_playtime", "target": <seconds operand>, "days"?: 14} or '
                          '{"mode": "formula", "value": <percent operand>}, plus "show_value", "high" and "low". '
                          'An operand is anything a value_config takes. {} is none, null back to the pack\'s')
    overview_tiles: list[str] | None = Field(
        None, max_length=16, description='The tiles at the top of the page of one of its entities, in order (#545): stat '
                                         'keys (a group\'s are its members\', added up), "info:<key>" and the page\'s own '
                                         '("@playtime"). [] goes back to the defaults: the pack\'s order, else the built-in ones')
    auto_create: bool | None = None
    keep_in_memory: bool | None = None
    hidden: bool | None = None
    restricted: bool | None = Field(None, description="Staff only: visible to a viewer with 'entities.view_restricted' "
                                                      "(or 'hidden.view')")
    image: str | None = Field(None, max_length=256)
    type_image: str | None = Field(None, max_length=256,
                                   description="The TYPE's own icon, separate from its entities' default")
    main_stat: str | None = Field(None, max_length=64,
                                  description="Stat this type is ranked by by default ('' clears it)")
    image_fit: str | None = Field(None, max_length=16, description="How its entities' pictures sit in their box: contain (letterboxed) or cover (filled and cropped, for screenshots)")
    subtype: dict[str, Any] | None = Field(None, description='What the type is a part of (#319): {"of": "<type>", '
                                                      '"rule": "infos.<key> == entity.target_name"}; null clears it')
    links: list[dict[str, Any]] | None = Field(
        None, max_length=32, description='The rankings every one of its entities shows on its page ("Most P90 kills", '
                                         'data.links): [] for none, null back to the pack\'s')
    favourites: dict[str, dict[str, Any]] | None = Field(
        None, description='What a profile of this type prefers (data.favourites), in the order it draws them: '
                          '{"<name>": {"group": ...} or {"breakdown": ...}}. {} or null declares none')
    group_ranking: dict[str, Any] | None = Field(
        None, description='A group of other entities (a country, a clan): how it is ranked by its members - '
                          '{"stat": "<member stat>" | "@players" | "info:<key>" | null, "how": "average" | "total"}. '
                          "{} or null goes back to the default: the pack's, else the average of the members' main stat")
    opponents: dict[str, Any] | None = Field(
        None, description='The player type only: its profiles\' Opponents tab - {"show": false} hides it, '
                          '{"stats": ["kills", "deaths"]} lists those stats in that order. {} or null goes back to '
                          "the default: shown, with every stat the pack's rules give a counterpart")
    data: dict[str, Any] | None = None


class StatDefinitionBody(Body):
    """
    A stat definition. `value_config` is the whole rule object -
    `{"type": "int", "initial": 0, "events": {...}, "min": ..., "max": ..., "formula": ...}` - and is replaced as
    a whole: a PUT with one event removed really removes it (a merge patch could not).
    """
    stat_key: str = Field(min_length=1, max_length=64, pattern=IDENTIFIER)
    display_name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=256)
    value_config: dict[str, Any]
    is_main: bool = False
    is_leaderboard: bool = False
    is_hidden: bool = False


class InfoDefinitionBody(Body):
    """Same as StatDefinitionBody for an info; `value_config.type` may also be `entity_<entity_type_code>`."""
    info_key: str = Field(min_length=1, max_length=64, pattern=IDENTIFIER)
    display_name: str = Field(min_length=1, max_length=128)
    description: str | None = Field(None, max_length=256)
    value_config: dict[str, Any]
    is_hidden: bool = False


class EventTypeBody(Body):
    """
    An event type: who takes part (`roles`) and the payload the game server sends (`event_data`). Replaced as a
    whole, like a stat's `value_config`.
    """
    event_name: str = Field(min_length=1, max_length=64, pattern=IDENTIFIER)
    event_displayname: str = Field(min_length=1, max_length=256)
    description: str | None = Field(None, max_length=255)
    event_entity_type: str | None = Field(None, max_length=64,
                                          description="The entity type the event is mainly about (informational)")
    roles: dict[str, str] = Field(default_factory=dict,
                                  description="{\"attacker\": \"player\", \"weapon\": \"weapon\"}")
    event_data: dict[str, Any] = Field(
        default_factory=dict,
        description="{\"headshot\": {\"type\": \"bool\", \"default\": false}}; empty accepts any scalar field")
    event_override_name: str | None = Field(None, max_length=64,
                                            description="This event replaces that one on this server")
    dont_save: bool = Field(False, description="Process it but keep no row in the event log (a chat line, a hit)")
    ignore_min_players: bool = Field(False, description="Its stats count however empty the server is (a boss fight)")
    is_active: bool = True
    listeners: list[dict[str, Any]] = Field(
        default_factory=list, max_length=16,
        description="What the event does on its own, without a stat (#497): [{enabled?, variables?, run?, "
                    "notification?}], see Event listeners in the docs")


# ---- entities ---------------------------------------------------------------------------------------
class EntityCreateBody(Body):
    """
    Add one entity by hand (a weapon, a map, a team...). Players are not created here: a player entity is created
    by the game server when someone connects, with their SteamID as the target name.
    """
    target_name: str = Field(min_length=1, max_length=128)
    display_name: str | None = Field(None, max_length=128)
    image: str | None = Field(None, max_length=256)
    data: dict[str, Any] | None = Field(None, description="The raw `data` object; the fields above win over it")
    stats: dict[str, Any] = Field(default_factory=dict, description="stat_key -> starting value")
    infos: dict[str, Any] = Field(default_factory=dict, description="info_key -> starting value")


class EntityValuesBody(Body):
    stats: dict[str, Any] = Field(default_factory=dict, description="stat_key -> new value")
    infos: dict[str, Any] = Field(default_factory=dict, description="info_key -> new value")
    display_name: str | None = Field(None, max_length=128, description="Its `data.display_name`")
    image: str | None = Field(None, max_length=256, description="Its `data.image`; an empty string removes it")
    links: list[dict[str, Any]] | None = Field(
        None, max_length=32, description='Its own rankings ("Most P90 kills", `data.links`), shown before its type\'s: '
                                         '[] for none of its own, null back to what a pack gives it')
    hidden_links: list[str] | None = Field(
        None, max_length=256, description="The keys of its type's rankings it does not show on its page ([] shows "
                                          "them all again)")
    reason: str | None = Field(None, max_length=256, description="Shows up in the audit log")


class PlayerPrivacyBody(Body):
    hide_rank: bool | None = None
    hide_profile: bool | None = None


# ---- pictures (#170) -------------------------------------------------------------------------------
class ImageUploadBody(Body):
    """
    A picture to store in `WebAPI.ImagesPath`. JSON rather than a multipart form - see routes/images.py for
    why - so `data` is base64, with or without the `data:image/png;base64,` prefix FileReader produces.
    """
    name: str = Field(min_length=1, max_length=160, description="The file name, e.g. ak47.png")
    data: str = Field(min_length=1, description="The file's bytes as base64, or a data: URL")


# ---- copying one server's settings onto another (#170) ---------------------------------------------
class ConfigCopyBody(Body):
    source: str = Field(min_length=1, max_length=64,
                        description="The server to copy from: its short name or its id")
    overwrite: bool = Field(False, description="Replace overrides this server already has")


# ---- applying a game pack to a server (#170) -------------------------------------------------------
class ApplyPackBody(Body):
    pack: str = Field(min_length=1, max_length=128, description="A file name from games/, e.g. css_ze.json")


# ---- the pack files (#293) ---------------------------------------------------------------------------
class PackCreateBody(Body):
    """A new file in games/: `content` as given (an upload), else a blank pack, or one that `extends` another."""
    name: str = Field(min_length=1, max_length=64, description="my_pack or my_pack.json")
    content: dict[str, Any] | None = None
    description: str | None = Field(None, max_length=1024, description="Its _comment")
    extends: str | None = Field(None, max_length=64, description="The pack it is built on (#291)")


class PackSaveBody(Body):
    content: dict[str, Any]


class PackCopyBody(Body):
    name: str = Field(min_length=1, max_length=64, description="The new file")
    mode: str = Field("copy", pattern="^(copy|extend)$",
                      description="copy: the same file; extend: a child that only says what it changes")


class PackGenerateBody(Body):
    """A pack made of what a server has. `name` saves it to games/; without one it is only answered."""
    name: str | None = Field(None, min_length=1, max_length=64)
    description: str | None = Field(None, max_length=1024)
    entity_types: list[str] | None = Field(None, description="Whose entities it carries; the declared-only types when null")
    overwrite: bool = Field(False, description="Replace a pack of that name instead of refusing")


# ---- schedules --------------------------------------------------------------------------------------
class ScheduleCreateBody(Body):
    name: str = Field(min_length=1, max_length=128)
    entity_type: str = Field(min_length=1, max_length=64)
    action: str = Field(pattern=r"^(delete_entities|reset_stats|reset_breakdowns)$")
    target_name: str | None = Field(None, max_length=128)
    stat_keys: list[str] | None = None
    older_than_days: int = Field(28, ge=0)
    interval_hours: int = Field(24, ge=1)
    is_active: bool = True

    @model_validator(mode="after")
    def _delete_needs_an_age(self) -> "ScheduleCreateBody":
        check_schedule(self.action, self.older_than_days)
        return self


class ScheduleActionBody(Body):
    """One schedule action run once, now, with no schedule (#252): what a schedule row would hold, minus its timing."""
    entity_type: str = Field(min_length=1, max_length=64)
    action: str = Field(pattern=r"^(delete_entities|reset_stats|reset_breakdowns)$")
    target_name: str | None = Field(None, max_length=128)
    stat_keys: list[str] | None = None
    older_than_days: int = Field(28, ge=0)

    @model_validator(mode="after")
    def _delete_needs_an_age(self) -> "ScheduleActionBody":
        check_schedule(self.action, self.older_than_days)
        return self


def check_schedule(action: str | None, older_than_days: int | None) -> None:
    """delete_entities with 0 days would delete every entity of the type (and, by cascade, all of its history)."""
    if action == "delete_entities" and (older_than_days or 0) < 1:
        raise ValueError("delete_entities needs older_than_days >= 1")


# Columns of pulsestats_schedules that are NOT NULL: a PATCH may omit them, not set them to null.
SCHEDULE_REQUIRED = ("name", "entity_type", "action", "older_than_days", "interval_hours", "is_active")


class ScheduleUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=128)
    entity_type: str | None = Field(None, min_length=1, max_length=64)
    action: str | None = Field(None, pattern=r"^(delete_entities|reset_stats|reset_breakdowns)$")
    target_name: str | None = Field(None, max_length=128)
    stat_keys: list[str] | None = None
    older_than_days: int | None = Field(None, ge=0)
    interval_hours: int | None = Field(None, ge=1)
    is_active: bool | None = None


# ---- config groups (server/ConfigGroups.py) ------------------------------------------------------------
ConfigValue = str | bool | int | float
GroupMoment = Annotated[datetime | None, NAIVE_UTC]
HHMM = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="A time of day, HH:MM (UTC)")


class ConfigGroupCreateBody(Body):
    """Config values that are only in force some of the time: a Christmas event, a weekend happy hour."""
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$",
                      description="Its handle, unique per server: `\"christmas\" in server.config_groups`")
    description: str | None = Field(None, max_length=255)
    config_values: dict[str, ConfigValue] = Field(min_length=1, description="What it sets while it is on")
    mode: str = Field("schedule", pattern=r"^(schedule|on|off)$")
    starts_at: GroupMoment = None
    ends_at: GroupMoment = None
    yearly: bool = Field(False, description="Only the month, day and time of starts_at / ends_at count")
    weekdays: list[int] | None = Field(None, description="Only on these days, Monday = 0")
    daily_from: str | None = HHMM
    daily_until: str | None = HHMM
    priority: int = Field(0, ge=-1000, le=1000, description="The higher wins a key two groups that are on set")


# Columns of pulsestats_config_groups that are NOT NULL: a PATCH may omit them, not set them to null.
CONFIG_GROUP_REQUIRED = ("name", "config_values", "mode", "yearly", "priority")


class ConfigGroupUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    description: str | None = Field(None, max_length=255)
    config_values: dict[str, ConfigValue] | None = Field(None, min_length=1)
    mode: str | None = Field(None, pattern=r"^(schedule|on|off)$")
    starts_at: GroupMoment = None
    ends_at: GroupMoment = None
    yearly: bool | None = None
    weekdays: list[int] | None = None
    daily_from: str | None = HHMM
    daily_until: str | None = HHMM
    priority: int | None = Field(None, ge=-1000, le=1000)


# ---- countdowns (#232) ------------------------------------------------------------------------------
# A countdown reads a deadline that already exists somewhere else, so `source` decides which other field has to
# be filled in. The check is here rather than in the route because it is the same check for a POST and a PATCH:
# a `schedule` countdown with no schedule_id has nothing to count down to, and a row like that must not exist.
Moment = Annotated[datetime | None, NAIVE_UTC]


def check_countdown(source: str | None, schedule_id: int | None, period_kind: str | None,
                    ends_at: datetime | None) -> None:
    if source == "schedule" and schedule_id is None:
        raise ValueError("a 'schedule' countdown needs schedule_id: the schedule whose next run it counts down to")
    if source == "period" and not period_kind:
        raise ValueError("a 'period' countdown needs period_kind: the period type whose end it counts down to")
    if source == "manual" and ends_at is None:
        raise ValueError("a 'manual' countdown needs ends_at: the moment it counts down to")


class CountdownCreateBody(Body):
    name: str = Field(min_length=1, max_length=128, description="The operator's handle for it, unique per server")
    title: str = Field(min_length=1, max_length=128, description="What a reader sees")
    description: str | None = Field(None, max_length=512)
    source: str = Field("manual", pattern=r"^(manual|schedule|period)$")
    schedule_id: int | None = Field(None, ge=1, description="source=schedule: whose next run it counts down to")
    period_kind: str | None = Field(None, max_length=32, description="source=period: whose end it counts down to")
    ends_at: Moment = Field(None, description="source=manual: the moment itself")
    repeat_hours: int | None = Field(None, ge=1, description="source=manual: roll forward instead of expiring")
    entity_type: str | None = Field(None, max_length=64, description="What it is about, when it is about something")
    target_name: str | None = Field(None, max_length=128)
    show_on_overview: bool = True
    is_active: bool = True

    @model_validator(mode="after")
    def _a_source_needs_its_target(self) -> "CountdownCreateBody":
        check_countdown(self.source, self.schedule_id, self.period_kind, self.ends_at)
        if bool(self.entity_type) != bool(self.target_name):
            raise ValueError("entity_type and target_name name one entity together: give both or neither")
        return self


# ---- webhooks: a closed period's awards posted to Discord (utils/webhooks.py) --------------------------
# The URL is checked here, for a POST and for a PATCH alike: https, a public host (#418). `period_kinds` is a list;
# empty (or null) is every kind, which the panel offers as "every period".
def _webhook_url(value: str | None) -> str | None:
    return None if value is None else check_webhook_url(value)


class WebhookCreateBody(Body):
    name: str = Field(min_length=1, max_length=64, description="The operator's handle for it, unique per server")
    url: str = Field(min_length=1, max_length=512, description="https only, to a public host. Never answered back")
    format: str = Field("discord", pattern=r"^(discord|json)$")
    period_kinds: list[Annotated[str, Field(min_length=1, max_length=32)]] | None = Field(
        None, max_length=32, description="The kinds it announces; empty or null for every kind")
    is_active: bool = True

    @model_validator(mode="after")
    def _a_public_https_url(self) -> "WebhookCreateBody":
        self.url = _webhook_url(self.url) or ""
        return self


class WebhookUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=64)
    url: str | None = Field(None, min_length=1, max_length=512, description="Leave out to keep the stored one")
    format: str | None = Field(None, pattern=r"^(discord|json)$")
    period_kinds: list[Annotated[str, Field(min_length=1, max_length=32)]] | None = Field(None, max_length=32)
    is_active: bool | None = None

    @model_validator(mode="after")
    def _a_public_https_url(self) -> "WebhookUpdateBody":
        if self.url is not None:                   # assigning marks a field as sent: a PATCH without one keeps it
            self.url = _webhook_url(self.url)
        return self


class StatPauseBody(Body):
    """
    A stat pause: no stat counts while a period of `period_kind` is open that is about `scope_target` (when given)
    and starts in the dates (when given; a day or a week is in them when it overlaps them).
    """
    name: str = Field(min_length=1, max_length=64, description="Yours, to tell them apart")
    period_kind: str = Field(min_length=1, max_length=32, description="A period type of the server ('map', 'day')")
    scope_target: str | None = Field(None, max_length=255,
                                     description="Only the periods about this entity ('ze_mako_reactor'); empty: any")
    from_date: date | None = Field(None, description="Only the periods from this day (UTC)")
    to_date: date | None = Field(None, description="...until this day, included")
    is_active: bool = True
    condition: str | None = Field(None, max_length=2000,
                                  description="Only the events this expression is true for ('event.name == \"x\"'); "
                                              "empty: every event of the periods")

    @model_validator(mode="after")
    def _dates_in_order(self) -> "StatPauseBody":
        self.name = self.name.strip()
        self.condition = (self.condition or "").strip() or None
        if not self.name:
            raise ValueError("a stat pause needs a name")
        self.scope_target = (self.scope_target or "").strip() or None
        if self.from_date and self.to_date and self.to_date < self.from_date:
            raise ValueError("to_date is before from_date")
        return self


# Columns of pulsestats_countdowns that are NOT NULL: a PATCH may omit them, not set them to null.
COUNTDOWN_REQUIRED = ("name", "title", "source", "show_on_overview", "is_active")


class CountdownUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=128)
    title: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=512)
    source: str | None = Field(None, pattern=r"^(manual|schedule|period)$")
    schedule_id: int | None = Field(None, ge=1)
    period_kind: str | None = Field(None, max_length=32)
    ends_at: Moment = None
    repeat_hours: int | None = Field(None, ge=1)
    entity_type: str | None = Field(None, max_length=64)
    target_name: str | None = Field(None, max_length=128)
    show_on_overview: bool | None = None
    is_active: bool | None = None
