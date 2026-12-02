"""
api/web/avatar_data.py

A player's picture as a `data:` URI, so it can go INSIDE an SVG (issue #238).

An SVG loaded through `<img>` is sealed: the browser gives it no network. So `<image href="https://avatars.
steamstatic.com/...">` draws nothing at all - which is why the first version of the signature had initials
where the avatar belongs. The only way a picture gets into a sealed document is to be part of it, and that
means the bytes, base64, in the markup.

Two places a picture can be:

  * a **path** (`uploads/alice.png`, `flags/h32/fr.png`) - a file under `WebAPI.ImagesPath`, which the daemon
    already serves. Read from disk, no network involved;
  * an **https URL** - what the daemon stores when it looks a player up on Steam. One GET, cached.

Both are best-effort by design: the picture is decoration on a card whose point is the numbers. Anything that
goes wrong - the file is gone, Steam is down, the bytes are not an image, the file is enormous - falls back to
the initials, which is what the card drew before this existed and still looks deliberate.

Three rules worth knowing, because `data.image` is a free-text field an operator can type anything into:

  * **https only, to a public address.** Not a style preference: `http://169.254.169.254/...` is a cloud metadata
    endpoint, and a daemon that fetched it would be base64-ing the answer into a public SVG. Refusing every
    scheme but https costs nothing (Steam's avatars are https) and removes that shape of mistake. The rule holds
    for every redirect too (a 302 to http:// or to an internal host is refused), and the address actually
    connected to must be a public one, whatever the name resolved to.
  * **the response has to BE an image** - `Content-Type: image/*` and a recognised magic number. The same
    guard from a second angle: an endpoint that answers with JSON is not an avatar.
  * **a size cap and a deadline.** The bytes land in every copy of the SVG, so a 4MB picture would be a 5.5MB
    response on a route built to be cached and embedded. And the whole fetch has FETCH_DEADLINE seconds: the
    timeout alone is per socket read, and a server sending a byte every two seconds would hold one of the
    panel's few threads for as long as it liked.
"""
from __future__ import annotations

import base64
import functools
import http.client
import ipaddress
import logging
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# What a picture may weigh before it stops being worth embedding. A Steam avatarfull is a 184x184 JPEG, a few
# kilobytes; this is generous for an uploaded PNG and still far from making the SVG the heavy part of a page.
MAX_BYTES = 256 * 1024
FETCH_TIMEOUT = 3.0                    # per socket operation
FETCH_DEADLINE = 6.0                   # the whole fetch: connect, redirects, headers and body
MAX_REDIRECTS = 3
# One hour. An avatar changes when somebody changes it on Steam, which is rarely; the daemon's own avatar
# lookup keeps URLs for `Steam.AvatarRefreshDays` (14 by default), so an hour here is the cautious end.
CACHE_SECONDS = 3600.0
CACHE_LIMIT = 512

# Magic numbers, so a response has to look like what it claims to be. Also the whole list of types a `data:`
# URI in an SVG can usefully carry.
_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _sniff(raw: bytes) -> str | None:
    """The media type these bytes actually are, or None. WEBP needs both halves of its container checked."""
    for signature, media_type in _SIGNATURES:
        if raw.startswith(signature):
            return media_type
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _is_public(address: str) -> bool:
    """A globally routable address: not loopback, private, link-local (the cloud metadata one), CGNAT, reserved."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


class _Deadline:
    """
    Cuts the fetch's sockets when the time is up. The fetch runs in a worker thread blocked in a read, which no
    timeout set beforehand can bound as a whole: a timer shuts the socket down instead, and the read returns.
    Each socket is watched through a dup() of it, so the descriptor stays ours until stop(), whatever http.client
    closes meanwhile.
    """

    def __init__(self, seconds: float):
        self.expired = False
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._stopped = False
        self._timer = threading.Timer(seconds, self._cut)
        self._timer.daemon = True
        self._timer.start()

    def watch(self, sock: socket.socket) -> None:
        copy = sock.dup()
        with self._lock:
            if self._stopped:
                copy.close()
                return
            self._sockets.append(copy)
            if self.expired:
                self._shutdown(copy)

    def _cut(self) -> None:
        with self._lock:
            if self._stopped:
                return
            self.expired = True
            for sock in self._sockets:
                self._shutdown(sock)

    @staticmethod
    def _shutdown(sock: socket.socket) -> None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def stop(self) -> None:
        self._timer.cancel()
        with self._lock:
            self._stopped = True
            for sock in self._sockets:
                sock.close()
            self._sockets.clear()


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    """
    An https connection that refuses a peer that is not a public address, checked on the socket itself right after
    the TCP connect (before any byte is sent), so a name that resolves, or re-resolves, to 127.0.0.1 or 10.x gets
    nothing. Through a proxy the operator configured (HTTPS_PROXY), the peer is the proxy, which is theirs to trust.
    """

    def __init__(self, *args: Any, deadline: _Deadline, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._deadline = deadline
        # http.client opens its socket through this attribute (it has since Python 3.0): the one hook between
        # the TCP connect and the TLS handshake
        self._create_connection = self._connect_public

    def _connect_public(self, address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        sock = socket.create_connection(address, *args, **kwargs)
        peer = sock.getpeername()[0]
        if getattr(self, "_tunnel_host", None) is None and not _is_public(peer):
            sock.close()
            raise OSError(f"refusing to fetch a picture from a non-public address ({peer})")
        self._deadline.watch(sock)
        return sock


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, deadline: _Deadline):
        super().__init__()
        self._deadline = deadline

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(functools.partial(_PublicHTTPSConnection, deadline=self._deadline), req,
                            context=self._context)


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is followed only to another https URL (whose address the connection checks again)."""

    max_redirections = MAX_REDIRECTS

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(newurl, code, f"refusing a redirect to {newurl[:120]!r}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request: urllib.request.Request, deadline: _Deadline) -> Any:
    """urlopen() with the rules above: https only, public addresses only, redirects checked, cut at the deadline."""
    opener = urllib.request.build_opener(_PublicHTTPSHandler(deadline), _HttpsOnlyRedirects)
    return opener.open(request, timeout=FETCH_TIMEOUT)


def _encoded(raw: bytes) -> str | None:
    media_type = _sniff(raw)
    if media_type is None or not raw or len(raw) > MAX_BYTES:
        return None
    return f"data:{media_type};base64,{base64.b64encode(raw).decode('ascii')}"


class AvatarData:
    """
    `image` (a path or an https URL) -> `data:` URI, cached.

    One instance per app, so a thread of signatures for the same player is one read or one GET. The cache is
    keyed by the stored value and holds the failures too: a player whose picture 404s must not cost a request
    per signature for as long as the URL stays on their entity.
    """

    def __init__(self, images_path: Any = None):
        self._root = self._resolved_root(images_path)
        self._cache: dict[str, tuple[float, str | None]] = {}

    @staticmethod
    def _resolved_root(images_path: Any) -> Path | None:
        text = str(images_path or "").strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return path.resolve() if path.is_dir() else None

    def _cached(self, key: str) -> tuple[bool, str | None]:
        entry = self._cache.get(key)
        if entry is None or time.time() - entry[0] > CACHE_SECONDS:
            return False, None
        return True, entry[1]

    def _remember(self, key: str, value: str | None) -> str | None:
        if len(self._cache) >= CACHE_LIMIT:
            # the oldest half goes: a dict of 512 entries is not worth an LRU, and the cost of a miss is one GET
            for stale in sorted(self._cache, key=lambda one: self._cache[one][0])[: CACHE_LIMIT // 2]:
                self._cache.pop(stale, None)
        self._cache[key] = (time.time(), value)
        return value

    def data_uri(self, image: Any) -> str | None:
        """
        The picture as a `data:` URI, or None - and None is a normal answer, not an error: most entities have
        no picture, and a card with initials is the design, not a failure.

        Blocking (a file read or one GET), so call it off the event loop (`context.run`).
        """
        value = str(image or "").strip()
        if not value:
            return None
        hit, cached = self._cached(value)
        if hit:
            return cached
        try:
            raw = self._read(value)
        except Exception as error:                 # a picture is decoration: nothing here is worth a 500
            logger.debug("Could not read the picture %r: %s", value[:120], error)
            raw = None
        return self._remember(value, _encoded(raw) if raw else None)

    def _read(self, value: str) -> bytes | None:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme in ("http", "https"):
            if parsed.scheme != "https":
                # see the module docstring: refusing plain http is what keeps a typo'd `data.image` from
                # turning this into a fetch-anything-on-the-local-network tool
                logger.debug("Refusing to fetch a picture over plain http: %r", value[:120])
                return None
            return self._fetched(value)
        if parsed.scheme:                          # file:, data:, anything else: not ours to open
            return None
        return self._from_disk(value)

    def _from_disk(self, value: str) -> bytes | None:
        """
        A stored path, read from under `WebAPI.ImagesPath`.

        The path is the website's (`/api/images/...` serves this folder), so a leading slash or an
        `/api/images/` prefix are both things people paste and both mean the same file. It is resolved and then
        checked to still be INSIDE the folder: `../../etc/passwd` is a path somebody can type into the panel.
        """
        if self._root is None:
            return None
        relative = value.split("?", 1)[0].split("#", 1)[0].lstrip("/")
        for prefix in ("api/images/", "images/"):
            if relative.startswith(prefix):
                relative = relative[len(prefix):]
                break
        if not relative:
            return None
        target = (self._root / relative).resolve()
        if not target.is_file() or self._root not in target.parents:
            return None
        if target.stat().st_size > MAX_BYTES:
            return None
        return target.read_bytes()

    def _fetched(self, url: str) -> bytes | None:
        request = urllib.request.Request(url, headers={"User-Agent": "PulseStats"})
        deadline = _Deadline(FETCH_DEADLINE)
        try:
            with _open(request, deadline) as response:
                if not str(response.headers.get("Content-Type") or "").lower().startswith("image/"):
                    return None
                length = response.headers.get("Content-Length")
                if length and length.isdigit() and int(length) > MAX_BYTES:
                    return None
                # one byte past the cap, so a response with no Content-Length that lies about its size is caught
                raw = response.read(MAX_BYTES + 1)
            if deadline.expired:                   # cut mid-read: what arrived is not the whole picture
                return None
        finally:
            deadline.stop()
        return None if len(raw) > MAX_BYTES else raw
