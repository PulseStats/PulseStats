#!/usr/bin/env python3
"""
End-to-end smoke test against a REAL MySQL/MariaDB (the CI job `mysql-integration` runs it; you can run it locally too):

    PULSESTATS_DB_HOST=127.0.0.1 PULSESTATS_DB_USER=pulsestats PULSESTATS_DB_PASSWORD=... python tools/ci_db_smoke.py

It checks everything the in-memory tests cannot: schema.sql is valid MySQL and can be applied twice, the Repository SQL,
the defaults import (MysqlStore) and tools/clone_defaults.sql, the settings table, and a complete daemon run over TCP:
players, AFK state, a map period with awards, flush, restart and reload. It creates fixture rows named smoke*/css1,
so use a database you do not mind: in CI it is a throw-away container.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import struct
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import importlib.util                                                         # noqa: E402

from pulsestats.core.Config import Config                                     # noqa: E402
from pulsestats.core.DatabaseHandler import DatabaseHandler                   # noqa: E402
from pulsestats.core.PulseStatsHandler import PulseStatsHandler               # noqa: E402
from pulsestats.api.web import repository as web_repository_module             # noqa: E402
from pulsestats.api.web.repository import InfoFilter, WebRepository           # noqa: E402
from pulsestats.api.web.routes.charts import hourly_points                     # noqa: E402
from pulsestats.core.Repository import RankingRules, Repository               # noqa: E402
from pulsestats.utils.common import hash_token, utcnow                        # noqa: E402
from pulsestats.utils.sql import split_sql_statements                         # noqa: E402
from tests.test_defaults_import import MINI                                   # noqa: E402

spec = importlib.util.spec_from_file_location("import_pack_to_defaults", ROOT / "tools" / "import_pack_to_defaults.py")
imp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(imp)

players_walk_bound = web_repository_module.players_walk_bound
TOKEN = "smoke-token-2"                       # belongs to the server 'css1' that the clone script fills
A, B = "76561198000000001", "76561198000000002"
BADGES_MIGRATION = Path(__file__).resolve().parent.parent / "migrations" / "039_playtime_badges_active.sql"
failures: list[str] = []


def check(name: str, condition: bool, detail: object = "") -> None:
    print(f"  [{'PASS' if condition else 'FAIL'}] {name}" + ("" if condition else f"   {detail}"))
    if not condition:
        failures.append(name)


class Client:
    """The framing the plugin uses: 4 bytes big-endian length + JSON."""

    def __init__(self, reader, writer):
        self.reader, self.writer, self.rid = reader, writer, 0

    @classmethod
    async def connect(cls, port: int, token: str) -> tuple["Client", dict]:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        client = cls(reader, writer)
        await client.send({"token": token})
        return client, await client.recv()

    async def send(self, obj: dict) -> None:
        payload = json.dumps(obj).encode()
        self.writer.write(struct.pack(">I", len(payload)) + payload)
        await self.writer.drain()

    async def recv(self) -> dict:
        (length,) = struct.unpack(">I", await asyncio.wait_for(self.reader.readexactly(4), 10))
        return json.loads(await asyncio.wait_for(self.reader.readexactly(length), 10))

    async def request(self, method: str, **body) -> dict:
        self.rid += 1
        await self.send({"request_id": self.rid, "method": method, **body})
        return await self.recv()

    async def close(self) -> None:
        self.writer.close()


def one(db: DatabaseHandler, sql: str, params: tuple = ()):
    row = db.fetch_one(sql, params)
    return None if row is None else next(iter(row.values()))


async def main() -> int:
    print("1. schema")
    config = Config.from_env()
    config.set("PulseStats.port", 0)                     # any free port
    config.set("PulseStats.FlushIntervalSeconds", 3600)  # the test flushes explicitly
    db = DatabaseHandler(config)
    db.apply_schema()
    db.apply_schema()                                    # twice: every CREATE must be idempotent
    check("schema applies twice", True)

    print("2. fixtures + defaults import + clone")
    db.execute("INSERT IGNORE INTO pulsestats_games (name, short_name) VALUES ('Smoke game', 'css')")
    game_id = int(one(db, "SELECT id FROM pulsestats_games WHERE short_name = 'css'"))
    for short, token, port in (("smoke1", "smoke-token-1", 27015), ("css1", TOKEN, 27016)):
        db.execute("INSERT IGNORE INTO pulsestats_servers (game_id, token_hash, name, short_name, ip, port) VALUES (%s, %s, %s, %s, '127.0.0.1', %s)",
                   (game_id, hash_token(token), short, short, port))
    problems = imp.validate_pack(MINI)
    check("the pack validates", not problems, problems)
    with db.transaction() as cur:
        counts = imp.import_pack(imp.MysqlStore(cur), game_id, MINI)
    check("defaults imported", counts["stats"] == len(MINI["stats"]) and counts["awards"] == len(MINI["awards"]), counts)
    clone = split_sql_statements((ROOT / "tools" / "clone_defaults.sql").read_text(encoding="utf-8"))
    db._run_statements(clone)
    db._run_statements(clone)                            # again: INSERT IGNORE must add nothing
    srv = int(one(db, "SELECT id FROM pulsestats_servers WHERE short_name = 'css1'"))
    db.execute("UPDATE pulsestats_servers SET main_player_stat = 'kills' WHERE id = %s", (srv,))
    # migration 040 on a table from before it, and again on one that has the column
    db.execute("ALTER TABLE pulsestats_servers DROP COLUMN name_from_hostname")
    hostname_migration = split_sql_statements((ROOT / "migrations" / "040_server_name_from_hostname.sql").read_text(encoding="utf-8"))
    db._run_statements(hostname_migration)
    db._run_statements(hostname_migration)
    check("a server from before migration 040 keeps its fixed name",
          int(one(db, "SELECT name_from_hostname FROM pulsestats_servers WHERE id = %s", (srv,))) == 0)
    n = lambda table: int(one(db, f"SELECT COUNT(*) FROM {table} WHERE server_id = %s", (srv,)))
    check("stats cloned once", n("pulsestats_stat_definitions") == len(MINI["stats"]), n("pulsestats_stat_definitions"))
    check("period types cloned", n("pulsestats_period_types") == len(MINI["period_types"]))
    check("awards cloned", n("pulsestats_award_definitions") == len(MINI["awards"]))
    check("server config left to the game's defaults", n("pulsestats_servers_config") == 0)
    check("event roles cloned", int(one(db, "SELECT COUNT(*) FROM pulsestats_event_roles r JOIN pulsestats_event_types e ON e.id = r.event_type_id WHERE e.server_id = %s", (srv,)))
          == sum(len(e["roles"]) for e in MINI["events"]))

    print("2b. pooled connections go back clean without a session reset on every return")
    reader = DatabaseHandler(config, pool_name="smoke_reader", pool_size=1)
    before = int(one(reader, "SELECT COUNT(*) FROM pulsestats_games"))
    db.execute("INSERT INTO pulsestats_games (name, short_name) VALUES ('Smoke snapshot', 'smokesnap')")
    after = int(one(reader, "SELECT COUNT(*) FROM pulsestats_games"))
    check("a read is not served the previous read's snapshot", after == before + 1, (before, after))
    db.execute("DELETE FROM pulsestats_games WHERE short_name = 'smokesnap'")
    reader._run_statements(["SET @smoke_session = 1"])
    check("statements that set the session leave nothing to the next user",
          one(reader, "SELECT @smoke_session AS v") is None)

    print("2c. reads in autocommit, writes in one transaction, a dead connection comes back")
    session = "SELECT CONNECTION_ID() AS id, @@session.time_zone AS tz, @@session.autocommit AS ac, " \
              "@@session.character_set_connection AS cs"
    settings = lambda row: (row["tz"], int(row["ac"]), row["cs"])
    first = reader.fetch_one(session)                                  # the session was reset just above
    check("session: UTC, autocommit, utf8mb4, after a reset too", settings(first) == ("+00:00", 1, "utf8mb4"), first)
    db.execute("CREATE TABLE IF NOT EXISTS smoke_tx (id INT PRIMARY KEY)")
    try:
        with db.transaction() as cur:
            cur.execute("INSERT INTO smoke_tx (id) VALUES (1)")
            check("an open transaction is not seen by another connection",
                  int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 0)
            cur.execute("INSERT INTO smoke_tx (id) VALUES (1)")         # duplicate key
    except Exception:                                                  # noqa: BLE001
        pass
    check("a failed transaction is rolled back as a whole", int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 0)
    with db.transaction() as cur:
        cur.execute("INSERT INTO smoke_tx (id) VALUES (2)")
        cur.execute("SELECT COUNT(*) AS n FROM smoke_tx")
        check("a transaction reads its own writes", int(cur.fetchone()["n"]) == 1)
    check("a committed write is read at once elsewhere", int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 1)
    try:
        db._run_statements(["INSERT INTO smoke_tx (id) VALUES (3)", "INSERT INTO smoke_tx (id) VALUES (2)"])
    except Exception:                                                  # noqa: BLE001
        pass
    check("a failed migration keeps none of its writes", int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 1)
    recorded = one(reader, "SELECT version FROM pulsestats_schema_migrations LIMIT 1")
    try:
        db._run_statements(["INSERT INTO smoke_tx (id) VALUES (4)"], recorded)          # its version is there already
    except Exception:                                                  # noqa: BLE001
        pass
    check("a migration that cannot be recorded keeps none of its writes",
          int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 1)
    db.execute("KILL %s", (int(first["id"]),))                         # the reader's only connection
    after_kill = reader.fetch_one(session)
    check("a read on a killed connection reconnects", int(after_kill["id"]) != int(first["id"]), after_kill)
    check("session settings kept after a reconnect", settings(after_kill) == settings(first), after_kill)
    db.execute("KILL %s", (int(after_kill["id"]),))
    reader.execute("INSERT INTO smoke_tx (id) VALUES (4)")
    check("a write on a killed connection reconnects first", int(one(reader, "SELECT COUNT(*) FROM smoke_tx")) == 2)
    with concurrent.futures.ThreadPoolExecutor(8) as threads:            # 8 workers, 1 connection: they queue
        counts = list(threads.map(lambda _: int(one(reader, "SELECT COUNT(*) FROM smoke_tx")), range(16)))
    check("more readers than connections wait their turn", counts == [2] * 16, counts)
    db.execute("DROP TABLE smoke_tx")

    print("3. the daemon over TCP")
    repo = Repository(db)
    handler = PulseStatsHandler(config, repository=repo)       # reads (and seeds) pulsestats_settings
    check("settings seeded", int(one(db, "SELECT COUNT(*) FROM pulsestats_settings")) >= 10)
    await handler.start()
    server = handler.server_manager.get_server_by_id(srv)
    check("cloned schema loaded by the daemon", "kills" in server.entity_manager.player_entity_type.stats)
    check("the game's config defaults are in force", all(server.config.get(key) == value for key, value in MINI["server_config"].items()))
    check("built-in events created", server.event_manager.get_event_by_name("player_connect") is not None)

    client, hello = await Client.connect(handler.server.bound_port, TOKEN)
    check("handshake", hello.get("success") is True, hello)
    seq = hello["last_seq"]
    for uid, name, userid in ((A, "Alice", 1), (B, "Bob", 2)):
        reply = await client.request("push", push={"type": "player", "action": "connect", "player": {"unique_id": uid, "name": name, "ip": "10.0.0.1", "userid": userid}})
        check(f"{name} connected", reply["success"], reply)
    await client.request("push", push={"type": "player", "action": "state", "player": {"unique_id": B, "state": "afk"}})

    def ev(name, **data):
        nonlocal seq
        seq += 1
        return {"name": name, "seq": seq, "data": data}

    events = [ev("map_start", map="ze_smoke")] + [ev("player_death", attacker=A, victim=B, weapon="ak47") for _ in range(3)] \
        + [ev("player_infect", attacker=A, victim=B) for _ in range(2)]
    reply = await client.request("push", push={"type": "event", "events": events})
    check("events processed", reply["success"] and reply["data"]["processed"] == len(events) and not reply["data"]["errors"], reply)
    check("events without notifications are not reported", "reports" not in reply["data"], reply)
    reply = await client.request("push", push={"type": "event", "events": [events[1]]})   # a replay after a reconnect
    check("a replayed event is reported as a duplicate", reply["success"] and reply["data"]["duplicates"] == 1
          and reply["data"].get("reports") == [{"seq": events[1]["seq"], "status": "duplicate", "changes": []}], reply)
    reply = await client.request("push", push={"type": "info", "entity_type": "weapon", "target_name": "ak47", "info_key": "slot", "value": "rifle"})
    check("info pushed during the map", reply["success"], reply)
    await server.flush()                                                       # the open periods' rows go through the normal flush
    end = ev("map_end", map="ze_smoke")
    events.append(end)
    reply = await client.request("push", push={"type": "event", "events": [end]})
    check("map_end processed", reply["success"] and reply["data"]["processed"] == 1, reply)

    # what a client can send (Python's json writes NaN, sm-json writes "\ud800" for some bytes): MySQL refuses these
    # values, and one refused value would fail every later flush of the server
    reply = await client.request("register", register={"type": "event", "event": {
        "event_name": "smoke_free", "event_displayname": "Payload without declared fields", "roles": {"player": "player"}}})
    check("event without declared fields registered", reply["success"], reply)
    odd = ev("smoke_free", player=A, nan=float("nan"), text="\ud800", big=2**70, ok=1.5)
    reply = await client.request("push", push={"type": "event", "events": [odd]})
    check("odd payload processed", reply["success"] and reply["data"]["processed"] == 1, reply)
    for uid in (A, B):
        await client.request("push", push={"type": "player", "action": "disconnect", "player": {"unique_id": uid}})
    await client.close()
    await server.flush()

    print("4. what is in MySQL")
    value = lambda key, who: one(db, """SELECT v.value_int FROM pulsestats_stat_values v
        JOIN pulsestats_stat_definitions d ON d.id = v.stat_id JOIN pulsestats_entity_types t ON t.id = d.entity_type_id
        JOIN pulsestats_entities e ON e.id = v.entity_id
        WHERE d.server_id = %s AND t.code = 'player' AND d.stat_key = %s AND e.target_name = %s""", (srv, key, who))
    check("kills stored (3)", value("kills", A) == 3, value("kills", A))
    check("deaths stored (3)", value("deaths", B) == 3, value("deaths", B))
    check("infections stored (2)", value("infections", A) == 2, value("infections", A))
    check("events logged", int(one(db, "SELECT COUNT(*) FROM pulsestats_events WHERE server_id = %s", (srv,))) >= len(events))
    order = db.fetch_all("SELECT server_seq, occurred_at FROM pulsestats_events WHERE server_id = %s ORDER BY id", (srv,))
    check("events stored in the order they happened, the daemon's own (no seq) among the plugin's",
          [row["occurred_at"] for row in order] == sorted(row["occurred_at"] for row in order), order)
    check("participants logged", int(one(db, "SELECT COUNT(*) FROM pulsestats_event_participants p JOIN pulsestats_events e ON e.id = p.event_id WHERE e.server_id = %s", (srv,))) > 0)
    stored = one(db, "SELECT event_data FROM pulsestats_events WHERE server_id = %s AND server_seq = %s", (srv, odd["seq"]))
    stored = json.loads(stored) if stored is not None else None
    check("odd payload stored without what MySQL refuses", stored == {"player": A, "text": "�", "ok": 1.5}, stored)
    check("last_event_seq stored", int(one(db, "SELECT last_event_seq FROM pulsestats_servers WHERE id = %s", (srv,))) == seq)
    check("aliases stored", int(one(db, "SELECT COUNT(*) FROM pulsestats_player_changes")) >= 2)
    sessions = db.fetch_all("SELECT disconnected_at, session_seconds FROM pulsestats_player_sessions WHERE server_id = %s", (srv,))
    check("two closed sessions", len(sessions) == 2 and all(s["disconnected_at"] is not None for s in sessions), sessions)
    check("session seconds stored", all("total" in json.loads(s["session_seconds"]) for s in sessions if s["session_seconds"]))
    period = db.fetch_one("SELECT id, scope_entity_id, ended_at, data FROM pulsestats_periods WHERE server_id = %s AND kind = 'map'", (srv,))
    check("map period closed", period is not None and period["ended_at"] is not None, period)
    awards = {(r["award_key"], r["rank_position"]): (r["target_name"], r["value"]) for r in db.fetch_all(
        "SELECT a.award_key, a.rank_position, e.target_name, a.value FROM pulsestats_awards a JOIN pulsestats_entities e ON e.id = a.entity_id WHERE a.period_id = %s",
        (period["id"],))} if period else {}
    check("best killer awarded", awards.get(("best_killer", 1)) == (A, 3.0), awards)
    check("best infector awarded (infections * 2)", awards.get(("best_infector", 1)) == (A, 4.0), awards)
    week = db.fetch_one("SELECT id, parent_id FROM pulsestats_periods WHERE server_id = %s AND kind = 'week' AND ended_at IS NULL", (srv,))
    check("the map is a sub-period of the week (level 10 < 40)", period is not None and week is not None and week["parent_id"] is None
          and one(db, "SELECT parent_id FROM pulsestats_periods WHERE id = %s", (period["id"],)) == week["id"], (period, week))
    deaths = db.fetch_one("""SELECT s.value, s.start_value, s.end_value FROM pulsestats_period_stats s
        JOIN pulsestats_stat_definitions d ON d.id = s.stat_id JOIN pulsestats_entities e ON e.id = s.entity_id
        WHERE s.period_id = %s AND d.stat_key = 'deaths' AND e.target_name = %s""", (period["id"] if period else 0, B))
    check("every stat is kept in the period, with its values (deaths 0 -> 3)", deaths is not None and deaths["value"] == 3.0
          and (json.loads(deaths["start_value"]), json.loads(deaths["end_value"])) == (0, 3), deaths)
    slot = db.fetch_one("""SELECT i.start_value, i.end_value FROM pulsestats_period_infos i
        JOIN pulsestats_info_definitions d ON d.id = i.info_id WHERE i.period_id = %s AND d.info_key = 'slot'""", (period["id"] if period else 0,))
    check("infos are kept in the period (slot primary -> rifle)", slot is not None
          and (json.loads(slot["start_value"]), json.loads(slot["end_value"])) == ("primary", "rifle"), slot)
    played = {r["target_name"] for r in db.fetch_all("""SELECT e.target_name FROM pulsestats_period_players p
        JOIN pulsestats_entities e ON e.id = p.player_id WHERE p.period_id = %s""", (period["id"] if period else 0,))}
    check("the players of the period", played == {A, B}, played)
    check("the summary counts them", period is not None and json.loads(period["data"]).get("players") == 2, period)
    check("value_config award: variables and an if without else (Bob has no kills, no rank)",
          awards.get(("clean_killer", 1)) == (A, 3.0) and ("clean_killer", 2) not in awards, awards)
    # what `!awards` and `!rank` read in game: a rank needs its denominator, and that query puts a column name
    # from the value type's own enum into the SQL, which only a real server confirms
    alice = int(one(db, "SELECT id FROM pulsestats_entities WHERE target_name = %s", (A,)))
    won = repo.entity_awards(alice, 10)
    check("the awards one player has won, newest first, each with the map it was won on",
          won and len(won) == repo.count_entity_awards(alice)
          and all(row["scope_target"] is not None for row in won), won)
    check("the names a webhook announcement calls offline winners by", repo.entity_names([alice, 0]) == {alice: "Alice"},
          repo.entity_names([alice, 0]))
    # the loaded definition rather than a query of its own: the value type lives in value_config, and which
    # column a stat is stored in is the server's answer, not something to re-derive here
    kills = server.entity_manager.get_entity_type(code="player").stats["kills"]
    ranked = repo.stat_ranked_count(kills.id, kills.stat_type)
    position = repo.stat_rank(kills.id, kills.stat_type, 3.0, alice)
    # "#1" says nothing without how many there are to be first of, so the pair has to agree
    check("a player's rank and the size of the ranking agree", 1 <= position <= ranked, (position, ranked))

    # the website's own award queries, which no unit test sends to a real server: the per-scope one numbers the
    # periods of each map in a window, and "the last period of each map" is only right if MySQL agrees it is
    web = WebRepository(db)
    # a ranking is read from idx_leaderboard_int (STRAIGHT_JOIN, ties by v.entity_id): the same rows as the values
    # sorted here, page by page, in both orders, and in game (`!top`)
    bob = int(one(db, "SELECT id FROM pulsestats_entities WHERE target_name = %s", (B,)))
    tied = db.execute("INSERT IGNORE INTO pulsestats_stat_values (entity_id, stat_id, value_int) VALUES (%s, %s, 3)",
                      (bob, kills.id))                                 # Bob ties with Alice for a moment
    values = db.fetch_all("SELECT entity_id, value_int FROM pulsestats_stat_values WHERE stat_id = %s "
                          "AND value_int IS NOT NULL", (kills.id,))
    for descending in (True, False):
        expected = [int(row["entity_id"]) for row in sorted(
            values, key=lambda row: (-row["value_int"] if descending else row["value_int"], row["entity_id"]))]
        rows, total = web.leaderboard(kills.id, "value_int", 50, 0, False, descending=descending)
        paged = [int(row["id"]) for n in range(len(expected))
                 for row in web.leaderboard(kills.id, "value_int", 1, n, False, descending=descending, total=0)[0]]
        check(f"a ranking {'highest' if descending else 'lowest'} first: rows, pages and total",
              [int(row["id"]) for row in rows] == expected == paged and total == len(expected) >= 2,
              (rows, expected, paged, total))
    in_game = [row["target_name"] for row in repo.get_leaderboard(kills.id, kills.stat_type, 50)]
    check("`!top` reads the same ranking", in_game == [row["target_name"] for row in web.leaderboard(
        kills.id, "value_int", 50, 0, False)[0]], in_game)
    if tied:
        db.execute("DELETE FROM pulsestats_stat_values WHERE entity_id = %s AND stat_id = %s", (bob, kills.id))
    # the new-players chart (#260): its hour buckets must be readable by the route, whatever type the driver
    # answers them as, and add up to what the dashboard's tile counts
    joined = hourly_points(web.new_players_per_hour(srv, 24), 24)
    check("the new-players chart counts the players who joined today, like the tile",
          sum(point["players"] for point in joined) == web.new_players_count([srv], 24) >= 1,
          (web.new_players_per_hour(srv, 24), web.new_players_count([srv], 24)))
    # the attendance chart (#774): who played in each map, who was on when it started, who was still on at its end
    attendance = {mode: web.period_player_counts(srv, "map", 5, mode) for mode in ("all", "start", "end")}
    check("the attendance chart counts the same periods three ways",
          len({tuple(int(row["id"]) for row in rows) for rows in attendance.values()}) == 1
          and len(attendance["all"]) >= 1
          and all(int(row["players"]) >= 0 for rows in attendance.values() for row in rows), attendance)
    recent = web.award_periods(srv, "map", 5)
    per_scope = web.award_periods(srv, "map", 5, latest_per_scope=True)
    check("the awards of each period, newest first",
          [r["id"] for r in recent] == [period["id"]] if period else False, recent)
    check("one award period per map, the last one played on it",
          [r["id"] for r in per_scope] == [period["id"]] and per_scope[0]["scope_target_name"] is not None,
          per_scope)
    # the Activity tab: what somebody of a name took part in, in one of its roles, while a map was played
    player_type_row = int(one(db, "SELECT type_id FROM pulsestats_entities WHERE id = %s", (alice,)))
    map_type_row = int(one(db, "SELECT type_id FROM pulsestats_entities WHERE target_name = 'ze_smoke'"))
    check("the activity search finds a player by name and by SteamID, and a map",
          web.find_participants([player_type_row], "alic") == [alice] == web.find_participants([player_type_row], A)
          and len(web.find_participants([player_type_row, map_type_row], "ze_smo")) == 1
          and web.find_participants([player_type_row], "%") == [], web.find_participants([player_type_row], "alic"))
    logged, logged_total = web.list_events(srv, None, None, 500)
    killed = [row for row in logged if (row["participants"].get("attacker") or {}).get("entity_id") == alice]
    found, found_total = web.list_events(srv, None, None, 500, 0, None, None, None, [([alice], ("attacker",))])
    check("the activity of one player in one role", killed and [row["id"] for row in found] == [row["id"] for row in killed]
          and found_total == len(killed), (len(killed), found_total))
    both, _total = web.list_events(srv, None, None, 500, 0, None, None, None, [([alice], ()), ([bob], ())])
    check("the activity two players share", both and all({alice, bob} <= {one["entity_id"] for one in row["participants"].values()}
                                                         for row in both), both[:2])
    second = timedelta(seconds=1)
    span = db.fetch_one("SELECT started_at, ended_at FROM pulsestats_periods WHERE id = %s", (period["id"],))
    inside, _total = web.list_events(srv, None, None, 500, 0, None, None, None, (),
                                     [(span["started_at"] - second, span["ended_at"] + second)])
    check("the activity of one map", inside and all(span["started_at"] - second <= row["occurred_at"] <= span["ended_at"] + second
                                                    for row in inside) and len(inside) <= logged_total, len(inside))
    check("no window is no activity", web.list_events(srv, None, None, 500, 0, None, None, None, (), []) == ([], 0))
    check("one logged event", (web.get_event(srv, int(logged[0]["id"])) or {}).get("participants") == logged[0]["participants"])
    check("the period an event opened and the one it closed",
          web.period_at(srv, "map", span["started_at"], False) == web.period_at(srv, "map", span["ended_at"], True) == period["id"],
          (web.period_at(srv, "map", span["started_at"], False), web.period_at(srv, "map", span["ended_at"], True)))
    # a day's ranking with who it did not change for, and what a session gained
    moved, moved_total = web.period_ranking([period["id"]], kills.id, player_type_row, 50, 0, False)
    everybody, everybody_total = web.period_ranking([period["id"]], kills.id, player_type_row, 50, 0, False, who="all")
    unchanged, _total = web.period_ranking([period["id"]], kills.id, player_type_row, 50, 0, False, who="unchanged")
    check("a period's players, the ones it changed nothing for too",
          {int(row["id"]) for row in everybody} == {alice, bob} and everybody_total == 2
          and {int(row["id"]) for row in unchanged} == {alice, bob} - {int(row["id"]) for row in moved if row["value"]}
          and moved_total <= 2, (moved, everybody, unchanged))
    whole = web.period_stats(period["id"])
    best = web.period_stats(period["id"], per_stat=1)
    check("the best of each stat, with how many moved it",
          sorted(row["stat_id"] for row in best) == sorted({row["stat_id"] for row in whole})
          and all(int(row["stat_count"]) == sum(one["stat_id"] == row["stat_id"] for one in whole) for row in best), best)
    here, here_total = web.player_scope_periods(srv, "map", period["scope_entity_id"], alice, 5)
    check("every time a player played a map", here_total >= 1 and period["id"] in {row["id"] for row in here}
          and set(web.period_active_seconds(period["id"], [alice, bob])) <= {alice, bob}, here)
    visit = repo.open_player_session(srv, alice, span["started_at"])
    repo.close_player_session(visit, span["ended_at"], {"total": 60}, {"kills": {"gained": 3, "total": 3}})
    kept = next(row for row in web.player_sessions(alice, 100) if int(row["id"]) == visit)
    # asked of a session that ended, as it is of the ones from before 038: this whole game lasts less than a second, and
    # a period's start is kept to the second, rounded, which may be later than now
    estimate = web.sessions_period_gains([visit], "map").get(visit) or {}
    # an hour around the map: this whole game lasts less than a second, so the visit above begins as the map ends
    around_it = repo.open_player_session(srv, alice, span["started_at"] - timedelta(hours=1))
    repo.close_player_session(around_it, utcnow() + timedelta(hours=1), {"total": 60})
    scopes = web.sessions_scopes([around_it], "map").get(around_it)
    long_ago = span["started_at"] - timedelta(days=1)
    smoked = next(int(row["scope_id"]) for row in web.entity_scopes(srv, alice, "map", long_ago, True)
                  if row["target_name"] == "ze_smoke")
    check("a day says its maps: a player's, a group's and a map's own",
          [[row["target_name"] for row in web.entity_scopes(srv, who, "map", long_ago, players)].count("ze_smoke") > 0
           for who, players in ((alice, True), ([alice, bob], True), (smoked, False), ([smoked], False))] == [True] * 4)
    db.execute("DELETE FROM pulsestats_player_sessions WHERE id = %s", (around_it,))
    check("a session says the maps it was played on", scopes is not None and scopes[0]["target_name"] == "ze_smoke", scopes)
    db.execute("DELETE FROM pulsestats_player_sessions WHERE id = %s", (visit,))
    check("a session keeps what it gained (038), and an older one is estimated from its maps",
          kept["session_stats"] == {"kills": {"gained": 3, "total": 3}} and estimate.get(kills.id) == 3.0, (kept, estimate, span, utcnow()))
    # migration 039 again, on a badge as a server had it before
    db.execute("INSERT IGNORE INTO pulsestats_entity_types (server_id, code, display_name, data) "
               "VALUES (%s, 'playtime_badge', 'Playtime badges', '{}')", (srv,))
    badge_type = int(one(db, "SELECT id FROM pulsestats_entity_types WHERE server_id = %s AND code = 'playtime_badge'", (srv,)))
    db.execute("INSERT IGNORE INTO pulsestats_info_definitions (server_id, entity_type_id, info_key, display_name, value_type, "
               "default_value) VALUES (%s, %s, 'stat', 'Stat', 'string', '\"\"')", (srv, badge_type))
    db.execute("INSERT IGNORE INTO pulsestats_stat_definitions (server_id, entity_type_id, stat_key, display_name, value_config) "
               "VALUES (%s, %s, 'active_playtime', 'Active play time', '{\"type\": \"duration\", \"initial\": 0}')",
               (srv, player_type_row))
    stat_info = int(one(db, "SELECT id FROM pulsestats_info_definitions WHERE entity_type_id = %s AND info_key = 'stat'", (badge_type,)))
    old_badges = [int(repo.get_or_create_entity(srv, badge_type, name)) for name in ("smoke_old", "smoke_own")]
    for badge, stat_key in zip(old_badges, ("playtime", "kills"), strict=True):
        db.execute("INSERT INTO pulsestats_info_values (entity_id, info_id, info_value) VALUES (%s, %s, %s)",
                   (badge, stat_info, json.dumps(stat_key)))
    for statement in split_sql_statements(BADGES_MIGRATION.read_text(encoding="utf8")):
        db.execute(statement)
    stats_now = [json.loads(one(db, "SELECT info_value FROM pulsestats_info_values WHERE entity_id = %s AND info_id = %s",
                                (badge, stat_info))) for badge in old_badges]
    db.execute("DELETE FROM pulsestats_entities WHERE id IN (%s, %s)", tuple(old_badges))
    check("a playtime badge moves to the active playtime (039), one on another stat stays",
          stats_now == ["active_playtime", "kills"], stats_now)
    # the award log and the medal table choose their page before reading names: against the awards themselves, in every
    # order, page after page and filter by filter
    given = db.fetch_all("SELECT a.id, a.award_key, a.rank_position AS place, a.value, a.entity_id, pe.kind, pe.ended_at, "
                         "e.type_id FROM pulsestats_awards a JOIN pulsestats_periods pe ON pe.id = a.period_id "
                         "JOIN pulsestats_entities e ON e.id = a.entity_id WHERE pe.server_id = %s", (srv,))
    ties = lambda row: (row["award_key"], row["place"], row["id"])
    log_orders = {"newest": lambda row: (-row["ended_at"].timestamp(), *ties(row)),
                  "oldest": lambda row: (row["ended_at"].timestamp(), *ties(row)),
                  "value": lambda row: (-row["value"], -row["ended_at"].timestamp(), *ties(row))}
    searches = [({}, lambda row: True), ({"rank": 1}, lambda row: row["place"] == 1),
                ({"period_kind": "map"}, lambda row: row["kind"] == "map"),
                ({"award_key": "best_killer"}, lambda row: row["award_key"] == "best_killer"),
                ({"type_id": given[0]["type_id"] if given else 0}, lambda row: row["type_id"] == given[0]["type_id"]),
                ({"winner": "ali"}, lambda row: row["entity_id"] == alice), ({"award_keys": ["none"]}, lambda row: False)]
    for order_name, sort_key in log_orders.items():
        for search, matches in searches:
            expected = [row["id"] for row in sorted(filter(matches, given), key=sort_key)]
            rows, total = web.list_awards(srv, sort=order_name, **search)
            paged = [row["id"] for n in range(len(expected)) for row in web.list_awards(srv, sort=order_name, limit=1, offset=n, **search)[0]]
            check(f"the award log, {order_name} first, {search or 'unfiltered'}: rows, pages and total", bool(given)
                  and [row["id"] for row in rows] == expected == paged and total == len(expected) == web.count_awards(srv, **search),
                  (rows, expected, paged, total))
    medals = {int(row["entity_id"]): (int(row["golds"]), int(row["podiums"])) for row in web.award_leaders(srv)[0]}
    check("the medal table counts every winner's firsts and placings", medals == {
        winner: (sum(row["place"] == 1 for row in given if row["entity_id"] == winner),
                 sum(row["entity_id"] == winner for row in given)) for winner in {row["entity_id"] for row in given}}, medals)
    podiums = web.latest_award_podiums(srv, 1)
    check("the trophy wall has each award's last podium, named", {row["award_key"] for row in podiums}
          == {row["award_key"] for row in given} and all(row["target_name"] and row["recency"] == 1 for row in podiums), podiums)
    # one award's own page, whose two queries no unit test sends to a real server either: the holders one
    # counts firsts with SUM(rank = 1) and reads the best winning value out of a CASE
    history, periods_total = web.award_history_periods(srv, "best_killer", 20)
    holders = {row["target_name"]: row for row in web.award_holders(srv, "best_killer", 10)}
    check("one award's history is the periods that gave it",
          periods_total == 1 and [r["id"] for r in history] == [period["id"]] if period else False, history)
    check("one award's rows alone are read for that history",
          {r["award_key"] for r in web.awards_of_periods([period["id"]], "best_killer")} == {"best_killer"}
          if period else False)
    check("who owns the award: Alice took its only first, with the value she won on",
          A in holders and int(holders[A]["won"]) == 1 and int(holders[A]["podiums"]) >= 1
          and float(holders[A]["best_value"]) == 3.0 and holders[A]["last_won"] is not None, holders)
    # the types a viewer may not see: every award query leaves their winners out, in its count too
    types = server.entity_manager.entity_types
    players_id = server.entity_manager.player_entity_type.id
    others = [type_id for type_id in types if type_id != players_id]
    read = {
        "log": lambda ids: web.list_awards(srv, exclude_types=ids),
        "leaders": lambda ids: web.award_leaders(srv, exclude_types=ids),
        "podiums": lambda ids: web.latest_award_podiums(srv, 3, ids),
        "periods": lambda ids: web.award_periods(srv, "map", 5, exclude_types=ids),
        "periods per map": lambda ids: web.award_periods(srv, "map", 5, True, ids),
        "history": lambda ids: web.award_history_periods(srv, "best_killer", exclude_types=ids),
        "holders": lambda ids: web.award_holders(srv, "best_killer", 10, ids),
    }
    nothing = {"log": ([], 0), "leaders": ([], 0), "history": ([], 0)}
    for name, query in read.items():
        check(f"award {name}: without the players there is none, without the other types they are all there",
              query([players_id]) == nothing.get(name, []) and query(others) == query([]) != nothing.get(name, []),
              (query([players_id]), query(others)))
    # a player who hid their rank: out of the holders and of the period's counters, and still in the log, flagged
    repo.update_player_privacy(alice, True, False)
    check("the daemon knows which winners hid", repo.hidden_players([alice, players_id + 10**6]) == {alice})
    check("a hidden player holds no award and has no counter for the public",
          A not in {r["target_name"] for r in web.award_holders(srv, "best_killer", 10, (), True)}
          and A in {r["target_name"] for r in web.award_holders(srv, "best_killer", 10)}
          and A not in {r["target_name"] for r in web.period_stats(period["id"], exclude_hidden_players=True)}
          and A in {r["target_name"] for r in web.period_stats(period["id"])})
    flagged = {name: {r["target_name"] for r in rows if r["hide_rank"]} for name, rows in (
        ("log", web.list_awards(srv)[0]), ("period", web.period_awards(period["id"])),
        ("periods", web.awards_of_periods([period["id"]])), ("podiums", web.latest_award_podiums(srv)),
        ("entities", web.entity_rows_by_ids([alice]).values()))}
    check("every award row says its winner hid", all(names == {A} for names in flagged.values()), flagged)
    check("a search by name does not find them, their public profile's tab does",
          web.list_awards(srv, winner=A, exclude_hidden_players=True)[1] == 0
          and web.list_awards(srv, target=A, exclude_hidden_profiles=True)[1] > 0)
    repo.update_player_privacy(alice, False, True)
    check("a hidden profile has no tab", web.list_awards(srv, target=A, exclude_hidden_profiles=True) == ([], 0))
    repo.update_player_privacy(alice, False, False)
    # the players page's ranking of one day: what a stat GAINED, summed in a derived table and joined after it,
    # which the memory repository of the unit tests cannot say MySQL accepts
    player_type = server.entity_manager.player_entity_type
    # everybody's favourites in one query each (api/web/favourites.py), against the players' own rows
    fav_rows = db.fetch_all("SELECT entity_id, value_int FROM pulsestats_stat_values WHERE stat_id = %s AND value_int > 0",
                            (kills.id,))
    seen = {int(row["entity_id"]) for row in db.fetch_all(
        "SELECT p.entity_id FROM pulsestats_players p JOIN pulsestats_entities e ON e.id = p.entity_id "
        "WHERE p.hide_rank = 0 AND p.hide_profile = 0 AND e.target_name NOT LIKE 'BOT%'")}
    check("the favourite by categorised stats",
          repo.favourites_by_stats([(kills.id, "ak47", 1.0)]) == {int(row["entity_id"]): "ak47" for row in fav_rows
                                                                  if int(row["entity_id"]) in seen}, fav_rows)
    fav_map = server.entity_manager.get_entity_type(code="map")
    # the time played on a map is the time playing: what the daemon counted, else the active part of the sessions
    played_there = lambda: {row["player_id"]: row["seconds"] for row in repo.breakdown_presence(srv, "map", fav_map.id, utcnow())}
    presence_now = utcnow().replace(microsecond=0)
    fav_period = repo.insert_period(srv, "map", repo.get_or_create_entity(srv, fav_map.id, "ze_active"), presence_now - timedelta(seconds=1000))
    db.execute("INSERT INTO pulsestats_period_players (period_id, player_id, active_seconds) VALUES (%s, %s, 123)", (fav_period, alice))
    check("the active seconds of a period come back", repo.load_period_players(fav_period) == {alice: 123}, repo.load_period_players(fav_period))
    before_active = played_there().get(alice, 0)
    db.execute("UPDATE pulsestats_period_players SET active_seconds = NULL WHERE period_id = %s", (fav_period,))
    away = repo.open_player_session(srv, alice, presence_now - timedelta(seconds=800))
    repo.close_player_session(away, presence_now, {"total": 800, "active": 200, "afk": 600, "spec": 0})
    repo.close_period(fav_period, presence_now, {}, [], [], [], [], server.entity_manager.player_entity_type.id)
    closed_row = lambda: int(one(db, "SELECT b.seconds FROM pulsestats_breakdown_players b JOIN pulsestats_entities e ON e.id = b.scope_entity_id "
                                     "WHERE e.target_name = 'ze_active' AND b.player_id = %s", (alice,)))
    check("the time played on a map is the active time", before_active == 123 and closed_row() == 200, (before_active, closed_row()))
    # a map that never had MinPlayers is no "times played" for its players, while it is on (its data has the payload of
    # its map_start) and once it closed
    times = lambda: {row["scope_target"]: row["periods"] for row in repo.breakdown_presence(srv, "map", fav_map.id, utcnow(), [alice])}
    quiet = repo.insert_period(srv, "map", repo.get_or_create_entity(srv, fav_map.id, "ze_quiet"), presence_now - timedelta(seconds=60))
    db.execute("INSERT INTO pulsestats_period_players (period_id, player_id, active_seconds) VALUES (%s, %s, 5)", (quiet, alice))
    times_live = times().get("ze_quiet")
    db.execute("UPDATE pulsestats_periods SET data = %s WHERE id = %s", ('{"uncounted": {"map": "ze_quiet"}}', quiet))
    times_waiting = times().get("ze_quiet")
    repo.close_period(quiet, presence_now, {"uncounted": True}, [], [], [], [], server.entity_manager.player_entity_type.id)
    check("a map without MinPlayers is not one more time played", (times_live, times_waiting, times().get("ze_quiet")) == (1, 0, 0),
          (times_live, times_waiting, times()))
    db.execute("DELETE b FROM pulsestats_breakdown_players b JOIN pulsestats_entities e ON e.id = b.scope_entity_id "
               "WHERE e.target_name = 'ze_quiet'")               # the checks below read alice's maps
    # migration 042 on totals from before it: each by the part of their sessions the player was active
    parts = db.fetch_one("SELECT SUM(JSON_EXTRACT(session_seconds, '$.active') + 0) AS a, SUM(JSON_EXTRACT(session_seconds, '$.total') + 0) AS t "
                         "FROM pulsestats_player_sessions WHERE player_id = %s AND JSON_EXTRACT(session_seconds, '$.active') IS NOT NULL", (alice,))
    db.execute("UPDATE pulsestats_breakdown_players SET seconds = 1000 WHERE player_id = %s", (alice,))
    db._run_statements(split_sql_statements((ROOT / "migrations" / "042_map_time_is_active.sql").read_text(encoding="utf-8")))
    check("the maps' totals become active time (042)", abs(closed_row() - 1000 * float(parts["a"]) / float(parts["t"])) <= 1, (closed_row(), parts))
    db.execute("DELETE FROM pulsestats_player_sessions WHERE id = %s", (away,))
    db.execute("DELETE FROM pulsestats_periods WHERE id = %s", (fav_period,))
    db.execute("DELETE FROM pulsestats_entities WHERE target_name = 'ze_active'")
    fav_presence = repo.breakdown_presence(srv, "map", fav_map.id, utcnow())
    fav_maps = repo.favourites_by_breakdown(srv, "map", fav_map.id, utcnow(), {"periods": 1.0, kills.id: 0.5}, {kills.id: 1.0})
    check("the favourite by breakdown", set(fav_maps) == {row["player_id"] for row in fav_presence} & seen
          and set(fav_maps.values()) <= {row["scope_target"] for row in fav_presence}, (fav_maps, fav_presence))
    together, together_stats = repo.breakdown_together(srv, "map", fav_map.id, utcnow(), list(seen), [kills.id])
    apart: dict = {}
    for row in repo.breakdown_stats(srv, "map", fav_map.id, list(seen)):
        if row["stat_id"] == kills.id:
            apart[row["scope_entity_id"]] = apart.get(row["scope_entity_id"], 0.0) + row["value"]
    check("the breakdowns of a group's players add up in the database",
          {row["scope_entity_id"]: row["value"] for row in together_stats} == apart
          and sum(row["periods"] for row in together) == sum(row["periods"] for row in fav_presence if row["player_id"] in seen),
          (together, together_stats, apart))
    gained, gained_total = web.period_ranking([period["id"]] if period else [], kills.id, player_type.id)
    check("a period's ranking is who gained the most in it, Alice first",
          gained_total >= 1 and gained[0]["target_name"] == A and float(gained[0]["value"]) == 3.0, gained)
    columns = web.period_gains_for([period["id"]] if period else [], [int(row["id"]) for row in gained], [kills.id])
    check("the other columns of that ranking are summed per player and stat",
          columns.get(int(gained[0]["id"]) if gained else 0, {}).get(kills.id) == 3.0, columns)
    # the arrow next to each value of the players list: what moved during the player's latest session, read
    # through a derived table of the latest session per player that only a real server confirms
    trend = web.session_stat_trends(srv, [alice], [kills.id], "map")
    check("a player's trend is what moved in their latest session (Alice +3 kills on the map)",
          trend == {alice: {kills.id: 3.0}}, trend)
    # the stat changes of one period (#500): the log, its reasons and the ranking of one, by the periods they are stored with
    family = web.period_family_ids(week["id"]) if week else []
    check("a period and the periods inside it", period is not None and family[:1] == [week["id"]] and period["id"] in family, family)
    changes, changes_total = web.player_stat_changes(srv, alice, kills.id, period_ids=family)
    reasons = web.player_stat_change_reasons(srv, alice, kills.id, period_ids=family)
    by_reason, _ = web.stat_change_ranking(srv, kills.id, "player_death", player_type.id, period_ids=family)
    check("the stat changes of a period: Alice's 3 kills", changes_total == len(changes) == 3
          and [(r["reason"], int(r["changes"])) for r in reasons] == [("player_death", 3)]
          and [(int(r["entity_id"]), int(r["changes"])) for r in by_reason] == [(alice, 3)], (changes, reasons, by_reason))
    check("none in a period that has none", web.player_stat_changes(srv, alice, kills.id, period_ids=[0]) == ([], 0))
    # the head-to-head of a comparison of players (GET .../players/compare): a derived table of one player's newest
    # participant rows (DISTINCT, ORDER BY, LIMIT) joined back to the participants and the events by key
    bob = int(one(db, "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = %s", (player_type.id, B)))
    duel_types = [server.event_manager.get_event_by_name(name).id for name in ("player_death", "player_infect")]
    duels, duels_capped = web.head_to_head(srv, [alice, bob], duel_types, "attacker", "victim")
    duel_counts = {int(row["event_type_id"]): int(row["times"]) for row in duels if int(row["attacker_id"]) == alice}
    check("what two players did to each other: Alice killed Bob 3 times and infected him twice",
          duel_counts == {duel_types[0]: 3, duel_types[1]: 2} and not duels_capped, duels)
    # a page of players in every order: the page is chosen in a derived table, then ordered again with its sessions
    orders = [(sort, {}) for sort in ("last_seen", "first_joined", "name", "activity")]
    orders.append(("stat", {"sort_stat_id": kills.id, "sort_column": kills.stat_type.column}))
    for sort, ranked_by in orders:
        whole, count = web.list_players(srv, player_type.id, sort=sort, **ranked_by)
        paged = [web.list_players(srv, player_type.id, sort=sort, limit=1, offset=n, **ranked_by)[0] for n in range(count)]
        check(f"the players by {sort}: page after page is the whole listing, with each one's sessions",
              count >= 2 and [row for rows in paged for row in rows] == whole
              and all(int(row["sessions_count"]) == int(one(db, "SELECT COUNT(*) FROM pulsestats_player_sessions WHERE "
                                                                "player_id = %s", (row["id"],))) for row in whole), whole)
    # what the players are ordered by for their playtime: the sums each row shows, 0 without a session
    played = {int(row["id"]): (int(row["playtime"]), int(row["active_playtime"])) for row in web.players_playtimes(player_type.id)}
    shown = web.players_activity(list(played))
    check("the players' playtimes, added up for their order, are the ones their rows show",
          alice in played and played == {one: tuple((shown.get(one) or {}).get(key, 0) for key in ("playtime", "active_playtime"))
                                         for one in played}, (played, shown))
    # the page read from its sort column's index (#752) is the page read as before: every order, both ways, page by
    # page, with filters, on players tied on every key - one last_seen, one first_joined, names that differ only by
    # case or a trailing space, equal values, a NULL value and none at all
    moment = utcnow().replace(microsecond=0) - timedelta(days=3)
    kdr = player_type.stats["kdr"]
    tie_ids = []
    for n in range(8):
        target = "BOT_smoke_tie" if n == 7 else f"smoke_tie_{n}"
        db.execute("INSERT INTO pulsestats_entities (server_id, type_id, target_name, data) VALUES (%s, %s, %s, '{}')",
                   (srv, player_type.id, target))
        entity = int(one(db, "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = %s",
                         (player_type.id, target)))
        tie_ids.append(entity)
        db.execute("INSERT INTO pulsestats_players (entity_id, current_name, first_joined, last_seen, hide_profile) "
                   "VALUES (%s, %s, %s, %s, %s)", (entity, ("Tie", "tie", "TIE ", "Zed")[n % 4],
                                                   moment - timedelta(days=400 + n % 2),
                                                   moment if n % 3 else moment - timedelta(days=200), int(n == 5)))
        if n % 4 != 3:
            db.execute("INSERT INTO pulsestats_stat_values (entity_id, stat_id, value_int) VALUES (%s, %s, %s)",
                       (entity, kills.id, None if n == 2 else n % 2))
            db.execute("INSERT INTO pulsestats_stat_values (entity_id, stat_id, value_real) VALUES (%s, %s, %s)",
                       (entity, kdr.id, 0.1 * (n % 3)))
    # one of them online, for the order by activity (the ones online first)
    db.execute("INSERT INTO pulsestats_player_sessions (server_id, player_id, connected_at, last_seen) "
               "VALUES (%s, %s, %s, %s)", (srv, tie_ids[4], moment, moment))
    walks: dict[str, list] = {"never": [], "whole": [], "bounded": []}
    page_from_index = web._page_from_index
    sorts = [("last_seen", {}), ("first_joined", {}), ("name", {}), ("activity", {}),
             ("stat", {"sort_stat_id": kills.id, "sort_column": kills.stat_type.column}),
             ("stat", {"sort_stat_id": kdr.id, "sort_column": "value_real"})]
    filters = [{}, {"include_hidden": True}, {"search": "tie"}, {"bots": False},
               {"rules": RankingRules(hide_bots=True, active_since=moment - timedelta(days=100))},
               {"seen_since": moment - timedelta(days=300)}]
    # the walk never tried, tried over the whole index (no bound), and stopped after 3 entries (bounded: some walks
    # come back whole, the others short)
    bounds = {"never": None, "whole": 10 ** 9, "bounded": 3}

    def listed(mode: str, **kwargs):
        web_repository_module.players_walk_bound = lambda *args: bounds[mode]
        web._page_from_index = lambda *args: walks[mode].append(page_from_index(*args)) or walks[mode][-1]
        whole = web.list_players(srv, player_type.id, limit=1000, **kwargs)
        return whole, [row for n in range(0, whole[1] + 2, 2)
                       for row in web.list_players(srv, player_type.id, limit=2, offset=n, **kwargs)[0]]

    same = []
    for sort, ranked_by in sorts:
        for descending in (True, False):
            for narrowed in filters:
                asked = dict(sort=sort, descending=descending, **ranked_by, **narrowed)
                before = listed("never", **asked)
                for mode in ("whole", "bounded"):
                    after = listed(mode, **asked)
                    same.append(before == after and [row for row in before[0][0]] == before[1])
                    if not same[-1]:
                        print("    differs:", mode, asked, [r["id"] for r in before[0][0]], [r["id"] for r in after[0][0]])
    # by kills from the lowest, the first entry of the index has no value (one tie player's is NULL): with the bound
    # there, the walk must not run to the far end - the page is read as before - while from the highest it walks
    by_kills = {"sort": "stat", "sort_stat_id": kills.id, "sort_column": kills.stat_type.column, "limit": 1}
    nulls_first = []
    for descending in (False, True):
        web_repository_module.players_walk_bound = lambda *args: None
        before = web.list_players(srv, player_type.id, descending=descending, **by_kills)
        web_repository_module.players_walk_bound = lambda *args: 0
        web._page_from_index = lambda *args: walks["never"].append(page_from_index(*args)) or walks["never"][-1]
        after = web.list_players(srv, player_type.id, descending=descending, **by_kills)
        nulls_first.append((walks["never"][-1] is not None, before == after))
    web_repository_module.players_walk_bound = players_walk_bound
    web._page_from_index = page_from_index
    check(f"a page from the index is the page read as before ({len(same)} listings, page by page)", all(same))
    check("...a stat from its lowest with no value at the bound is read as before, from its highest walked",
          nulls_first == [(False, True), (True, True)], nulls_first)
    check("...and it was read from the index, whole and bounded",
          sum(1 for walk in walks["whole"] if walk) >= 100 and sum(1 for walk in walks["bounded"] if walk) >= 10
          and sum(1 for walk in walks["bounded"] if walk is None) >= 10,
          {mode: (sum(1 for walk in found if walk), len(found)) for mode, found in walks.items()})
    db.execute(f"DELETE FROM pulsestats_entities WHERE id IN ({', '.join(['%s'] * len(tie_ids))})", tuple(tie_ids))
    # the global player search (GET /api/players/search): a prefix read of idx_players_name (migration 027), the
    # contains fallback with its NOT LIKE, both with the "!" escape, and the SteamID's exact probe
    by_prefix = web.search_players([player_type.id], name="ali")
    by_contains = web.search_players([player_type.id], name="lic")
    by_steam = web.search_players([player_type.id], steam64=B)
    check("the global search finds Alice by the start of her name, then inside it, and Bob by his SteamID",
          [row["target_name"] for row in by_prefix] == [A] and int(by_prefix[0]["match_rank"]) == 1
          and [row["target_name"] for row in by_contains] == [A] and int(by_contains[0]["match_rank"]) == 2
          and [row["target_name"] for row in by_steam] == [B], (by_prefix, by_contains, by_steam))
    # #778: a name she used before finds her (case-blind, though the history is utf8mb4_bin), and an address she
    # had finds her for whoever may search addresses - in the global search and in a server's Players listing
    alice_id = int(one(db, "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = %s",
                       (player_type.id, A)))
    repo.record_player_change(alice_id, "name", "SmokeOldAlias")
    repo.record_player_change(alice_id, "ip", "198.51.100.77")
    by_alias = web.search_players([player_type.id], name="oldalias", include_hidden=True)
    by_ip = web.search_players([player_type.id], name="198.51.100", include_hidden=True, ip="198.51.100")
    by_whole_ip = web.search_players([player_type.id], name="198.51.100.77", include_hidden=True, ip="198.51.100.77")
    check("the global search finds Alice by an old name and by an address she had",
          [(row["target_name"], int(row["match_rank"]), row["matched_on"], row["matched_value"]) for row in by_alias]
          == [(A, 3, "old_name", "SmokeOldAlias")]
          and [(row["target_name"], int(row["match_rank"]), row["matched_value"]) for row in by_ip]
          == [(A, 1, "198.51.100.77")]
          and [int(row["match_rank"]) for row in by_whole_ip] == [0], (by_alias, by_ip, by_whole_ip))
    listed_alias = web.list_players(srv, player_type.id, search="OLDALIAS", include_hidden=True)
    listed_ip = web.list_players(srv, player_type.id, search="198.51.100.7", include_hidden=True, search_ips=True)
    unlisted_ip = web.list_players(srv, player_type.id, search="198.51.100.7", include_hidden=True)
    check("a server's Players listing finds her by an old name, and by an address only when asked to",
          [row["target_name"] for row in listed_alias[0]] == [A] and listed_alias[1] == 1
          and [row["target_name"] for row in listed_ip[0]] == [A] and unlisted_ip[0] == [],
          (listed_alias, listed_ip, unlisted_ip))
    plan = db.fetch_all("EXPLAIN SELECT pc.player_id FROM pulsestats_player_changes pc "
                        "WHERE pc.changed_key = 'ip' AND pc.changed_value LIKE %s", ("198.51.%",))
    check("an address in the history is read from an index (migration 034)",
          any("idx_player_change_value" in str(row.get("possible_keys") or "") for row in plan), plan)
    db.execute("DELETE FROM pulsestats_player_changes WHERE player_id = %s "
               "AND changed_value IN ('SmokeOldAlias', '198.51.100.77')", (alice_id,))
    # the countries listing (#152, #162): how many entities hold each row's name in an info, and what they did
    # together, from ONE derived table grouped once (a correlated count per row read the whole info per row). The
    # weapon's slot stands in for a player's country: for a moment ak47's slot names the map.
    weapon_type, map_type = (server.entity_manager.get_entity_type(code=code) for code in ("weapon", "map"))
    slot_info, weapon_kills = weapon_type.infos["slot"], weapon_type.stats["kills"]
    ak47_id = int(one(db, "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = 'ak47'", (weapon_type.id,)))
    saved_slot = one(db, "SELECT info_value FROM pulsestats_info_values WHERE entity_id = %s AND info_id = %s", (ak47_id, slot_info.id))
    db.execute("UPDATE pulsestats_info_values SET info_value = %s WHERE entity_id = %s AND info_id = %s",
               (json.dumps("ze_smoke"), ak47_id, slot_info.id))
    listed, listed_total = web.list_entities(map_type.id, holders_info_id=slot_info.id,
                                             holders_sort=(weapon_kills.id, weapon_kills.stat_type.column, 0, "SUM"))
    by_name = {row["target_name"]: row for row in listed}
    check("a listing counts the holders of each row and adds up what they did (ak47 holds ze_smoke, 3 kills)",
          listed_total >= 1 and int(by_name["ze_smoke"]["holders"]) == 1 and float(by_name["ze_smoke"]["holders_total"]) == 3.0,
          listed)
    # the filters of an info (?info_filter=): each op's condition on a real server, a row nobody wrote being the initial value
    kept = [InfoFilter(slot_info.id, op, values, "") for op, values in (
        ("has", ("SMOKE",)), ("is", ("ZE_smoke", "x")), ("not", ("other",)), ("lacks", ("100%",)), ("filled", ()))]
    check("every text filter of an info finds the weapon that holds it",
          "ak47" in [row["target_name"] for row in web.list_entities(weapon_type.id, info_filters=kept, limit=500)[0]])
    check("...and an unwritten info is its initial value, a number compared as one",
          "ak47" not in [row["target_name"] for row in web.list_entities(
              weapon_type.id, info_filters=[InfoFilter(slot_info.id, "empty", (), "")], limit=500)[0]]
          and web.list_entities(weapon_type.id, info_filters=[InfoFilter(0, "max", (3.0,), 2, True)])[1]
          == web.list_entities(weapon_type.id)[1])
    check("the values an info filter offers", "ze_smoke" in [row["value"] for row in web.info_choices(slot_info.id)])
    # the members of a group by their info's value (migration 020): value_key and its index, for `get group(s)`
    check("value_key is the unquoted value", one(db, "SELECT value_key FROM pulsestats_info_values WHERE entity_id = %s "
                                                      "AND info_id = %s", (ak47_id, slot_info.id)) == "ze_smoke")
    check("a group's members by its value", repo.info_holder_ids(slot_info.id, "ze_smoke") == [ak47_id]
          and web.info_holder_ids(slot_info.id, "ze_smoke") == [ak47_id])
    groups = {row["target_name"]: row for row in repo.group_totals(slot_info.id, weapon_kills.id, weapon_kills.stat_type)}
    check("every group with its members and what they did", int(groups["ze_smoke"]["members"]) == 1
          and float(groups["ze_smoke"]["value"]) == 3.0, groups)
    together = repo.holders_stat_totals(slot_info.id, [weapon_kills.id], ["ze_smoke"])
    check("one group's stats together", together.get("ze_smoke", {}).get(weapon_kills.id, {}).get("valued") == 1, together)
    best = web.group_best(slot_info.id, "ze_smoke", [weapon_kills.id], 3, True, RankingRules(hide_bots=True, active_since=utcnow()))
    check("the best of a group in every stat", [(row["target_name"], float(row["value"]), int(row["place"]))
                                                for row in best.get(weapon_kills.id, [])] == [("ak47", 3.0, 1)], best)
    check("the members of it a ranking counts", [row["id"] for row in web.group_ranked(slot_info.id, "ze_smoke")] == [ak47_id])
    check("how many hold each value", web.players_per_info_value(slot_info.id, ["ze_smoke"]) == {"ze_smoke": 1})
    # the ranking of one reason: added up first, then who may be ranked, counted by a window in the same pass
    players_id = server.entity_manager.player_entity_type.id
    added_up = {int(row["entity_id"]): (float(row["total"]), int(row["changes"])) for row in db.fetch_all(
        "SELECT entity_id, SUM(delta) AS total, COUNT(*) AS changes FROM pulsestats_stat_changes sc WHERE server_id = %s "
        "AND stat_id = %s AND reason = 'player_death' GROUP BY entity_id", (srv, kills.id))}
    ranking, ranked = web.stat_change_ranking(srv, kills.id, "player_death", players_id)
    everything, _ = web.stat_change_ranking(srv, kills.id, None, players_id)
    check("the ranking of the whole log, read in its own order",
          bool(everything) and int(everything[0]["entity_id"]) == int(ranking[0]["entity_id"]), everything)
    check("the ranking of a reason", ranked == len(added_up) > 0 and added_up == {
        int(row["entity_id"]): (float(row["total"]), int(row["changes"])) for row in ranking}, (ranking, added_up))
    check("a page past its end still says how many there are",
          web.stat_change_ranking(srv, kills.id, "player_death", players_id, "lost", 50, 50) == ([], ranked))
    db.execute("UPDATE pulsestats_info_values SET info_value = %s WHERE entity_id = %s AND info_id = %s",
               (saved_slot, ak47_id, slot_info.id))
    listed, _ = web.list_entities(map_type.id, holders_info_id=slot_info.id)
    check("a row nobody holds is still listed, at 0", [int(row["holders"]) for row in listed if row["target_name"] == "ze_smoke"] == [0],
          listed)
    # a ranking by a formula: the ids a listing keeps (many in a row), then the rows of one page of them
    player_type = server.entity_manager.player_entity_type
    everyone, _ = web.list_players(srv, player_type.id, include_hidden=True, limit=1000)
    found, count = web.list_players(srv, player_type.id, include_hidden=True, ids_only=True)
    check("the ids of a listing are its rows'", count == len(everyone) > 1
          and {row["id"] for row in found} == {row["id"] for row in everyone}
          == {row["id"] for row in web.list_entities(player_type.id, ids_only=True)[0]}
          == {row["id"] for row in web.entities_of_type(player_type.id)}, found)
    some = [row["id"] for row in everyone[:1]]
    check("a listing narrowed to a page of ids",
          [row["id"] for row in web.list_players(srv, player_type.id, include_hidden=True, entity_ids=some)[0]] == some
          == [row["id"] for row in web.list_entities(player_type.id, entity_ids=some)[0]])
    # a group's charts and days (#385): its members' rows, the periods picked first (EXISTS, STRAIGHT_JOIN)
    bob = int(one(db, "SELECT id FROM pulsestats_entities WHERE target_name = %s", (B,)))
    members = [alice, bob]
    kinds = web.entity_history_kinds(members, [kills.id], server_id=srv)
    check("a group's chart kinds say which kinds its members have rows under", kinds.get("map") == 1, kinds)
    drawn = web.entity_stat_history(members, [kills.id], "map", 30, server_id=srv)
    check("a group's chart sums its members' rows of the last periods", [(int(r["period_id"]), float(r["value"])) for r in drawn]
          == [(period["id"], 3.0)] if period else False, drawn)
    summed = web.entity_period_stats(members, [period["id"]] if period else [])
    check("a group's day sums its members' rows of those periods",
          [float(r["value"]) for r in summed if int(r["stat_id"]) == kills.id] == [3.0], summed)
    # the dashboard's last day of play (#341): the sessions still open or ended inside the window, the query
    # idx_sessions_open answers; one that ended before it is not counted, one that started and ended in it is
    before = web.activity_since([srv], 24)
    now = utcnow().replace(microsecond=0)
    old_and_recent = ((now - timedelta(days=3), now - timedelta(days=2)), (now - timedelta(hours=2), now - timedelta(hours=1)))
    for connected, disconnected in old_and_recent:
        db.execute("INSERT INTO pulsestats_player_sessions (server_id, player_id, connected_at, disconnected_at, "
                   "last_seen, session_seconds) VALUES (%s, %s, %s, %s, %s, %s)",
                   (srv, alice, connected, disconnected, disconnected, json.dumps({"total": 60})))
    after = web.activity_since([srv], 24)
    check("the last day's sessions are the open ones and those that ended in it, not older ones",
          after["sessions"] == before["sessions"] + 1 and after["playtime"] == before["playtime"] + 60, (before, after))
    db.execute("DELETE FROM pulsestats_player_sessions WHERE server_id = %s AND player_id = %s AND connected_at IN (%s, %s)",
               (srv, alice, old_and_recent[0][0], old_and_recent[1][0]))
    # a crash: the session left open is closed at its last heartbeat, with the active time known then
    played_before = web.players_activity([alice])[alice]
    crashed = repo.open_player_session(srv, alice, now - timedelta(minutes=10))
    repo.touch_sessions(now - timedelta(minutes=5), {crashed: {"total": 300, "active": 200, "afk": 100, "spec": 0}})
    check("an open session is in no playtime yet", web.players_activity([alice])[alice]["playtime"] == played_before["playtime"])
    unseen = repo.open_player_session(srv, bob, now)                           # no heartbeat yet
    active_stat = int(one(db, "SELECT id FROM pulsestats_stat_definitions WHERE server_id = %s AND stat_key = 'active_playtime'", (srv,)))
    active_of = lambda: int(one(db, "SELECT COALESCE(MAX(value_int), 0) FROM pulsestats_stat_values WHERE entity_id = %s AND stat_id = %s",
                                (alice, active_stat)))
    active_before = active_of()
    repo.close_stale_sessions(srv, {active_stat: "active"})
    check("...which is added to the stat that counts it", active_of() == active_before + 200, (active_before, active_of()))
    # migration 041: the stat catches up with the sessions, only where it adds the visits up, and is never lowered
    db.execute("UPDATE pulsestats_stat_values SET value_int = 1 WHERE entity_id = %s AND stat_id = %s", (alice, active_stat))
    catch_up = split_sql_statements((ROOT / "migrations" / "041_active_playtime_from_sessions.sql").read_text(encoding="utf-8"))
    db._run_statements(catch_up)
    untouched = active_of()
    db.execute("UPDATE pulsestats_stat_definitions SET value_config = JSON_MERGE_PATCH(value_config, "
               "'{\"events\": {\"player_disconnect\": {\"increment\": \"event.playtime\"}}}') WHERE id = %s", (active_stat,))
    db._run_statements(catch_up)
    caught_up = active_of()
    db.execute("UPDATE pulsestats_stat_values SET value_int = 999999 WHERE entity_id = %s AND stat_id = %s", (alice, active_stat))
    db._run_statements(catch_up)
    check("the active playtime stat catches up with the sessions (041)",
          (untouched, caught_up, active_of()) == (1, int(web.players_activity([alice])[alice]["active_playtime"]), 999999),
          (untouched, caught_up, active_of()))
    ladder_rows, ladder_values = repo.load_ladder_players(server.entity_manager.player_entity_type.id, stat_info, [active_stat])
    check("the players and what their badges are worked out from",
          ladder_values.get(alice) == {active_stat: 999999.0} and alice in {row["id"] for row in ladder_rows}, ladder_values)
    db.execute("DELETE FROM pulsestats_stat_values WHERE entity_id = %s AND stat_id = %s", (alice, active_stat))
    stale = {int(row["id"]): json.loads(row["session_seconds"]) for row in db.fetch_all(
        "SELECT id, session_seconds FROM pulsestats_player_sessions WHERE id IN (%s, %s)", (crashed, unseen))}
    played = web.players_activity([alice])[alice]
    check("a session a crash left open keeps its active time",
          stale == {crashed: {"total": 300, "active": 200, "afk": 100, "spec": 0, "aborted": True}, unseen: {"total": 0, "aborted": True}}
          and int(played["playtime"]) == int(played_before["playtime"]) + 300
          and int(played["active_playtime"]) == int(played_before["active_playtime"]) + 200, (stale, played_before, played))
    db.execute("DELETE FROM pulsestats_player_sessions WHERE id IN (%s, %s)", (crashed, unseen))
    # #737: the IP match reads the players of a server by their last address (Alice and Bob connected from the same
    # one), and a session opened for a client Steam had not validated says how, until Steam validates them
    sharing = repo.players_with_ip(server.entity_manager.player_entity_type.id, "10.0.0.1", 2)
    check("the players whose last address it is, at most two", sorted(row["target_name"] for row in sharing) == sorted([A, B])
          and all({"entity_id", "hide_rank", "hide_profile", "last_seen"} <= set(row) for row in sharing), sharing)
    check("an address nobody has is nobody", repo.players_with_ip(server.entity_manager.player_entity_type.id, "192.0.2.99", 2) == [])
    # bots with Alice's address are left out by the query itself, before its limit (#737 review), and the lookup is
    # read from idx_players_current_ip (migration 033), whoever causes it
    player_type_id = server.entity_manager.player_entity_type.id
    bots = []
    for name in ("BOT_Smoke1", "BOT_Smoke2"):
        db.execute("INSERT INTO pulsestats_entities (server_id, type_id, target_name, data) VALUES (%s, %s, %s, '{}')",
                   (srv, player_type_id, name))
        bots.append(int(one(db, "SELECT id FROM pulsestats_entities WHERE type_id = %s AND target_name = %s",
                            (player_type_id, name))))
        repo.upsert_player_profile(bots[-1], name, "192.0.2.61")
    alice_name = one(db, "SELECT current_name FROM pulsestats_players WHERE entity_id = %s", (alice,))
    alice_ip = one(db, "SELECT current_ip FROM pulsestats_players WHERE entity_id = %s", (alice,))
    repo.upsert_player_profile(alice, alice_name, "192.0.2.61")
    with_bots = repo.players_with_ip(player_type_id, "192.0.2.61", 2)
    check("the bots of an address are left out before the limit", [row["target_name"] for row in with_bots] == [A],
          with_bots)
    plan = db.fetch_all("EXPLAIN SELECT p.entity_id FROM pulsestats_players p WHERE p.current_ip = %s", ("192.0.2.61",))
    check("the players of one address are read from an index",
          any("idx_players_current_ip" in str(row.get("possible_keys") or "") for row in plan), plan)
    repo.upsert_player_profile(alice, alice_name, alice_ip)
    db.execute(f"DELETE FROM pulsestats_entities WHERE id IN ({', '.join(['%s'] * len(bots))})", tuple(bots))
    guessed = repo.open_player_session(srv, alice, now, "ip_match")
    marks = lambda: {int(row["id"]): row["identified_by"] for row in web.player_sessions(alice, 100)}
    before_validation = marks()
    repo.set_session_identified_by(guessed, None)
    check("a session says how it was opened, and Steam validating them clears it",
          before_validation.get(guessed) == "ip_match" and marks().get(guessed) is None, (before_validation, marks()))
    db.execute("DELETE FROM pulsestats_player_sessions WHERE id = %s", (guessed,))
    # PeriodCleanupTimeDays: the map ended 100 days ago -> its details go, the period and its awards stay
    pid = period["id"] if period else 0
    details = lambda p: int(one(db, "SELECT (SELECT COUNT(*) FROM pulsestats_period_stats WHERE period_id = %s) + "
                                    "(SELECT COUNT(*) FROM pulsestats_period_infos WHERE period_id = %s) + "
                                    "(SELECT COUNT(*) FROM pulsestats_period_players WHERE period_id = %s)", (p, p, p)))
    db.execute("UPDATE pulsestats_periods SET ended_at = ended_at - INTERVAL 100 DAY WHERE id = %s", (pid,))
    week_rows = details(week["id"]) if week else 0
    deleted = repo.cleanup_period_details(90, batch_size=2, periods_per_batch=1)   # several batches, a cursor
    check("old period details deleted in batches", deleted > 2 and details(pid) == 0, (deleted, details(pid)))
    check("the period, its summary and its awards are kept", int(one(db, "SELECT COUNT(*) FROM pulsestats_awards WHERE period_id = %s", (pid,))) == len(awards)
          and one(db, "SELECT data FROM pulsestats_periods WHERE id = %s", (pid,)) is not None)
    check("an open period keeps its details", week_rows > 0 and details(week["id"]) == week_rows, week_rows)

    print("5. restart: everything is reloaded from MySQL")
    await handler.shutdown()
    config2 = Config.from_env()
    config2.set("PulseStats.port", 0)
    handler2 = PulseStatsHandler(config2, repository=Repository(DatabaseHandler(config2)))
    await handler2.start()
    em2 = handler2.server_manager.get_server_by_id(srv).entity_manager
    ak47 = em2.get_entity_type(code="weapon").get_entity_by_targetname("ak47")
    check("weapons and maps are loaded at startup", ak47 is not None and ak47.get_stat_value("kills") == 3
          and em2.get_entity_type(code="map").get_entity_by_targetname("ze_smoke") is not None, ak47)
    check("players are not loaded at startup", not em2.player_entity_type.entities, list(em2.player_entity_type.entities))
    client, hello = await Client.connect(handler2.server.bound_port, TOKEN)
    check("last_seq survives the restart", hello.get("last_seq") == seq, hello)
    reply = await client.request("get", get={"type": "entity", "entity_type": "player", "target_name": A})
    check("stats reload from MySQL", reply["success"] and reply["data"]["stats"].get("kills") == 3, reply)
    check("main_player_stat read with the server", handler2.server_manager.get_server_by_id(srv).main_player_stat == "kills")
    handler2.server_manager.get_server_by_id(srv).name_from_hostname = True
    await client.request("push", push={"type": "server", "server": {"hostname": "Smoke é #1"}})
    check("the hostname is saved as the server's name",
          one(db, "SELECT name FROM pulsestats_servers WHERE id = %s", (srv,)) == "Smoke é #1")
    reply = await client.request("get", get={"type": "leaderboard"})
    check("leaderboard by the main stat", reply["success"] and reply["data"]["stat_key"] == "kills"
          and [(r["target_name"], r["name"], r["value"]) for r in reply["data"]["rows"]] == [(A, "Alice", 3)], reply)
    await client.close()
    await handler2.shutdown()

    print()
    print("ALL CHECKS PASSED" if not failures else f"{len(failures)} CHECK(S) FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
