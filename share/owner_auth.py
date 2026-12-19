"""One-use owner invitations and revocable browser sessions."""

import re
import secrets
import sqlite3
import uuid
from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from . import audit
from .tokens import SCOPES, TokenStore, hash_token

OWNER_ORIGIN = "https://owner.share.example.org"
VIEW_COOKIE = "__Secure-share-owner-view"
SESSION_SECONDS = 14 * 86400
INVITE_SECONDS = 900
_BROWSERS = ("Chrome", "Firefox", "Safari", "Edge", "Opera", "Яндекс Браузер")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_invites (
    token_id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    expires_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS owner_sessions (
    id TEXT PRIMARY KEY,
    token_id TEXT NOT NULL,
    digest TEXT NOT NULL UNIQUE,
    browser TEXT NOT NULL,
    created_ts REAL NOT NULL,
    last_seen_ts REAL NOT NULL,
    expires_ts REAL NOT NULL
);
"""


def _digest(secret: str, base_url: str) -> str | None:
    if isinstance(secret, str) and re.fullmatch(r"[a-zA-Z0-9_-]{43}", secret):
        return hash_token(base_url + "#" + secret)
    return None


def view_marker(session_id, digest):
    # Domain separation: neither the login secret nor its database digest leaves /admin.
    return session_id + "." + hash_token("share-view:" + digest)


def owner_view(db, marker, ts):
    if not marker or not re.fullmatch(r"[a-f0-9]{32}\.[a-f0-9]{64}", marker):
        return False
    session_id = marker[:32]
    row = db.execute(
        "SELECT s.digest,t.scopes FROM owner_sessions s JOIN mcp_tokens t ON t.id=s.token_id"
        " WHERE s.id=? AND s.expires_ts>? AND t.revoked_ts IS NULL",
        (session_id, ts),
    ).fetchone()
    return _allowed(row) and secrets.compare_digest(
        marker, view_marker(session_id, row["digest"])
    )


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, audit.MSK).isoformat()


def _allowed(row: sqlite3.Row | None) -> bool:
    return row is not None and set(SCOPES).issubset(row["scopes"].split(","))


def _device(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "browser": row["browser"],
        "created_at": _iso(row["created_ts"]),
        "last_seen_at": _iso(row["last_seen_ts"]),
        "expires_at": _iso(row["expires_ts"]),
    }


class OwnerAuth:
    def __init__(
        self,
        db_path: str | Path,
        *,
        base_url: str = OWNER_ORIGIN,
        now_fn: Callable[[], datetime] | None = None,
    ):
        self.base_url = base_url
        self.db_path = Path(db_path)
        self.now = now_fn or (lambda: datetime.now(UTC))
        TokenStore(self.db_path)
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db, self.now().timestamp()

    def issue(self, token_id: str) -> dict:
        with self._transaction() as (db, now):
            token = db.execute(
                "SELECT scopes FROM mcp_tokens WHERE id=? AND revoked_ts IS NULL",
                (token_id,),
            ).fetchone()
            if not _allowed(token):
                raise PermissionError("missing owner permissions")
            secret = secrets.token_urlsafe(32)
            expires = now + INVITE_SECONDS
            db.execute(
                "INSERT INTO owner_invites(token_id,digest,expires_ts) VALUES(?,?,?)"
                " ON CONFLICT(token_id) DO UPDATE SET digest=excluded.digest,"
                " expires_ts=excluded.expires_ts",
                (token_id, _digest(secret, self.base_url), expires),
            )
            audit.record(
                db, operation="owner.login", target_type="token", target_id=token_id
            )
        return {
            "ok": True,
            "url": f"{self.base_url}/login#{secret}",
            "expires_at": _iso(expires),
        }

    def exchange(self, secret: str, browser: str) -> str | None:
        with self._transaction() as (db, now):
            invite = db.execute(
                "SELECT i.token_id,t.scopes FROM owner_invites i JOIN mcp_tokens t"
                " ON t.id=i.token_id WHERE i.digest=? AND i.expires_ts>? AND t.revoked_ts IS NULL",
                (_digest(secret, self.base_url), now),
            ).fetchone()
            if not _allowed(invite):
                audit.record(
                    db,
                    operation="owner.exchange",
                    actor=audit.Actor(None, None, "owner"),
                    result="denied",
                    reason="invalid_invitation",
                )
                return None
            token_id = invite["token_id"]
            db.execute("DELETE FROM owner_invites WHERE token_id=?", (token_id,))
            session_id = uuid.uuid4().hex
            cookie = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO owner_sessions(id,token_id,digest,browser,created_ts,last_seen_ts,"
                "expires_ts) VALUES(?,?,?,?,?,?,?)",
                (
                    session_id,
                    token_id,
                    _digest(cookie, self.base_url),
                    browser if browser in _BROWSERS else "Другой браузер",
                    now,
                    now,
                    now + SESSION_SECONDS,
                ),
            )
            audit.record(
                db,
                operation="owner.exchange",
                actor=audit.Actor(token_id, "owner", "owner"),
                target_type="session",
                target_id=session_id,
            )
        return cookie

    def authenticate(self, secret: str) -> dict | None:
        digest = _digest(secret, self.base_url)
        if digest is None:
            return None
        with self._transaction() as (db, now):
            row = db.execute(
                "SELECT s.*,t.scopes FROM owner_sessions s JOIN mcp_tokens t ON t.id=s.token_id"
                " WHERE s.digest=? AND s.expires_ts>? AND t.revoked_ts IS NULL",
                (digest, now),
            ).fetchone()
            if not _allowed(row):
                return None
            db.execute(
                "UPDATE owner_sessions SET last_seen_ts=? WHERE id=?", (now, row["id"])
            )
            return {
                **_device(row),
                "last_seen_at": _iso(now),
                "token_id": row["token_id"],
                "view_marker": view_marker(row["id"], digest),
            }

    def sessions(self) -> list[dict]:
        with self._transaction() as (db, now):
            rows = db.execute(
                "SELECT s.*,t.scopes FROM owner_sessions s JOIN mcp_tokens t ON t.id=s.token_id"
                " WHERE s.expires_ts>? AND t.revoked_ts IS NULL ORDER BY s.last_seen_ts DESC",
                (now,),
            )
            devices = [_device(row) for row in rows if _allowed(row)]
            audit.record(db, operation="owner.sessions")
            return devices

    def revoke(self, id: str) -> bool:
        with self._transaction() as (db, _):
            if id == "all":
                db.execute("DELETE FROM owner_invites")
                db.execute("DELETE FROM owner_sessions")
                changed = True
            else:
                changed = (
                    db.execute("DELETE FROM owner_sessions WHERE id=?", (id,)).rowcount
                    > 0
                )
            audit.record(
                db,
                operation="owner.revoke",
                target_type="sessions" if id == "all" else "session",
                target_id=id,
                result="ok" if changed else "repeated",
            )
            return changed

    def cleanup(self) -> None:
        with self._transaction() as (db, now):
            for table in ("owner_invites", "owner_sessions"):
                db.execute(
                    f"DELETE FROM {table} WHERE expires_ts<=? OR token_id IN"
                    " (SELECT id FROM mcp_tokens WHERE revoked_ts IS NOT NULL)",
                    (now,),
                )
