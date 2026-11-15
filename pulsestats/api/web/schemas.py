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
    image: str | None = Field(None, max_length=128)


class GameUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=64)
    short_name: str | None = Field(None, min_length=1, max_length=16, pattern=r"^[A-Za-z0-9_]+$")
    hidden: bool | None = None
    image: str | None = Field(None, max_length=128)


class ServerCreateBody(Body):
    game: str | int = Field(description="Game short_name or id")
    name: str = Field(min_length=1, max_length=128)
    short_name: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ip: str = Field(min_length=1, max_length=45)
    port: int = Field(ge=1, le=65535)
    hidden: bool = False
    disabled: bool = False
    main_player_stat: str | None = Field(None, max_length=64)


class ServerUpdateBody(Body):
    name: str | None = Field(None, min_length=1, max_length=128)
    short_name: str | None = Field(None, min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    ip: str | None = Field(None, min_length=1, max_length=45)
    port: int | None = Field(None, ge=1, le=65535)
    hidden: bool | None = None
    disabled: bool | None = None
    main_player_stat: str | None = Field(None, max_length=64)


# ---- settings and server config ---------------------------------------------------------------------
class SettingsUpdateBody(Body):
    values: dict[str, Any] = Field(description="Dotted setting key -> new value, e.g. {\"PulseStats.port\": 27132}")


class ServerConfigUpdateBody(Body):
    values: dict[str, Any] = Field(default_factory=dict,
                                   description="Config key -> value; a null value removes the override")


# ---- entities ---------------------------------------------------------------------------------------
class EntityValuesBody(Body):
    stats: dict[str, Any] = Field(default_factory=dict, description="stat_key -> new value")
    infos: dict[str, Any] = Field(default_factory=dict, description="info_key -> new value")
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
