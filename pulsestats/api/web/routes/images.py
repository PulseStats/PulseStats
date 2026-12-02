"""
api/web/routes/images.py

Uploading a picture, instead of hosting it somewhere and pasting the URL (issue #170).

Every picture in this system is stored as **text**: a path or a URL on an entity's `data.image` or a type's
`data.image` / `data.type_image`. That is deliberate and does not change here - the daemon still keeps no
pictures in the database. What was missing is the other half: somewhere to put a file so that text can point
at it. `WebAPI.ImagesPath` is already served under `/api/images/`, so a file written into it is reachable the
moment it lands, and the path to paste is the one this returns.

Uploads go in one subfolder (`uploads/`) rather than next to the repository's own flags and weapons: a set that
ships with PulseStats and a set somebody added are different things to back up, and mixing them makes the
second impossible to find.

The rules a file has to pass are in `_checked_name` and `_check_bytes`:
  * a short list of extensions, matched against what the bytes actually start with - a `.png` that is really
    something else is refused, because this folder is served to every visitor;
  * SVG is accepted but refused-rather-than-cleaned: the file is parsed as XML and every element, attribute and
    link in it has to be on a short list of drawing-only ones (`_svg_problem`). A `<script>`, an `on...=` handler
    or a link that is not to the drawing itself is a stored XSS on the public site, so such a file is rejected
    instead of being quietly patched up. It is the second barrier, not the only one: `/api/images/` is also
    served with a policy that forbids script (API.py `_ImageFiles`);
  * a size cap, and a name reduced to characters that cannot walk out of the folder.
"""
from __future__ import annotations

import base64
import binascii
import logging
import re
import xml.parsers.expat
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from pulsestats.api.web import permissions as perms
from pulsestats.api.web.context import Viewer, WebContext
from pulsestats.api.web.dependencies import client_ip, get_context, require_any
from pulsestats.api.web.schemas import ImageUploadBody

router = APIRouter(prefix="/api/images-manage", tags=["images"])

# a picture ends up on an entity, a type, an award, a server, a game or the site itself: whoever may edit any
# one of those may upload one. Asking for `entities.manage` to set a server's banner would be an unrelated
# grant, and the site's logo is a `Website.*` setting - so the role that may change it has to be able to put
# the file somewhere (#196).
UPLOADERS = (perms.PERM_ENTITIES_MANAGE, perms.PERM_DEFINITIONS_MANAGE, perms.PERM_SERVERS_MANAGE,
             perms.PERM_GAMES_MANAGE, perms.PERM_PERIODS_MANAGE, perms.PERM_SETTINGS_MANAGE)
logger = logging.getLogger(__name__)

UPLOAD_FOLDER = "uploads"
MAX_BYTES = 2 * 1024 * 1024          # a 2 MB icon is already far larger than anything the panel draws
SERVED_PREFIX = "/api/images"

# extension -> the bytes a real file of that type starts with (None: checked another way)
_MAGIC: dict[str, tuple[bytes, ...] | None] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"),
    ".webp": (b"RIFF",),
    ".svg": None,
}
_SAFE_NAME = re.compile(r"[^a-zA-Z0-9._-]+")

# What an uploaded SVG may contain. A list of what is allowed, checked on the parsed XML, and not a pattern of
# what is refused, checked on the bytes: `<s:script>` with `xmlns:s` set to the SVG namespace, an `<h:script>`
# in the XHTML one, or `href="&#106;avascript:..."` are all a script to a browser and none of them is the text
# "<script" or "javascript:". The parser resolves prefixes and entities first, so what is checked here is what
# the browser will see.
_SVG_NS = "http://www.w3.org/2000/svg"
_SVG_ELEMENTS = frozenset({
    "svg", "g", "defs", "symbol", "use", "title", "desc", "metadata", "switch", "a", "view", "style",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan", "textPath", "image",
    "linearGradient", "radialGradient", "stop", "pattern", "clipPath", "mask", "marker", "filter",
    "animate", "animateMotion", "animateTransform", "mpath", "set",
    "feBlend", "feColorMatrix", "feComponentTransfer", "feComposite", "feConvolveMatrix", "feDiffuseLighting",
    "feDisplacementMap", "feDistantLight", "feDropShadow", "feFlood", "feFuncA", "feFuncB", "feFuncG",
    "feFuncR", "feGaussianBlur", "feImage", "feMerge", "feMergeNode", "feMorphology", "feOffset",
    "fePointLight", "feSpecularLighting", "feSpotLight", "feTile", "feTurbulence",
})
# what Inkscape and other editors leave in a saved file (<sodipodi:namedview>, <metadata><rdf:RDF>...): a browser
# knows nothing about these namespaces, so their elements are inert, and refusing them would refuse most drawings
_SVG_INERT_NAMESPACES = frozenset({
    "http://www.inkscape.org/namespaces/inkscape",
    "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "http://creativecommons.org/ns#",
    "http://web.resource.org/cc/",
    "http://purl.org/dc/elements/1.1/",
})
# a link may point inside the drawing (#gradient) or carry a picture in itself; anything else is a way out of it
_SVG_LINK = re.compile(r"#|data:image/(?:png|jpeg|gif|webp);base64,", re.IGNORECASE)
# what a browser drops from a URL before reading its scheme (WHATWG URL): C0 controls and spaces at either end,
# and a tab or a newline anywhere - " java\tscript:" is "javascript:"
_URL_IGNORED = re.compile(r"^[\x00-\x20]+|[\x00-\x20]+$|[\t\n\r]")


def _extension_of(name: str) -> str:
    return f".{name.rpartition('.')[2].lower()}"


def images_root(context: WebContext) -> Path:
    """The folder `/api/images/` serves, or a 409 saying why there is nowhere to put anything."""
    configured = str(context.settings.get("ImagesPath") or "").strip()
    if not configured:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "WebAPI.ImagesPath is empty: there is no folder to upload into")
    return Path(configured).expanduser()


def _checked_name(raw: Any) -> tuple[str, str]:
    """(file name, extension) for a name that cannot escape the folder, or a 400 explaining the refusal."""
    name = Path(str(raw or "")).name                      # drops any directory the client put in front
    stem, _, extension = name.rpartition(".")
    extension = f".{extension.lower()}"
    if not stem or extension not in _MAGIC:
        allowed = ", ".join(sorted(_MAGIC))
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"a picture has to be one of {allowed}")
    stem = _SAFE_NAME.sub("-", stem).strip("-.")[:64]
    if not stem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "that file name has nothing usable in it")
    return f"{stem}{extension}", extension


def _check_bytes(payload: bytes, extension: str) -> None:
    if not payload:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "the file is empty")
    if len(payload) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"a picture may be at most {MAX_BYTES // 1024} KB")
    magic = _MAGIC[extension]
    if magic is not None:
        if not payload.startswith(magic):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"this is not really a {extension} file")
        return
    # SVG: it is markup, and this folder is served to everybody who opens the site
    head = payload.lstrip()[:4096].lower()
    if b"<svg" not in head and b"<?xml" not in head:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "this is not really an .svg file")
    problem = _svg_problem(payload)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"that SVG is refused ({problem}); save it as a plain drawing (or upload a PNG) - "
                            f"this folder is served to every visitor")


class _RefusedSvg(Exception):
    pass


def _local(name: str) -> tuple[str, str]:
    """(namespace, local name) of an expat name: "uri local" with namespace processing, or just "local"."""
    namespace, _, local = name.rpartition(" ")
    return namespace, local


def _svg_problem(payload: bytes) -> str | None:
    """
    Why an uploaded SVG cannot be served, or None. Parsed with expat (the standard library's XML parser), with:
      * no DTD internal subset and no entity: `<!ENTITY>` is how markup is smuggled past a check on the bytes,
        and how a small file expands to gigabytes. A bare `<!DOCTYPE svg PUBLIC ...>`, which older editors
        write, is fine: expat never fetches it;
      * no processing instruction: `<?xml-stylesheet?>` loads a stylesheet or an XSLT that writes a page;
      * every element in the SVG namespace and on `_SVG_ELEMENTS` (or in an editor's inert namespace);
      * no `on...` attribute in any namespace, and every `href` (plain or `xlink:`) to `#...` or a data: picture;
      * no animation that rewrites an `href` or a handler (`<set attributeName="href" to="javascript:...">`).
    """
    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    depth = 0

    def refuse(reason: str) -> None:
        raise _RefusedSvg(reason)

    def doctype(_name: str, _system: str | None, _public: str | None, has_internal_subset: bool) -> None:
        if has_internal_subset:
            refuse("a DOCTYPE with declarations")

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal depth
        namespace, local = _local(name)
        if depth == 0 and (namespace, local) != (_SVG_NS, "svg"):
            refuse("its root is not an <svg> in the SVG namespace")
        depth += 1
        if namespace in _SVG_INERT_NAMESPACES:
            pass
        elif namespace != _SVG_NS or local not in _SVG_ELEMENTS:
            refuse(f"<{local}> is not a drawing element")
        for attribute, value in attributes.items():
            _ns, key = _local(attribute)
            key = key.lower()
            if key.startswith("on"):
                refuse(f"the {key} handler")
            if key == "href" and not _SVG_LINK.match(_URL_IGNORED.sub("", value)):
                refuse("a link out of the drawing")
            if key == "attributename":
                target = _URL_IGNORED.sub("", value).rpartition(":")[2].lower()
                if target == "href" or target.startswith("on"):
                    refuse(f"an animation of {target}")

    def end(_name: str) -> None:
        nonlocal depth
        depth -= 1

    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = lambda *_args: refuse("an entity declaration")
    parser.SkippedEntityHandler = lambda *_args: refuse("an entity")
    parser.ExternalEntityRefHandler = lambda *_args: refuse("an external entity")
    parser.ProcessingInstructionHandler = lambda *_args: refuse("a processing instruction")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(payload, True)
    except _RefusedSvg as reason:
        return str(reason)
    except xml.parsers.expat.ExpatError as error:
        return f"it is not well-formed XML: {error}"
    return None


def _decoded(data: str) -> bytes:
    """The base64 body as bytes, with the `data:image/png;base64,` prefix FileReader adds taken off."""
    text = data.strip()
    if text.startswith("data:"):
        _header, _, text = text.partition(",")
        if not text:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "that data: URL carries nothing")
    # a 2 MB cap on the bytes is a ~2.8 MB cap on the base64 of them: refuse before decoding
    if len(text) > (MAX_BYTES // 3 + 1) * 4 + 16:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"a picture may be at most {MAX_BYTES // 1024} KB")
    try:
        return base64.b64decode(text, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "'data' is not valid base64") from None


def _unique(folder: Path, name: str) -> Path:
    """`ak47.png`, then `ak47-2.png`: replacing somebody else's upload by name is not an upload."""
    candidate = folder / name
    if not candidate.exists():
        return candidate
    stem, _, extension = name.rpartition(".")
    for index in range(2, 1000):
        candidate = folder / f"{stem}-{index}.{extension}"
        if not candidate.exists():
            return candidate
    raise HTTPException(status.HTTP_409_CONFLICT, f"too many files called {name}")


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_image(
    body: ImageUploadBody,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require_any(*UPLOADERS)),
) -> dict:
    """
    Store a picture and answer the path to paste into an entity, a type or an award.

    The body is JSON - `{"name": "ak47.png", "data": "<base64>"}` - and not a multipart form, on purpose:
    multipart would make `python-multipart` a hard dependency of the whole web API, and a deployment that
    upgraded the code without reinstalling requirements would fail to import EVERY route, not just this one.
    A picture is capped at 2 MB here, so the base64 of one is a body like any other. The panel reads the file
    with FileReader and posts it the same way it posts everything else. A `data:` URL is accepted as-is, since
    that is what FileReader hands back.

    The answer's `path` is what every `image` field here takes, so the panel writes it straight into the field
    it was opened from.
    """
    name, extension = _checked_name(body.name)
    payload = _decoded(body.data)
    _check_bytes(payload, extension)

    folder = images_root(context) / UPLOAD_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    target = _unique(folder, name)
    target.write_bytes(payload)

    path = f"{SERVED_PREFIX}/{UPLOAD_FOLDER}/{target.name}"
    await context.audit(viewer, "image.upload", f"image:{target.name}",
                        {"path": path, "bytes": len(payload)}, client_ip(request))
    logger.info("uploaded %s (%d bytes) as %s", target.name, len(payload), path)
    return {"success": True, "path": path, "name": target.name, "bytes": len(payload)}


@router.get("/uploads")
async def list_uploads(
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require_any(*UPLOADERS)),
) -> dict:
    """What has been uploaded, newest first: the panel offers them so the same file is not uploaded twice."""
    folder = images_root(context) / UPLOAD_FOLDER
    if not folder.is_dir():
        return {"items": []}
    files = [one for one in folder.iterdir() if one.is_file() and _extension_of(one.name) in _MAGIC]
    files.sort(key=lambda one: one.stat().st_mtime, reverse=True)
    return {"items": [{"name": one.name,
                       "path": f"{SERVED_PREFIX}/{UPLOAD_FOLDER}/{one.name}",
                       "bytes": one.stat().st_size} for one in files[:200]]}


@router.delete("/uploads/{name}")
async def delete_upload(
    name: str,
    request: Request,
    context: WebContext = Depends(get_context),
    viewer: Viewer = Depends(require_any(*UPLOADERS)),
) -> dict:
    """
    Remove an uploaded picture. Only ever one of ours: the name goes through the same reduction as an upload,
    and only `uploads/` is looked in, so this cannot reach the repository's own pictures or anything outside.

    Nothing rewrites the entities that pointed at it - a picture that is gone draws the same fallback as one
    that was never set, and silently blanking somebody's `image` fields would be the worse surprise.
    """
    safe, _extension = _checked_name(name)
    target = images_root(context) / UPLOAD_FOLDER / safe
    if not target.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no uploaded picture called {safe}")
    target.unlink()
    await context.audit(viewer, "image.delete", f"image:{safe}", {"name": safe}, client_ip(request))
    return {"success": True, "name": safe}
