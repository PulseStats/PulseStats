"""
api/web/activity.py

The Activity tab of a server's page: its event log told as sentences - who joined, who killed whom, which map was
nominated - instead of the raw rows of routes/events.py.

What each event says is a config key, `activity.<group>.<event>`, so a pack words its own events and a server changes
or hides them (an empty one) on its Configuration page:

    "activity.kills.player_death": "{attacker} killed {victim} with {weapon}{' (headshot)' if event.headshot else ''} || {victim} died"

* `{attacker}`, a role of the event, is that entity, drawn as a link to its page;
* `{...}` anything else is an expression on `event` and the roles, as in a chat message;
* `||` separates versions: the first one whose roles all took part is used, and one that names the same entity twice (a
  suicide told as a kill) is passed over. None that fits: the event is not told.

The group is the filter it is under (kills, joins, maps...). The daemon's own events have a sentence here; an event of a
pack that says nothing about it is left out.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pulsestats.Constants import HIDDEN_PLAYER_NAME, SERVER_ENTITY_TYPE
from pulsestats.resolvers.Evaluator import EvaluationError, Evaluator

PREFIX = "activity."
DEFAULTS = {
    "activity.joins.player_connect": "{player} joined",
    "activity.joins.player_disconnect": "{player} left{concat(' after ', format_duration(event.session_time)) if event.session_time else ''}",
    "activity.joins.player_changename": "{player} was called {event.oldname}",
}
_TOKEN = re.compile(r"\{([^{}]+)\}")


def sentences(server: Any) -> dict[str, tuple[str, str]]:
    """event name -> (group, its sentence), of the events this server has: the config's, else the defaults."""
    own = {key: value for key, value in server.config.merged().items() if isinstance(key, str) and key.startswith(PREFIX)}
    config = {**DEFAULTS, **own}
    # a server's word wins over the default for the same event, whatever group it files it under
    config = {key: value for key, value in config.items() if key not in DEFAULTS or key in own
              or not any(other.endswith("." + key.rpartition(".")[2]) for other in own)}
    known = {event.event_name for event in server.event_manager.events.values() if not event.dont_save}
    told = {}
    for key, value in config.items():
        group, _, name = key[len(PREFIX):].partition(".")
        if name in known and isinstance(value, str) and value.strip():
            told[name] = (group, value)
    return told


def tell(server: Any, row: Mapping[str, Any], template: str, unseen: frozenset[str] | set[str],
         sensitive: bool) -> list[dict[str, Any]] | None:
    """
    One logged event as the parts of its sentence: {"text"} or {"text", "entity_type", "target_name", "image"}.
    None when it is not to be told: no version fits, or it is about an entity of a type this viewer does not see.
    """
    event = server.event_manager.events.get(int(row.get("event_type_id") or 0))
    if event is None:
        return None
    entities: dict[str, dict[str, Any]] = {}
    for key, found in (row.get("participants") or {}).items():
        role = event.roles.get(key)
        if role is None or role.entity_type.code == SERVER_ENTITY_TYPE:
            continue
        code = role.entity_type.code
        if code in unseen:
            return None
        held = role.entity_type.get_entity_by_targetname(found["target_name"])
        name = found.get("name") if role.entity_type.is_player else (held.display_name if held is not None else None)
        part: dict[str, Any] = {"text": name or found["target_name"], "entity_type": code, "target_name": found["target_name"]}
        if role.entity_type.is_player and found.get("hidden") and not sensitive:
            if event.event_name == "player_changename":
                return None                                   # its old and new names are who they are
            part = {"text": HIDDEN_PLAYER_NAME}               # they hid their profile: what happened, not who
        entities[key] = {"part": part, "id": found["entity_id"]}

    context = {"event": {"name": event.event_name, **(row.get("event_data") or {})},
               **{key: None for key in event.roles},
               **{key: {"name": one["part"]["text"], "target_name": one["part"].get("target_name")}
                  for key, one in entities.items()}}
    for version in template.split("||"):
        named = [token.strip() for token in _TOKEN.findall(version) if token.strip() in event.roles]
        ids = [entities[key]["id"] for key in named if key in entities]
        if len(ids) < len(named) or len(set(ids)) < len(ids):
            continue
        parts: list[dict[str, Any]] = []
        at = 0
        version = version.strip()
        try:
            for match in _TOKEN.finditer(version):
                if match.start() > at:
                    parts.append({"text": version[at:match.start()]})
                token, at = match.group(1).strip(), match.end()
                if token in entities:
                    parts.append(dict(entities[token]["part"]))
                else:
                    value = Evaluator.evaluate(token, context)
                    if value not in (None, ""):
                        parts.append({"text": str(value)})
        except (EvaluationError, ValueError, TypeError):
            continue                                          # a field an older plugin did not send: the next version
        if at < len(version):
            parts.append({"text": version[at:]})
        return parts or None
    return None
