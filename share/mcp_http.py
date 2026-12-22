"""Protected MCP entry over Streamable HTTP, plus the upload endpoint.

One process serves:

* ``/mcp`` — MCP Streamable HTTP in stateless JSON mode. Every request carries
  ``Authorization: Bearer <MCP token>``; tools run against the local store.
* ``POST /v1/upload`` — raw gzipped tar of one root. The same token, with the
  ``publish`` scope, reserves a staged upload and returns ``upload_id``.

The optional owner host is routed separately. Secrets, bodies and link keys never reach the logs.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any, AsyncIterator, Callable
from urllib.parse import urlparse

import anyio
from mcp.server import MCPServer
from mcp.server.apps import Apps
from mcp.server.extension import Extension
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent

from . import admin, audit, video_api
from .config import Settings, load_settings
from .mcp_auth import CLIENT_IP_HEADER, McpGuard, identity_allows, parse_bearer
from .mcp_resources import SkillsExtension, default_skills_dir, load_catalog, register_catalog
from .mcp_ui import (
    PUBLISH_RESULT_URI,
    PUBLICATIONS_URI,
    RENEW_RESULT_URI,
    load_app,
)
from .store import NotFound, ShareError, Store, ValidationError
from .owner_auth import OwnerAuth
from .tokens import SCOPES, TokenRecord, TokenStore
from .uploads import (
    AlreadyPublished,
    UploadError,
    UploadQuotaExceeded,
    UploadTooLarge,
    Uploads,
)

UTC = timezone.utc

log = logging.getLogger("share.mcp")

#: Identity of the token that authorized the current request.
CURRENT_TOKEN: contextvars.ContextVar[TokenRecord | None] = contextvars.ContextVar(
    "share_mcp_token", default=None
)

TOOL_OPERATIONS: dict[str, str] = {
    "list": "catalog.list",
    "publish": "publication.publish",
    "status": "publication.status",
    "revoke": "publication.revoke",
    "reissue": "publication.reissue",
    "list_links": "links.read",
    "stats": "publication.stats",
    "update": "publication.update",
    "owner_login": "owner.login",
    "owner_sessions": "owner.sessions",
    "owner_revoke": "owner.revoke",
}

TOOL_SCOPES: dict[str, tuple[str, ...]] = {
    **video_api.SCOPES,
    "list": ("list",),
    "publish": ("publish",),
    "status": ("status",),
    "revoke": ("revoke",),
    "reissue": ("reissue",),
    "list_links": ("list", "links_read"),
    "stats": ("status",),
    "update": ("publish", "update"),
    "owner_login": SCOPES,
    "owner_sessions": SCOPES,
    "owner_revoke": SCOPES,
}


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "code": code, "message": message, **extra}


def _tool_error(code: str, message: str, **extra: Any) -> ToolError:
    return ToolError(json.dumps(_error(code, message, **extra), ensure_ascii=False))


class AuthzExtension(Extension):
    """Reject a tool call before its handler runs when the token lacks scope."""

    identifier = "org.selfshare.share/authz"

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _denied(self, tool: str, scope: str) -> None:
        """One refusal of a known client; a broken log never changes the answer."""
        try:
            audit.log(
                self.db_path,
                operation=TOOL_OPERATIONS.get(tool, tool),
                target_type="tool",
                target_id=tool,
                result="denied",
                reason="missing_scope",
            )
        except sqlite3.Error:
            pass

    async def intercept_tool_call(self, params, ctx, call_next):
        record = CURRENT_TOKEN.get()
        scopes = TOOL_SCOPES.get(params.name, ())
        if record is None:
            missing = "required"
        else:
            missing = next((scope for scope in scopes if not record.allows(scope)), None)
        if missing is not None:
            payload = _error("forbidden", f"token has no {missing} scope")
            if record is not None:
                self._denied(params.name, missing)
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
                structured_content=payload,
                is_error=True,
            )
        return await call_next(ctx)


def _run(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    return anyio.to_thread.run_sync(partial(fn, *args, **kwargs))


def _reason(exc: Exception) -> str:
    """A safe code for the log: never the exception text."""
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return code
    if isinstance(exc, ValidationError):
        return "invalid_input"
    if isinstance(exc, NotFound):
        return "not_found"
    if isinstance(exc, sqlite3.Error):
        return "unavailable"
    return "internal"


def _translate(exc: Exception) -> ToolError:
    if isinstance(exc, UploadError):
        extra = {}
        if isinstance(exc, AlreadyPublished):
            extra["bundle_id"] = exc.bundle_id
        return _tool_error(getattr(exc, "code", "upload_error"), str(exc), **extra)
    if isinstance(exc, admin.CommandError):
        return _tool_error(exc.code, str(exc))
    if isinstance(exc, ValidationError):
        return _tool_error("invalid_input", str(exc))
    if isinstance(exc, NotFound):
        return _tool_error("not_found", str(exc))
    if isinstance(exc, ShareError):
        return _tool_error("invalid_input", str(exc))
    if isinstance(exc, sqlite3.Error):
        return _tool_error("unavailable", "storage is unavailable")
    return _tool_error("internal", "unexpected failure")


def build_server(
    settings: Settings,
    store: Store,
    uploads: Uploads,
    *,
    skills_dir: str | Path | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> MCPServer:
    apps = Apps()
    apps.add_html_resource(
        PUBLICATIONS_URI, load_app(PUBLICATIONS_URI), title="Выгрузки"
    )
    apps.add_html_resource(
        PUBLISH_RESULT_URI, load_app(PUBLISH_RESULT_URI), title="Публикация создана"
    )
    apps.add_html_resource(
        RENEW_RESULT_URI, load_app(RENEW_RESULT_URI), title="Ссылка продлена"
    )
    catalog = load_catalog(skills_dir or default_skills_dir())
    base_url = settings.public_base_url

    def failure(
        operation: str,
        exc: Exception | None = None,
        *,
        result: str | None = None,
        reason: str | None = None,
    ) -> None:
        """One event per failed call, after any rollback; a broken log is silent."""
        if result is None:
            result = "repeated" if isinstance(exc, AlreadyPublished) else "failed"
        try:
            audit.log(
                settings.db_path,
                operation=operation,
                result=result,
                reason=reason if reason is not None else (_reason(exc) if exc else None),
            )
        except sqlite3.Error:
            pass

    def token() -> TokenRecord:
        record = CURRENT_TOKEN.get()
        if record is None:  # defensive: the gate always sets it
            raise _tool_error("forbidden", "missing token identity")
        return record

    # UI-bound tools must be declared before the server consumes the Apps
    # extension, which validates every resource URI at construction.
    @apps.tool(resource_uri=PUBLICATIONS_URI)
    async def list() -> dict:
        """List current publications with state, deadlines and link counts."""
        try:
            return await _run(admin.list_publications, store, base_url=base_url)
        except Exception as exc:  # noqa: BLE001 - translated to a tool result
            failure("catalog.list", exc)
            raise _translate(exc) from exc

    @apps.tool(resource_uri=PUBLISH_RESULT_URI)
    async def publish(upload_id: str, title: str) -> dict:
        """Publish the staged upload `upload_id` under `title`.

        The source was uploaded earlier with the same token; this call returns
        the HTTPS link and both deadlines. A repeated call returns
        `already_published` with the bundle id and never re-issues the key.
        """
        record = token()
        try:
            issued = await _run(uploads.publish, record.id, upload_id, title, embed_allowed=record.allows("reissue"))
        except Exception as exc:  # noqa: BLE001
            failure("publication.publish", exc)
            raise _translate(exc) from exc
        return admin.issued_payload(issued, base_url)

    @apps.tool(resource_uri=RENEW_RESULT_URI)
    async def reissue(id: str) -> dict:
        """Issue a new HTTPS key with its own 30/30 window for a stored bundle."""
        try:
            return await _run(admin.reissue, store, id, base_url=base_url)
        except Exception as exc:  # noqa: BLE001
            failure("publication.reissue", exc)
            raise _translate(exc) from exc

    server = MCPServer(
        "selfshare",
        title="share.example.org",
        instructions=(
            "For video, upload and return the link first. Offer local transcription to help viewers find key moments. Wait for consent before adding "
            "transcript, title, summary and main point via video_notes. See share-publish. "
            "For mini-sites, run share-publish/scripts/upload.py --check-only before upload "
            "or update. Preview with JavaScript disabled and verify CSS, fonts and images "
            "in a browser before and after publication. Preserve the trailing slash. "
            "Publish static files and mini-sites with an expiring HTTPS link, list "
            "current publications, inspect status, revoke links, or reissue a key "
            "for stored material. Upload the source first with the share-publish "
            "skill and publish it by upload_id. Publishing happens only on an "
            "explicit owner command."
        ),
        extensions=[AuthzExtension(settings.db_path), apps, SkillsExtension(catalog)],
    )
    register_catalog(server, catalog)

    @server.tool()
    async def status(id: str) -> dict:
        """Show a publication and the state of each of its links."""
        try:
            return await _run(admin.status, store, id, base_url=base_url)
        except Exception as exc:  # noqa: BLE001
            failure("publication.status", exc)
            raise _translate(exc) from exc

    @server.tool()
    async def list_links() -> CallToolResult:
        """Owner table of active links; counters only with the status scope."""
        record = token()
        include_stats = record.allows("status")
        try:
            payload = await _run(
                admin.list_links,
                store,
                base_url=base_url,
                include_stats=include_stats,
            )
        except Exception as exc:  # noqa: BLE001
            failure("links.read", exc)
            raise _translate(exc) from exc
        return CallToolResult(
            content=[
                TextContent(type="text", text=json.dumps(payload, ensure_ascii=False)),
                TextContent(
                    type="text",
                    text=admin.links_table(payload, include_stats=include_stats),
                ),
            ],
            structured_content=payload,
        )

    @server.tool()
    async def stats(id: str) -> dict:
        """Visit and unique-browser counters per link of one publication."""
        try:
            return await _run(admin.stats, store, id)
        except Exception as exc:  # noqa: BLE001
            failure("publication.stats", exc)
            raise _translate(exc) from exc

    @server.tool()
    async def update(upload_id: str, id: str) -> dict:
        """Replace the files of publication `id` with the staged upload.

        The publication id, its links, deadlines and counters stay the same.
        Repeating the same call returns the saved result.
        """
        record = token()
        try:
            result = await _run(uploads.update, record.id, upload_id, id, embed_allowed=record.allows("reissue"))
        except Exception as exc:  # noqa: BLE001
            failure("publication.update", exc)
            raise _translate(exc) from exc
        if result.repeated:
            failure("publication.update", result="repeated", reason="saved_result")
        return admin.updated_payload(result)

    @server.tool()
    async def revoke(id: str) -> dict:
        """Revoke a link by link id, or every open link of a publication."""
        try:
            return await _run(admin.revoke, store, id, base_url=base_url)
        except Exception as exc:  # noqa: BLE001
            failure("publication.revoke", exc)
            raise _translate(exc) from exc

    if settings.owner_enabled:
        owner = OwnerAuth(settings.db_path, base_url=settings.owner_base_url, now_fn=now_fn)

        async def owner_call(operation: str, fn: Callable, *args):
            try:
                return await _run(fn, *args)
            except PermissionError as exc:
                failure(operation, result="denied", reason="missing_scope")
                raise _tool_error("forbidden", "missing owner permissions") from exc
            except Exception as exc:
                failure(operation, exc)
                raise _translate(exc) from exc

        @server.tool()
        async def owner_login() -> dict:
            """Only on explicit owner request, return one private 15-minute sign-in URL."""
            return await owner_call("owner.login", owner.issue, token().id)

        @server.tool()
        async def owner_sessions() -> dict:
            """List active owner browser sessions without credentials."""
            return {"ok": True, "sessions": await owner_call("owner.sessions", owner.sessions)}

        @server.tool()
        async def owner_revoke(id: str) -> dict:
            """End a session by id or use 'all' to end all sessions and cancel invitations."""
            changed = await owner_call("owner.revoke", owner.revoke, id)
            return {"ok": True, "revoked": changed}

    if video_api.enabled():
        video_api.register(server, store, base_url, token, _run, _translate)
    return server


def _headers(scope: dict) -> list[tuple[str, str]]:
    return [
        (name.decode("latin-1").lower(), value.decode("latin-1"))
        for name, value in scope.get("headers", [])
    ]


def _header(headers: list[tuple[str, str]], name: str) -> str | None:
    values = [value for key, value in headers if key == name]
    return values[0] if values else None


async def _send_json(
    send: Callable, status: int, body: dict, headers: dict[str, str] | None = None
) -> None:
    payload = json.dumps(body, ensure_ascii=False).encode()
    merged = {
        "content-type": "application/json; charset=utf-8",
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
        "content-length": str(len(payload)),
    }
    merged.update(headers or {})
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(key.encode(), value.encode()) for key, value in merged.items()],
        }
    )
    await send({"type": "http.response.body", "body": payload})


class ClientDisconnected(Exception):
    """The client closed the connection while the body was still arriving."""


class ProtectedHttp:
    """ASGI gate in front of the MCP app, with the upload endpoint inside."""

    def __init__(
        self,
        app: Callable,
        *,
        guard: McpGuard,
        tokens: TokenStore,
        uploads: Uploads,
        base_url: str,
        now_fn: Callable[[], datetime],
    ) -> None:
        self.app = app
        self.guard = guard
        self.tokens = tokens
        self.uploads = uploads
        self.base_url = base_url
        self.now = now_fn

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path not in ("/mcp", "/v1/upload", "/v1/video"):
            await self.app(scope, receive, send)
            return

        headers = _headers(scope)
        remote = (scope.get("client") or (None, None))[0]
        ip = self.guard.client_ip(remote, _header(headers, CLIENT_IP_HEADER))
        if ip is None:
            await _send_json(
                send, 400, _error("invalid_client_ip", "client address is not a single valid IP")
            )
            return
        current = self.now()

        origin = _header(headers, "origin")
        if not self.guard.origin_allowed(origin):
            await _send_json(send, 403, _error("forbidden_origin", "origin is not allowed"))
            return

        try:
            blocked = self.guard.block_retry_after(ip, now=current)
        except sqlite3.Error:
            await _send_json(send, 503, _error("unavailable", "storage is unavailable"))
            return
        if blocked is not None:
            await _send_json(
                send,
                429,
                _error("blocked", "too many failed authorization attempts"),
                {"retry-after": str(blocked)},
            )
            return

        ok, raw_token = parse_bearer(headers)
        record = None
        if ok and raw_token:
            try:
                record = self.tokens.authenticate(raw_token, now=current)
            except sqlite3.Error:
                await _send_json(send, 503, _error("unavailable", "storage is unavailable"))
                return
        if record is None:
            try:
                blocked = self.guard.record_failure(ip, now=current)
            except sqlite3.Error:
                await _send_json(send, 503, _error("unavailable", "storage is unavailable"))
                return
            log.info("mcp auth denied ip=%s", ip)
            if blocked is not None:
                await _send_json(
                    send,
                    429,
                    _error("blocked", "too many failed authorization attempts"),
                    {"retry-after": str(blocked)},
                )
                return
            await _send_json(
                send,
                401,
                _error("unauthorized", "a valid bearer token is required"),
                {"www-authenticate": "Bearer"},
            )
            return

        try:
            self.guard.clear_failures(ip)
            retry = self.guard.check_rates(ip, record.id, now=current)
        except sqlite3.Error:
            await _send_json(send, 503, _error("unavailable", "storage is unavailable"))
            return
        if retry is not None:
            await _send_json(
                send,
                429,
                _error("rate_limited", "request limit is exhausted"),
                {"retry-after": str(retry)},
            )
            return

        # The token identity travels with every store and upload write, so one
        # logical operation leaves one event, whatever layer commits it.
        reset_actor = audit.CURRENT_ACTOR.set(
            audit.Actor(
                id=record.id,
                label=record.label,
                source="upload" if path == "/v1/upload" else "mcp",
            )
        )
        try:
            if path == "/v1/video":
                await self._video(scope, headers, receive, send, record)
                return
            if path == "/v1/upload":
                await self._upload(scope, headers, receive, send, record, current)
                return
            await self._serve_mcp(scope, receive, send, record)
        finally:
            audit.CURRENT_ACTOR.reset(reset_actor)

    async def _video(self, scope, headers, receive, send, record):
        if not video_api.enabled() or scope["method"] != "POST":
            return await _send_json(send, 404, {"ok": False})
        if not record.allows("video_publish"):
            return await _send_json(send, 403, {"ok": False})
        if (_header(headers, "content-type") or "").split(";")[0] != "application/json":
            return await _send_json(send, 415, {"ok": False})
        try:
            raw = bytearray()
            async for chunk in self._body(receive):
                if len(raw) + len(chunk) > 16384:
                    return await _send_json(send, 413, {"ok": False})
                raw.extend(chunk)
            result = await _run(video_api.execute, self.uploads.store, self.base_url, record.id, json.loads(raw), update=record.allows("update"))
        except ClientDisconnected:
            return
        except (ValueError, RecursionError, ShareError):
            return await _send_json(send, 400, {"ok": False})
        except (OSError, sqlite3.Error):
            return await _send_json(send, 503, {"ok": False})
        await _send_json(send, 200, result)

    async def _serve_mcp(
        self, scope: dict, receive: Callable, send: Callable, record: TokenRecord
    ) -> None:
        reset = CURRENT_TOKEN.set(record)

        async def send_no_store(message: dict) -> None:
            if message.get("type") == "http.response.start":
                headers = message.get("headers", [])
                if not any(name.lower() == b"cache-control" for name, _ in headers):
                    message = {
                        **message,
                        "headers": [*headers, (b"cache-control", b"no-store")],
                    }
            await send(message)

        try:
            await self.app(scope, receive, send_no_store)
        finally:
            CURRENT_TOKEN.reset(reset)

    # --- POST /v1/upload -----------------------------------------------------

    async def _body(self, receive: Callable) -> AsyncIterator[bytes]:
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                raise ClientDisconnected()
            if message.get("type") != "http.request":
                continue
            body = message.get("body", b"")
            if body:
                yield body
            if not message.get("more_body", False):
                return

    def _upload_failed(self, reason: str) -> None:
        """One event per refused or broken upload; a broken log changes nothing."""
        try:
            audit.log(
                self.tokens.db_path,
                operation="upload.receive",
                target_type="upload",
                result="failed",
                reason=reason,
            )
        except sqlite3.Error:
            pass

    async def _upload(
        self,
        scope: dict,
        headers: list[tuple[str, str]],
        receive: Callable,
        send: Callable,
        record: TokenRecord,
        current: datetime,
    ) -> None:
        if scope.get("method") != "POST":
            await _send_json(send, 405, _error("method_not_allowed", "use POST"))
            return
        if not identity_allows(record, "publish"):
            try:
                audit.log(
                    self.tokens.db_path,
                    operation="upload.receive",
                    target_type="upload",
                    result="denied",
                    reason="missing_scope",
                )
            except sqlite3.Error:
                pass
            await _send_json(send, 403, _error("forbidden", "token has no publish scope"))
            return

        length = _header(headers, "content-length")
        if length is not None:
            try:
                declared = int(length)
            except ValueError:
                self._upload_failed("invalid_length")
                await _send_json(send, 400, _error("invalid_length", "bad content length"))
                return
            if declared > self.uploads.max_upload_bytes:
                self._upload_failed("upload_too_large")
                await _send_json(send, 413, _error("upload_too_large", "upload body is too large"))
                return

        try:
            upload_id = await self.uploads.receive(record.id, self._body(receive), now=current)
        except ClientDisconnected:
            return
        except UploadTooLarge:
            self._upload_failed("upload_too_large")
            await _send_json(send, 413, _error("upload_too_large", "upload body is too large"))
            return
        except UploadQuotaExceeded:
            self._upload_failed("upload_quota_exceeded")
            await _send_json(
                send, 409, _error("upload_quota_exceeded", "upload quota is exhausted")
            )
            return
        except UploadError as exc:
            self._upload_failed(audit.safe_code(exc.code) or "upload_error")
            await _send_json(send, 400, _error(exc.code, str(exc)))
            return
        except sqlite3.Error:
            self._upload_failed("unavailable")
            await _send_json(send, 503, _error("unavailable", "storage is unavailable"))
            return

        expires = current + timedelta(seconds=self.uploads.ttl_seconds)
        await _send_json(
            send,
            200,
            {
                "ok": True,
                "upload_id": upload_id,
                "expires_at": expires.isoformat(),
                "max_bytes": self.uploads.max_upload_bytes,
            },
        )


def create_app(
    settings: Settings,
    *,
    now_fn: Callable[[], datetime] | None = None,
    skills_dir: str | Path | None = None,
) -> Any:
    now = now_fn or (lambda: datetime.now(UTC))
    store = settings.open_store()
    tokens = settings.open_tokens()
    uploads = settings.open_uploads(store=store, now_fn=now)
    guard = McpGuard(
        settings.db_path,
        trusted_proxies=settings.mcp_trusted_proxies,
        allowed_origins=settings.allowed_origins(),
        rate_per_ip=settings.mcp_rate_per_ip,
        rate_per_token=settings.mcp_rate_per_token,
        rate_window_seconds=settings.mcp_rate_window_seconds,
        auth_fail_limit=settings.mcp_auth_fail_limit,
        auth_fail_window_seconds=settings.mcp_auth_fail_window_seconds,
        block_seconds=settings.mcp_block_seconds,
    )

    server = build_server(settings, store, uploads, skills_dir=skills_dir, now_fn=now)
    public_host = urlparse(settings.public_base_url).hostname or "localhost"
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[
            public_host,
            f"{public_host}:*",
            "127.0.0.1",
            "127.0.0.1:*",
            "localhost",
            "localhost:*",
            "[::1]",
            "[::1]:*",
        ],
        allowed_origins=list(settings.allowed_origins()),
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=security,
        max_request_body_size=1024 * 1024,
    )
    app.add_middleware(
        ProtectedHttp,
        guard=guard,
        tokens=tokens,
        base_url=settings.public_base_url,
        uploads=uploads,
        now_fn=now,
    )
    # Expose the collaborators for tests and diagnostics; no secrets here.
    app.state.share_mcp = {
        "store": store,
        "tokens": tokens,
        "uploads": uploads,
        "guard": guard,
        "settings": settings,
    }
    if settings.owner_enabled:
        from .owner_http import OwnerRouter

        app.add_middleware(OwnerRouter, settings=settings)
    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    settings = load_settings()
    app = create_app(settings)
    # Access logging is off: paths carry publication keys on the public service
    # and request lines must never include tokens. Proxy headers are not
    # interpreted by uvicorn: only the explicit Caddy allowlist and the
    # dedicated X-Share-Client-IP header identify the client for MCP.
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=settings.mcp_port,
        access_log=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
