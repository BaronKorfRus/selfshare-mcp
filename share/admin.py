"""Owner commands shared by the CLI and the MCP bridge.

Every command returns a structured, JSON-serialisable dict and raises
``CommandError`` (or a store error) when the operation cannot be completed
in full. The CLI reads its parameters as JSON on stdin so untrusted paths
never reach a command line.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable

from . import audit
from .config import load_settings
from .link_vault import VaultError
from .store import BundleStatus, IssuedLink, NotFound, ShareError, Store

if TYPE_CHECKING:
    from .uploads import UpdateResult


class CommandError(ShareError):
    """A command could not complete."""

    def __init__(self, message: str, *, code: str = "invalid_input") -> None:
        super().__init__(message)
        self.code = code


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _record_read(
    store: Store, operation: str, *, target_type: str | None = None, target_id: str | None = None
) -> bool:
    """One event per administrative read; False when the log is unavailable."""
    try:
        audit.log(
            store.db_path,
            operation=operation,
            target_type=target_type,
            target_id=target_id,
        )
    except sqlite3.Error:
        return False
    return True


def link_url(base_url: str | None, key: str) -> str:
    base = (base_url or "").rstrip("/")
    return f"{base}/s/{key}/" if base else f"/s/{key}/"


def issued_payload(issued: IssuedLink, base_url: str | None) -> dict[str, Any]:
    return {
        "ok": True,
        "id": issued.bundle_id,
        "link_id": issued.link_id,
        "title": issued.title,
        "main_file": issued.main_file,
        "url": link_url(base_url, issued.key),
        "active_until": _iso(issued.active_until),
        "retention_until": _iso(issued.retention_until),
        "active_until_epoch": int(issued.active_until.timestamp()),
        "retention_until_epoch": int(issued.retention_until.timestamp()),
    }


def publish(store: Store, source: str, title: str, *, base_url: str | None = None) -> dict[str, Any]:
    try:
        issued = store.publish(source, title)
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    return issued_payload(issued, base_url)


def status(store: Store, bundle_id: str, *, base_url: str | None = None) -> dict[str, Any]:
    try:
        info: BundleStatus = store.status(bundle_id)
    except NotFound as exc:
        raise CommandError(str(exc), code="not_found") from exc
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    payload = {
        "ok": True,
        "id": info.bundle_id,
        "title": info.title,
        "main_file": info.main_file,
        "created_at": _iso(info.created_at),
        "links": [
            {
                "link_id": link.link_id,
                "state": link.state,
                "created_at": _iso(link.created_at),
                "active_until": _iso(link.active_until),
                "retention_until": _iso(link.retention_until),
                "revoked_at": _iso(link.revoked_at),
            }
            for link in info.links
        ],
    }
    if not _record_read(
        store, "publication.status", target_type="publication", target_id=info.bundle_id
    ):
        payload["audit"] = "unavailable"
    return payload


def revoke(store: Store, identifier: str, *, base_url: str | None = None) -> dict[str, Any]:
    try:
        count = store.revoke(identifier)
    except NotFound as exc:
        raise CommandError(str(exc), code="not_found") from exc
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    return {"ok": True, "id": identifier, "revoked": count}


def reissue(store: Store, bundle_id: str, *, base_url: str | None = None) -> dict[str, Any]:
    try:
        issued = store.reissue(bundle_id)
    except NotFound as exc:
        raise CommandError(str(exc), code="not_found") from exc
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    return issued_payload(issued, base_url)


def list_links(
    store: Store, *, base_url: str | None = None, include_stats: bool = False
) -> dict[str, Any]:
    """Active links with their original URLs; ``null`` for old hash-only rows.

    Counters are added to the same rows only when the caller may read them.
    Any vault or decryption problem fails the whole call, so a caller never
    receives a partially revealed catalog.
    """
    try:
        if store.vault is None:
            raise VaultError("link vault is unavailable")
        publications: dict[str, dict[str, Any]] = {}
        for row in store.list_active_links():
            url = None
            if row.key_ciphertext is not None:
                key = store.vault.decrypt(row.key_ciphertext)
                if Store.hash_key(key) != row.key_hash:
                    raise VaultError("stored key does not match")
                url = link_url(base_url, key)
            publication = publications.setdefault(
                row.bundle_id,
                {"id": row.bundle_id, "title": row.title, "links": []},
            )
            link = {
                "id": row.link_id,
                "active_until": _iso(row.active_until),
                "retention_until": _iso(row.retention_until),
                "url": url,
            }
            if include_stats:
                link["visits"] = row.visits
                link["unique_visitors"] = row.unique_visitors
            publication["links"].append(link)
    except VaultError as exc:
        raise CommandError(str(exc), code="unavailable") from exc
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    # Addresses leave the service only with a recorded read of them.
    if not _record_read(store, "links.read", target_type="catalog"):
        raise CommandError("action log is unavailable", code="unavailable")
    return {"ok": True, "publications": list(publications.values())}


def _title_cell(value: object) -> str:
    """A title as literal text: no Markdown or HTML can be interpreted."""
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for char in "\\`*_[]()#!~|":
        text = text.replace(char, "\\" + char)
    return text


def links_table(payload: dict[str, Any], *, include_stats: bool) -> str:
    """One row per active link, in the order of the grouped JSON."""
    if include_stats:
        lines = [
            "| Публикация | Ссылка | Входы | Уникальные браузеры | Доступ до |",
            "|---|---|---|---|---|",
        ]
    else:
        lines = [
            "| Публикация | Ссылка | Доступ до |",
            "|---|---|---|",
        ]
    for publication in payload["publications"]:
        for link in publication["links"]:
            url = link.get("url")
            cells = [
                _title_cell(publication.get("title", "")),
                f"<{url}>" if url else "Исходный адрес не сохранён",
            ]
            if include_stats:
                cells.extend(
                    [str(link.get("visits", 0)), str(link.get("unique_visitors", 0))]
                )
            cells.append(link.get("active_until") or "")
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def purge(store: Store, *, base_url: str | None = None) -> dict[str, Any]:
    try:
        count = store.purge()
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    return {"ok": True, "purged": count}


def stats(store: Store, bundle_id: str) -> dict[str, Any]:
    """Per-link counters only: no address, cookie, fingerprint or client data."""
    try:
        info = store.visit_stats(bundle_id)
    except NotFound as exc:
        raise CommandError(str(exc), code="not_found") from exc
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    payload = {
        "ok": True,
        "id": info.bundle_id,
        "title": info.title,
        "links": [
            {
                "id": link.link_id,
                "state": link.state,
                "visits": link.visits,
                "unique_visitors": link.unique_visitors,
            }
            for link in info.links
        ],
    }
    if not _record_read(
        store, "publication.stats", target_type="publication", target_id=info.bundle_id
    ):
        payload["audit"] = "unavailable"
    return payload


def updated_payload(result: UpdateResult) -> dict[str, Any]:
    """Successful replacement: same publication, no keys or addresses."""
    return {"ok": True, "id": result.bundle_id, "main_file": result.main_file}


def list_publications(store: Store, *, base_url: str | None = None) -> dict[str, Any]:
    """Catalog of stored publications, contract §5. Never includes link keys."""
    try:
        summaries = store.list_publications()
    except ShareError as exc:
        raise CommandError(str(exc)) from exc
    payload = {
        "ok": True,
        "publications": [
            {
                "id": item.bundle_id,
                "title": item.title,
                "main_file": item.main_file,
                "created_at": _iso(item.created_at),
                "state": item.state,
                "active_until": _iso(item.active_until),
                "retention_until": _iso(item.retention_until),
                "links": item.links,
            }
            for item in summaries
        ],
    }
    if not _record_read(store, "catalog.list", target_type="catalog"):
        payload["audit"] = "unavailable"
    return payload


Handler = Callable[..., dict[str, Any]]

#: A failed command is logged once, with its stable operation code.
_OPERATIONS: dict[str, str] = {
    "list": "catalog.list",
    "publish": "publication.publish",
    "status": "publication.status",
    "revoke": "publication.revoke",
    "reissue": "publication.reissue",
    "purge": "maintenance.purge",
}

_COMMANDS: dict[str, Handler] = {
    "list": list_publications,
    "publish": publish,
    "status": status,
    "revoke": revoke,
    "reissue": reissue,
    "purge": purge,
}

# Which stdin fields each command accepts, mapped to the handler kwarg name.
_FIELDS: dict[str, dict[str, str]] = {
    "list": {},
    "publish": {"source": "source", "title": "title"},
    "status": {"id": "bundle_id"},
    "revoke": {"id": "identifier"},
    "reissue": {"id": "bundle_id"},
    "purge": {},
}


def dispatch(command: str, store: Store, payload: dict[str, Any], *, base_url: str | None = None) -> dict[str, Any]:
    if command not in _COMMANDS:
        raise CommandError(f"unknown command: {command}")
    kwargs = {}
    for field_name, arg_name in _FIELDS[command].items():
        if field_name not in payload:
            raise CommandError(f"missing field: {field_name}")
        kwargs[arg_name] = payload[field_name]
    return _COMMANDS[command](store, base_url=base_url, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="share.admin")
    parser.add_argument("command", choices=sorted(_COMMANDS))
    args = parser.parse_args(argv)

    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        print(json.dumps({"ok": False, "error": "invalid json on stdin"}))
        return 2
    if not isinstance(payload, dict):
        print(json.dumps({"ok": False, "error": "stdin must be a json object"}))
        return 2

    settings = load_settings()
    store = settings.open_store()
    reset_actor = audit.CURRENT_ACTOR.set(audit.local_actor("cli"))
    try:
        result = dispatch(args.command, store, payload, base_url=settings.public_base_url)
    except ShareError as exc:
        # The store transaction has rolled back; record the failure once.
        try:
            audit.log(
                store.db_path,
                operation=_OPERATIONS[args.command],
                result="failed",
                reason=audit.safe_code(getattr(exc, "code", "")) or "invalid_input",
            )
        except sqlite3.Error:
            pass
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    finally:
        audit.CURRENT_ACTOR.reset(reset_actor)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
