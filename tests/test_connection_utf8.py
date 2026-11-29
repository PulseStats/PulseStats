"""
A frame to a game server is UTF-8 as it is (Connection.send): the plugins' JSON decoder (sm-json) cannot read an
escaped surrogate pair back, and crashed on a clan whose name has an emoji (!clans).
"""
import asyncio
import json
import struct
import unittest

from pulsestats.server.Connection import Connection


class _Writer:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    async def drain(self):
        return None


class ConnectionUtf8Tests(unittest.IsolatedAsyncioTestCase):
    async def test_non_ascii_goes_out_as_utf8(self):
        connection = Connection.__new__(Connection)
        connection.writer = _Writer()
        connection._write_lock = asyncio.Lock()
        name = chr(0x3A3) + "lite Of Over Defenders " + chr(0x3A3) + chr(0x1EDA) + chr(0x110) + " | " + chr(0x1F600)
        await Connection.send(connection, {"name": name})
        length = struct.unpack(">I", connection.writer.data[:4])[0]
        body = connection.writer.data[4:]
        self.assertEqual(length, len(body))
        self.assertNotIn(b"\\u", body)
        self.assertEqual(json.loads(body.decode("utf-8"))["name"], name)
