"""
What a game server sends must never close its connection in a loop or reach the flush with a value MySQL refuses:
invalid UTF-8 (a player name cut in the middle of a character), lone surrogates, NaN / Infinity, numbers too large,
a seq above BIGINT.
"""
import json
import unittest

from pulsestats.Constants import INT64_MAX
from pulsestats.server.Connection import ProtocolError, decode_frame
from pulsestats.server.ServerConfig import ServerConfig
from tests.test_integration import IntegrationBase, death, A, B


def storable(payload: dict) -> bool:
    """What Repository.write_batch does with an event payload, as strict as MySQL's JSON column."""
    try:
        json.dumps(payload, allow_nan=False, ensure_ascii=False).encode("utf-8")
        return True
    except (ValueError, UnicodeEncodeError):
        return False


class DecodeFrameTests(unittest.TestCase):
    def test_invalid_utf8_becomes_a_replacement_character(self):
        data = decode_frame(b'{"name": "Al\xc3", "other": "\xff\xfe ok"}')
        self.assertEqual(data["name"], "Al�")
        self.assertEqual(data["other"], "�� ok")

    def test_valid_utf8_and_surrogate_pairs_are_kept(self):
        data = decode_frame('{"a": "Zoë", "b": "\\ud83d\\ude00"}'.encode())
        self.assertEqual(data, {"a": "Zoë", "b": "\U0001F600"})

    def test_lone_surrogates_become_a_replacement_character(self):
        data = decode_frame(b'{"s": "x\\ud800y", "\\udfff": ["\\uDC00"], "n": {"k": "\\ud83d"}}')
        self.assertEqual(data, {"s": "x�y", "�": ["�"], "n": {"k": "�"}})
        self.assertTrue(storable(data))

    def test_non_finite_numbers_read_as_null(self):
        data = decode_frame(b'{"a": NaN, "b": Infinity, "c": -Infinity, "d": 1e400, "e": -1e400, "f": 1.5, "g": 2}')
        self.assertEqual(data, {"a": None, "b": None, "c": None, "d": None, "e": None, "f": 1.5, "g": 2})

    def test_bad_frames_are_still_refused(self):
        for raw in (b"nope", b"[1, 2]", b'"text"', b"{"):
            with self.subTest(raw=raw), self.assertRaises(ProtocolError):
                decode_frame(raw)


class ConnectionTests(IntegrationBase):
    async def send_raw(self, client, payload: bytes) -> dict:
        client.writer.write(len(payload).to_bytes(4, "big") + payload)
        await client.writer.drain()
        return await client.recv()

    async def test_a_name_cut_in_a_character_keeps_the_connection(self):
        c = await self.client()
        payload = (b'{"request_id": 1, "method": "push", "push": {"type": "player", "action": "connect", "player": '
                   b'{"unique_id": "' + A.encode() + b'", "name": "Al\xc3", "userid": 1}}}')
        reply = await self.send_raw(c, payload)
        self.assertTrue(reply["success"], reply)
        self.assertEqual(reply["data"]["accepted"], 1)
        self.assertTrue((await c.request({"method": "ping"}))["success"])        # still connected
        self.assertEqual(self.server.player_manager.sessions[A].name, "Al�")

    async def test_payload_without_declared_fields_keeps_only_storable_values(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        reply = await c.request({"method": "register", "register": {"type": "event", "event": {
            "event_name": "free_event", "event_displayname": "Free", "roles": {"player": "player"}}}})
        self.assertTrue(reply["success"], reply)
        payload = ('{"request_id": 9, "method": "push", "push": {"type": "event", "events": [{"name": "free_event", '
                   '"seq": 1, "data": {"player": "' + A + '", "nan": NaN, "huge": 1e400, "big": 1180591620717411303424, '
                   '"s": "\\ud800", "ok": 2.5, "n": 7}}]}}')
        reply = await self.send_raw(c, payload.encode())
        self.assertEqual(reply["data"]["processed"], 1, reply)
        buffered = self.server.event_buffer[-1].data
        self.assertEqual(buffered, {"player": A, "s": "�", "ok": 2.5, "n": 7})
        self.assertTrue(storable(buffered))

    async def test_a_seq_above_bigint_is_refused(self):
        c = await self.client()
        await c.connect_player(A, "Alice", 1)
        reply = await c.push_events(death(INT64_MAX + 1, A, B))
        self.assertEqual(reply["data"]["processed"], 0, reply)
        self.assertIn("seq must be", reply["data"]["errors"][0]["error"])
        self.assertEqual(self.server.last_seq, 0)
        reply = await c.push_events(death(1, A, B))                      # the next normal event still counts
        self.assertEqual(reply["data"]["processed"], 1, reply)
        reply = await c.push_events(death(INT64_MAX, A, B))              # the largest storable seq is fine
        self.assertEqual(reply["data"]["processed"], 1, reply)

    async def test_config_defaults_stay_readable_by_the_plugin(self):
        c = await self.client()
        payload = (b'{"request_id": 3, "method": "register", "register": {"type": "config", "config": '
                   b'[{"key": "mod.ratio", "default": 1e400}]}}')
        reply = await self.send_raw(c, payload)
        self.assertFalse(reply["success"], reply)                        # 1e400 reads as null: not a valid default
        config = ServerConfig()
        for bad in (float("inf"), float("nan"), 2**64):
            with self.subTest(default=bad), self.assertRaises(ValueError):
                config.add_definition("mod.value", bad)
        config.add_definition("mod.value", INT64_MAX)
        json.dumps(config.to_flat(), allow_nan=False)


if __name__ == "__main__":
    unittest.main()
