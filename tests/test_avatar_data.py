"""
A picture as a `data:` URI (api/web/avatar_data.py), so it can go INSIDE a signature SVG (#238).

An SVG loaded through `<img>` is sealed: no network. So a Steam avatar URL in an `<image href>` draws nothing
at all, and the only way the picture gets in is as bytes. This is that, and most of what it has to get right is
what it REFUSES - `data.image` is a free-text field somebody types into the panel, and this is the one place
the daemon reads it as an address rather than printing it.
"""
import base64
import socket
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from pulsestats.api.web import avatar_data
from pulsestats.api.web.avatar_data import MAX_BYTES, AvatarData

PNG = b"\x89PNG\r\n\x1a\n" + b"pretend this is pixels"
JPEG = b"\xff\xd8\xff" + b"pixels"
GIF = b"GIF89a" + b"pixels"
WEBP = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"pixels"


class FakeResponse:
    """What urlopen gives back, as a context manager, with only the two things that are read."""

    def __init__(self, raw: bytes, content_type: str = "image/png", length: object = None):
        self._raw = raw
        self.headers = {"Content-Type": content_type}
        if length is not None:
            self.headers["Content-Length"] = str(length)

    def read(self, limit: int | None = None) -> bytes:
        return self._raw if limit is None else self._raw[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class DiskTests(unittest.TestCase):
    """A stored path: a file under WebAPI.ImagesPath, read with no network at all."""

    def setUp(self):
        self._folder = TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.root = Path(self._folder.name)
        (self.root / "uploads").mkdir()
        (self.root / "uploads" / "alice.png").write_bytes(PNG)
        self.avatars = AvatarData(self.root)

    def test_a_stored_path_becomes_a_data_uri(self):
        uri = self.avatars.data_uri("uploads/alice.png")
        self.assertIsNotNone(uri)
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(uri.split(",", 1)[1]), PNG)

    def test_the_spellings_people_actually_paste_all_find_the_file(self):
        """The path is the website's, and `/api/images/...` is what the panel shows next to it."""
        for value in ("uploads/alice.png", "/uploads/alice.png", "/api/images/uploads/alice.png",
                      "images/uploads/alice.png", "uploads/alice.png?v=2"):
            self.assertIsNotNone(self.avatars.data_uri(value), value)

    def test_a_path_cannot_walk_out_of_the_folder(self):
        """`../../etc/passwd` is a path somebody can type into the panel's picture field."""
        outside = self.root.parent / "secret.png"
        outside.write_bytes(PNG)
        self.addCleanup(outside.unlink)
        self.assertIsNone(self.avatars.data_uri("../secret.png"))
        self.assertIsNone(self.avatars.data_uri("uploads/../../secret.png"))

    def test_a_missing_file_is_simply_no_picture(self):
        self.assertIsNone(self.avatars.data_uri("uploads/nobody.png"))

    def test_a_file_that_is_not_an_image_is_refused(self):
        (self.root / "notes.png").write_bytes(b"just some text, named .png")
        self.assertIsNone(self.avatars.data_uri("notes.png"))

    def test_a_file_over_the_cap_is_refused(self):
        (self.root / "huge.png").write_bytes(PNG + b"x" * MAX_BYTES)
        self.assertIsNone(self.avatars.data_uri("huge.png"))

    def test_every_type_a_data_uri_can_carry_is_recognised(self):
        for index, (raw, expected) in enumerate(((PNG, "png"), (JPEG, "jpeg"), (GIF, "gif"), (WEBP, "webp"))):
            (self.root / f"p{index}.img").write_bytes(raw)
            uri = self.avatars.data_uri(f"p{index}.img")
            self.assertIsNotNone(uri, expected)
            self.assertTrue(uri.startswith(f"data:image/{expected};base64,"), uri[:40])

    def test_nothing_at_all_is_no_picture_rather_than_an_error(self):
        for value in (None, "", "   "):
            self.assertIsNone(self.avatars.data_uri(value))

    def test_with_no_images_folder_a_path_reads_nothing(self):
        self.assertIsNone(AvatarData(None).data_uri("uploads/alice.png"))
        self.assertIsNone(AvatarData(self.root / "nope").data_uri("uploads/alice.png"))


class FetchTests(unittest.TestCase):
    """An https URL: what the daemon stores when it looks a player up on Steam."""

    def setUp(self):
        self.avatars = AvatarData(None)

    def fetching(self, response, side_effect=None):
        return mock.patch("pulsestats.api.web.avatar_data._open", side_effect=side_effect, return_value=response)

    def test_an_https_picture_is_fetched_and_embedded(self):
        with self.fetching(FakeResponse(PNG)) as opened:
            uri = self.avatars.data_uri("https://avatars.steamstatic.com/abc_full.jpg")
        self.assertTrue(uri.startswith("data:image/png;base64,"))
        self.assertEqual(opened.call_count, 1)

    def test_the_same_url_is_fetched_once(self):
        """A run of signatures for one player must not be a request per signature."""
        with self.fetching(FakeResponse(PNG)) as opened:
            first = self.avatars.data_uri("https://example.test/a.png")
            second = self.avatars.data_uri("https://example.test/a.png")
        self.assertEqual(first, second)
        self.assertEqual(opened.call_count, 1)

    def test_a_failure_is_remembered_too(self):
        """A dead URL on an entity must not cost a request for every signature drawn afterwards."""
        with self.fetching(None, side_effect=OSError("nope")) as opened:
            self.assertIsNone(self.avatars.data_uri("https://example.test/gone.png"))
            self.assertIsNone(self.avatars.data_uri("https://example.test/gone.png"))
        self.assertEqual(opened.call_count, 1)

    def test_plain_http_is_never_fetched(self):
        """`http://169.254.169.254/...` is a cloud metadata endpoint, and this would base64 the answer."""
        with self.fetching(FakeResponse(PNG)) as opened:
            self.assertIsNone(self.avatars.data_uri("http://169.254.169.254/latest/meta-data/"))
        self.assertEqual(opened.call_count, 0)

    def test_no_other_scheme_is_opened_either(self):
        with self.fetching(FakeResponse(PNG)) as opened:
            for value in ("file:///etc/passwd", "ftp://example.test/a.png", "data:image/png;base64,AAAA"):
                self.assertIsNone(self.avatars.data_uri(value), value)
        self.assertEqual(opened.call_count, 0)

    def test_a_response_that_is_not_an_image_is_refused(self):
        """The same guard from a second angle: an endpoint answering with JSON is not an avatar."""
        with self.fetching(FakeResponse(b'{"token": "secret"}', content_type="application/json")):
            self.assertIsNone(self.avatars.data_uri("https://example.test/creds"))

    def test_an_image_content_type_over_bytes_that_are_not_one_is_refused(self):
        with self.fetching(FakeResponse(b"not really a png", content_type="image/png")):
            self.assertIsNone(self.avatars.data_uri("https://example.test/liar.png"))

    def test_a_declared_length_over_the_cap_is_not_even_read(self):
        with self.fetching(FakeResponse(PNG, length=MAX_BYTES + 1)):
            self.assertIsNone(self.avatars.data_uri("https://example.test/huge.png"))

    def test_a_body_that_lies_about_its_length_is_still_capped(self):
        """No Content-Length, or a false one: the read asks for one byte past the cap to catch it."""
        with self.fetching(FakeResponse(PNG + b"x" * (MAX_BYTES + 10))):
            self.assertIsNone(self.avatars.data_uri("https://example.test/sneaky.png"))

    def test_a_fetch_cut_by_the_deadline_is_no_picture(self):
        """A server dripping its answer: what arrived when the time ran out is not the whole picture."""
        class SlowResponse(FakeResponse):
            def read(self, limit=None):
                time.sleep(0.3)
                return super().read(limit)

        with mock.patch.object(avatar_data, "FETCH_DEADLINE", 0.05), self.fetching(SlowResponse(PNG)):
            self.assertIsNone(self.avatars.data_uri("https://example.test/drip.png"))


class FetchRulesTests(unittest.TestCase):
    """What the fetch refuses on the way: redirects off https, addresses that are not public, a slow server."""

    def test_only_public_addresses_are_fetched_from(self):
        for address in ("127.0.0.1", "10.1.2.3", "192.168.0.10", "172.17.0.1", "169.254.169.254", "100.64.0.1",
                        "0.0.0.0", "::1", "fd00::1", "fe80::1%eth0", "::ffff:127.0.0.1", "not an address"):
            self.assertFalse(avatar_data._is_public(address), address)
        for address in ("8.8.8.8", "23.45.67.89", "2606:4700:4700::1111"):
            self.assertTrue(avatar_data._is_public(address), address)

    def test_a_redirect_off_https_is_refused(self):
        handler = avatar_data._HttpsOnlyRedirects()
        request = urllib.request.Request("https://example.test/a.png")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data/")
        followed = handler.redirect_request(request, None, 302, "Found", {}, "https://cdn.example.test/a.png")
        self.assertEqual(followed.full_url, "https://cdn.example.test/a.png")

    def test_a_connection_to_a_loopback_address_is_refused_before_anything_is_sent(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        deadline = avatar_data._Deadline(5)
        self.addCleanup(deadline.stop)
        connection = avatar_data._PublicHTTPSConnection("127.0.0.1", listener.getsockname()[1], timeout=2,
                                                        deadline=deadline)
        with self.assertRaises(OSError) as raised:
            connection.connect()
        self.assertIn("non-public", str(raised.exception))
        accepted, _ = listener.accept()
        with accepted:
            accepted.settimeout(1)
            self.assertEqual(accepted.recv(16), b"")            # closed without a TLS hello or a request

    def test_the_deadline_cuts_a_read_that_is_blocked(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        deadline = avatar_data._Deadline(0.2)
        deadline.watch(ours)
        ours.settimeout(5)
        started = time.monotonic()
        try:
            data = ours.recv(16)                                # the other end never writes
        except OSError:
            data = b""
        deadline.stop()
        self.assertEqual(data, b"")
        self.assertTrue(deadline.expired)
        self.assertLess(time.monotonic() - started, 3)

    def test_a_deadline_stopped_in_time_cuts_nothing(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        deadline = avatar_data._Deadline(0.1)
        deadline.watch(ours)
        deadline.stop()
        time.sleep(0.2)
        self.assertFalse(deadline.expired)
        theirs.sendall(b"ok")
        ours.settimeout(1)
        self.assertEqual(ours.recv(2), b"ok")
