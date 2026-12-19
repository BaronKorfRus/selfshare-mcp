"""Owner operations. Authentication and actor context belong to the HTTP layer."""

from __future__ import annotations

import hmac
import re
from datetime import datetime
from pathlib import Path

from . import audit
from .link_vault import VaultError
from .store import NotFound, Store, ValidationError, _from_ts, _to_ts


def _size(directory: Path) -> int:
    total = 0
    for path in directory.rglob("*"):
        try:
            if not path.is_symlink() and path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            continue  # Concurrent content replacement.
    return total


def catalog(store: Store, *, now: datetime | None = None) -> dict:
    """Snapshot of metadata only. File sizes are sampled after the DB read."""
    with store._connect() as conn:
        conn.execute("BEGIN")
        since = conn.execute(
            "SELECT value FROM meta WHERE key='daily_tracking_since'"
        ).fetchone()[0]
        ts = _to_ts(now)
        pending = conn.execute("SELECT count(*) FROM content_cleanup").fetchone()[0]
        bundles = conn.execute("SELECT * FROM bundles ORDER BY created_ts DESC, id").fetchall()
        publications = {
            b["id"]: {
                "id": b["id"],
                "title": b["title"],
                "main_file": b["main_file"],
                "created_at": _from_ts(b["created_ts"]).isoformat(),
                "links": [],
                "daily": {},
            }
            for b in bundles
        }
        for row in conn.execute(
            "SELECT l.id, l.bundle_id, l.revoked_ts, l.active_until_ts, l.retention_until_ts,"
            " l.key_ciphertext IS NOT NULL AS stored, v.visits, v.unique_visitors"
            " FROM links l JOIN bundles b ON b.id=l.bundle_id"
            " LEFT JOIN link_visits v ON v.link_id=l.id ORDER BY l.created_ts, l.id"
        ):
            state = store._link_state(row, ts)
            publications[row["bundle_id"]]["links"].append(
                {
                    "id": row["id"],
                    "state": state,
                    "active_until": _from_ts(row["active_until_ts"]).isoformat(),
                    "retention_until": _from_ts(row["retention_until_ts"]).isoformat(),
                    "visits": row["visits"] or 0,
                    "unique_visitors": row["unique_visitors"] or 0,
                    "available": state == "active"
                    and store.vault is not None
                    and bool(row["stored"]),
                }
            )
        for bid, day, visits in conn.execute(
            "SELECT l.bundle_id, d.day, SUM(d.visits) FROM daily_visits d"
            " JOIN links l ON l.id=d.link_id JOIN bundles b ON b.id=l.bundle_id"
            " GROUP BY l.bundle_id, d.day"
        ):
            publications[bid]["daily"][day] = visits
    for b in bundles:
        item = publications[b["id"]]
        states = {link["state"] for link in item["links"]}
        item["state"] = next((s for s in ("active", "expired") if s in states), "closed")
        item["size"] = _size(store.bundles_dir / (b["content_dir"] or b["id"]))
    return {
        "publications": list(publications.values()),
        "tracking_since": since,
        "pending": pending,
    }


def reveal(store: Store, link_id: str, base_url: str, *, now: datetime | None = None) -> str:
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT l.* FROM links l JOIN bundles b ON b.id=l.bundle_id WHERE l.id=?", (link_id,)
        ).fetchone()
        if row is None or store._link_state(row, _to_ts(now)) != "active":
            raise NotFound("link unavailable")
        if store.vault is None or not isinstance(row["key_ciphertext"], bytes):
            raise VaultError("link key unavailable")
        key = store.vault.decrypt(row["key_ciphertext"])
        if not hmac.compare_digest(store.hash_key(key), row["key_hash"]):
            raise VaultError("link key mismatch")
        audit.record(conn, operation="links.read", target_type="link", target_id=link_id, now=now)
    return f"{base_url.rstrip('/')}/s/{key}/"


def mutate(
    store: Store,
    action: str,
    bundle_id: str,
    link_id: str | None,
    request_id: str,
    title: str | None,
    *,
    now: datetime | None = None,
) -> dict:
    if action not in ("issue", "rotate", "revoke", "delete"):
        raise ValidationError("unsupported action")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
        raise ValidationError("request id required")
    if action in ("issue", "delete"):
        link_id = None
    request_hash = store.hash_key(request_id)
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT action,bundle_id,link_id,issued_id FROM owner_actions WHERE request_hash=?",
            (request_hash,),
        ).fetchone()
        if previous:
            if previous[:3] != (action, bundle_id, link_id):
                raise ValidationError("request id reused")
            return {"ok": True, "link_id": previous["issued_id"]}

        ts = _to_ts(now)
        bundle = conn.execute("SELECT * FROM bundles WHERE id=?", (bundle_id,)).fetchone()
        if bundle is None:
            raise NotFound("publication missing")
        issued_id = None
        if action in ("rotate", "revoke"):
            row = conn.execute(
                "SELECT * FROM links WHERE id=? AND bundle_id=?", (link_id, bundle_id)
            ).fetchone()
            if row is None or store._link_state(row, ts) == "closed":
                raise NotFound("link unavailable")
            store._revoke_link(conn, link_id, ts)
        if action in ("issue", "rotate"):
            if store.vault is None:
                raise VaultError("link vault unavailable")
            issued_id = store._issue_with_conn(
                conn,
                bundle_id,
                bundle["title"],
                bundle["main_file"],
                ts,
                operation="link.rotate" if action == "rotate" else "publication.reissue",
            ).link_id
        if action == "delete":
            if title != bundle["title"]:
                raise ValidationError("title mismatch")
            _delete(store, conn, bundle_id, ts, now)
        conn.execute(
            "INSERT INTO owner_actions(request_hash,action,bundle_id,link_id,issued_id,created_ts)"
            " VALUES(?,?,?,?,?,?)",
            (request_hash, action, bundle_id, link_id, issued_id, ts),
        )
    return {"ok": True, "link_id": issued_id}


def _delete(store, conn, bundle_id, ts, now):
    store._drop_bundle(conn, bundle_id, ts)
    audit.record(
        conn,
        operation="publication.delete",
        target_type="publication",
        target_id=bundle_id,
        now=now,
    )


def delete_many(store: Store, ids: list[str], request_id: str) -> dict:
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 24
        or not all(isinstance(i, str) and re.fullmatch("[0-9a-f]{32}", i) for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValidationError("invalid publication selection")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 128:
        raise ValidationError("request id required")
    request_hash = store.hash_key(request_id)
    selection = store.hash_key(",".join(sorted(ids)))
    with store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT action,bundle_id FROM owner_actions WHERE request_hash=?", (request_hash,)
        ).fetchone()
        if previous:
            if tuple(previous) != ("delete_many", selection):
                raise ValidationError("request id reused")
            return {"ok": True}
        ts = _to_ts(None)
        for bid in ids:
            if not conn.execute("SELECT 1 FROM bundles WHERE id=?", (bid,)).fetchone():
                raise NotFound("publication missing")
            _delete(store, conn, bid, ts, None)
        conn.execute(
            "INSERT INTO owner_actions(request_hash,action,bundle_id,created_ts)"
            " VALUES(?, 'delete_many', ?, ?)",
            (request_hash, selection, ts),
        )
    return {"ok": True}


def access_requests(store: Store, *, now: datetime | None = None) -> list[dict]:
    """Only requests still in the form window. Contact data stays with the notifier."""
    ts = _to_ts(now)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT r.id,r.bundle_id,r.link_id,r.last_seen_ts,r.count,r.seen_count,b.title "
            "FROM access_requests r JOIN links l ON l.id=r.link_id "
            "JOIN bundles b ON b.id=r.bundle_id WHERE l.revoked_ts IS NULL "
            "AND l.active_until_ts<=? AND l.retention_until_ts>? ORDER BY r.last_seen_ts DESC",
            (ts, ts),
        )
        return [
            {
                "id": row["id"],
                "bundle_id": row["bundle_id"],
                "link_id": row["link_id"],
                "title": row["title"],
                "last_seen": _from_ts(row["last_seen_ts"]).isoformat(),
                "count": row["count"],
                "unread": row["count"] > row["seen_count"],
            }
            for row in rows
        ]


def mark_request_seen(store: Store, request_id: str, count: str) -> None:
    if not re.fullmatch("[0-9a-f]{32}", request_id or "") or not re.fullmatch(
        "[1-9][0-9]{0,9}", count or ""
    ):
        raise ValidationError("invalid request")
    with store._connect() as conn:
        # A concurrent repeat stays unread, even if an old tab acknowledges the first request.
        result = conn.execute(
            "UPDATE access_requests SET seen_count=max(seen_count, ?) WHERE id=? AND count>=?",
            (int(count), request_id, int(count)),
        )
        if not result.rowcount:
            raise NotFound("request missing")
