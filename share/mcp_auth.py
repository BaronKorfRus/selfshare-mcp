"""Protection for the MCP entry: client address, Origin, tokens and limits.

Every check runs before the MCP request is handled. The client address is never
taken from the peer's private range: only an explicitly listed Caddy address may
forward it, and only in the dedicated ``X-Share-Client-IP`` header, which Caddy
rewrites from the verified remote host. The value must be a single valid IP.
Uvicorn's automatic proxy-header handling is disabled for this entry.

The success and failure counters live in the shared SQLite ``rate_events`` table
so every process sees them.
"""

from __future__ import annotations

import ipaddress
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .tokens import TokenRecord

UTC = timezone.utc

CLIENT_IP_HEADER = "x-share-client-ip"

SCOPE_IP = "mcp_ip"
SCOPE_TOKEN = "mcp_token"
SCOPE_FAIL = "mcp_auth_fail"
SCOPE_BLOCK = "mcp_block"


def _to_ts(value: datetime | None) -> float:
    if value is None:
        value = datetime.now(UTC)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.timestamp()


def parse_bearer(headers: list[tuple[str, str]]) -> tuple[bool, str | None]:
    """Return ``(ok, token)`` for exactly one ``Authorization: Bearer`` header."""
    values = [value for name, value in headers if name == "authorization"]
    if len(values) != 1:
        return False, None
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return False, None
    return True, token.strip()


class McpGuard:
    def __init__(
        self,
        db_path: str | Path,
        *,
        trusted_proxies: tuple[str, ...] = (),
        allowed_origins: tuple[str, ...] = (),
        rate_per_ip: int = 120,
        rate_per_token: int = 60,
        rate_window_seconds: int = 60,
        auth_fail_limit: int = 10,
        auth_fail_window_seconds: int = 600,
        block_seconds: int = 900,
    ) -> None:
        self.db_path = Path(db_path)
        self.trusted_proxies = tuple(trusted_proxies)
        self.allowed_origins = tuple(allowed_origins)
        self.rate_per_ip = rate_per_ip
        self.rate_per_token = rate_per_token
        self.rate_window_seconds = rate_window_seconds
        self.auth_fail_limit = auth_fail_limit
        self.auth_fail_window_seconds = auth_fail_window_seconds
        self.block_seconds = block_seconds

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    # --- address and origin --------------------------------------------------

    @staticmethod
    def _normalize(value: str) -> str | None:
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            return None

    def _is_trusted_proxy(self, remote: str) -> bool:
        normalized = self._normalize(remote)
        for entry in self.trusted_proxies:
            if entry == remote:
                return True
            if normalized is not None and self._normalize(entry) == normalized:
                return True
        return False

    def client_ip(self, remote: str | None, forwarded: str | None) -> str | None:
        """Effective client address, or ``None`` for a malformed forwarded value.

        Only an explicitly configured proxy address may supply the dedicated
        header. Any other peer, including a neighbouring private address, is
        identified by its own address and the header is ignored.
        """
        if not remote:
            return None
        if not self._is_trusted_proxy(remote):
            return remote
        if forwarded is None:
            return remote
        parts = [part.strip() for part in forwarded.split(",")]
        if len(parts) != 1:
            return None
        return self._normalize(parts[0])

    def origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return True
        return origin in self.allowed_origins

    # --- brute force ---------------------------------------------------------

    def _block_until(self, conn: sqlite3.Connection, ip: str, now_ts: float) -> float | None:
        since = now_ts - self.block_seconds
        row = conn.execute(
            "SELECT MAX(ts) AS ts FROM rate_events WHERE scope=? AND scope_key=? AND ts > ?",
            (SCOPE_BLOCK, ip, since),
        ).fetchone()
        if row is None or row["ts"] is None:
            return None
        return row["ts"] + self.block_seconds

    def block_retry_after(self, ip: str, *, now: datetime | None = None) -> int | None:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            until = self._block_until(conn, ip, now_ts)
        if until is None:
            return None
        return max(1, math.ceil(until - now_ts))

    def record_failure(self, ip: str, *, now: datetime | None = None) -> int | None:
        """Count one failed authorization; return Retry-After once blocked."""
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO rate_events(scope, scope_key, ts) VALUES(?,?,?)",
                (SCOPE_FAIL, ip, now_ts),
            )
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM rate_events WHERE scope=? AND scope_key=? AND ts >= ?",
                (SCOPE_FAIL, ip, now_ts - self.auth_fail_window_seconds),
            ).fetchone()
            blocked = None
            if row["n"] >= self.auth_fail_limit:
                conn.execute(
                    "INSERT INTO rate_events(scope, scope_key, ts) VALUES(?,?,?)",
                    (SCOPE_BLOCK, ip, now_ts),
                )
                blocked = self.block_seconds
            conn.commit()
        return blocked

    def clear_failures(self, ip: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM rate_events WHERE scope=? AND scope_key=?",
                (SCOPE_FAIL, ip),
            )
            conn.commit()

    # --- request rate --------------------------------------------------------

    def _window_retry_after(
        self, conn: sqlite3.Connection, scope: str, key: str, limit: int, now_ts: float
    ) -> int | None:
        if limit <= 0:
            return None
        since = now_ts - self.rate_window_seconds
        rows = conn.execute(
            "SELECT ts FROM rate_events WHERE scope=? AND scope_key=? AND ts >= ? ORDER BY ts",
            (scope, key, since),
        ).fetchall()
        if len(rows) < limit:
            return None
        index = max(0, len(rows) - limit)
        oldest = rows[index]["ts"]
        return max(1, math.ceil(oldest + self.rate_window_seconds - now_ts))

    def check_rates(
        self, ip: str, token_id: str, *, now: datetime | None = None
    ) -> int | None:
        """Count this request against both limits; return Retry-After if over."""
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            retry = self._window_retry_after(conn, SCOPE_IP, ip, self.rate_per_ip, now_ts)
            if retry is None:
                retry = self._window_retry_after(
                    conn, SCOPE_TOKEN, token_id, self.rate_per_token, now_ts
                )
            if retry is not None:
                conn.commit()
                return retry
            conn.executemany(
                "INSERT INTO rate_events(scope, scope_key, ts) VALUES(?,?,?)",
                [(SCOPE_IP, ip, now_ts), (SCOPE_TOKEN, token_id, now_ts)],
            )
            conn.commit()
        return None


def identity_allows(record: TokenRecord | None, scope: str) -> bool:
    return record is not None and record.allows(scope)
