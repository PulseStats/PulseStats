"""
api/web/schemas.py

The request bodies of the panel (pydantic). Responses are plain dicts built by api/web/serializers.py: the daemon
decides their shape, and a model per response would only duplicate it.

`None` means "do not change this field" in every `*Update` model, so a PATCH-style request can send one key.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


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
    name: str = Field(min_length=1, max_length=128)
    short_name: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ip: str = Field(min_length=1, max_length=45)
    port: int = Field(ge=1, le=65535)
    hidden: bool = False
    disabled: bool = False
    main_player_stat: str | None = Field(None, max_length=64)
    image: str | None = Field(None, max_length=128, description="The server's banner")
    thumbnail: str | None = Field(None, max_length=128, description="The server's small icon")


class ServerUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=128)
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


class WebsiteSettingsBody(Body):
    """What `PUT /api/website` takes. Every field is optional: one sent is one changed."""
    title: str | None = Field(None, max_length=64)
    tagline: str | None = Field(None, max_length=160)
    logo: str | None = Field(None, max_length=256, description="A path or a URL; empty uses the title's letter")
    icon: str | None = Field(None, max_length=256, description="The browser tab icon; empty uses the built-in one")
    theme: str | None = Field(None, pattern="^(system|light|dark)$")
    accent: str | None = Field(None, max_length=32, description="A hex colour (#4c8dff); empty keeps the built-in one")
    message: str | None = Field(None, max_length=1000, description="A notice on the dashboard; empty for none")
    message_tone: str | None = Field(None, pattern="^(info|warn|danger)$")
    show_games: bool | None = None
    show_charts: bool | None = None


class ServerConfigUpdateBody(Body):
    values: dict[str, Any] = Field(default_factory=dict,
                                   description="Config key -> value; a null value removes the override")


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
    image: str | None = Field(None, max_length=256, description="Default image of the type's entities")
    main_stat: str | None = Field(None, max_length=64,
                                  description="Stat this type is ranked by by default ('' clears it)")
    data: dict[str, Any] | None = Field(None, description="The raw `data` object; the fields above win over it")


class EntityTypeUpdateBody(Body):
    display_name: str | None = Field(None, min_length=1, max_length=128)
    auto_create: bool | None = None
    keep_in_memory: bool | None = None
    hidden: bool | None = None
    image: str | None = Field(None, max_length=256)
    main_stat: str | None = Field(None, max_length=64,
                                  description="Stat this type is ranked by by default ('' clears it)")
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
    is_active: bool = True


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
    reason: str | None = Field(None, max_length=256, description="Shows up in the audit log")


class PlayerPrivacyBody(Body):
    hide_rank: bool | None = None
    hide_profile: bool | None = None


# ---- schedules --------------------------------------------------------------------------------------
class ScheduleCreateBody(Body):
    name: str = Field(min_length=1, max_length=128)
    entity_type: str = Field(min_length=1, max_length=64)
    action: str = Field(pattern=r"^(delete_entities|reset_stats)$")
    target_name: str | None = Field(None, max_length=128)
    stat_keys: list[str] | None = None
    older_than_days: int = Field(28, ge=0)
    interval_hours: int = Field(24, ge=1)
    is_active: bool = True

    @model_validator(mode="after")
    def _delete_needs_an_age(self) -> "ScheduleCreateBody":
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
    action: str | None = Field(None, pattern=r"^(delete_entities|reset_stats)$")
    target_name: str | None = Field(None, max_length=128)
    stat_keys: list[str] | None = None
    older_than_days: int | None = Field(None, ge=0)
    interval_hours: int | None = Field(None, ge=1)
    is_active: bool | None = None
