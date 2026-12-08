"""
utils/outbound.py

The one guard every request the daemon makes to a URL somebody TYPED goes through (#418): https only, and only to
a public address.

Two callers so far, and they are why this is a module of its own rather than a corner of one of them:

  * api/web/avatar_data.py - a player's picture, from the free-text `data.image` of an entity;
  * utils/webhooks.py - the period announcements an operator points at their Discord (or anything else).

The shape of the mistake is the same in both: a URL field is a field anybody with the panel can type
`http://169.254.169.254/...` (a cloud metadata endpoint) or `https://127.0.0.1:3306/` into, and a daemon that
connects to whatever it is given turns that field into a tool for probing the machine and its network. So:

  * **https only.** Not a style preference: every legitimate target (Steam's avatars, Discord's webhooks) is https,
    and refusing every other scheme removes most of the shape of the mistake for nothing.
  * **the address actually connected to must be public** - checked on the socket itself, right after the TCP
    connect and before a single byte is sent, so a name that resolves (or RE-resolves, DNS rebinding) to
    127.0.0.1 or 10.x gets nothing. `check_url()` refuses the obvious cases early, when the URL is saved, so the
    operator hears about it in the form rather than in a log line a week later; the socket check is the one that
    actually holds.
  * **a deadline.** The timeout of a socket is per read, and a server sending one byte every two seconds would hold
    a worker thread for as long as it liked: `Deadline` cuts the sockets when the whole request is out of time.
"""
from __future__ import annotations

import functools
import http.client
import ipaddress
import socket
import threading
import urllib.parse
import urllib.request
from typing import Any

# Names that are never public, whatever a resolver says today. The socket check would refuse them anyway (they
# resolve to loopback or a private range); listing them makes the panel say so when the URL is saved.
_INTERNAL_NAMES = ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback")
_INTERNAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet", ".corp")


def is_public(address: str) -> bool:
    """A globally routable address: not loopback, private, link-local (the cloud metadata one), CGNAT, reserved."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global


def check_url(url: Any, max_length: int = 512) -> str:
    """
    The URL, trimmed, or a ValueError that says what is wrong with it - for a URL that is about to be STORED.

    https, a host name, no credentials in it, and not a host that is internal by its very name or address. A
    name that merely resolves to an internal address today is refused later, by `PublicHTTPSConnection`, on
    every request: checking the resolution here would be a check of what DNS said once.
    """
    text = str(url or "").strip()
    if not text:
        raise ValueError("the URL is empty")
    if len(text) > max_length:
        raise ValueError(f"the URL is longer than {max_length} characters")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("the URL cannot contain spaces or control characters")
    try:
        parsed = urllib.parse.urlsplit(text)
        host = (parsed.hostname or "").rstrip(".").lower()
        parsed.port                                            # noqa: B018 - raises on a port that is not a number
    except ValueError as error:
        raise ValueError(f"not a valid URL: {error}") from None
    if parsed.scheme != "https":
        raise ValueError("only https:// URLs are allowed")
    if not host:
        raise ValueError("the URL has no host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("the URL cannot carry a user name or password")
    if host in _INTERNAL_NAMES or host.endswith(_INTERNAL_SUFFIXES) or "." not in host.strip("[]") and ":" not in host:
        raise ValueError(f"'{host}' is not a public host")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return text                                            # a name: the socket check holds the rest
    if not is_public(host.strip("[]")):
        raise ValueError(f"'{host}' is not a public address")
    return text


class Deadline:
    """
    Cuts a request's sockets when the time is up. The request runs in a worker thread blocked in a read, which no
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


class PublicHTTPSConnection(http.client.HTTPSConnection):
    """
    An https connection that refuses a peer that is not a public address, checked on the socket itself right after
    the TCP connect (before any byte is sent), so a name that resolves, or re-resolves, to 127.0.0.1 or 10.x gets
    nothing. Through a proxy the operator configured (HTTPS_PROXY), the peer is the proxy, which is theirs to trust.
    """

    def __init__(self, *args: Any, deadline: Deadline, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._deadline = deadline
        # http.client opens its socket through this attribute (it has since Python 3.0): the one hook between
        # the TCP connect and the TLS handshake
        self._create_connection = self._connect_public

    def _connect_public(self, address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        sock = socket.create_connection(address, *args, **kwargs)
        peer = sock.getpeername()[0]
        if getattr(self, "_tunnel_host", None) is None and not is_public(peer):
            sock.close()
            raise OSError(f"refusing to connect to a non-public address ({peer})")
        self._deadline.watch(sock)
        return sock


class PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, deadline: Deadline):
        super().__init__()
        self._deadline = deadline

    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(functools.partial(PublicHTTPSConnection, deadline=self._deadline), req,
                            context=self._context)
