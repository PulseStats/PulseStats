"""
utils/webhooks.py

Period announcements to a webhook: "the week is over, here is who won", posted to a community's Discord (or to any
URL that takes JSON) the moment a period closes and hands out its awards.

Why the daemon does it rather than a bot reading the website: the moment a period closes is a moment only the
daemon sees. A bot polling `/awards/periods` would announce a week late or several times; the close itself is
exactly once (a close that fails to write is retried, and only the write that works announces).

The rules, from the operator's side:

  * **One message per closed period**, its awards batched in it: a map that gives five awards is one post, never
    five, which is what keeps a busy server under Discord's rate limit (a few messages a second per webhook).
  * **Which periods** is per webhook (`period_kinds`): a channel that wants the days and weeks does not want
    every map of a 24/7 server. Empty means every kind.
  * **Best effort.** The post runs in a worker thread of its own, after the period is closed and its events fired,
    with a short deadline. A dead Discord, a deleted webhook or a typo'd URL is a warning in the log and a `last_error`
    on the row the panel shows - never a period that fails to close, never a game event that waits.
  * **The URL is a secret.** A Discord webhook URL is the credential: whoever holds it can post in that channel
    as anything. It is stored as typed and never leaves the daemon whole: the API answers `mask_url()`, and
    every log line names the webhook by its name and the masked URL.
  * **https and public addresses only** (utils/outbound.py, #418): the URL is a field somebody types, and a daemon
    that POSTs wherever it is told is a tool for reaching the machine's own network.

Two formats: `discord` (content + one embed, mentions disabled so a player called "@everyone" pings nobody) and
`json`, the whole announcement as data for anything else (a Slack relay, a script, a home-made bot).
"""
from __future__ import annotations

import asyncio
import http.client
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Iterable, Mapping

from pulsestats.utils.common import utcnow
from pulsestats.utils.outbound import Deadline, PublicHTTPSHandler, check_url

logger = logging.getLogger(__name__)

FORMATS = ("discord", "json")
POST_TIMEOUT = 5.0                     # per socket operation
POST_DEADLINE = 8.0                    # the whole post: connect, TLS, body and answer
MAX_URL_LENGTH = 512                   # pulsestats_webhooks.url
USER_AGENT = "PulseStats (webhook announcements)"
# The announcements' own threads. On the default executor, the one every database call of the daemon waits on, the
# days of a few servers closing together while Discord does not answer held all its threads (as SteamGroups' did).
_POSTS = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webhooks")

# Discord's own limits for one message (https://discord.com/developers/docs/resources/message#embed-object-
# embed-limits). Past any of them the whole post is refused with a 400, so the message is cut to fit instead.
_DISCORD_FIELDS = 25
_DISCORD_FIELD_NAME = 256
_DISCORD_FIELD_VALUE = 1024
_DISCORD_TITLE = 256
_DISCORD_TOTAL = 5800                  # 6000 for every text of the embeds together, with some room
_DISCORD_CONTENT = 2000
_DISCORD_COLOR = 0x4C8DFF              # the panel's own accent
# what a name may not do in Discord markdown: be bold, italic, struck, a spoiler, a quote, code or a [masked](link)
_MARKDOWN = str.maketrans({ch: "\\" + ch for ch in "\\*_~`|>[]"})


# ---------------------------------------------------------------------------------------------------------------
# The URL: checked when it is saved, masked whenever it is shown
# ---------------------------------------------------------------------------------------------------------------
def check_webhook_url(url: Any) -> str:
    """The URL to store, or a ValueError the panel shows (https, a public host: utils/outbound.check_url)."""
    return check_url(url, MAX_URL_LENGTH)


def mask_url(url: Any) -> str:
    """
    What the panel and the logs show of a webhook URL: its host and the last four characters, enough to tell two
    webhooks apart and to recognise one, never enough to post with. `https://discord.com/api/webhooks/1234/abcd...wxyz`
    is `https://discord.com/…wxyz`.
    """
    text = str(url or "").strip()
    try:
        parsed = urllib.parse.urlsplit(text)
        host = parsed.hostname or ""
    except ValueError:
        host = ""
    if not host:
        return "…"
    rest = text[text.find(host) + len(host):]
    tail = rest[-4:] if len(rest) > 12 else ""
    return f"{parsed.scheme}://{host}/…{tail}"


def parse_kinds(value: Any) -> list[str]:
    """`period_kinds` as stored (a comma-separated list, NULL or empty for every kind) or as sent (a list)."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple, set)) else str(value).split(",")
    seen: list[str] = []
    for item in items:
        kind = str(item).strip()
        if kind and kind not in seen:
            seen.append(kind)
    return seen


def stored_kinds(kinds: Iterable[str] | None) -> str | None:
    """The other direction: NULL for "every kind", so an empty choice in the panel cannot mean "none"."""
    listed = parse_kinds(list(kinds) if kinds is not None else None)
    return ",".join(listed) if listed else None


def wants(row: Mapping[str, Any], kind: str) -> bool:
    """Whether this webhook announces a closed period of `kind`: it is on, and lists the kind or lists none."""
    if not row.get("is_active"):
        return False
    kinds = parse_kinds(row.get("period_kinds"))
    return not kinds or kind in kinds


# ---------------------------------------------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------------------------------------------
def format_value(value: Any) -> str:
    """42.0 -> "42", 1.23456 -> "1.23", 12345 -> "12,345": a number a reader reads, not a float's repr."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return f"{int(number):,}"
    return f"{number:,.2f}"


def _iso(moment: Any) -> str | None:
    if isinstance(moment, datetime):
        # the daemon's datetimes are naive UTC; say so, or Discord reads them as the reader's local time
        return moment.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    return None


def _escape(text: Any) -> str:
    """A player's name in Discord markdown: `*Alice*` stays the name, not italics."""
    return str(text).translate(_MARKDOWN)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _duration(seconds: Any) -> str:
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return ""
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def grouped_awards(announcement: Mapping[str, Any]) -> list[tuple[str, list[Mapping[str, Any]]]]:
    """The awards as (award name, its podium), in the order the period gave them."""
    groups: dict[str, tuple[str, list[Mapping[str, Any]]]] = {}
    for award in announcement.get("awards") or []:
        key = str(award.get("award_key"))
        groups.setdefault(key, (str(award.get("award_name") or key), []))[1].append(award)
    return [(name, sorted(podium, key=lambda one: int(one.get("rank") or 0))) for name, podium in groups.values()]


def headline(announcement: Mapping[str, Any]) -> str:
    """"Map ze_bathroom is over on My ZE server" - the line both formats lead with."""
    period = announcement.get("period") or {}
    server = announcement.get("server") or {}
    scope = period.get("scope_name") or period.get("scope")
    what = f"{period.get('name') or period.get('kind') or 'A period'}" + (f" {scope}" if scope else "")
    return f"{what} is over on {server.get('name') or server.get('short_name') or 'the server'}"


def discord_payload(announcement: Mapping[str, Any]) -> dict[str, Any]:
    """
    One Discord message: a line of content, then an embed with one field per award holding its podium.

    `allowed_mentions: {"parse": []}` is not decoration: a player who calls themselves "@everyone" would
    otherwise ping the whole community every time they top a leaderboard.
    """
    period = announcement.get("period") or {}
    test = bool(announcement.get("test"))
    title = _cut(("Test: " if test else "") + headline(announcement), _DISCORD_TITLE)
    fields: list[dict[str, Any]] = []
    used = len(title)
    groups = grouped_awards(announcement)
    for name, podium in groups[:_DISCORD_FIELDS]:
        lines = []
        for award in podium:
            unit = f" {award['unit']}" if award.get("unit") else ""
            lines.append(f"{award.get('rank')}. **{_escape(award.get('winner') or award.get('target_name'))}**"
                         f" — {format_value(award.get('value'))}{unit}")
        field = {"name": _cut(_escape(name), _DISCORD_FIELD_NAME),
                 "value": _cut("\n".join(lines) or "-", _DISCORD_FIELD_VALUE), "inline": False}
        size = len(field["name"]) + len(field["value"])
        if used + size > _DISCORD_TOTAL:
            break
        fields.append(field)
        used += size
    details = []
    if period.get("duration") is not None:
        details.append(f"Lasted {_duration(period.get('duration'))}")
    participants = period.get("players")
    if participants:
        details.append(f"{participants} player{'s' if participants != 1 else ''}")
    if len(fields) < len(groups):
        details.append(f"{len(groups) - len(fields)} more award(s) on the website")
    embed: dict[str, Any] = {"title": title, "color": _DISCORD_COLOR, "fields": fields,
                             "footer": {"text": "PulseStats"}}
    if details:
        embed["description"] = " · ".join(details)
    if _iso(period.get("ended_at")):
        embed["timestamp"] = _iso(period.get("ended_at"))
    content = ("This is a test message from PulseStats: the webhook works." if test
               else f"**{_escape(headline(announcement))}**")
    return {"content": _cut(content, _DISCORD_CONTENT), "embeds": [embed], "allowed_mentions": {"parse": []}}


def json_payload(announcement: Mapping[str, Any]) -> dict[str, Any]:
    """Everything, as data: `event` (period_closed or test), `server`, `period` and `awards`."""
    period = dict(announcement.get("period") or {})
    for key in ("started_at", "ended_at"):
        if isinstance(period.get(key), datetime):
            period[key] = _iso(period[key])
    return {"event": "test" if announcement.get("test") else "period_closed", "text": headline(announcement),
            "server": dict(announcement.get("server") or {}), "period": period,
            "awards": [dict(award) for award in announcement.get("awards") or []]}


def payload(fmt: str | None, announcement: Mapping[str, Any]) -> dict[str, Any]:
    return json_payload(announcement) if fmt == "json" else discord_payload(announcement)


def sample_announcement(server_name: str, short_name: str = "") -> dict[str, Any]:
    """What "Send a test message" sends: a made-up week with one award, so the operator sees the real layout."""
    now = utcnow().replace(microsecond=0)
    return {
        "test": True,
        "server": {"name": server_name, "short_name": short_name},
        "period": {"id": 0, "kind": "week", "name": "Week", "scope": None, "scope_name": None,
                   "started_at": now, "ended_at": now, "duration": 7 * 86400, "players": 3},
        "awards": [
            {"award_key": "example", "award_name": "Example award", "rank": rank, "winner": winner,
             "target_name": winner, "entity_type": "player", "value": value}
            for rank, (winner, value) in enumerate((("Alice", 42), ("Bob", 30), ("Carl", 12.5)), start=1)
        ],
    }


# ---------------------------------------------------------------------------------------------------------------
# The post
# ---------------------------------------------------------------------------------------------------------------
class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A webhook answers, it does not send us elsewhere: a 3xx is a failure, not a second POST to a new URL."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        return None


def _open(request: urllib.request.Request, deadline: Deadline) -> Any:
    opener = urllib.request.build_opener(PublicHTTPSHandler(deadline), _NoRedirects)
    return opener.open(request, timeout=POST_TIMEOUT)


def send(url: str, body: Mapping[str, Any]) -> tuple[bool, str | None]:
    """
    POST `body` as JSON to `url`. (True, None) on a 2xx, (False, why) otherwise - never an exception, and never
    the URL in the reason: it ends up in the panel and in the log.

    Blocking: call it in a worker thread (`asyncio.to_thread`).
    """
    try:
        url = check_webhook_url(url)
    except ValueError as error:
        return False, str(error)
    data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT})
    deadline = Deadline(POST_DEADLINE)
    try:
        with _open(request, deadline) as response:
            status = int(getattr(response, "status", 0) or 0)
            response.read(4096)
        if deadline.expired:
            return False, "timed out"
        if 200 <= status < 300:
            return True, None
        return False, f"HTTP {status}"
    except urllib.error.HTTPError as error:
        reason = ""
        try:
            raw = error.read(512).decode("utf-8", "replace")
            reason = str((json.loads(raw) or {}).get("message") or "") if raw.startswith("{") else ""
        except Exception:                                  # the answer is a courtesy, not something to fail on
            reason = ""
        return False, f"HTTP {error.code}" + (f": {_cut(reason, 160)}" if reason else "")
    except urllib.error.URLError as error:
        return False, "timed out" if deadline.expired else _cut(f"could not connect ({error.reason})", 200)
    except (OSError, ValueError) as error:
        return False, "timed out" if deadline.expired else _cut(f"could not connect ({error})", 200)
    except http.client.HTTPException as error:             # its text can hold the path of the URL: only its name
        return False, "timed out" if deadline.expired else f"not a valid HTTP answer ({type(error).__name__})"
    finally:
        deadline.stop()


async def deliver(repository: Any, server_id: int, kind: str, announcement: Mapping[str, Any],
                  label: str = "", log: logging.Logger | None = None) -> int:
    """
    Post one closed period to every webhook of the server that announces `kind`; how many posts worked.

    Each result is written back (`last_sent_at`, `last_ok`, `last_error`) so the panel can say "this one has
    been failing since Tuesday" instead of the operator finding out from a quiet channel. Nothing raises: this
    runs as a task nobody awaits, after the period is closed.
    """
    log = log or logger
    loader = getattr(repository, "load_webhooks", None)
    if loader is None:
        return 0
    try:
        rows = await asyncio.to_thread(loader, server_id)
    except Exception as error:
        log.warning("[%s] could not read the webhooks, the %s announcement is skipped: %s", label, kind, error)
        return 0
    sent = 0
    for row in rows:
        if not wants(row, kind):
            continue
        try:
            ok, error = await asyncio.get_running_loop().run_in_executor(
                _POSTS, send, row["url"], payload(row.get("format"), announcement))
        except Exception as unexpected:                    # send() does not raise; a bug in it must not either
            ok, error = False, f"could not post ({type(unexpected).__name__})"
        if ok:
            sent += 1
            log.debug("[%s] announced the %s to webhook '%s'", label, kind, row.get("name"))
        else:
            log.warning("[%s] webhook '%s' (%s) refused the %s announcement: %s", label, row.get("name"),
                        mask_url(row.get("url")), kind, error)
        try:
            await asyncio.to_thread(repository.record_webhook_result, row["id"], ok, error)
        except Exception:
            log.debug("[%s] could not store the result of webhook '%s'", label, row.get("name"), exc_info=True)
    return sent
