#!/usr/bin/env python3
"""
tools/load_test.py - many fake game servers against one daemon, to see where it starts to lag.

Each fake server connects with its own token, announces its players (bots: BOT_<n>), opens a map and then
sends, every `--tick` seconds, what pulsestats_css sends for a busy deathmatch: the added-up `player_hurt`
lines and `weapon_fire` shots of the last interval, and the kills (`player_death`, which the css_default pack
answers with a report and a chat notification). It measures how long the daemon takes to answer each push.

    python tools/load_test.py --servers 8 --players 30 --kills 2 --seconds 120 \\
        --host 127.0.0.1 --port 27132 --token-prefix load-token-

The servers must exist with the tokens `<token-prefix>1` .. `<token-prefix>N` and the css_default pack applied
(the panel's "Load a pack", or tools/clone_defaults.sql), with IncludeBotsPlayers / IncludeBotsInvoled on, since
the players are bots. Use a database you do not mind: every run adds events and stats.

The numbers to read are the push latency percentiles and `slow` (pushes over 100 ms): a game plugin sends a push
every 0.25 s and waits for nothing, so a daemon that answers late does not lag the game server, but its queue
grows, and replies that pile up arrive in bursts the game thread has to decode in one frame. Standard library only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import struct
import time


class FakeServer:
    """One game server: its connection, its players, and the latencies of its pushes."""

    def __init__(self, args: argparse.Namespace, index: int):
        self.args = args
        self.index = index
        self.players = [f"BOT_load{index}_{n}" for n in range(args.players)]
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.request_id = 0
        self.seq = 0
        self.pending: dict[int, float] = {}            # request id -> time it was sent
        self.latencies: list[float] = []
        self.timeline: list[tuple[float, float]] = []      # (sent at, latency), for --timeline
        self.events = 0
        self.errors = 0
        self.reply_bytes = 0

    async def send(self, payload: dict) -> int:
        self.request_id += 1
        payload = {"request_id": self.request_id, **payload}
        data = json.dumps(payload, separators=(",", ":")).encode()
        assert self.writer is not None
        self.writer.write(struct.pack(">I", len(data)) + data)
        self.pending[self.request_id] = time.perf_counter()
        await self.writer.drain()
        return self.request_id

    async def read_frame(self) -> dict:
        assert self.reader is not None
        header = await self.reader.readexactly(4)
        body = await self.reader.readexactly(struct.unpack(">I", header)[0])
        self.reply_bytes += len(body) + 4
        return json.loads(body)

    async def reader_loop(self) -> None:
        while True:
            try:
                message = await self.read_frame()
            except (asyncio.IncompleteReadError, ConnectionError):
                return
            sent = self.pending.pop(message.get("request_id", -1), None)
            if sent is not None:
                self.latencies.append(time.perf_counter() - sent)
                self.timeline.append((sent, time.perf_counter() - sent))
            if message.get("success") is False or (message.get("data") or {}).get("errors"):
                self.errors += 1

    async def connect(self) -> None:
        self.reader, self.writer = await asyncio.open_connection(self.args.host, self.args.port)
        hello = json.dumps({"token": f"{self.args.token_prefix}{self.index}", "version": 1}).encode()
        self.writer.write(struct.pack(">I", len(hello)) + hello)
        await self.writer.drain()
        handshake = await self.read_frame()
        if not handshake.get("success"):
            raise SystemExit(f"server {self.index}: handshake refused: {handshake}")
        self.seq = int(handshake.get("last_seq") or 0)
        asyncio.get_running_loop().create_task(self.reader_loop())
        for userid, player in enumerate(self.players, 1):
            await self.send({"method": "push", "push": {"type": "player", "action": "connect", "player": {
                "unique_id": player, "name": player[4:], "userid": userid, "bot": True}}})
        await self.push([self.event("map_start", {"map": self.args.map, "is_change": False})])
        teams = []
        for n, player in enumerate(self.players):
            teams.append(self.event("player_team", {"player": player, "team": "t" if n % 2 else "ct",
                                                    "oldteam": "none"}))
        await self.push(teams)

    def event(self, name: str, data: dict) -> dict:
        self.seq += 1
        return {"name": name, "seq": self.seq, "time": int(time.time()), "data": data}

    async def push(self, events: list[dict]) -> None:
        for start in range(0, len(events), 100):            # the core's PS_EVENTS_PER_PUSH
            chunk = events[start:start + 100]
            self.events += len(chunk)
            await self.send({"method": "push", "push": {"type": "event", "events": chunk}})

    def one_tick(self) -> list[dict]:
        """What pulsestats_css sends for one interval of a busy deathmatch, for every player."""
        args, events = self.args, []
        for player in self.players:
            events.append(self.event("weapon_fire", {"attacker": player, "shots": random.randint(1, 12),
                                                     "map": args.map}))
            if random.random() < args.hit_lines:
                victim = random.choice(self.players)
                if victim != player:
                    events.append(self.event("player_hurt", {
                        "attacker": player, "victim": victim, "damage": random.randint(10, 120),
                        "hits": random.randint(1, 4), "hitgroup": random.randint(1, 7), "map": args.map}))
        for _ in range(_poisson(args.kills * args.tick)):
            attacker, victim = random.sample(self.players, 2)
            events.append(self.event("player_death", {
                "attacker": attacker, "victim": victim, "weapon": random.choice(_WEAPONS),
                "headshot": random.random() < 0.3, "attacker_present": True, "map": args.map}))
        return events

    async def run(self, deadline: float) -> None:
        while time.perf_counter() < deadline:
            started = time.perf_counter()
            await self.push(self.one_tick())
            await asyncio.sleep(max(0.0, self.args.tick - (time.perf_counter() - started)))
        await asyncio.sleep(2.0)                             # the last replies
        assert self.writer is not None
        self.writer.close()


_WEAPONS = ["ak47", "m4a1", "awp", "deagle", "usp", "glock", "p90", "mp5navy", "m3", "hegrenade", "knife"]


def _poisson(mean: float) -> int:
    """Kills per tick: Knuth's method is plenty for means this small."""
    limit, count, product = pow(2.718281828459045, -mean), 0, random.random()
    while product > limit:
        count += 1
        product *= random.random()
    return count


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * len(ordered)))] if ordered else 0.0


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=27132)
    parser.add_argument("--token-prefix", default="load-token-")
    parser.add_argument("--servers", type=int, default=4)
    parser.add_argument("--players", type=int, default=30)
    parser.add_argument("--kills", type=float, default=1.5, help="kills per second on each server")
    parser.add_argument("--hit-lines", type=float, default=0.5,
                        help="chance a player has a player_hurt line in an interval")
    parser.add_argument("--tick", type=float, default=0.25, help="seconds between two pushes (the core's timer)")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--map", default="de_load")
    parser.add_argument("--timeline", action="store_true", help="print when the slow pushes were sent")
    args = parser.parse_args()

    servers = [FakeServer(args, index) for index in range(1, args.servers + 1)]
    connecting = time.perf_counter()
    for server in servers:
        await server.connect()
    for _ in range(600):                                     # the players' connects and the map, answered
        if not any(server.pending for server in servers):
            break
        await asyncio.sleep(0.05)
    print(f"connected {args.servers} server(s) and {args.servers * args.players} player(s) in "
          f"{time.perf_counter() - connecting:.1f} s")
    for server in servers:                                   # measure the steady state, not the connects
        server.latencies.clear()
        server.timeline.clear()
        server.events = 0
        server.reply_bytes = 0
    started = time.perf_counter()
    await asyncio.gather(*(server.run(started + args.seconds) for server in servers))
    elapsed = time.perf_counter() - started

    latencies = [value for server in servers for value in server.latencies]
    events = sum(server.events for server in servers)
    print(f"{args.servers} server(s) x {args.players} player(s), {elapsed:.0f} s: {events} events "
          f"({events / elapsed:.0f}/s), {len(latencies)} replies, "
          f"{sum(s.reply_bytes for s in servers) / elapsed / 1024:.1f} KiB/s of replies, "
          f"{sum(s.errors for s in servers)} with errors, {sum(len(s.pending) for s in servers)} unanswered")
    if latencies:
        ms = [value * 1000 for value in latencies]
        print(f"push latency ms: median {statistics.median(ms):.1f}  p95 {_percentile(ms, 0.95):.1f}  "
              f"p99 {_percentile(ms, 0.99):.1f}  max {max(ms):.1f}  slow(>100ms) {sum(v > 100 for v in ms)}")
    if args.timeline:
        slow = sorted((sent - started, latency * 1000) for server in servers for sent, latency in server.timeline
                      if latency > 0.1)
        print("slow pushes (sent at s: ms):", "  ".join(f"{at:.1f}: {ms:.0f}" for at, ms in slow))


if __name__ == "__main__":
    asyncio.run(main())
