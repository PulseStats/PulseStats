"""
utils/steam.py

Steam avatars: the picture a player already has, used as their picture on the website.

Every player entity of a CS:S server is named by a SteamID64, which is exactly what Steam's own
`ISteamUser/GetPlayerSummaries` takes - so with a Web API key (the `Steam.WebAPIKey` setting) the site can show
the face a player chose themselves instead of their initials. Nothing else about the account is read or stored:
one URL, in the entity's `data.image`, the same field somebody with `entities.manage` can set by hand.

Three rules shape this file:

* **A connect is never delayed by it.** The lookup is an HTTP request to somebody else's server, so PlayerManager
  fires it off and forgets about it; the player is in the game either way.
* **One request for many players.** Steam takes up to 100 ids at a time, so ids asked for within `BATCH_WINDOW`
  of each other are fetched together - a map change with twenty connects is one call.
* **It fails quietly.** No key, a network error, Steam answering nonsense: the player keeps the picture they had,
  the failure is logged once, and the daemon carries on.

`urllib` in a thread rather than a new dependency: this is a handful of GET requests per map, and the daemon
already uses `asyncio.to_thread` for the GeoIP lookup this sits next to.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SUMMARIES_URL = "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/"
# Steam's own limit for one call; it silently drops the rest.
MAX_IDS = 100
# How long ids wait for company before the call goes out. A map change is a burst of connects: one call for all
# of them is kinder to Steam, and to us, than twenty.
BATCH_WINDOW = 1.0
# The sizes Steam returns, by the key each arrives under.
SIZES = {"small": "avatar", "medium": "avatarmedium", "full": "avatarfull"}


class SteamAvatars:
    """
    SteamID64 -> avatar URL: batched, cached, and never fatal.

    `enabled` is false without a Web API key, and then `urls()` answers with nothing: no caller has to know
    whether this installation has a key.
    """

    def __init__(self, api_key: str = "", size: str = "full", timeout: float = 5.0,
                 cache_seconds: float = 3600.0):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.api_key = (api_key or "").strip()
        self.size = size if size in SIZES else "full"
        self.timeout = max(1.0, float(timeout))
        # the same player reconnecting twice in an hour is not two lookups
        self.cache_seconds = max(0.0, float(cache_seconds))
        self._cache: dict[str, tuple[float, str]] = {}
        self._waiting: dict[str, asyncio.Future] = {}
        self._batch: asyncio.Task | None = None
        self._complained = False

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def configure(self, api_key: str = "", size: str = "full", timeout: float = 5.0) -> bool:
        """
        Adopt new settings without a restart. Returns whether anything actually changed.

        A Steam Web API key is set in the panel (`Steam.WebAPIKey`), and this object was built once at startup
        from the config - so saving the key did nothing at all until the daemon was bounced, while the panel
        said the setting was live. That is issue #193's "players are not getting their avatar from steam".

        A new key or a new size invalidates the cache: the cache holds "Steam has nothing for this id" as an
        answer too, and every one of those was recorded while there was no key to ask with. Whatever complaint
        was logged is forgotten with it, so a key that is wrong is reported once per key rather than once per
        daemon.
        """
        key, wanted = (api_key or "").strip(), size if size in SIZES else "full"
        changed = (key, wanted) != (self.api_key, self.size)
        self.api_key, self.size, self.timeout = key, wanted, max(1.0, float(timeout))
        if changed:
            self._cache.clear()
            self._complained = False
        return changed

    # ----------------------------------------------------------------------------------
    async def url(self, steam_id: str) -> str | None:
        """One player's avatar URL, or None: no key, not a SteamID64, unknown to Steam, Steam unreachable."""
        found = await self.urls([steam_id])
        return found.get(str(steam_id))

    async def urls(self, steam_ids: list[str]) -> dict[str, str]:
        """
        The avatar URL of every id Steam knows one for. An id Steam has nothing for is simply absent - a bot, a
        typo, an account with no picture.

        Ids asked for at the same moment share one call: each waits on its own future, and what goes out is
        whatever has accumulated when the window closes.
        """
        wanted = [str(steam_id) for steam_id in steam_ids if str(steam_id).isdigit()]
        if not wanted or not self.enabled:
            return {}

        pending: list[asyncio.Future] = []
        for steam_id in dict.fromkeys(wanted):                  # de-duplicated, order kept
            if self._fresh(steam_id) is not None:
                continue
            future = self._waiting.get(steam_id)
            if future is None:
                future = self._waiting[steam_id] = asyncio.get_running_loop().create_future()
            pending.append(future)

        if pending and (self._batch is None or self._batch.done()):
            self._batch = asyncio.create_task(self._run_batch(), name="steam-avatars")
        for future in pending:
            await asyncio.shield(future)                        # the result itself is read from the cache below

        found = {}
        for steam_id in dict.fromkeys(wanted):
            url = self._fresh(steam_id)
            if url:
                found[steam_id] = url
        return found

    def _fresh(self, steam_id: str) -> str | None:
        """What the cache holds for `steam_id` while it is still fresh: a URL, "" for "Steam has none", or None."""
        cached = self._cache.get(steam_id)
        if cached is None:
            return None
        if self.cache_seconds and time.monotonic() - cached[0] >= self.cache_seconds:
            return None
        return cached[1]

    def forget(self, steam_id: str) -> None:
        """Drop one id from the cache, so the next lookup really asks Steam (the panel's refresh button)."""
        self._cache.pop(str(steam_id), None)

    # ----------------------------------------------------------------------------------
    async def _run_batch(self) -> None:
        """
        Let the window close, then fetch everything waiting, in calls of at most `MAX_IDS`.

        The **outer** loop is what makes this safe to be the only batch: an id added after the inner loop
        emptied `_waiting` but before this task finished was waiting on a future nobody would ever resolve,
        because its own caller saw a task that was not done yet and started no new one. That is a player whose
        avatar is never looked up (and a task that never ends) - one connect in the wrong second of a map
        change. Re-checking here, and clearing `_batch` before the task completes, closes both halves of it:
        between the last `pop` and `_batch = None` there is no `await`, so nothing can slip in unnoticed.
        """
        try:
            while self._waiting:
                await asyncio.sleep(BATCH_WINDOW)
                while self._waiting:
                    batch = list(self._waiting)[:MAX_IDS]
                    try:
                        avatars = await asyncio.to_thread(self._fetch, batch)
                    except Exception as error:
                        self._complain(error)
                        avatars = {}
                    now = time.monotonic()
                    for steam_id in batch:
                        # "" is an answer too: it stops a player Steam knows nothing about from being asked
                        # about on every single connect
                        self._cache[steam_id] = (now, avatars.get(steam_id, ""))
                        future = self._waiting.pop(steam_id, None)
                        if future is not None and not future.done():
                            future.set_result(self._cache[steam_id][1])
        finally:
            self._batch = None

    def _fetch(self, steam_ids: list[str]) -> dict[str, str]:
        """One GetPlayerSummaries call, in a thread. Raises for a network or decoding problem."""
        query = urllib.parse.urlencode({"key": self.api_key, "steamids": ",".join(steam_ids)})
        request = urllib.request.Request(f"{SUMMARIES_URL}?{query}", headers={"User-Agent": "PulseStats"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:   # noqa: S310 - a fixed https URL
            payload = json.loads(response.read().decode("utf-8", "replace"))
        key = SIZES[self.size]
        avatars: dict[str, str] = {}
        for player in ((payload.get("response") or {}).get("players") or []):
            steam_id, url = str(player.get("steamid") or ""), str(player.get(key) or "")
            if steam_id and url.startswith("http"):
                avatars[steam_id] = url
        return avatars

    def _complain(self, error: Exception) -> None:
        """Once per daemon, not once per player: a key that is wrong is one problem, not fifty."""
        if self._complained:
            self.logger.debug("Steam avatars: %s", error)
            return
        self._complained = True
        if isinstance(error, urllib.error.HTTPError) and error.code in (401, 403):
            self.logger.warning("Steam avatars are off: Steam refused the Web API key (HTTP %s). Check the "
                                "Steam.WebAPIKey setting.", error.code)
        else:
            self.logger.warning("Steam avatars: %s (further failures are logged at debug level)", error)


# ======================================================================================
# Steam groups: what a clan is called, where it lives, and its picture (#304)
# ======================================================================================
GROUP_URL = "https://steamcommunity.com/gid/{gid}/memberslistxml/?xml=1"
GROUP_PAGE = "https://steamcommunity.com/gid/{gid}"


class SteamGroups:
    """
    A Steam group's SteamID64 -> {"name", "url", "avatar", "members", "headline", "tag"}: cached, one lookup at a time per group,
    and never fatal - the same rules as the avatars above.

    A group's public page answers without a Web API key, so a clan always gets its name and its link; its
    picture is only taken when the installation has a key (`Steam.WebAPIKey`), the setting that already says
    "this daemon may put Steam's pictures on the website" (PlayerManager.apply_clan_details).
    """

    # a failed lookup is retried after this long, not after cache_seconds: Steam's members list answers 429/503
    # often enough that six hours without a name would leave a clan shown as its id for no reason
    FAILURE_CACHE_SECONDS = 600.0
    # Lookups at the same time, in threads of their own. A lookup is up to three blocking requests (5 s, 20 s and
    # 5 s timeouts): on the default executor, the one every database call of the daemon waits on, the start's
    # refresh of a few hundred clans (or a player cycling cl_clanid) held its threads for minutes. The others wait
    # their turn here, in asyncio, so nothing piles up in the pool's own queue either.
    MAX_LOOKUPS = 2
    # Groups remembered (answers and failures alike), oldest dropped first: one entry per id ever asked about grew
    # with every value a client put in cl_clanid.
    MAX_CACHED = 4096

    def __init__(self, timeout: float = 5.0, cache_seconds: float = 6 * 3600.0):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.timeout = max(1.0, float(timeout))
        self.cache_seconds = max(0.0, float(cache_seconds))
        self._cache: dict[str, tuple[float, dict[str, str] | None]] = {}
        self._running: dict[str, asyncio.Task] = {}
        self._complained = False
        self._executor = ThreadPoolExecutor(max_workers=self.MAX_LOOKUPS, thread_name_prefix="steam-groups")
        self._slots = asyncio.Semaphore(self.MAX_LOOKUPS)

    def close(self) -> None:
        """The daemon stops: a lookup still running ends with its timeout, nothing queued starts."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def details(self, gid: str) -> dict[str, str] | None:
        """The group's details, or None: not a group id, unknown to Steam, Steam unreachable."""
        gid = str(gid)
        if not gid.isdigit():
            return None
        cached = self._cache.get(gid)
        ttl = self.cache_seconds if cached is None or cached[1] else min(self.cache_seconds, self.FAILURE_CACHE_SECONDS)
        if cached is not None and (not ttl or time.monotonic() - cached[0] < ttl):
            return cached[1]
        task = self._running.get(gid)
        if task is None:
            task = self._running[gid] = asyncio.create_task(self._lookup(gid), name=f"steam-group-{gid}")
        try:
            return await asyncio.shield(task)
        finally:
            if task.done():
                self._running.pop(gid, None)

    async def _lookup(self, gid: str) -> dict[str, str] | None:
        loop = asyncio.get_running_loop()
        async with self._slots:
            try:
                found = await loop.run_in_executor(self._executor, self._fetch, gid)
            except Exception as error:
                self._complain(error)
                found = None
            if not found:
                # the members list (XML) failed or said nothing: the group's own page has its name, tag and picture
                try:
                    found = await loop.run_in_executor(self._executor, self._fetch_page, gid)
                except Exception as error:
                    self.logger.debug("Steam groups: the page of %s did not answer either: %s", gid, error)
                    found = None
        self._cache.pop(gid, None)                        # re-inserted last: the dict's order is the age
        self._cache[gid] = (time.monotonic(), found)
        while len(self._cache) > self.MAX_CACHED:
            self._cache.pop(next(iter(self._cache)))
        return found

    def _fetch(self, gid: str) -> dict[str, str] | None:
        """One request for the group's members list (its first page is enough: the details head it)."""
        import xml.etree.ElementTree as ElementTree

        request = urllib.request.Request(GROUP_URL.format(gid=gid), headers={"User-Agent": "PulseStats"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:   # noqa: S310 - a fixed https URL
            body = response.read(256 * 1024)
        root = ElementTree.fromstring(body)       # Steam's own XML; no DTD, nothing external is resolved
        details = root.find("groupDetails")
        if details is None:
            return None

        def text(node, key: str) -> str:
            found = node.find(key) if node is not None else None
            return (found.text or "").strip() if found is not None and found.text else ""

        name = text(details, "groupName")
        if not name:
            return None
        custom = text(details, "groupURL")
        avatar = text(details, "avatarFull") or text(details, "avatarMedium")
        url = (f"https://steamcommunity.com/groups/{urllib.parse.quote(custom)}" if custom
               else GROUP_PAGE.format(gid=gid))
        return {
            "name": name[:128],
            "url": url,
            "avatar": avatar if avatar.startswith("http") else "",
            "members": text(details, "memberCount") or text(root, "memberCount"),
            "headline": text(details, "headline")[:255],
            # the tag is not in the XML: it is the abbreviation the group's own page heads with
            "tag": self._tag(url),
        }

    def _fetch_page(self, gid: str) -> dict[str, str] | None:
        """
        The fallback of _fetch: the group's public page (steamcommunity.com/gid/<id>, which redirects to its custom
        URL). Its title is "Steam Community :: Group :: <name>", its header has the tag, og:image the picture.
        """
        import html
        import re

        request = urllib.request.Request(GROUP_PAGE.format(gid=gid), headers={"User-Agent": "PulseStats"})
        # steamcommunity.com is often slow rather than down: the last try gets more time than the first
        with urllib.request.urlopen(request, timeout=max(self.timeout, 20.0)) as response:   # noqa: S310
            page = response.read(512 * 1024).decode("utf-8", "replace")
            url = response.geturl()
        title = re.search(r"<title>\s*Steam Community :: Group :: (.*?)\s*</title>", page, re.S)
        if not title:
            return None                                   # "Steam Community :: Error": no such group
        name = html.unescape(title.group(1)).strip()
        if not name:
            return None
        tag = re.search(r'class="grouppage_header_abbrev"[^>]*>([^<]*)<', page)
        avatar = re.search(r'<meta property="og:image" content="([^"]+)"', page)
        avatar_url = html.unescape(avatar.group(1)) if avatar else ""
        return {
            "name": name[:128],
            "url": url if url.startswith("https://steamcommunity.com/") else GROUP_PAGE.format(gid=gid),
            "avatar": avatar_url if avatar_url.startswith("http") else "",
            "members": "",
            "headline": "",
            "tag": html.unescape(tag.group(1)).strip()[:32] if tag else "",
        }

    def _tag(self, url: str) -> str:
        """A group's tag, from its public page; "" when the page does not say or cannot be read."""
        import html
        import re

        try:
            request = urllib.request.Request(url, headers={"User-Agent": "PulseStats"})
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - steamcommunity
                page = response.read(512 * 1024).decode("utf-8", "replace")
        except Exception as error:
            self.logger.debug("Steam groups: no tag for %s: %s", url, error)
            return ""
        found = re.search(r'class="grouppage_header_abbrev"[^>]*>([^<]*)<', page)
        return html.unescape(found.group(1)).strip()[:32] if found else ""

    def _complain(self, error: Exception) -> None:
        if self._complained:
            self.logger.debug("Steam groups: %s", error)
            return
        self._complained = True
        self.logger.warning("Steam groups: %s (further failures are logged at debug level)", error)


def clan_gid(clan_id: object) -> str | None:
    """
    A player's `cl_clanid` as the group's SteamID64, or None for "no clan".

    The game sends the group's 32-bit account id; 0, an empty value or anything that is not a number is no
    clan. A value that already is a SteamID64 of a group is taken as it is.
    """
    from pulsestats.Constants import STEAM_GROUP_ID64_BASE

    raw = str(clan_id if clan_id is not None else "").strip()
    if not raw.isdigit():
        return None
    value = int(raw)
    if value <= 0:
        return None
    if value >= STEAM_GROUP_ID64_BASE:
        return str(value)
    if value >= 1 << 32:
        return None
    return str(STEAM_GROUP_ID64_BASE + value)
