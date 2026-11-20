#!/usr/bin/env python3
"""
pulsestats_test_client.py - pretends to be a game server (what your SourceMod plugin will do)
and checks that PulseStats tracks it. Standard library only.

    python pulsestats_test_client.py --token test-token-1
    python pulsestats_test_client.py --host 127.0.0.1 --port 27132 --token test-token-1

Run it against a daemon whose server row has token_hash = SHA2('<that token>', 256) and a game with
short_name 'css' whose defaults (games/css_default.json) are cloned to that server. Exit code 0 = everything tracked correctly.
The two fake players use made-up SteamID64s; each run adds to their stats (the checks use differences).
"""
import argparse
import json
import socket
import struct
import sys
import time

A, B = "76561198000000001", "76561198000000002"     # fake SteamID64s


class Client:
    """Framing: 4 bytes big-endian length + UTF-8 JSON object, both directions."""

    def __init__(self, host, port, timeout=10):
        self.sock = socket.create_connection((host, port), timeout)
        self.rid = 0

    def _read(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("server closed the connection")
            data += chunk
        return data

    def send(self, obj):
        payload = json.dumps(obj).encode()
        self.sock.sendall(struct.pack(">I", len(payload)) + payload)

    def recv(self):
        (length,) = struct.unpack(">I", self._read(4))
        return json.loads(self._read(length))

    def request(self, method, **body):
        """request('push', push={...}) -> response dict ({'success': ..., 'data'/'error': ...})."""
        self.rid += 1
        self.send({"request_id": self.rid, "method": method, **body})
        reply = self.recv()
        assert reply["request_id"] == self.rid, f"unexpected reply {reply}"
        return reply


failures = 0


def check(name, ok, detail=""):
    global failures
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"   {detail}" if detail and not ok else ""))
    failures += 0 if ok else 1


def stats_of(client, target):
    reply = client.request("get", get={"type": "entity", "entity_type": "player", "target_name": target})
    if not reply["success"]:
        sys.exit(f"get entity failed: {reply['error']}")
    return reply["data"]["stats"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=27132)
    ap.add_argument("--token", default="test-token-1")
    args = ap.parse_args()

    try:
        c = Client(args.host, args.port)
    except OSError as e:
        sys.exit(f"Cannot connect to {args.host}:{args.port}: {e}  (is the daemon running? is the IP whitelisted?)")

    print("1. handshake")
    c.send({"token": args.token, "version": 1})
    hello = c.recv()
    check("token accepted", hello.get("success") is True, str(hello))
    if not hello.get("success"):
        sys.exit(1)
    seq = hello["last_seq"]            # IMPORTANT: continue numbering after the daemon's last_seq
    print(f"     server id={hello['id']}  last_seq={seq}  heartbeat every {hello['heartbeat']:.0f}s")

    print("2. players connect (fires the built-in player_connect event)")
    for uid, name, userid in ((A, "Alice", 101), (B, "Bob", 102)):
        r = c.request("push", push={"type": "player", "action": "connect",
                                    "player": {"unique_id": uid, "name": name, "ip": "127.0.0.1:27005", "userid": userid}})
        check(f"{name} accepted", r["success"] and r["data"]["accepted"] == 1, str(r))
    c.request("push", push={"type": "server", "server": {"max_players": 24}})
    r = c.request("push", push={"type": "info", "entity_type": "server", "info_key": "current_map", "value": "de_dust2"})
    check("current map set (the pack's server.current_map info)", r["success"], str(r))

    before = {A: stats_of(c, A), B: stats_of(c, B)}
    if "kills" not in before[A]:
        sys.exit("Stat 'kills' does not exist: import games/css_default.json into the defaults and clone them to this server (README)")

    print("3. events (A kills B twice, B kills A once)")

    def death(attacker, victim, headshot=False, weapon="ak47"):
        nonlocal seq
        seq += 1
        return {"name": "player_death", "seq": seq, "time": time.time(),
                "data": {"attacker": attacker, "victim": victim, "weapon": weapon, "headshot": headshot}}

    first = death(A, B, headshot=True)
    r = c.request("push", push={"type": "event", "events": [first, death(A, B), death(B, A)]})
    check("3 events processed", r["success"] and r["data"]["processed"] == 3 and not r["data"]["errors"], str(r))

    print("4. duplicate (same seq again) and a bad event")
    r = c.request("push", push={"type": "event", "events": [first]})
    check("duplicate ignored", r["data"]["duplicates"] == 1 and r["data"]["processed"] == 0, str(r))
    r = c.request("push", push={"type": "event", "events": [{"name": "no_such_event", "data": {}}]})
    check("unknown event reported, daemon alive", r["success"] and len(r["data"]["errors"]) == 1, str(r))

    print("5. trigger (processes now and returns what changed)")
    r = c.request("trigger", trigger={"event": "player_death", "data": {"attacker": A, "victim": B, "weapon": "awp"}})
    changes = {(x["target_name"], x["stat_key"]): x["new"] for x in r["data"]["changes"]} if r["success"] else {}
    check("kills changed for A", (A, "kills") in changes, str(r))

    print("6. stats after (difference to before)")
    after = {A: stats_of(c, A), B: stats_of(c, B)}
    delta = lambda who, key: after[who].get(key, 0) - before[who].get(key, 0)
    check("A kills +3", delta(A, "kills") == 3, f"got {delta(A, 'kills')}")
    check("B kills +1", delta(B, "kills") == 1, f"got {delta(B, 'kills')}")
    check("A deaths +1", delta(A, "deaths") == 1, f"got {delta(A, 'deaths')}")
    check("B deaths +3", delta(B, "deaths") == 3, f"got {delta(B, 'deaths')}")
    if "headshots" in after[A]:
        check("A headshots +1", delta(A, "headshots") == 1, f"got {delta(A, 'headshots')}")
    print(f"     A: {after[A]}")

    print("7. leaderboard (flushes to the database first)")
    r = c.request("get", get={"type": "leaderboard", "entity_type": "player", "stat_key": "kills", "limit": 5})
    check("leaderboard answered", r["success"], str(r))
    if r["success"]:
        for row in r["data"]["rows"]:
            print(f"     {row['value']:>6}  {row['name'] or row['target_name']}")

    print("8. players disconnect (fires player_disconnect), heartbeat")
    for uid in (A, B):
        c.request("push", push={"type": "player", "action": "disconnect", "player": {"unique_id": uid}})
    check("ping answered", c.request("ping")["success"])
    c.sock.close()

    print()
    print("ALL CHECKS PASSED" if not failures else f"{failures} CHECK(S) FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
