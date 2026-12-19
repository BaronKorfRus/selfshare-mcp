"""Administrative action log.

The owner needs to see which access was used, when, and what changed. Events
live in the service SQLite volume, so they survive container re-creation, and
there is no automatic expiry for tokens: the log only records.

Only identifiers, operation codes, results and token labels are stored. Tokens
and their hashes, link keys and addresses, titles, file paths, request bodies,
authorization headers, nicknames and exception texts never reach a row.
"""

from __future__ import annotations

import contextvars
import getpass
import os
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

UTC = timezone.utc
MSK = timezone(timedelta(hours=3))
RETENTION_DAYS = 90
DEFAULT_LIMIT = 50
MAX_LIMIT = 500

SOURCES = ("mcp", "upload", "ssh", "cli", "local", "owner")
RESULTS = ("ok", "repeated", "denied", "failed")

_START_KEY = "audit_started_ts"

#: Event fields that come from input are kept as short internal codes only:
#: a link address, a title or free text can never reach the log.
_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
#: Every object in the service is named by a uuid4 hex string. Public keys have
#: different lengths and must never pass as internal ids.
_ID = re.compile(r"^[0-9a-f]{32}$")
#: A label is owner text, but a pasted secret must not be kept in history.
_SECRET = re.compile(
    r"://|[A-Za-z0-9_+/=-]{22,}|^(ghp_|gho_|github_pat_|sk-|xox[abp]-|AKIA)"
)
HIDDEN = "[скрыто]"

_STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS admin_events ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " ts REAL NOT NULL,"
    " source TEXT NOT NULL,"
    " actor_id TEXT,"
    " actor_label TEXT,"
    " operation TEXT NOT NULL,"
    " target_type TEXT,"
    " target_id TEXT,"
    " result TEXT NOT NULL,"
    " reason TEXT,"
    " request_id TEXT NOT NULL,"
    " old_label TEXT,"
    " new_label TEXT)",
    "CREATE INDEX IF NOT EXISTS admin_events_by_time ON admin_events(ts, id)",
    "CREATE INDEX IF NOT EXISTS admin_events_by_actor ON admin_events(actor_id, ts)",
    "CREATE INDEX IF NOT EXISTS admin_events_by_target"
    " ON admin_events(target_type, target_id, ts)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)


@dataclass(frozen=True)
class Actor:
    """Who performed an operation: a token, or a local OS account."""

    id: str | None
    label: str | None
    source: str = "local"


CURRENT_ACTOR: contextvars.ContextVar[Actor | None] = contextvars.ContextVar(
    "share_audit_actor", default=None
)


def _to_ts(value: datetime | None) -> float:
    if value is None:
        value = datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def _open(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def local_actor(source: str = "cli") -> Actor:
    """The OS account behind a command; no machine name is invented.

    ``share.admin`` and ``share.ingest`` run in a container, so the caller
    passes its own source and account through the environment.
    """
    source = os.environ.get("SHARE_ACTOR_SOURCE", source)
    if source not in SOURCES:
        source = "local"
    try:
        user = os.environ.get("SHARE_ACTOR_LABEL") or getpass.getuser()
    except Exception:  # noqa: BLE001 - the log must not depend on it
        user = os.environ.get("SHARE_ACTOR_LABEL") or None
    return Actor(id=user, label=user, source=source)


def safe_code(value: str | None) -> str | None:
    return value if isinstance(value, str) and _CODE.match(value) else None


def safe_id(value: str | None) -> str | None:
    return value if isinstance(value, str) and _ID.match(value) else None


def _label(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    # A pasted key is still shown as hidden: the log is not a secret store.
    return HIDDEN if _SECRET.search(text) else text[:120]


def current_actor() -> Actor:
    return CURRENT_ACTOR.get() or local_actor("local")


def ensure_schema(db_path: str | Path) -> float:
    """Create the log once and return the accounting start; repeatable."""
    conn = _open(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for statement in _STATEMENTS:
            conn.execute(statement)
        conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES(?, ?)",
            (_START_KEY, repr(_to_ts(None))),
        )
        started = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (_START_KEY,)
        ).fetchone()["value"]
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return float(started)


def started_at(db_path: str | Path) -> datetime | None:
    conn = _open(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = ?", (_START_KEY,)
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return datetime.fromtimestamp(float(row["value"]), tz=UTC) if row else None


def record(
    conn: sqlite3.Connection,
    *,
    operation: str,
    actor: Actor | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    result: str = "ok",
    reason: str | None = None,
    old_label: str | None = None,
    new_label: str | None = None,
    now: datetime | None = None,
) -> None:
    """Add one event to the caller's open transaction: no commit here.

    Free text and anything that is not an internal code is dropped, so an
    address or a title passed in by a caller cannot end up in the log.
    """
    who = actor if actor is not None else current_actor()
    if result not in RESULTS or who.source not in SOURCES:
        raise ValueError("unsupported audit field")
    code = safe_code(operation)
    if code is None:
        raise ValueError("operation must be an internal code")
    conn.execute(
        "INSERT INTO admin_events(ts, source, actor_id, actor_label, operation,"
        " target_type, target_id, result, reason, request_id, old_label, new_label)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            _to_ts(now),
            who.source,
            safe_code(who.id),
            _label(who.label),
            code,
            safe_code(target_type),
            safe_id(target_id),
            result,
            safe_code(reason),
            uuid.uuid4().hex,
            _label(old_label),
            _label(new_label),
        ),
    )


def log(db_path: str | Path, **fields) -> None:
    """Record one event in its own transaction; raises when it cannot."""
    conn = _open(db_path)
    try:
        with conn:
            record(conn, **fields)
    finally:
        conn.close()


def _event(row: sqlite3.Row) -> dict:
    at = datetime.fromtimestamp(row["ts"], tz=UTC)
    return {
        "id": row["id"],
        "at": at.isoformat(),
        "at_local": at.astimezone(MSK).isoformat(),
        "source": row["source"],
        "actor_id": row["actor_id"],
        "actor_label": row["actor_label"],
        "operation": row["operation"],
        "target_type": row["target_type"],
        "target_id": row["target_id"],
        "result": row["result"],
        "reason": row["reason"],
        "request_id": row["request_id"],
        "old_label": row["old_label"],
        "new_label": row["new_label"],
    }


def history(
    db_path: str | Path,
    *,
    limit: int = DEFAULT_LIMIT,
    operation: str | None = None,
    result: str | None = None,
    source: str | None = None,
    actor_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    cursor: str | None = None,
) -> dict:
    """Newest first; equal timestamps by descending id; ``cursor`` pages on.

    ``since`` is inclusive and ``until`` exclusive, both on the stored UTC time.
    """
    if result and result not in RESULTS:
        raise ValueError(f"unknown result: {result}")
    if source and source not in SOURCES:
        raise ValueError(f"unknown source: {source}")
    limit = max(1, min(int(limit), MAX_LIMIT))
    clauses: list[str] = []
    params: list = []
    for column, value in (
        ("operation", operation),
        ("result", result),
        ("source", source),
        ("actor_id", actor_id),
        ("target_type", target_type),
        ("target_id", target_id),
    ):
        if value:
            clauses.append(f"{column} = ?")
            params.append(value)
    if since is not None:
        clauses.append("ts >= ?")
        params.append(_to_ts(since))
    if until is not None:
        clauses.append("ts < ?")
        params.append(_to_ts(until))
    if cursor:
        ts, _, event_id = cursor.partition(":")
        clauses.append("(ts, id) < (?, ?)")
        params.extend([float(ts), int(event_id)])
    sql = "SELECT * FROM admin_events"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    params.append(limit)

    conn = _open(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    events = [_event(row) for row in rows]
    next_cursor = f"{rows[-1]['ts']}:{rows[-1]['id']}" if len(rows) == limit else None
    return {"events": events, "next_cursor": next_cursor}


def last_action(db_path: str | Path, actor_id: str) -> dict | None:
    """The newest event of one actor, whatever its result."""
    conn = _open(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM admin_events WHERE actor_id = ?"
            " ORDER BY ts DESC, id DESC LIMIT 1",
            (actor_id,),
        ).fetchone()
    finally:
        conn.close()
    return _event(row) if row is not None else None


def purge(
    db_path: str | Path,
    *,
    days: int = RETENTION_DAYS,
    batch: int = 500,
    now: datetime | None = None,
) -> int:
    """Delete events older than ``days`` in short batches; returns the count."""
    cutoff = _to_ts(now) - days * 86400
    total = 0
    while True:
        conn = _open(db_path)
        try:
            with conn:
                cur = conn.execute(
                    "DELETE FROM admin_events WHERE id IN"
                    " (SELECT id FROM admin_events WHERE ts < ? ORDER BY ts LIMIT ?)",
                    (cutoff, batch),
                )
            deleted = cur.rowcount
        finally:
            conn.close()
        total += deleted
        if deleted < batch:
            return total
