"""MCP access tokens: issue, verify, list and revoke.

Only the SHA-256 digest of a token is stored. The plaintext value is returned
once, by ``issue``, and never again. Managing tokens is an owner action on the
VPS (``python -m share.tokens ...``); the public MCP server cannot issue or
revoke them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit

UTC = timezone.utc

SCOPES: tuple[str, ...] = (
    "publish", "list", "status", "revoke", "reissue", "update", "links_read", "admin_login",
)
DEFAULT_SCOPE_CATALOG = SCOPES + ("video_publish",)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_tokens (
    id           TEXT PRIMARY KEY,
    token_hash   TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    scopes       TEXT NOT NULL,
    created_ts   REAL NOT NULL,
    revoked_ts   REAL,
    last_used_ts REAL
);
"""


class TokenError(Exception):
    """A token command could not be completed."""


class UnknownScope(TokenError):
    """A scope outside the supported catalog was requested."""


@dataclass(frozen=True)
class TokenRecord:
    id: str
    label: str
    scopes: frozenset[str]
    created_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None = None

    def allows(self, scope: str) -> bool:
        return self.revoked_at is None and scope in self.scopes


def _to_ts(value: datetime | None) -> float:
    if value is None:
        value = datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def _from_ts(ts: float | None) -> datetime | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=UTC)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class TokenStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            conn.commit()
            self._migrate(conn)
        audit.ensure_schema(self.db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        # One write lock around the check and the ALTER: two starting processes
        # cannot both try to add the column.
        conn.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(mcp_tokens)")}
        if "last_used_ts" not in columns:
            conn.execute("ALTER TABLE mcp_tokens ADD COLUMN last_used_ts REAL")
        conn.commit()

    @staticmethod
    def _record(row: sqlite3.Row) -> TokenRecord:
        scopes = frozenset(part for part in row["scopes"].split(",") if part)
        return TokenRecord(
            id=row["id"],
            label=row["label"],
            scopes=scopes,
            created_at=_from_ts(row["created_ts"]),
            revoked_at=_from_ts(row["revoked_ts"]),
            last_used_at=_from_ts(row["last_used_ts"]),
        )

    def issue(
        self,
        label: str,
        scopes: list[str] | tuple[str, ...],
        *,
        now: datetime | None = None,
    ) -> tuple[TokenRecord, str]:
        wanted = [scope.strip() for scope in scopes if scope and scope.strip()]
        if not wanted:
            raise UnknownScope("at least one scope is required")
        unknown = sorted(set(wanted) - set(DEFAULT_SCOPE_CATALOG))
        if unknown:
            raise UnknownScope(f"unknown scope: {', '.join(unknown)}")
        if not label or not label.strip():
            raise TokenError("label is required")

        raw = secrets.token_urlsafe(32)
        token_id = uuid.uuid4().hex
        created = _to_ts(now)
        ordered = tuple(scope for scope in DEFAULT_SCOPE_CATALOG if scope in wanted)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO mcp_tokens(id, token_hash, label, scopes, created_ts)"
                " VALUES(?,?,?,?,?)",
                (token_id, hash_token(raw), label.strip(), ",".join(ordered), created),
            )
            audit.record(
                conn,
                operation="token.issue",
                target_type="token",
                target_id=token_id,
                new_label=label.strip(),
                now=now,
            )
            conn.commit()
        return (
            TokenRecord(
                id=token_id,
                label=label.strip(),
                scopes=frozenset(ordered),
                created_at=_from_ts(created),
                revoked_at=None,
                last_used_at=None,
            ),
            raw,
        )

    def authenticate(self, raw: str, *, now: datetime | None = None) -> TokenRecord | None:
        """A valid secret marks its last use; revoked and unknown ones do not."""
        if not raw:
            return None
        now_ts = _to_ts(now)
        digest = hash_token(raw)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mcp_tokens WHERE token_hash = ?", (digest,)
            ).fetchone()
            if row is None or row["revoked_ts"] is not None:
                conn.rollback()
                return None
            # MAX keeps the newest observed time under concurrent requests.
            conn.execute(
                "UPDATE mcp_tokens SET last_used_ts = MAX(COALESCE(last_used_ts, 0), ?)"
                " WHERE id = ?",
                (now_ts, row["id"]),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM mcp_tokens WHERE id = ?", (row["id"],)
            ).fetchone()
        return self._record(row)

    def list(self, *, now: datetime | None = None) -> list[TokenRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM mcp_tokens ORDER BY created_ts, id"
            ).fetchall()
        return [self._record(row) for row in rows]

    def rename(self, token_id: str, label: str, *, now: datetime | None = None) -> bool:
        """Give a token a clearer name; the secret and its scopes stay."""
        if not label or not label.strip():
            raise TokenError("label is required")
        new_label = label.strip()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT label FROM mcp_tokens WHERE id = ?", (token_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                return False
            if row["label"] == new_label:
                audit.record(
                    conn,
                    operation="token.rename",
                    target_type="token",
                    target_id=token_id,
                    result="repeated",
                    reason="same_label",
                    old_label=new_label,
                    new_label=new_label,
                    now=now,
                )
                conn.commit()
                return False
            conn.execute(
                "UPDATE mcp_tokens SET label = ? WHERE id = ?", (new_label, token_id)
            )
            audit.record(
                conn,
                operation="token.rename",
                target_type="token",
                target_id=token_id,
                old_label=row["label"],
                new_label=new_label,
                now=now,
            )
            conn.commit()
        return True

    def revoke(self, token_id: str, *, now: datetime | None = None) -> bool:
        """Revoke once; a repeated revoke is safe and recorded as a repeat."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "UPDATE mcp_tokens SET revoked_ts = ? WHERE id = ? AND revoked_ts IS NULL",
                (_to_ts(now), token_id),
            )
            revoked = cur.rowcount > 0
            known = revoked or (
                conn.execute(
                    "SELECT 1 FROM mcp_tokens WHERE id = ?", (token_id,)
                ).fetchone()
                is not None
            )
            if revoked:
                result, reason = "ok", None
            elif known:
                result, reason = "repeated", "already_revoked"
            else:
                result, reason = "failed", "not_found"
            audit.record(
                conn,
                operation="token.revoke",
                target_type="token",
                target_id=token_id,
                result=result,
                reason=reason,
                now=now,
            )
            conn.commit()
        return revoked


# --- local owner CLI ---------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _local(value: datetime | None) -> str | None:
    return value.astimezone(audit.MSK).isoformat() if value is not None else None


def _cell(value: object) -> str:
    """One table cell: literal text, no newlines, no column breaks."""
    text = " ".join(str(value).split()) if value is not None else "-"
    return text.replace("|", "\\|") or "-"


def _history_table(events: list[dict]) -> str:
    lines = [
        "| ID | Время (МСК) | Источник | Клиент | Операция | Объект | Результат | Причина |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for event in events:
        target = event["target_type"] or ""
        if event["target_id"]:
            target = f"{target}:{event['target_id']}"
        when = event["at_local"][:19].replace("T", " ")
        lines.append(
            "| "
            + " | ".join(
                _cell(value)
                for value in (
                    event["id"],
                    when,
                    event["source"],
                    event["actor_label"],
                    event["operation"],
                    target or None,
                    event["result"],
                    event["reason"],
                )
            )
            + " |"
        )
    return "\n".join(lines)


def _day(value: str) -> datetime:
    """A date in Moscow time, as the owner reads the terminal."""
    parsed = datetime.strptime(value.strip(), "%Y-%m-%d")
    return parsed.replace(tzinfo=audit.MSK)


def _describe(record: TokenRecord, last: dict | None = None) -> dict:
    return {
        "id": record.id,
        "label": record.label,
        "scopes": [scope for scope in DEFAULT_SCOPE_CATALOG if scope in record.scopes],
        "created_at": _iso(record.created_at),
        "revoked_at": _iso(record.revoked_at),
        "status": "revoked" if record.revoked_at is not None else "active",
        "last_used_at": _iso(record.last_used_at),
        "last_used_at_local": _local(record.last_used_at),
        "last_action": (
            {
                "at_local": last["at_local"],
                "source": last["source"],
                "operation": last["operation"],
                "result": last["result"],
                "reason": last["reason"],
            }
            if last is not None
            else None
        ),
    }


def main(argv: list[str] | None = None) -> int:
    from .config import load_settings

    parser = argparse.ArgumentParser(prog="share.tokens")
    sub = parser.add_subparsers(dest="command", required=True)

    issue = sub.add_parser("issue", help="issue a token and print it once")
    issue.add_argument("--label", required=True)
    issue.add_argument("--scope", action="append", default=[], required=True)

    sub.add_parser("list", help="list token ids, labels, scopes and dates")
    revoke = sub.add_parser("revoke", help="revoke a token by id")
    revoke.add_argument("id")

    rename = sub.add_parser("rename", help="rename a token by id; the secret stays")
    rename.add_argument("id")
    rename.add_argument("--label", required=True)

    history = sub.add_parser("history", help="recent administrative actions")
    history.add_argument("--limit", type=int, default=audit.DEFAULT_LIMIT)
    history.add_argument("--operation")
    history.add_argument("--result")
    history.add_argument("--source")
    history.add_argument("--actor")
    history.add_argument("--target")
    history.add_argument("--since", help="first Moscow date, YYYY-MM-DD")
    history.add_argument("--until", help="last Moscow date, YYYY-MM-DD")
    history.add_argument("--cursor")
    history.add_argument("--format", default="json")

    args = parser.parse_args(argv)
    # Every event of this command belongs to the owner's terminal.
    token_actor = audit.local_actor("cli")
    reset_actor = audit.CURRENT_ACTOR.set(token_actor)
    tokens = TokenStore(load_settings().db_path)
    try:
        if args.command == "issue":
            record, raw = tokens.issue(args.label, args.scope)
            payload = {"ok": True, **_describe(record), "token": raw}
        elif args.command == "list":
            started = audit.started_at(tokens.db_path)
            payload = {
                "ok": True,
                "audit_started_at": _iso(started),
                "audit_started_at_local": _local(started),
                "tokens": [
                    _describe(item, audit.last_action(tokens.db_path, item.id))
                    for item in tokens.list()
                ],
            }
        elif args.command == "rename":
            renamed = tokens.rename(args.id, args.label)
            payload = {
                "ok": True,
                "id": args.id,
                "renamed": renamed,
                "label": args.label.strip(),
            }
        elif args.command == "history":
            if args.format not in ("json", "table"):
                raise TokenError("unknown format: " + str(args.format))
            since = _day(args.since) if args.since else None
            until = _day(args.until) + timedelta(days=1) if args.until else None
            started = audit.started_at(tokens.db_path)
            page = audit.history(
                tokens.db_path,
                limit=args.limit,
                operation=args.operation,
                result=args.result,
                source=args.source,
                actor_id=args.actor,
                target_id=args.target,
                since=since,
                until=until,
                cursor=args.cursor,
            )
            payload = {
                "ok": True,
                "audit_started_at": _iso(started),
                "audit_started_at_local": _local(started),
                **page,
            }
        else:
            revoked = tokens.revoke(args.id)
            record = next((item for item in tokens.list() if item.id == args.id), None)
            payload = {
                "ok": True,
                "id": args.id,
                "revoked": revoked,
                "label": record.label if record is not None else None,
                "last_used_at": _iso(record.last_used_at) if record is not None else None,
            }
    except TokenError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    except ValueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    except sqlite3.Error:
        print(json.dumps({"ok": False, "error": "history is unavailable"}))
        return 1
    finally:
        audit.CURRENT_ACTOR.reset(reset_actor)
    if args.command == "history" and args.format == "table":
        print(_history_table(payload["events"]))
        return 0
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
