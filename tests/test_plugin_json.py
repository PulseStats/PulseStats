"""
The JSON pulsestats_core writes must be valid whatever bytes a player's name, chat line or clan holds: the daemon
closes the connection on a frame it cannot read, and the plugin sends its events again after every reconnection.

The encoder is SourcePawn, which only runs on a game server. Its string functions are plain enough to be C++ after
a few replacements, so these tests compile the plugin's own source (skipped without a C++ compiler) and read what it
writes with the daemon's decode_frame.
"""
import json
import random
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from pulsestats.server.Connection import decode_frame
from tests.test_integration import A, B, IntegrationBase, death

SOURCE = (Path(__file__).resolve().parent.parent / "sourcemod" / "scripting" / "pulsestats_core.sp").read_text("utf-8")
COMPILER = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")

# what the functions use of SourceMod, and a main that encodes one hex line of stdin at a time: first into no buffer
# at all (the size), then into one of exactly that size, with a guard byte after it
HARNESS = r"""
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
typedef unsigned char byte;
static int strlen(const byte *s) { return (int)strlen((const char *)s); }
static int strcopy(byte *to, int maxlen, const byte *from)
{
    int length = strlen(from);
    if (length >= maxlen)
        length = maxlen - 1;
    memcpy(to, from, length);
    to[length] = 0;
    return length;
}
int Utf8Length(const byte *text);
%s
int main()
{
    static char line[1 << 16];
    while (fgets(line, sizeof line, stdin))
    {
        std::string text;
        unsigned value;
        for (char *p = line; sscanf(p, "%%2x", &value) == 1; p += 2)
            text += (char)value;
        std::vector<byte> input(text.c_str(), text.c_str() + text.size() + 1);   // its own block: no byte after the 0
        int size = 0;
        byte none[1];
        WriteJsonString(input.data(), none, 0, size);
        std::vector<byte> out(size + 2, 0xAA);
        int pos = 0;
        WriteJsonString(input.data(), out.data(), size + 1, pos);
        if (pos != size || out[size + 1] != 0xAA)
            return 1;
        for (int i = 0; i < size; i++)
            printf("%%02x", out[i]);
        puts("");
    }
}
"""


def as_cpp(name: str) -> str:
    """One function of pulsestats_core.sp as C++: an array is a pointer, and one that starts at an index an address."""
    source = re.search(rf"^\w+ {name}\([^)]*\)\n\{{\n.*?^\}}", SOURCE, re.M | re.S).group(0)
    source = re.sub(r"\bchar\[\] (\w+)", r"byte *\1", source)
    source = source.replace("strcopy(buffer[pos]", "strcopy(buffer + pos").replace("Utf8Length(text[i])", "Utf8Length(text + i)")
    # a string literal handed to a byte pointer; (?!const ) leaves WriteJsonText's own signature alone
    return re.sub(r"WriteJsonText\((?!const )(.*?), buffer, maxlen, pos\)", r"WriteJsonText((const byte *)(\1), buffer, maxlen, pos)", source)


@unittest.skipUnless(COMPILER, "no C++ compiler")
class StringEncodingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.encoder = Path(folder.name) / "encoder"
        functions = "\n".join(as_cpp(name) for name in ("WriteJsonText", "WriteJsonString", "Utf8Length"))
        source = Path(folder.name) / "encoder.cpp"
        source.write_text(HARNESS % functions, "utf-8")
        subprocess.run([COMPILER, "-O1", "-o", str(cls.encoder), str(source)], check=True)

    def encode(self, texts: list[bytes]) -> list[bytes]:
        lines = "".join(text.hex() + "\n" for text in texts)
        result = subprocess.run([str(self.encoder)], input=lines, capture_output=True, text=True, check=True)
        return [bytes.fromhex(line) for line in result.stdout.splitlines()]

    def read(self, encoded: bytes) -> str:
        """What the daemon reads, between two other strings: one that does not end would swallow its neighbour."""
        encoded.decode("utf-8")                      # strict: not one invalid byte leaves the plugin
        data = decode_frame(b'{"before":"a","text":' + encoded + b',"after":"b"}')
        self.assertEqual((data["before"], data["after"]), ("a", "b"))
        return data["text"]

    def test_valid_text_arrives_as_it_is(self):
        texts = ["", "plain", "Gagn\u00e9 \\o/", 'he said "hi" \\', "\u043f\u0440\u0438\u0432\u0435\u0442", "\U0001f600 \U0001d56f\U0001d586",
                 "\x7f\x80\u07ff\u0800\ud7ff\ue000\uffff\U00010000\U0010ffff", "".join(map(chr, range(1, 0x20))),
                 "\\u0041 \\n \\\\"]
        for text, encoded in zip(texts, self.encode([text.encode() for text in texts]), strict=True):
            with self.subTest(text=text):
                self.assertEqual(self.read(encoded), text)

    def test_a_broken_character_is_one_question_mark(self):
        cases = {
            b"Gagn\xe9 \\o/": "Gagn? \\o/",               # ANSI text
            b'd\xe9sol\xe9 "lag"': 'd?sol? "lag"',
            b'\xff"': '?"',
            b"cut \xd0": "cut ?",                          # the text ends inside a character of 2, 3 and 4 bytes
            b"cut \xe2\x82": "cut ?",
            b"cut \xf0\x9f\x98": "cut ?",
            b"\xc0\xaf \xe0\x80\xaf \xf0\x80\x80\xaf": "? ? ?",      # written longer than they are
            b"\xed\xa0\x80 \xed\xbf\xbf": "? ?",          # surrogates
            b"\xf4\x90\x80\x80 \xf5\x80\x80\x80": "? ?",  # past U+10FFFF
            b"\x80\xbf ok": "? ok",                        # the rest of a character without its start
            b"\xe2\x82\xc3\xa9": "?\u00e9",                 # the next one starts before it ended
        }
        for (text, expected), encoded in zip(cases.items(), self.encode(list(cases)), strict=True):
            with self.subTest(text=text):
                self.assertEqual(self.read(encoded), expected)

    def test_any_bytes_are_valid_json(self):
        rng = random.Random(1)
        # every pair of bytes, then random ones: mostly those that start, continue or escape something
        texts = [bytes((a, b)) for a in range(1, 256) for b in range(1, 256)]
        likely = b'\\"/\x01\x1f aA\x80\x8f\x90\x9f\xa0\xbf\xc0\xc2\xdf\xe0\xe2\xed\xef\xf0\xf4\xf5\xff'
        for _ in range(20000):
            pool = likely if rng.random() < 0.8 else range(1, 256)
            texts.append(bytes(rng.choice(pool) for _ in range(rng.randrange(1, 40))))
        for text, encoded in zip(texts, self.encode(texts), strict=True):
            read = self.read(encoded)
            try:
                self.assertEqual(read, text.decode("utf-8"))
            except UnicodeDecodeError:
                self.assertIn("?", read)


class CoreEncodingTests(unittest.TestCase):
    def test_the_core_never_encodes_with_sm_json(self):
        self.assertEqual(re.findall(r"\w+\.Encode(?:Size)?\(", re.sub(r'"[^"\n]*"', "", SOURCE)), [])

    def test_an_event_of_another_plugin_is_parsed_whatever_it_says_of_it(self):
        native = re.search(r"^public any Native_PushEvent\(.*?^\}", SOURCE, re.M | re.S).group(0)
        self.assertIn("QueueEvent(plugin, name, data, false,", native)


class RefusedFrameTests(IntegrationBase):
    """What NoteRefusedFrame (pulsestats_core) relies on to drop an event the daemon cannot read, and only that one."""

    async def test_a_refused_frame_is_answered_in_its_turn_without_an_id_and_its_seq_can_be_skipped(self):
        client = await self.client()
        await client.connect_player(A, "Alice", 1)
        await client.connect_player(B, "Bob", 2)
        bad = b'{"request_id":8,"method":"push","push":{"type":"event","events":[{"name":"player_death","seq":2,"data":{"x":"}}]}}'
        good = json.dumps({"request_id": 7, "method": "push", "push": {"type": "event", "events": [death(1, A, B)]}}).encode()
        for frame in (good, bad):
            client.writer.write(len(frame).to_bytes(4, "big") + frame)
        await client.writer.drain()
        self.assertEqual((await client.recv())["request_id"], 7)
        refusal = await client.recv()
        self.assertFalse(refusal["success"])
        self.assertNotIn("request_id", refusal)
        self.assertNotIn("method", refusal)

        await client.close()
        client = await self.client()
        self.assertEqual(client.hello["last_seq"], 1)
        await client.connect_player(A, "Alice", 1)
        await client.connect_player(B, "Bob", 2)
        reply = await client.push_events(death(3, A, B))              # 2 was dropped by the plugin
        self.assertEqual(reply["data"]["processed"], 1)
        self.assertEqual(self.stat("player", A, "kills"), 2)
