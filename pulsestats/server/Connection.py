"""
server/Connection.py

One live TCP connection of a game server.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import struct
import time
from typing import Any

from pulsestats.Constants import MAX_PACKET_SIZE

# a \uD800-\uDFFF escape: json.loads turns a pair into one character, but keeps a LONE surrogate as it is
_SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


class ProtocolError(Exception):
    """The peer sent something that is not valid protocol (bad size, bad JSON)."""


def _finite_or_none(text: str) -> float | None:
    """json `parse_float`: 1e400 would become inf, which MySQL cannot store (and json.dumps writes as `Infinity`)."""
    value = float(text)
    return value if math.isfinite(value) else None


def _no_constant(_name: str) -> None:
    """json `parse_constant`: NaN / Infinity / -Infinity are not JSON (Python accepts them), they read as null."""
    return None


def _replace_lone_surrogates(value: Any) -> Any:
    """A lone surrogate is not valid Unicode: MySQL refuses it in a JSON column and the driver cannot encode it."""
    if isinstance(value, str):
        return _LONE_SURROGATE.sub("�", value)
    if isinstance(value, list):
        return [_replace_lone_surrogates(item) for item in value]
    if isinstance(value, dict):
        return {_replace_lone_surrogates(key): _replace_lone_surrogates(item) for key, item in value.items()}
    return value


def decode_frame(payload: bytes) -> dict:
    """
    The JSON object of one frame, with only values the database can store.

    * Invalid UTF-8 becomes U+FFFD instead of refusing the frame. Game servers send player names as the engine gives
      them, and a name cut in the middle of a character is invalid UTF-8. Refusing the frame closes the connection, the
      plugin reconnects and pushes the same player again: a loop that stops every stat of the server.
    * A lone surrogate escape (`"\\ud800"`, which sm-json produces for some byte sequences) becomes U+FFFD too.
    * NaN, Infinity and numbers too large for a double (1e400) read as null.
    """
    text = payload.decode("utf-8", errors="replace")
    try:
        data = json.loads(text, parse_float=_finite_or_none, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise ProtocolError("Packet is not valid JSON") from None
    if not isinstance(data, dict):
        raise ProtocolError("Packet must be a JSON object")
    if _SURROGATE_ESCAPE.search(text):
        try:
            data = _replace_lone_surrogates(data)
        except RecursionError:
            raise ProtocolError("Packet is nested too deeply") from None
    return data


class RateLimiter:
    def __init__(self, limit: int):
        self.limit = limit
        self._window_start = time.monotonic()
        self._count = 0

    def allow(self) -> bool:
        now = time.monotonic()
        if now - self._window_start >= 1.0:
            self._window_start, self._count = now, 0
        self._count += 1
        return self._count <= self.limit

    async def wait(self) -> None:
        """Sleep until the next window, and count one message in it (the one allow() refused)."""
        delay = self._window_start + 1.0 - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        self._window_start, self._count = time.monotonic(), 1


class Connection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer_ip: str, max_per_second: int):
        self.reader = reader
        self.writer = writer
        self.peer_ip = peer_ip
        self.connected_at = time.time()
        self.closed = False
        # The handshake reply went out. The plugin reads the first frame it gets as that reply, so a notification
        # must not be sent before it: on a reconnect, connect() ends the old sessions while this connection is
        # already the server's, and their player_disconnect notifications came first.
        self.handshake_sent = False
        self.limiter = RateLimiter(max_per_second)
        self._write_lock = asyncio.Lock()   # frames must never interleave on the wire

    async def read_message(self, max_size: int = MAX_PACKET_SIZE) -> dict:
        """
        Read one frame: 4 bytes big-endian length + UTF-8 JSON object (see decode_frame).
        Raises asyncio.IncompleteReadError when the peer closed, ProtocolError for a bad frame.
        """
        header = await self.reader.readexactly(4)
        length = int.from_bytes(header, "big")
        if length <= 0 or length > max_size:
            raise ProtocolError(f"Invalid packet size: {length}")
        return decode_frame(await self.reader.readexactly(length))

    async def send(self, data: dict, timeout: float = 10.0) -> None:
        # UTF-8 as it is, never escaped: sm-json (the plugins' decoder) cannot turn an escaped surrogate pair - an
        # emoji, any character past U+FFFF - back into a character, and json_unescape_string then makes an array
        # of size 0: "Invalid array size" in pulsestats_core, on a clan whose Steam group name has one (!clans).
        # The bytes of a character pass through its decoder untouched. "replace" for a lone surrogate, which a
        # str can hold and UTF-8 cannot.
        payload = json.dumps(data, separators=(",", ":"), default=str, ensure_ascii=False).encode("utf-8", "replace")
        async with self._write_lock:
            self.writer.write(struct.pack(">I", len(payload)) + payload)
            # drain() applies backpressure; the timeout stops a stuck peer from blocking us forever
            await asyncio.wait_for(self.writer.drain(), timeout)

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.close()
            await asyncio.wait_for(self.writer.wait_closed(), 5.0)
        except Exception:
            pass
