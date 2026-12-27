#!/usr/bin/env python3
"""
Write the reference page of every game pack: docs/packs/<pack>.md, from games/<pack>.json itself.

A pack says what each of its config keys, formulas, stats, events and awards is, so its page is generated and never
drifts from it: what gives points, every config key and formula with its default, the chat messages, the stats, the
events, the awards, the teams and the weapons, those of the packs it extends included.

    python tools/pack_docs.py            write the pages
    python tools/pack_docs.py --check    say which are out of date (exit 1), without writing: tests/test_pack_docs.py

The names of the games and their plugins are the table of docs/game-servers/games.md. docs/packs/index.md,
configuration.md and formulas.md are written by hand.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pulsestats.resolvers.Evaluator import Evaluator                            # noqa: E402
from tools.import_pack_to_defaults import load_pack                             # noqa: E402

GAMES = ROOT / "games"
DOCS = ROOT / "docs" / "packs"
GAMES_PAGE = ROOT / "docs" / "game-servers" / "games.md"
CONFIG_KEY = re.compile(r"config\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)")
GIVEN = re.compile(r"set_entity_stat\('player', player, '(\w+)', 'increment', ((?:config|variables)\.[\w.]+)\)")
# the config keys with a section of their own on the page
ACTIVITY = ("activity.", "activity_")
POINTS = re.compile(r"(?:\w+\.)?points_(?:groups$|list\.)")
NOTIFY = "notify."
# the config keys the daemon reads itself: no rule names them
DAEMON_KEYS = {"MainPlayerStat", "PauseStatsWhen", "PauseStatsName", "ChatTag"}
ROLES = {"attacker": "the attacker", "victim": "the victim", "player": "the player", "super": "who infected the attacker",
         "team": "the team", "srv": "the server", "map": "the map", "weapon": "the weapon", "boss": "the boss",
         "hitgroup": "the hit group", "this": "everybody"}


# ---- text -----------------------------------------------------------------------------------------------------
def text(value: Any) -> str:
    """Words of a pack as Markdown text: its issue numbers dropped, nothing of it read as markup."""
    words = re.sub(r"\s*\((?:#\d+(?:, )?)+\)", "", str(value or "")).strip()
    words = re.sub(r"\s*Negative takes points away\.", "", words)
    words = words.replace("\\", "\\\\").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    words = re.sub(r"([*|\[\]])", r"\\\1", words)
    words = re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", words)
    return " ".join(words.replace("`", "'").split())


def code(value: Any) -> str:
    """A key, a value or an expression as code, on one line and safe in a table."""
    shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    shown = " ".join(shown.split())
    if not shown:
        return "*empty*"
    ticks = "``" if "`" in shown else "`"
    return f"{ticks}{shown}{ticks}"


def cell(value: str) -> str:
    """Code in a table: the table splits on a pipe inside backticks unless it is escaped by an entity."""
    if "|" not in value or not value.startswith("`"):
        return value
    inner = value.strip("`").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;")
    return f"<code>{inner}</code>"


def anchor(kind: str, key: str) -> str:
    return f"{kind}-{re.sub(r'[^a-z0-9]+', '-', key.lower()).strip('-')}"


def table(head: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(cell(one) for one in row) + " |" for row in rows), ""]


# ---- what a pack says --------------------------------------------------------------------------------------------
def games() -> dict[str, tuple[str, str]]:
    """pack file name -> (the game, its plugin), as the table of the Supported games page has them."""
    found = {}
    for line in GAMES_PAGE.read_text(encoding="utf-8").splitlines():
        cells = [one.strip() for one in line.strip().strip("|").split("|")]
        pack = re.search(r"`(\w+\.json)`", cells[2]) if len(cells) == 3 else None
        if pack:
            found[pack[1]] = (cells[0], cells[1])
    return found


def config_keys(value: Any) -> set[str]:
    """The config keys an expression, or any JSON with expressions in it, reads."""
    return set(CONFIG_KEY.findall(value if isinstance(value, str) else json.dumps(value)))


def is_formula(value: Any) -> bool:
    """Whether a config value is worked out rather than a plain number, text or switch."""
    return isinstance(value, list) or (isinstance(value, str) and bool(re.search(r"config\.|event\.|stats\.|infos\.", value))
                                       and "{" not in value)


def rules_of(definition: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """(event name, rule) of everything a stat or an info does on events."""
    for event, rules in ((definition.get("value_config") or {}).get("events") or {}).items():
        for rule in rules if isinstance(rules, list) else [rules]:
            if isinstance(rule, Mapping):
                yield event, rule


def operation(rule: Mapping[str, Any]) -> tuple[str, Any]:
    for op in ("increment", "decrement", "absolute"):
        if op in rule:
            value = rule[op]
            return op, value["value"] if isinstance(value, Mapping) and "value" in value else value
    return "", None


class PackPage:
    def __init__(self, path: Path, game: str, plugin: str):
        self.path, self.game, self.plugin = path, game, plugin
        self.own = json.loads(path.read_text(encoding="utf-8"))
        self.pack = load_pack(path)
        self.config: dict[str, Any] = self.pack.get("server_config") or {}
        self.says: dict[str, str] = self.pack.get("server_config_descriptions") or {}
        self.formulas: dict[str, dict[str, str]] = self.pack.get("formulas") or {}
        self.events = {event["event_name"]: event for event in self.pack.get("events") or []}
        self.types = {one["code"]: one for one in self.pack.get("entity_types") or []}
        self.readers = self._readers()

    # ---- who reads a key -------------------------------------------------------------------------------------
    def _readers(self) -> dict[str, list[str]]:
        """config key -> what reads it: a stat on an event, an event's own listener, another formula, a message."""
        readers: dict[str, list[str]] = {}

        def add(keys: set[str], who: str) -> None:
            for key in keys:
                if who not in readers.setdefault(key, []):
                    readers[key].append(who)

        for stat in self.pack.get("stats") or []:
            name = f"{self.type_name(stat['entity_type'])}: {text(stat.get('display_name') or stat['stat_key'])}"
            for event, rule in rules_of(stat):
                add(config_keys({k: v for k, v in rule.items() if k != "notification"}), f"{name}, on {self.event_name(event)}")
                add(config_keys(rule.get("notification") or {}) - {"ChatTag"}, f"The chat message of {name}")
            config = stat.get("value_config") or {}
            add(config_keys(config.get("formula") or ""), name)
            add(config_keys(config.get("notification") or {}) - {"ChatTag"}, f"The chat message of {name}")
        for info in self.pack.get("infos") or []:
            add(config_keys(info.get("value_config") or {}) - {"ChatTag"},
                f"{self.type_name(info['entity_type'])}: {text(info.get('display_name') or info['info_key'])}")
        for event in self.events.values():
            add(config_keys(event.get("listeners") or []), f"What the chat says on {self.event_name(event['event_name'])}")
        for key, value in self.config.items():
            if isinstance(value, (str, list)):
                if key.startswith(NOTIFY):
                    add(config_keys(value) - {key, "ChatTag"}, "A chat message")
                else:
                    add(config_keys(value) - {key}, self.link(key))
        return readers

    def link(self, key: str) -> str:
        """A key as a link to where the page explains it."""
        name = text(self.formulas[key]["display_name"]) if key in self.formulas else code(key)
        return f"[{name}](#{anchor('c', key)})" if key in self.config and not key.startswith(NOTIFY) else code(key)

    def event_name(self, event: str) -> str:
        found = self.events.get(event)
        return text(found.get("event_displayname") or event) if found else BUILTIN_EVENTS.get(event, event)

    def type_name(self, entity_type: str) -> str:
        return text((self.types.get(entity_type) or {}).get("display_name") or entity_type)

    # ---- what gives points ----------------------------------------------------------------------------------
    def worth(self, op: str, value: Any, variables: Mapping[str, Any]) -> str | None:
        """What a rule adds, in words: a number from the config, or the formula it is."""
        if isinstance(value, str) and value.startswith("variables."):
            value = variables.get(value.removeprefix("variables."), value)
        sign = -1 if op == "decrement" else 1
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return f"{sign * value:+g}" if value else "0"
        whole = CONFIG_KEY.fullmatch(value) if isinstance(value, str) else None
        if whole and whole[1] in self.config:
            held = self.config[whole[1]]
            if isinstance(held, (int, float)) and not isinstance(held, bool):
                return f"**{sign * held:+g}** ({self.link(whole[1])})" if held else f"0 ({self.link(whole[1])})"
            return ("minus " if sign < 0 else "") + self.link(whole[1])
        # several amounts, one a case: each of them, without the yes / no questions the cases ask
        keys = [key for key in sorted(config_keys(value)) if key in self.config and key != "MinRoundSeconds"
                and not str(self.says.get(key) or "").rstrip().endswith("(true or false).")]
        return " or ".join(self.worth(op, f"config.{key}", {}) or self.link(key) for key in keys) if keys else "by its rule"

    def points(self) -> list[str]:
        rows: dict[str, list[list[str]]] = {}
        for stat in self.pack.get("stats") or []:
            for event, rule in rules_of(stat):
                op, value = operation(rule)
                variables = rule.get("variables") or {}
                if stat.get("is_main") and stat["stat_key"] in ("skill", "team_points", "points"):
                    worth = self.worth(op, value, variables)
                    if worth:
                        rows.setdefault(f"{stat['entity_type']}:{stat['stat_key']}", []).append(
                            [self.event_name(event), ROLES.get(rule.get("role") or stat["entity_type"], text(rule.get("role"))), worth])
                # one loop over the players of a side (a round won): the stat it gives is in the expression
                for given, what in GIVEN.findall(json.dumps(value) if value is not None else ""):
                    if given == "skill":
                        rows.setdefault("player:skill", []).append(
                            [self.event_name(event), f"each player it pays (*{text(stat.get('display_name') or stat['stat_key'])}*)",
                             self.worth("increment", what, variables) or "by its rule"])
        titles = {"player:skill": "Skill, the players' points", "team:team_points": "Team points", "boss:points": "Boss points"}
        names = {event["event_name"]: index for index, event in enumerate(self.pack.get("events") or [])}
        out: list[str] = []
        for key, title in titles.items():
            found = rows.get(key)
            if found:
                order = {self.event_name(name): index for name, index in names.items()}
                found.sort(key=lambda row: order.get(row[0], len(order)))
                out += [f"**{title}**", "", *table(["When", "Who", "How much"], found)]
        return out

    def kill_examples(self) -> list[str]:
        """The kill formula with numbers in it, worked out by the daemon's own evaluator."""
        rule = self.config.get("skill.player_death.attacker")
        if not isinstance(rule, list):
            return []
        config: dict[str, Any] = {}
        for key, value in self.config.items():
            if isinstance(value, (int, float)):
                *path, last = key.split(".")
                level = config
                for part in path:
                    level = level.setdefault(part, {})
                level[last] = value
        rows = []
        for attacker, victim, multiplier in ((1000, 1000, 1.0), (1000, 2000, 1.0), (2000, 1000, 1.0), (1000, 1000, 2.0),
                                             (1000, 8000, 1.0)):
            context = {"config": config, "variables": {}, "event": {},
                       "attacker": {"target_name": "a", "stats": {"skill": attacker}, "infos": {}},
                       "victim": {"target_name": "v", "stats": {"skill": victim}, "infos": {}},
                       "weapon": {"target_name": "w", "stats": {}, "infos": {"multiplier": multiplier}}}
            value = evaluate(rule, context)
            rows.append([f"{attacker:,}", f"{victim:,}", f"x{multiplier:g}", f"**{value:g}**"])
        return ["With the defaults, a kill gives:", "",
                *table(["The attacker has", "The victim has", "The weapon", "Points"], rows)]

    # ---- config ----------------------------------------------------------------------------------------------
    def config_table(self, keys: list[str]) -> list[str]:
        rows = []
        for key in keys:
            value = self.config[key]
            shown = code({True: "true", False: "false"}[value] if isinstance(value, bool) else value)
            rows.append([f'<span id="{anchor("c", key)}"></span>{code(key)}', shown, text(self.says.get(key) or "")])
        return table(["Key", "Default", "What it does"], rows)

    def formula(self, key: str) -> list[str]:
        """One worked out value: what it is, its cases or its expression, what it reads and what reads it."""
        spec, value = self.formulas.get(key), self.config[key]
        title = text(spec["display_name"]) if spec else code(key)
        out = [f"#### {title} {{ #{anchor('c', key)} }}", "", f"{code(key)}", "", text(self.says.get(key) or ""), ""]
        if isinstance(value, list):
            for branch in value:
                condition = branch.get("if", branch.get("elif"))
                gives = branch.get("then") if condition is not None else branch.get("else")
                label = f"**{text(branch['label'])}**: " if branch.get("label") else ""
                out.append(f"- {label}" + (f"when {code(condition)}, " if condition is not None else "otherwise ") + code(gives))
            out.append("")
        else:
            out += ["```text", " ".join(str(value).split()), "```", ""]
        reads = sorted(one for one in config_keys(value) if one in self.config and one != key)
        if reads:
            out += ["Reads: " + ", ".join(self.link(one) for one in reads) + ".", ""]
        return [*out, *self.used_by(key)]

    def used_by(self, key: str) -> list[str]:
        readers = self.readers.get(key) or []
        if not readers:
            return []
        more = f" and {len(readers) - 6} more" if len(readers) > 6 else ""
        return ["Used by: " + "; ".join(readers[:6]) + more + ".", ""]

    # ---- stats -----------------------------------------------------------------------------------------------
    def how(self, definition: Mapping[str, Any]) -> str:
        """When a stat or an info changes, from its rules, for the ones nobody described."""
        config = definition.get("value_config") or {}
        if config.get("formula"):
            return f"Worked out from the others: {code(config['formula'])}"
        said = []
        for event, rule in rules_of(definition):
            op, value = operation(rule)
            when = ""
            # one case that adds something, and nothing otherwise: what it adds, and when
            if (isinstance(value, list) and value and isinstance(value[0], Mapping) and "then" in value[0]
                    and all(set(one) == {"else"} and not one["else"] for one in value[1:])):
                when = f", when {code(value[0]['if'])}" if len(value[0]["if"]) <= 180 else " (when its condition holds)"
                value = value[0]["then"]
            amount = {"increment": "+", "decrement": "-"}.get(op)
            if amount and value == 1:
                said.append(f"{amount}1 on {self.event_name(event)}{when}")
            elif amount and isinstance(value, str) and re.fullmatch(r"event\.\w+", value):
                said.append(f"{amount} the {value.removeprefix('event.')} of {self.event_name(event)}{when}")
            else:
                said.append(f"changes on {self.event_name(event)}")
        said = list(dict.fromkeys(said))
        shown = "; ".join(said[:4]) + ("..." if len(said) > 4 else ".")
        return shown[0].upper() + shown[1:] if said else ""

    def stats(self) -> list[str]:
        out: list[str] = []
        by_type: dict[str, list[Mapping[str, Any]]] = {}
        for stat in self.pack.get("stats") or []:
            by_type.setdefault(stat["entity_type"], []).append(stat)
        for entity_type, stats in by_type.items():
            sections = {key: one.get("name") or key for key, one in
                        (((self.types.get(entity_type) or {}).get("data") or {}).get("sections") or {}).items() if one}
            grouped: dict[str, list[list[str]]] = {}
            for stat in stats:
                section = sections.get((stat.get("value_config") or {}).get("section") or "general", "General")
                name = text(stat.get("display_name") or stat["stat_key"])
                grouped.setdefault(section, []).append([
                    f"**{name}**" if stat.get("is_main") or stat.get("is_leaderboard") else name, code(stat["stat_key"]),
                    text(stat.get("description")) or self.how(stat)])
            out += [f"### {self.type_name(entity_type)} ({len(stats)})", ""]
            for section, rows in grouped.items():
                out += [f"*{text(section)}*", ""] if len(grouped) > 1 else []
                out += table(["Stat", "Key", "What it counts"], rows)
        return out

    # ---- the page --------------------------------------------------------------------------------------------
    def entities(self, entity_type: str) -> list[Mapping[str, Any]]:
        return [one for one in self.pack.get("entities") or [] if one["entity_type"] == entity_type]

    def intro(self) -> list[str]:
        about = re.sub(r"\s*Import it into the defaults.*$", "", self.own.get("_comment") or "", flags=re.S)
        about = re.sub(r"\s*Use it INSTEAD.*$", "", about, flags=re.S)
        parent = self.own.get("extends")
        teams = [text(one.get("display_name") or one["target_name"]) for one in self.entities("team")
                 if one["target_name"] not in ("spec", "none")]
        rows = [["Game", self.game], ["Plugins", f"`pulsestats_core` + {self.plugin}"], ["Pack", code(f"games/{self.path.name}")]]
        if parent:
            rows.append(["Built on", f"[`{parent}`]({parent.removesuffix('.json')}.md): this page has everything of it too"])
        if teams:
            rows.append(["Teams", ", ".join(teams)])
        rows.append(["Holds", f"{len(self.pack.get('stats') or [])} stats, {len(self.events)} events, "
                              f"{len(self.formulas)} formulas, {len(self.pack.get('awards') or [])} awards"])
        notes = {"css_default.json": "[How stats work](../guides/how-stats-work.md)",
                 "css_zombie.json": "[Zombie mods: how points are given](formulas.md#zombie-mods)",
                 "css_ze.json": "[Zombie Escape](../game-servers/zombie-escape.md) and "
                                "[how its points are given](../game-servers/zombie-escape-scoring.md)"}
        related = notes.get(self.path.name, f"[Supported games](../game-servers/games.md): what the plugin sends for {self.game}")
        return [f"# {self.game}", "",
                "<!-- Generated by tools/pack_docs.py from the pack itself: edit the pack, then run it again. -->", "",
                text(about), "", *table(["", ""], rows), f"Also read: {related}.", "",
                "The tables are the pack's defaults. A server changes any of them on its **Configuration**, **Formulas** and "
                "**Notifications** pages: [how](configuration.md). A key is read in a rule as `config.<key>`.", ""]

    def render(self) -> str:
        used = [key for key in self.config if key in DAEMON_KEYS or self.readers.get(key)]
        unused = [key for key in self.config if key not in used and not key.startswith((NOTIFY, *ACTIVITY)) and not POINTS.match(key)]
        plain = [key for key in used if key not in self.formulas and not key.startswith((NOTIFY, *ACTIVITY))
                 and not POINTS.match(key)]
        worked_out = [key for key in plain if is_formula(self.config[key])]
        settings = [key for key in plain if key not in worked_out]
        formulas = [key for key in self.formulas if key in used]
        numbers = [key for key in formulas if not is_formula(self.config[key])]
        out = [*self.intro(), "## What gives points", "", *self.points(), *self.kill_examples(),
               "## Configuration", "", "On the server's **Configuration** page.", "", *self.config_table(settings)]
        for key in worked_out:
            out += self.formula(key)
        out += ["## Formulas", "", "On the server's **Formulas** page: the values the rules score with. "
                "[How formulas work](formulas.md).", "", "### Amounts", ""]
        by_category: dict[str, list[str]] = {}
        for key in numbers:
            by_category.setdefault(self.formulas[key].get("category") or "Other", []).append(key)
        for category, keys in by_category.items():
            rows = [[f'<span id="{anchor("c", key)}"></span>{text(self.formulas[key]["display_name"])}', code(key),
                     f"**{self.config[key]}**".replace("True", "true").replace("False", "false"), text(self.says.get(key) or "")]
                    for key in keys]
            out += [f"*{text(category)}*", "", *table(["Name", "Key", "Default", "What it does"], rows)]
        cases = [key for key in formulas if key not in numbers]
        if cases:
            out += ["### Worked out", "", "These are worked out each time a rule reads them, from the event, the players and "
                    "the amounts above.", ""]
            for key in cases:
                out += self.formula(key)
        if unused:
            out += ['??? note "Kept from the pack it is built on, read by nothing here"', "",
                    f"    {', '.join(code(key) for key in unused)}", ""]
        activity = [key for key in self.config if key.startswith(ACTIVITY)]
        if activity:
            out += ["## The Activity tab { data-search-exclude }", "", "What the tab of a server's page tells, a sentence per "
                    "event ([how it is written](../guides/game-packs.md#what-the-activity-tab-says)).", "",
                    *self.config_table(activity)]
        listed = [key for key in self.config if POINTS.match(key)]
        if listed:
            out += ["## What !pointsinfo lists { data-search-exclude }", "", "The points of each action, told in game "
                    "([how it is written](../guides/game-packs.md#what-pointsinfo-lists)).", "", *self.config_table(listed)]
        messages = self.pack.get("notifications") or {}
        if messages:
            out += ["## Chat messages { data-search-exclude }", "", "On the server's **Notifications** page: its words, its colours "
                    "and when it is sent.", ""]
            for key, spec in messages.items():
                value = self.config.get(key)
                shown = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
                out += [f'??? note "{text(spec["display_name"])}"', "", f"    {code(key)}", "", "    ```text",
                        *(f"    {line}" for line in str(shown).splitlines()), "    ```", ""]
        out += ["## Stats", "", "In **bold**, the ones players and things can be ranked by.", "", *self.stats()]
        infos = [[self.type_name(one["entity_type"]), text(one.get("display_name") or one["info_key"]), code(one["info_key"]),
                  text(one.get("description"))] for one in self.pack.get("infos") or []]
        out += ["## Infos", "", "What is known about a player, a map or a team, next to what is counted.", "",
                *table(["Of", "Info", "Key", "What it is"], infos)]
        events = []
        for event in self.events.values():
            fields = ", ".join(code(name) for name in event.get("event_data") or {})
            events.append([text(event.get("event_displayname") or event["event_name"]), code(event["event_name"]),
                           text(event.get("description")), ", ".join(code(role) for role in event.get("roles") or {}), fields or "-"])
        out += ["## Events", "", "What the plugins send. A rule reads a role as `attacker.stats.kills` and a field as "
                "`event.damage`.", "", *table(["Event", "Key", "What happened", "Roles", "Fields"], events)]
        kinds = {one["kind"]: text(one.get("display_name") or one["kind"]) for one in self.pack.get("period_types") or []}
        awards = [[text(one.get("display_name") or one["award_key"]), kinds.get(one["period_kind"], one["period_kind"]),
                   code(one.get("value_expression") or (one.get("value_config") or {}).get("value") or ""),
                   str(one.get("top_n") or 1), text(one.get("description"))] for one in self.pack.get("awards") or []]
        out += ["## Awards", "", f"Periods it counts in: {', '.join(kinds.values())}. An award is given when its period ends, to the "
                "highest value ([periods and awards](../guides/periods-and-awards.md)).", "",
                *table(["Award", "Every", "Ranked by", "Places", ""], awards)]
        for entity_type in ("badge", "playtime_badge"):
            badges = [[text(one.get("display_name") or one["target_name"]), needed(one.get("infos") or {}),
                       code((one.get("infos") or {}).get("stat") or "skill")] for one in self.entities(entity_type)]
            if badges:
                out += [f"## {self.type_name(entity_type)}", "", *table(["Badge", "Needs", "Of the stat"], badges)]
        weapons = [[text(one.get("display_name") or one["target_name"]), code(one["target_name"]),
                    *([f"x{one['infos']['multiplier']:g}"] if (one.get("infos") or {}).get("multiplier") is not None else ["x1"])]
                   for one in self.entities("weapon")]
        if weapons:
            scored = "weapon.infos.multiplier" in json.dumps(self.config)
            out += ["## Weapons { data-search-exclude }", "",
                    "A kill's points are multiplied by its weapon's **Multiplier**, on the weapon's page." if scored
                    else "This pack gives no points by weapon.", "",
                    *table(["Weapon", "Key", "Multiplier"], weapons if scored else []),
                    *([] if scored else table(["Weapon", "Key"], [row[:2] for row in weapons]))]
        return "\n".join(out).rstrip() + "\n"


def needed(infos: Mapping[str, Any]) -> str:
    value = infos.get("needed") or 0
    if infos.get("stat") in ("active_playtime", "playtime"):
        return f"{value / 3600:g} h"
    return f"{value:,}"


def evaluate(rule: list[Mapping[str, Any]], context: Mapping[str, Any]) -> float:
    """An if / elif / else formula in `context`, by the daemon's evaluator."""
    for branch in rule:
        condition = branch.get("if", branch.get("elif"))
        if condition is None or Evaluator.evaluate_condition(condition, context):
            value = branch["else"] if condition is None else branch["then"]
            return float(Evaluator.evaluate(value, context) if isinstance(value, str) else value)
    return 0.0


# the daemon's own events a pack's stats may count, which no pack declares
BUILTIN_EVENTS = {
    "player_connect": "a player connects", "player_disconnect": "a player leaves", "player_state": "a player goes AFK or back",
    "player_team_time": "time on a team", "player_alive": "a player spawns or dies", "player_changename": "a name change",
    "award_given": "an award won", "period_start": "a period starting", "period_end": "a period ending",
    "ranking_pause": "the ranking paused or resumed",
}


def pages() -> dict[Path, str]:
    """docs/packs/<pack>.md -> what it should hold, of every pack in games/."""
    named = games()
    missing = sorted(path.name for path in GAMES.glob("*.json") if path.name not in named)
    if missing:
        raise SystemExit(f"docs/game-servers/games.md has no row for {', '.join(missing)}")
    return {DOCS / f"{path.stem}.md": PackPage(path, *named[path.name]).render() for path in sorted(GAMES.glob("*.json"))}


def main() -> int:
    parser = argparse.ArgumentParser(description="Write docs/packs/<pack>.md from the game packs.")
    parser.add_argument("--check", action="store_true", help="only say which pages are out of date (exit 1)")
    check = parser.parse_args().check
    stale = [path for path, wanted in pages().items()
             if not path.exists() or path.read_text(encoding="utf-8") != wanted]
    if check:
        for path in stale:
            print(f"out of date: {path.relative_to(ROOT).as_posix()} (run python tools/pack_docs.py)")
        return 1 if stale else 0
    DOCS.mkdir(parents=True, exist_ok=True)
    wanted = pages()
    for path in stale:
        path.write_text(wanted[path], encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
