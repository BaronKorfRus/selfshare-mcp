"""Bounded browser uploads and passive thumbnail responses."""

import asyncio
import re
import runpy
import tarfile
import tempfile
import textwrap
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from .store import NotFound, ValidationError, _norm_rel, _to_ts
from .thumbnails import cached
from .uploads import UploadTooLarge


@lru_cache(maxsize=1)
def _site_rules():
    # The same standalone checker ships with the client skill and the MCP image.
    script = (
        Path(__file__).resolve().parents[1]
        / ".agents/skills/share-publish/scripts/upload.py"
    )
    rules = runpy.run_path(str(script))
    return rules["check_site"], rules["PackagingError"]


def _check(staging):
    check, error = _site_rules()
    try:
        check(staging)
    except (error, UnicodeError, ValueError) as exc:
        raise ValidationError("invalid static site") from exc


def _pack(files, stream, limit):
    total = 0
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for item in files:
            parts = _norm_rel(item.filename or "")
            if not parts or any(":" in p for p in parts) or item.size is None:
                raise ValidationError("invalid file")
            total += item.size
            if total > limit:
                raise UploadTooLarge("source too large")
            info = tarfile.TarInfo("/".join(parts))
            info.size = item.size
            archive.addfile(info, item.file)
    stream.seek(0)


async def upload_files(req, uploads, auth, device, secret, *, publish):
    # Reserve quota before parsing multipart. The owner session is part of the
    # claim identity, but quota is shared with the originating MCP token.
    if not req.headers.get("content-type", "").startswith("multipart/form-data;"):
        raise HTTPException(415)
    owner = device["token_id"] + ":owner:" + device["id"]
    received = 0

    async def limited():
        nonlocal received
        message = await req.receive()
        received += len(message.get("body", b""))
        if received > uploads.max_upload_bytes + 1024 * 1024:
            raise HTTPException(413)
        return message

    request = Request(req.scope, limited)
    fields = {}

    async def archive():
        async with request.form(
            max_files=uploads.store.max_files, max_fields=2, max_part_size=16384
        ) as form:
            files = form.getlist("files")
            bid = form.get("bundle_id")
            rid = form.get("request_id", "")
            if publish:
                title = form.get("title")
                if bid is not None or not isinstance(title, str) or not 1 <= len(title.strip()) <= 200 or not rid:
                    raise ValidationError("invalid title or request")
                fields["title"] = title.strip()
            elif not isinstance(bid, str) or not re.fullmatch("[0-9a-f]{32}", bid):
                raise ValidationError("invalid publication")
            if (
                not isinstance(rid, str)
                or len(rid) > 128
                or not files
                or any(not getattr(f, "filename", None) for f in files)
            ):
                raise ValidationError("invalid upload")
            fields["id"] = bid
            fields["hash"] = uploads.store.hash_key(owner + ":" + rid) if rid else None
            with tempfile.TemporaryFile(dir=uploads.uploads_dir) as tmp:
                if (
                    len(files) == 1
                    and files[0].filename.lower().endswith(".tar.gz")
                    and "/" not in files[0].filename
                ):
                    src = files[0].file
                else:
                    await asyncio.to_thread(
                        _pack, files, tmp, uploads.store.max_total_bytes
                    )
                    src = tmp
                while chunk := await asyncio.to_thread(src.read, 128 * 1024):
                    yield chunk

    uid = await uploads.receive(owner, archive())

    def validate(staging):
        _check(staging)
        if not auth.authenticate(secret):
            raise HTTPException(401)

    try:
        if publish:
            issued = await asyncio.to_thread(
                uploads.publish, owner, uid, fields["title"], validate=validate,
                owner_request=fields["hash"], embed_allowed=True,
            )
            return {"ok": True, "bundle_id": issued.bundle_id}
        await asyncio.to_thread(
            uploads.update,
            owner,
            uid,
            fields["id"],
            validate=validate,
            owner_request=fields["hash"],
        )
    except Exception:
        # No client sees this upload id. Failed attempts cannot be resumed.
        await asyncio.to_thread(uploads.discard_private, uid, owner)
        raise
    return {"ok": True}


class _Heading(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tag = ""
        self.titles = {}
        self.image = None

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        if tag == "img" and self.image is None:
            self.image = dict(attrs).get("src")

    def handle_endtag(self, tag):
        self.tag = ""

    def handle_data(self, data):
        if self.tag in ("h1", "title") and data.strip():
            self.titles.setdefault(self.tag, data.strip()[:120])


def _image(path, headers):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 4 * 1024 * 1024:
        return None
    with path.open("rb") as src:
        head = src.read(12)
        for magic, mime in [
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff", "image/jpeg"),
            (b"GIF87a", "image/gif"),
            (b"GIF89a", "image/gif"),
            (b"RIFF", "image/webp"),
        ]:
            if head.startswith(magic) and (magic != b"RIFF" or head[8:] == b"WEBP"):
                return Response(head + src.read(), media_type=mime, headers=headers)
    return None


def preview(store, bid):
    """No iframe or HTML execution, no requests to public secret links."""
    with store._connect() as db:
        row = db.execute(
            "SELECT title, main_file, COALESCE(content_dir,id) dir FROM bundles WHERE id=?",
            (bid,),
        ).fetchone()
    if not row:
        raise NotFound("missing")
    path = store.bundles_dir / row["dir"] / row["main_file"]
    title = row["title"]
    suffix = path.suffix.lower()
    headers = {"Content-Security-Policy": "default-src 'none'; sandbox"}
    if data := cached(store, "s", row["dir"]):
        return Response(data, media_type="image/jpeg", headers=headers)
    try:
        if image := _image(path, headers):
            return image
        if suffix in (".html", ".htm"):
            parser = _Heading()
            with path.open("rb") as src:
                parser.feed(src.read(65536).decode("utf8", "replace"))
            title = parser.titles.get("h1") or parser.titles.get("title") or title
            # Confine relative references to this bundle. Never fetch external data.
            for name in ("cover.webp", "cover.png", "cover.jpg", parser.image):
                parts = _norm_rel(name) if name else None
                if not parts or any(":" in part for part in parts):
                    continue
                candidate = path.parent.joinpath(*parts)
                if not candidate.resolve().is_relative_to(path.parent.resolve()):
                    continue
                if image := _image(candidate, headers):
                    return image
    except (FileNotFoundError, ValueError, AssertionError):
        pass
    colors = ["#3055c5", "#146655", "#7146aa", "#304259", "#a44938"]
    color = colors[int(bid[:4], 16) % len(colors)]
    lines = textwrap.wrap(
        " ".join(title.split())[:100], width=19, max_lines=3, placeholder="…"
    )
    text = "".join(
        f'<text x="34" y="{95 + i * 38}" font-size="29">{escape(line)}</text>'
        for i, line in enumerate(lines)
    )
    rings = "".join(
        f'<circle cx="455" cy="208" r="{40 + i * 10}" fill="none" stroke="white" opacity=".23"/>'
        for i in range(16)
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 256" font-family="sans-serif" font-weight="bold" fill="white"><rect width="480" height="256" fill="{color}"/>{rings}{text}<text x="34" y="215" font-size="15">{escape((suffix[1:] or "file")[:10].upper())}</text></svg>'
    return Response(svg, media_type="image/svg+xml", headers=headers)


def view_publication(store, link_id, relative):
    """Serve the current active revision under the authenticated owner path."""
    from .web import _ACTIVE_DOWNLOAD, _CSP_HTML, _CSP_OTHER, _guess_mime

    with store._connect() as db:
        row = db.execute(
            """SELECT l.revoked_ts, l.active_until_ts, l.retention_until_ts,
                      b.main_file, coalesce(b.content_dir, b.id) AS directory
               FROM links l JOIN bundles b ON b.id=l.bundle_id WHERE l.id=?""",
            (link_id,),
        ).fetchone()
        if not row or store._link_state(row, _to_ts(None)) != "active":
            raise NotFound("link unavailable")
        path = store.safe_path(row["directory"], relative or row["main_file"])
        if not path:
            raise NotFound("file unavailable")
        stat = path.stat()
    mime = _guess_mime(path)
    attachment = path.suffix.lower() in _ACTIVE_DOWNLOAD
    return FileResponse(
        path,
        stat_result=stat,
        media_type=mime,
        filename=path.name,
        content_disposition_type="attachment" if attachment else "inline",
        headers={
            "Content-Security-Policy": _CSP_HTML if mime == "text/html" else _CSP_OTHER
        },
    )

def video_preview(store, vid):
    from .social import render
    from .video_store import JOIN

    with store._connect() as db:
        row = db.execute(f"SELECT title FROM {JOIN} WHERE video_id=? AND state='ready' AND deleted IS NULL",
                         (vid,)).fetchone()
    if not row:
        raise NotFound("missing")
    data = cached(store, "v", vid) or render("Видео", row["title"], "")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
