"""
server/Connection.py

One live TCP connection of a game server.
"""
from __future__ import annotations

import asyncio
import json
import struct
import time

from pulsestats.Constants import MAX_PACKET_SIZE


class ProtocolError(Exception):
    """The peer sent something that is not valid protocol (bad size, bad JSON)."""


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


class Connection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer_ip: str, max_per_second: int):
        self.reader = reader
        self.writer = writer
        self.peer_ip = peer_ip
        self.connected_at = time.time()
        self.closed = False
        self.limiter = RateLimiter(max_per_second)
        self._write_lock = asyncio.Lock()   # frames must never interleave on the wire

    async def read_message(self) -> dict:
        """
        Read one frame: 4 bytes big-endian length + UTF-8 JSON object (same framing as your original).
        Raises asyncio.IncompleteReadError when the peer closed, ProtocolError for a bad frame.
        """
        header = await self.reader.readexactly(4)
        length = int.from_bytes(header, "big")
        if length <= 0 or length > MAX_PACKET_SIZE:
            raise ProtocolError(f"Invalid packet size: {length}")
        payload = await self.reader.readexactly(length)
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ProtocolError("Packet is not valid UTF-8 JSON") from None
        if not isinstance(data, dict):
            raise ProtocolError("Packet must be a JSON object")
        return data

    async def send(self, data: dict, timeout: float = 10.0) -> None:
        payload = json.dumps(data, separators=(",", ":"), default=str).encode("utf-8")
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
