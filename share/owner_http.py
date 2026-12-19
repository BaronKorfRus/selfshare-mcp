"""Private ASGI dispatch on the owner host. Never serve a publication here."""

import asyncio
import json
import re
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import audit, owner_store, video_api
from .video_store import VideoRemovalError
from .config import Settings
from .mcp_auth import McpGuard
from .owner_auth import SESSION_SECONDS, VIEW_COOKIE, OwnerAuth
from .owner_media import preview, upload_files, view_publication, video_preview
from .store import NotFound, ShareError
from .uploads import UploadQuotaExceeded

COOKIE = "__Host-share-owner"
SHARED_COOKIE = "__Secure-share-owner"
UI = Path(__file__).with_name("owner_ui")
LOGIN = Path(__file__).with_name("owner_login.html")
ASSETS = {
    "app.js": "text/javascript",
    "app.css": "text/css",
    "inter-latin.woff2": "font/woff2",
    "inter-cyrillic.woff2": "font/woff2",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
    "form-action 'none'; base-uri 'none'; object-src 'none'"
)
SECURITY = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": CSP,
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "X-Robots-Tag": "noindex",
}


def _error(status, message="Запрос отклонён"):
    return JSONResponse({"error": message}, status_code=status)


def _missing():
    return Response("Not Found", status_code=404, media_type="text/plain")


def _clear(response, name, path):
    response.delete_cookie(name, path=path, secure=True, httponly=True, samesite="lax")
    if name == SHARED_COOKIE:
        for scope in ("/s/", "/v/"):
            response.delete_cookie(VIEW_COOKIE, path=scope, secure=True, httponly=True, samesite="lax")
    return response


def _browser(agent):
    for pattern, name in (
        ("Edg", "Edge"),
        ("YaBrowser/", "Яндекс Браузер"),
        ("OPR/", "Opera"),
        ("Firefox/", "Firefox"),
        ("FxiOS/", "Firefox"),
        ("Chrome/", "Chrome"),
        ("CriOS/", "Chrome"),
        ("Safari/", "Safari"),
    ):
        if pattern in agent:
            return name
    return "Другой браузер"


def _same_host(scope, origin):
    host = urlsplit(origin).netloc.lower()
    hosts = [v.lower() for k, v in scope["headers"] if k.lower() == b"host"]
    return hosts in ([host.encode()], [(host + ":443").encode()])


class OwnerRouter:
    def __init__(self, app, settings):
        self.public = app
        self.owner = create_owner_app(settings)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and (
            scope["path"].startswith("/admin/")
            if self.owner.prefix
            else _same_host(scope, self.owner.origin)
        ):
            return await self.owner(scope, receive, send)
        return await self.public(scope, receive, send)


class OwnerApp:
    def __init__(self, settings):
        self.settings = settings
        self.store = settings.open_store()
        base = settings.owner_base_url
        self.prefix = urlsplit(base).path
        self.origin = base.removesuffix(self.prefix)
        self.cookie = SHARED_COOKIE if self.prefix else COOKIE
        self.cookie_path = self.prefix + "/"
        self.auth = OwnerAuth(settings.db_path, base_url=base)
        self.guard = McpGuard(
            settings.db_path,
            trusted_proxies=settings.mcp_trusted_proxies,
            rate_per_ip=10,
            rate_per_token=10,
            rate_window_seconds=60,
        )
        self.uploads = settings.open_uploads(store=self.store)
        self.gate = asyncio.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await receive()
            await send({"type": "lifespan.startup.complete"})
            await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        req = Request(scope, receive)
        try:
            response = await self.route(req)
        except ClientDisconnect:
            return
        except VideoRemovalError:
            response = _error(502, "Не удалось подтвердить удаление из Kinescope. Публикация осталась в Share. Проверьте ролик в Kinescope.")
        except UploadQuotaExceeded:
            response = _error(429, "Лимит загрузок исчерпан. Повторите позже.")
        except NotFound:
            response = _error(404, "Публикация или ссылка больше недоступна.")
        except HTTPException as exc:
            response = _error(exc.status_code)
        except (ValueError, ShareError, RecursionError):
            response = _error(
                400, "Проверьте параметры, содержимое файлов и состояние ссылки."
            )
        except (OSError, sqlite3.Error):
            response = _error(503, "Хранилище временно недоступно.")
        if video_api.enabled() and req.scope["path"] == self.cookie_path:
            policy = CSP + "; frame-src https://kinescope.io"
            if video_api.browser():
                policy = policy.replace(
                    "connect-src 'self'", "media-src blob:; connect-src 'self' https://*.kinescope.io"
                )
            response.headers["Content-Security-Policy"] = policy
        for k, v in SECURITY.items():
            response.headers.setdefault(k, v)
        await response(scope, receive, send)

    async def route(self, req):
        path = req.scope["path"]
        if not self.settings.owner_enabled or not _same_host(req.scope, self.origin):
            return _missing()
        if not path.startswith(self.cookie_path):
            return _missing()
        path = path.removeprefix(self.prefix)
        if req.method == "GET" and path == "/login":
            nonce = secrets.token_urlsafe(24)
            return HTMLResponse(
                LOGIN.read_text(encoding="utf-8").replace("NONCE", nonce),
                headers={
                    "Content-Security-Policy": CSP.replace(
                        "script-src 'self'", f"script-src 'nonce-{nonce}'"
                    )
                },
            )
        if req.method not in ("GET", "POST"):
            return _missing()
        params = {}
        if req.method == "POST":
            if req.headers.getlist("origin") != [self.origin] or req.headers.getlist(
                "x-share-owner"
            ) != ["1"]:
                return _error(403)
            upload = path in ("/api/update", "/api/publish")
            limit = (
                self.settings.upload_max_bytes + 1024 * 1024
                if upload
                else 16384
            )
            if int(req.headers.get("content-length", "0")) > limit:
                return _error(413)
            if not upload:
                if (
                    req.headers.get("content-type", "").split(";")[0].strip()
                    != "application/json"
                ):
                    return _error(415)
                raw = bytearray()
                async for part in req.stream():
                    if len(raw) + len(part) > limit:
                        return _error(413)
                    raw.extend(part)
                params = json.loads(raw)
                if not isinstance(params, dict) or not all(
                    isinstance(v, str) or v is None or (path == "/api/video" and type(v) in (int, bool)) or (
                        path == "/api/action" and params.get("action") == "delete_many"
                        and k == "bundle_ids" and isinstance(v, list)
                    )
                    for k, v in params.items()
                ):
                    return _error(400)
                if path == "/api/login":
                    return await self.login(req, params)
        secret = req.cookies.get(self.cookie, "")
        device = await asyncio.to_thread(self.auth.authenticate, secret)
        if not device:
            # The proxy sends the home page here so the scoped cookie stays under /admin/.
            if self.prefix and path == "/" and req.method == "GET":
                home = RedirectResponse("/about/", status_code=302)
                return _clear(home, self.cookie, self.cookie_path) if secret else home
            result = (
                _error(401, "Сеанс завершён. Запросите новую ссылку через MCP.")
                if path.startswith("/api/")
                else _missing()
            )
            return _clear(result, self.cookie, self.cookie_path) if secret else result
        marker = audit.CURRENT_ACTOR.set(
            audit.Actor(device["token_id"], "owner", "owner")
        )
        try:
            if req.method == "GET":
                return await asyncio.to_thread(self.read, path, device)
            if upload:
                if self.gate.locked():
                    return _error(429, "Уже идёт загрузка. Попробуйте позже.")
                async with self.gate:
                    return JSONResponse(
                        await upload_files(
                            req, self.uploads, self.auth, device, secret, publish=path == "/api/publish"
                        )
                    )
            return await asyncio.to_thread(self.action, path, params, device)
        except (ValueError, ShareError, OSError, sqlite3.Error, HTTPException):
            await asyncio.to_thread(
                audit.log,
                self.settings.db_path,
                operation="owner.request",
                result="failed",
                reason="request_failed",
                target_type="session",
                target_id=device["id"],
            )
            raise
        finally:
            audit.CURRENT_ACTOR.reset(marker)

    async def login(self, req, data):
        ip = self.guard.client_ip(
            req.client.host if req.client else None,
            req.headers.get("x-share-client-ip"),
        )
        if not ip or await asyncio.to_thread(
            self.guard.check_rates, "owner:" + ip, "owner:" + ip
        ):
            return _error(429, "Слишком много попыток. Подождите минуту.")
        cookie = await asyncio.to_thread(
            self.auth.exchange,
            data.get("secret"),
            _browser(req.headers.get("user-agent", "")),
        )
        if not cookie:
            return _error(403, "Ссылка недействительна. Запросите новую через MCP.")
        response = JSONResponse({"ok": True})
        response.set_cookie(
            self.cookie,
            cookie,
            path=self.cookie_path,
            max_age=SESSION_SECONDS,
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    def read(self, path, device):
        if path == "/":
            response = HTMLResponse((UI / "index.html").read_bytes())
            if self.prefix:
                for scope in ("/s/", "/v/"):
                    response.set_cookie(
                        VIEW_COOKIE, device["view_marker"], path=scope, max_age=SESSION_SECONDS,
                        secure=True, httponly=True, samesite="lax",
                    )
            return response
        name = path.removeprefix("/assets/")
        if path.startswith("/assets/") and name in ASSETS:
            return Response((UI / name).read_bytes(), media_type=ASSETS[name])
        if path == "/api/sessions":
            return JSONResponse(
                {"sessions": self.auth.sessions(), "current": device["id"]}
            )
        if path == "/api/requests":
            data = {"requests": owner_store.access_requests(self.store)}
            if video_api.enabled():
                data["video_alerts"] = video_api.alerts(self.store)
            return JSONResponse(data)
        if path == "/api/catalog":
            data = owner_store.catalog(self.store)
            data["public_view"] = bool(self.prefix)
            audit.log(
                self.settings.db_path, operation="catalog.list", target_type="catalog"
            )
            return JSONResponse({**data, "video_enabled": video_api.enabled(), "quota": self.settings.storage_quota_bytes})
        match = re.fullmatch(r"/open/([0-9a-f]{32})", path)
        if match and self.prefix:
            url = owner_store.reveal(self.store, match[1], self.settings.public_base_url)
            return RedirectResponse(url, status_code=302)
        match = re.fullmatch(r"/view/([0-9a-f]{32})/(.*)", path)
        if match:
            return view_publication(self.store, match[1], match[2])
        match = re.fullmatch(r"/api/video-preview/([0-9a-f]{32})", path)
        if match and video_api.enabled():
            return video_preview(self.store, match[1])
        match = re.fullmatch(r"/api/preview/([0-9a-f]{32})", path)
        if match:
            return preview(self.store, match[1])
        return _missing()

    def action(self, path, params, device):
        if path == "/api/video" and video_api.enabled():
            return JSONResponse(video_api.execute(
                self.store, self.settings.public_base_url, "owner:" + device["id"], params, owner=True
            ))
        if path == "/api/logout":
            target = params.get("id")
            if target != "all" and not re.fullmatch("[0-9a-f]{32}", target or ""):
                return _error(400)
            self.auth.revoke(target)
            response = JSONResponse({"ok": True})
            return (
                _clear(response, self.cookie, self.cookie_path)
                if target in ("all", device["id"])
                else response
            )
        if path != "/api/action":
            return _missing()
        op = params.get("action")
        link = params.get("link_id")
        if op == "request_seen":
            owner_store.mark_request_seen(self.store, params.get("id"), params.get("count"))
            return JSONResponse({"ok": True})
        if op == "delete_many":
            if params.get("confirm") != "delete":
                return _error(400)
            return JSONResponse(owner_store.delete_many(
                self.store, params.get("bundle_ids"), params.get("request_id")
            ))
        if op == "reveal":
            url = owner_store.reveal(self.store, link, self.settings.public_base_url)
            return JSONResponse({"ok": True, "url": url})
        return JSONResponse(
            owner_store.mutate(
                self.store,
                op,
                params.get("bundle_id"),
                link,
                params.get("request_id"),
                params.get("title"),
            )
        )


def create_owner_app(settings: Settings):
    return OwnerApp(settings)
