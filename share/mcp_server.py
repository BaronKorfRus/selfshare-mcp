"""Closed MCP control plane for selfshare.

The MCP server runs where the trusted agent runs and reaches the VPS through
the existing private SSH channel. Each tool maps to one ``share.admin``
command; parameters travel as JSON on stdin, never interpolated into a shell
command line. A publication happens only on an explicit owner command.

Transports
----------
``ssh`` (default)  ``ssh <host> docker exec -i <container> python -m
                   share.admin <command>`` with JSON stdin.
``local``          run ``share.admin`` against the local store (tests / dry
                   runs), selected only when ``SHARE_MCP_TRANSPORT=local``.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Protocol

from . import audit

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import admin
from .config import Settings, load_settings
from .store import ShareError


class TransportError(Exception):
    """The private channel to the admin command failed."""


class Transport(Protocol):
    def run(self, command: str, payload: dict[str, Any]) -> dict[str, Any]: ...

    def publish(self, source: str, title: str) -> dict[str, Any]: ...


class SshTransport:
    def __init__(
        self,
        host: str,
        container: str,
        *,
        timeout: float = 60.0,
        upload_timeout: float = 180.0,
    ) -> None:
        self.host = host
        self.container = container
        self.timeout = timeout
        self.upload_timeout = upload_timeout

    #: Only a plain account name may travel as a remote environment pair.
    _ACCOUNT = re.compile(r"[A-Za-z0-9._-]{1,32}")

    @classmethod
    def _actor_env(cls) -> list[str]:
        """The container sees the owner's account, not its own service user."""
        label = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
        args = ["-e", "SHARE_ACTOR_SOURCE=ssh"]
        if cls._ACCOUNT.fullmatch(label):
            args += ["-e", f"SHARE_ACTOR_LABEL={label}"]
        return args

    def _ssh(self, remote_argv: list[str], stdin: bytes, timeout: float) -> dict[str, Any]:
        argv = ["ssh", self.host, *remote_argv]
        try:
            proc = subprocess.run(
                argv,
                input=stdin,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise TransportError("ssh transport failed") from exc
        try:
            result = json.loads(proc.stdout.decode().strip() or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TransportError("admin command returned invalid json") from exc
        if not isinstance(result, dict):
            raise TransportError("admin command returned non-object json")
        if proc.returncode != 0 and result.get("ok") is not False:
            result = {"ok": False, "error": "admin command failed"}
        return result

    def run(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._ssh(
            [
                "docker",
                "exec",
                "-i",
                *self._actor_env(),
                self.container,
                "python",
                "-m",
                "share.admin",
                command,
            ],
            json.dumps(payload, ensure_ascii=False).encode(),
            self.timeout,
        )

    def publish(self, source: str, title: str) -> dict[str, Any]:
        from .upload import build_payload

        try:
            frame = build_payload(source, title)
        except ShareError as exc:
            raise TransportError(str(exc)) from exc
        return self._ssh(
            [
                "docker",
                "exec",
                "-i",
                *self._actor_env(),
                self.container,
                "python",
                "-m",
                "share.ingest",
            ],
            frame,
            self.upload_timeout,
        )


class LocalTransport:
    """Runs admin commands in-process; used for tests and offline dry runs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or load_settings()

    @staticmethod
    def _failed(store, operation: str, exc: ShareError) -> None:
        """One event for a failed in-process command; a broken log is silent."""
        try:
            audit.log(
                store.db_path,
                operation=operation,
                result="failed",
                reason=audit.safe_code(getattr(exc, "code", "")) or "invalid_input",
            )
        except Exception:  # noqa: BLE001 - the answer must not depend on the log
            pass

    def run(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        store = self.settings.open_store()
        reset_actor = audit.CURRENT_ACTOR.set(audit.local_actor("local"))
        try:
            return admin.dispatch(
                command, store, payload, base_url=self.settings.public_base_url
            )
        except ShareError as exc:
            self._failed(store, admin._OPERATIONS.get(command, command), exc)
            return {"ok": False, "error": str(exc)}
        finally:
            audit.CURRENT_ACTOR.reset(reset_actor)

    def publish(self, source: str, title: str) -> dict[str, Any]:
        store = self.settings.open_store()
        reset_actor = audit.CURRENT_ACTOR.set(audit.local_actor("local"))
        try:
            return admin.publish(
                store, source, title, base_url=self.settings.public_base_url
            )
        except ShareError as exc:
            self._failed(store, "publication.publish", exc)
            return {"ok": False, "error": str(exc)}
        finally:
            audit.CURRENT_ACTOR.reset(reset_actor)


def build_transport(environ: dict[str, str] | None = None) -> Transport:
    environ = environ if environ is not None else os.environ
    if environ.get("SHARE_MCP_TRANSPORT", "ssh").strip().lower() == "local":
        return LocalTransport(load_settings())
    return SshTransport(
        environ.get("SHARE_SSH_TARGET", "selfshare-host"),
        environ.get("SHARE_SSH_CONTAINER", "selfshare"),
    )


def _call(transport: Transport, command: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        result = transport.run(command, payload)
    except TransportError as exc:
        raise ToolError(str(exc)) from exc
    if not result.get("ok"):
        raise ToolError(str(result.get("error", "command failed")))
    return result


def _publish(transport: Transport, source: str, title: str) -> dict[str, Any]:
    try:
        result = transport.publish(source, title)
    except TransportError as exc:
        raise ToolError(str(exc)) from exc
    if not result.get("ok"):
        raise ToolError(str(result.get("error", "command failed")))
    return result


def create_server(transport: Transport) -> MCPServer:
    server = MCPServer(
        "selfshare",
        instructions=(
            "For mini-sites, run share-publish/scripts/upload.py --check-only before upload "
            "or update. Preview with JavaScript disabled and verify CSS, fonts and images "
            "in a browser before and after publication. Preserve the trailing slash. "
            "Рublish static files and mini-sites with an expiring HTTPS link, "
            "inspect status, revoke a link, or reissue a key for stored material. "
            "Publishing happens only on an explicit owner command."
        ),
    )

    @server.tool()
    def publish(source: str, title: str) -> dict:
        """Publish one file or a folder (mini-site with index.html).

        `source` is a path on the machine running this MCP server; it is
        uploaded over the private SSH channel. Returns id, HTTPS url,
        active_until, retention_until and main_file.
        """
        return _publish(transport, source, title)

    @server.tool()
    def status(id: str) -> dict:
        """Show a publication and the state of each of its links."""
        return _call(transport, "status", {"id": id})

    @server.tool()
    def revoke(id: str) -> dict:
        """Revoke a link (by link id) or every active link of a publication."""
        return _call(transport, "revoke", {"id": id})

    @server.tool()
    def reissue(id: str) -> dict:
        """Issue a new HTTPS key for a stored publication."""
        return _call(transport, "reissue", {"id": id})

    return server


def main() -> None:
    server = create_server(build_transport())
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
