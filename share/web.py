"""Public HTTP surface: expiring publication serving, request form, healthz."""

from __future__ import annotations

import hmac
import ipaddress
import logging
import mimetypes
import re
import os
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path
from typing import Callable

from flask import Flask, Response, abort, render_template, request, send_file

from . import social
from .owner_auth import VIEW_COOKIE, owner_view
from .store import NotFound, NotInFormWindow, RateLimited, Resolved, Store, ValidationError

UTC = timezone.utc

# Deterministic content types (avoid OS mime registry differences).
_MIME = {
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".svgz": "image/svg+xml",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".xml": "application/xml",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".zip": "application/zip",
}

# Types that can execute script when opened directly: force download.
_ACTIVE_DOWNLOAD = {".svg", ".svgz", ".xml", ".xhtml", ".js", ".mjs", ".wasm", ".json", ".swf"}

_TEXT_TYPES = {"text/html", "text/css", "text/javascript", "text/plain", "text/markdown", "application/json"}

_CSP_HTML = (
    "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; "
    "font-src 'self'; media-src 'self'; script-src 'none'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
    "sandbox allow-same-origin allow-popups allow-downloads"
)
_CSP_OTHER = "default-src 'none'; sandbox"
_CSP_PAGE = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; "
    "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
)

_VISITOR_COOKIE = "share_visitor"
_VISITOR_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")
_VISITOR_MAX_AGE = 30 * 86400


class _RedactPathFilter(logging.Filter):
    """Remove publication keys from access-log lines."""

    _pattern = re.compile(r"(/(?:s|v|preview|request-access)/)([^/\s?\"']+)")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            return True
        if self._pattern.search(message):
            record.msg = self._pattern.sub(r"\1<redacted>", message)
            record.args = ()
        return True


def install_log_redaction(logger: logging.Logger) -> None:
    for existing in list(logger.filters):
        if isinstance(existing, _RedactPathFilter):
            return
    logger.addFilter(_RedactPathFilter())


class _MissLimiter:
    def __init__(self, limit: int, window_seconds: int = 60) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=max(1,limit+1)))
        self._sweep = 0.0
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Record one miss; return True when the caller is over the limit."""
        now = time.monotonic()
        with self._lock:
            if now >= self._sweep:
                for name in [name for name, hits in self._hits.items() if now-hits[-1]>self.window]:
                    del self._hits[name]
                self._sweep = now+self.window
            bucket = self._hits[key]
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            bucket.append(now)
            return len(bucket) > self.limit


def _is_text(mime: str) -> bool:
    return mime in _TEXT_TYPES


def _guess_mime(path: Path) -> str:
    return _MIME.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or "application/octet-stream"


_ROOT = Path(__file__).parent
_BADGE = (
    (_ROOT / "templates/project_badge.html").read_bytes()
    + b"<style>" + (_ROOT / "video_ui/project.css").read_bytes() + b"</style>"
)


def _brand_html(resp: Response, tags) -> None:
    """Insert the site icon in the head without buffering a large publication."""
    stream = resp.response
    chunks = iter(stream)
    prefix = bytearray()
    for chunk in chunks:
        prefix.extend(chunk)
        if re.search(rb"<body\b[^>]*>", prefix, re.I) or len(prefix) >= 65536:
            break

    icon = b'<link rel="icon" href="/favicon.ico?v=1" type="image/x-icon">'
    position = prefix.lower().find(b"</head>")
    body = re.search(rb"<body\b[^>]*>", prefix, re.I)
    if body and body.start() > position:
        prefix[body.end():body.end()] = _BADGE
        resp.content_length += len(_BADGE)
    if position >= 0:
        head = re.search(rb"<head\b[^>]*>", prefix[:position], re.I)
        position = head.end() if head else position
        icon += tags.encode()
        prefix[position:position] = icon
        resp.content_length += len(icon)
    if body or position >= 0:
        resp.set_etag(resp.get_etag()[0] + "-brand4")
    resp.response = chain((bytes(prefix),), chunks)
    resp.call_on_close(stream.close)
    resp.make_conditional(request, accept_ranges=True, complete_length=resp.content_length)


def create_app(
    store: Store,
    *,
    now_fn: Callable[[], datetime] | None = None,
    healthz_token: str = "",
    trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1"),
    storage_quota_bytes: int = 5 * 1024 * 1024 * 1024,
    download_limit: int = 16,
    miss_limit: int = 30,
    base_url: str = "",
    shared_owner: bool = False,
) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False
    app.config["SHARE_BASE_URL"] = base_url
    now = now_fn or (lambda: datetime.now(UTC))
    miss_limiter = _MissLimiter(miss_limit)
    download_slots = threading.BoundedSemaphore(download_limit)

    install_log_redaction(app.logger)
    install_log_redaction(logging.getLogger("werkzeug"))

    social.register(app, store, now, os.getenv("SHARE_VIDEO_PUBLIC") == "1")

    @app.get("/about/<name>.webp")
    def about_screenshot(name):
        if name not in {"catalog", "tiles", "stats", "videos", "upload"}:
            abort(404)
        return send_file(Path(app.root_path) / "about_ui" / f"{name}.webp",
                         mimetype="image/webp", max_age=3600)

    @app.get("/")
    def home():
        return Response(status=302, headers={"Location": "/about/", "Cache-Control": "no-store"})

    @app.get("/about")
    @app.get("/about/")
    def about():
        repo = os.getenv("SHARE_PROJECT_URL", "")
        if not re.fullmatch(r"https://github[.]com/[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repo):
            repo = ""
        response = app.make_response(render_template("about.html", repo=repo, social_tags=social.metadata(
            base_url, social.ABOUT, "/preview/about.jpg"), canonical=base_url.rstrip("/") + "/about/"))
        response.headers["Cache-Control"] = "public, max-age=600"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        return response

    @app.get("/robots.txt")
    def robots():
        agents = "".join(f"User-agent: {name}\n" for name in social.BOTS)
        return Response(agents + "Allow: /s/\nAllow: /v/\nAllow: /about\nAllow: /preview/\n"
                        "Disallow: /admin/\nDisallow: /mcp\nDisallow: /v1/\n"
                        "Disallow: /request-access/\n\nUser-agent: *\n"
                        "Allow: /about\nAllow: /preview/about.jpg\nDisallow: /\n",
                        mimetype="text/plain")

    @app.get("/favicon.ico")
    def favicon():
        return send_file(Path(app.root_path) / "favicon.ico", mimetype="image/x-icon", max_age=3600)

    def _client_ip() -> str:
        remote = request.remote_addr or ""
        forwarded = request.headers.get("X-Forwarded-For", "")
        trusted = remote in trusted_proxies
        if not trusted and remote:
            try:
                trusted = ipaddress.ip_address(remote).is_private
            except ValueError:
                trusted = False
        if trusted and forwarded:
            return forwarded.split(",")[0].strip()
        return remote

    from .video_web import register
    register(app, store, now, base_url, _client_ip, _MissLimiter(240), shared_owner,
             public=os.getenv("SHARE_VIDEO_PUBLIC") == "1")

    def _page(mode: str, *, title: str | None = None, key: str = "", error: str = ""):
        resp = app.make_response(
            render_template("closed.html", mode=mode, title=title, key=key, error=error)
        )
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = _CSP_PAGE
        return resp

    def _serve(path: Path, tags=""):
        if not download_slots.acquire(blocking=False):
            resp = Response(
                "Сервис занят, попробуйте через секунду.",
                status=503,
                content_type="text/plain; charset=utf-8",
            )
            resp.headers["Retry-After"] = "1"
            resp.headers["Cache-Control"] = "no-store"
            resp.headers["X-Content-Type-Options"] = "nosniff"
            return resp
        try:
            mime = _guess_mime(path)
            as_attachment = path.suffix.lower() in _ACTIVE_DOWNLOAD
            resp = send_file(
                path,
                mimetype=mime,
                conditional=mime != "text/html",
                as_attachment=as_attachment,
                download_name=path.name,
            )
            if mime == "text/html":
                try:
                    _brand_html(resp, tags)
                except Exception:
                    resp.close()
                    raise
        except Exception:
            download_slots.release()
            raise
        # send_file defaults to direct_passthrough, which hands the file
        # iterator straight to the WSGI server. Closing that passthrough
        # response skips call_on_close, so the semaphore slot would leak and
        # later requests would get 503. Wrapping keeps lazy iteration and the
        # file close, and makes close() release the slot.
        resp.direct_passthrough = False
        resp.call_on_close(download_slots.release)

        ctype = mime
        if _is_text(mime) or mime in ("application/xml", "image/svg+xml"):
            ctype = f"{mime}; charset=utf-8"
        resp.headers["Content-Type"] = ctype
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = _CSP_HTML if mime == "text/html" else _CSP_OTHER
        return resp

    def _closed(status: int):
        return _page("closed"), status

    def _wants_prefetch() -> bool:
        purpose = " ".join(
            request.headers.get(name, "") for name in ("Purpose", "Sec-Purpose")
        ).lower()
        return "prefetch" in purpose or "prerender" in purpose

    def _count_visit(link_id: str, resp):
        value = request.cookies.get(_VISITOR_COOKIE, "")
        if not _VISITOR_PATTERN.match(value):
            value = secrets.token_urlsafe(32)
        try:
            stamp = now()
            marker = request.cookies.get(VIEW_COOKIE)
            if shared_owner and marker:
                with store._connect() as db:
                    if owner_view(db, marker, stamp.timestamp()):
                        return resp
            counted = store.record_visit(link_id, value, now=stamp)
        except sqlite3.Error:
            # The publication was already served; never fail it for statistics.
            app.logger.warning("visit statistics write failed")
            return resp
        if counted:
            resp.set_cookie(
                _VISITOR_COOKIE,
                value,
                max_age=_VISITOR_MAX_AGE,
                secure=True,
                httponly=True,
                samesite="Lax",
                path="/s/",
            )
        return resp

    def _handle(key: str, subpath: str | None):
        resolved: Resolved = store.resolve(key, now=now())
        if resolved.state == "missing":
            if miss_limiter.hit(_client_ip()):
                resp = _page("closed")
                resp.status_code = 429
                resp.headers["Retry-After"] = "60"
                return resp
            return _closed(404)
        if resolved.state == "closed":
            return _closed(410)
        if resolved.state == "expired":
            if subpath is None and not social.crawler():
                return _page("form", title=resolved.title, key=key)
            return _closed(410)

        # Browsers resolve relative assets against the parent of a slashless URL.
        if not social.crawler() and request.endpoint == "serve_root_no_slash" and _guess_mime(Path(resolved.main_file)) == "text/html":
            return Response(status=307, headers={
                "Location": f"/s/{key}/",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            })

        current_dir = resolved.content_dir or resolved.bundle_id

        def _serve_current(current_resolved, directory):
            rel = current_resolved.main_file if subpath is None else subpath
            if "_embed" in Path(rel).parts:
                return None
            candidate = store.safe_path(directory, rel)
            if candidate is None:
                return None
            if rel != current_resolved.main_file:
                return _serve(candidate)
            tags = ""
            if social.crawler() or _guess_mime(candidate) == "text/html":
                card = social.publication(current_resolved.title, candidate)
                image = social.image_path("s", current_resolved.link_id, store.hash_key(key), store, directory)
                tags = social.metadata(base_url, card, image)
                if social.crawler():
                    return social.document(current_resolved.title, tags)
            response = _serve(candidate, tags)
            if tags:
                with store._connect() as db:
                    enabled = db.execute("SELECT 1 FROM landing_players WHERE bundle_id=? LIMIT 1",
                                         (current_resolved.bundle_id,)).fetchone()
                if enabled:
                    # Only the vetted child document can execute its player. The
                    # landing retains script-src 'none', including inline events.
                    response.headers["Content-Security-Policy"] = (
                        _CSP_HTML + " allow-scripts; frame-src 'self'"
                    )
            response.vary.add("User-Agent")
            return response

        try:
            resp = _serve_current(resolved, current_dir)
        except FileNotFoundError:
            # The file vanished after safe_path resolved it but before the open.
            resp = None
        if resp is None:
            # Resolve the same link once more, but only when the content
            # pointer moved; otherwise this is a normal 404.
            refreshed = store.resolve(key, now=now())
            if refreshed.state == "active" and refreshed.link_id is not None:
                refreshed_dir = refreshed.content_dir or refreshed.bundle_id
                if refreshed_dir != current_dir:
                    try:
                        resp = _serve_current(refreshed, refreshed_dir)
                    except FileNotFoundError:
                        resp = None
                    resolved = refreshed
        if resp is None:
            abort(404)
        if (
            request.method == "GET"
            and resp.status_code == 200
            and (subpath is None or subpath == resolved.main_file)
            and not social.crawler()
            and not _wants_prefetch()
        ):
            resp = _count_visit(resolved.link_id, resp)
        return resp

    @app.get("/s/<key>/")
    def serve_root(key: str):
        return _handle(key, None)

    @app.get("/s/<key>")
    def serve_root_no_slash(key: str):
        return _handle(key, None)

    @app.get("/s/<key>/<path:subpath>")
    def serve_subpath(key: str, subpath: str):
        return _handle(key, subpath)

    @app.post("/request-access/<key>")
    def request_access(key: str):
        current = now()
        resolved = store.resolve(key, now=current)
        if resolved.state != "expired" or resolved.link_id is None:
            return _closed(410 if resolved.state != "missing" else 404)

        username = request.form.get("username", "")
        try:
            store.request_access(
                resolved.link_id, username, now=current, client=_client_ip()
            )
        except RateLimited as exc:
            resp = _page("form", title=resolved.title, key=key, error="Слишком много запросов. Попробуйте позже.")
            resp.status_code = 429
            resp.headers["Retry-After"] = str(exc.retry_after)
            return resp
        except ValidationError:
            resp = _page("form", title=resolved.title, key=key, error="Укажите ТГ ник в формате @username.")
            resp.status_code = 400
            return resp
        except (NotFound, NotInFormWindow):
            return _closed(410)
        return _page("requested", title=resolved.title)

    # --- healthz -------------------------------------------------------------

    def _component(name: str, fn: Callable[[], dict]) -> tuple[str, dict]:
        try:
            result = fn()
            result.setdefault("status", "ok")
            return name, result
        except Exception:
            app.logger.exception("healthz: %s", name)
            return name, {"status": "fail"}

    def check_db() -> dict:
        return {"status": "ok" if store.db_ok() else "fail"}

    def check_worker() -> dict:
        limit = 300
        age = store.heartbeat_age("worker", now=now())
        if age is None:
            return {"status": "fail"}
        return {
            "status": "ok" if age <= limit else "fail",
            "age_sec": int(age),
            "limit_sec": limit,
        }

    def check_queue() -> dict:
        stats = store.queue_stats(now=now())
        status = "ok"
        if stats["stuck"] > 0:
            status = "fail"
        elif stats["failed_24h"] > 0:
            status = "warn"
        return {"status": status, "stuck": stats["stuck"], "failed_24h": stats["failed_24h"]}

    def check_storage() -> dict:
        if storage_quota_bytes <= 0:
            return {"status": "ok"}
        used = store.storage_used_bytes()
        pct = round(used / storage_quota_bytes * 100)
        status = "ok"
        if pct > 95:
            status = "fail"
        elif pct > 85:
            status = "warn"
        return {"status": status, "used_pct": pct, "limit_pct": 85, "fail_pct": 95}

    @app.get("/healthz")
    def healthz():
        components = dict(
            [
                _component("db", check_db),
                _component("worker", check_worker),
                _component("requests", check_queue),
                _component("storage", check_storage),
            ]
        )
        status = (
            "fail"
            if any(c["status"] == "fail" for c in components.values())
            else "warn"
            if any(c["status"] == "warn" for c in components.values())
            else "ok"
        )
        code = 503 if status == "fail" else 200
        header = request.headers.get("Authorization", "")
        authorized = bool(healthz_token) and hmac.compare_digest(header, f"Bearer {healthz_token}")
        if not authorized:
            body = {"status": status}
        else:
            body = {
                "status": status,
                "checked_at": now().isoformat(timespec="seconds"),
                "problems": [name for name, comp in components.items() if comp["status"] != "ok"],
                "components": components,
            }
        resp = app.make_response(body)
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp, code

    return app
