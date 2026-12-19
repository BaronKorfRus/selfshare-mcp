"""Transactional storage for static publications.

Data model
----------
A *bundle* is one published file or folder and its private storage directory.
A *link* is one random public key issued for a bundle. A bundle may have
several links (reissue). A link is:

* ``active``  while ``now < active_until`` and not revoked,
* ``expired`` while ``active_until <= now < retention_until`` and not revoked
  (the public page shows the request-access form),
* ``closed``  once ``now >= retention_until`` or when revoked,
* ``missing`` when the key is unknown.

A bundle is purged once every link's retention window is over. For a revoked
link the 30-day retention counts from the revoke time.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from . import audit, public_keys

UTC = timezone.utc

if TYPE_CHECKING:
    from .link_vault import LinkVault

DEFAULT_LINK_DAYS = 30
DEFAULT_RETENTION_DAYS = 30
DEFAULT_MAX_TOTAL_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_FILES = 1000
DEFAULT_REQUEST_LIMIT_PER_CLIENT = 5
DEFAULT_REQUEST_LIMIT_PER_BUNDLE = 20
DEFAULT_REQUEST_WINDOW_SECONDS = 600

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")


class ShareError(Exception):
    """Base class for store errors."""


class ValidationError(ShareError):
    """The source cannot be published or the input is invalid."""


class NotFound(ShareError):
    """The requested bundle or link does not exist."""


class NotInFormWindow(ShareError):
    """The request-access form is not open for this link."""


class ContentConflict(ShareError):
    """The publication's content pointer changed while an update was prepared."""


class RateLimited(ShareError):
    def __init__(self, retry_after: int = 60) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


# --- value objects -----------------------------------------------------------


@dataclass(frozen=True)
class IssuedLink:
    bundle_id: str
    link_id: str
    key: str
    title: str
    main_file: str
    active_until: datetime
    retention_until: datetime


@dataclass(frozen=True)
class Resolved:
    state: str
    bundle_id: str | None = None
    link_id: str | None = None
    title: str | None = None
    main_file: str | None = None
    active_until: datetime | None = None
    retention_until: datetime | None = None
    content_dir: str | None = None


@dataclass(frozen=True)
class LinkStatus:
    link_id: str
    state: str
    created_at: datetime
    active_until: datetime
    retention_until: datetime
    revoked_at: datetime | None


@dataclass(frozen=True)
class BundleStatus:
    bundle_id: str
    title: str
    main_file: str
    created_at: datetime
    links: list[LinkStatus] = field(default_factory=list)


@dataclass(frozen=True)
class LinkVisits:
    link_id: str
    state: str
    visits: int
    unique_visitors: int


@dataclass(frozen=True)
class BundleStats:
    bundle_id: str
    title: str
    links: list[LinkVisits] = field(default_factory=list)


@dataclass(frozen=True)
class PublicationSummary:
    """One catalog row: a bundle still in storage, aggregated over its links."""

    bundle_id: str
    title: str
    main_file: str
    created_at: datetime
    state: str
    active_until: datetime | None
    retention_until: datetime
    links: int


@dataclass(frozen=True)
class ActiveLink:
    """One link that still grants access, with its stored ciphertext."""

    bundle_id: str
    title: str
    link_id: str
    key_hash: str
    created_at: datetime
    active_until: datetime
    retention_until: datetime
    key_ciphertext: bytes | None
    visits: int = 0
    unique_visitors: int = 0


@dataclass(frozen=True)
class AccessResult:
    request_id: str
    event_id: str
    username_public: str
    deduped: bool


@dataclass(frozen=True)
class PendingNotification:
    request_id: str
    event_id: str
    bundle_id: str
    link_id: str
    title: str
    username: str
    created_at: datetime
    attempts: int


# --- helpers -----------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bundles (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    main_file       TEXT NOT NULL,
    created_ts      REAL NOT NULL,
    content_dir     TEXT
);
CREATE TABLE IF NOT EXISTS links (
    id                  TEXT PRIMARY KEY,
    bundle_id           TEXT NOT NULL,
    key_hash            TEXT NOT NULL UNIQUE,
    created_ts          REAL NOT NULL,
    active_until_ts     REAL NOT NULL,
    retention_until_ts  REAL NOT NULL,
    revoked_ts          REAL,
    key_ciphertext      BLOB
);
CREATE INDEX IF NOT EXISTS links_by_bundle ON links(bundle_id);
CREATE TABLE IF NOT EXISTS link_visits (
    link_id          TEXT PRIMARY KEY,
    visits           INTEGER NOT NULL DEFAULT 0,
    unique_visitors  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS daily_visits (
    link_id TEXT NOT NULL,
    day TEXT NOT NULL,
    visits INTEGER NOT NULL,
    PRIMARY KEY (link_id, day)
);
CREATE TABLE IF NOT EXISTS owner_actions (
    request_hash TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    bundle_id TEXT NOT NULL,
    link_id TEXT,
    issued_id TEXT,
    created_ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS link_visitors (
    link_id             TEXT NOT NULL,
    visitor_fingerprint TEXT NOT NULL,
    PRIMARY KEY (link_id, visitor_fingerprint)
);
CREATE TABLE IF NOT EXISTS content_cleanup (
    content_dir TEXT PRIMARY KEY,
    queued_ts   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS access_requests (
    id              TEXT PRIMARY KEY,
    bundle_id       TEXT NOT NULL,
    link_id         TEXT NOT NULL,
    fingerprint     TEXT NOT NULL,
    username        TEXT,
    created_ts      REAL NOT NULL,
    last_seen_ts    REAL NOT NULL,
    count           INTEGER NOT NULL DEFAULT 1,
    event_id        TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_ts REAL NOT NULL,
    last_error_ts   REAL,
    sent_ts         REAL,
    UNIQUE(link_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS access_requests_pending
    ON access_requests(status, next_attempt_ts);
CREATE TABLE IF NOT EXISTS rate_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scope       TEXT NOT NULL,
    scope_key   TEXT NOT NULL,
    ts          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_events_lookup ON rate_events(scope, scope_key, ts);
CREATE TABLE IF NOT EXISTS heartbeat (
    name        TEXT PRIMARY KEY,
    beat_ts     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
"""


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


def _moscow_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=audit.MSK).date().isoformat()


def _norm_rel(rel: str) -> tuple[str, ...] | None:
    """Return safe POSIX path parts, or None when the path escapes/rejects."""
    if not rel or "\x00" in rel:
        return None
    posix = rel.replace("\\", "/")
    if posix.startswith("/"):
        return None
    pure = PurePosixPath(posix)
    if pure.is_absolute():
        return None
    parts = pure.parts
    if not parts or any(part in ("..", "", ".") for part in parts):
        return None
    return parts


def _is_link(path: Path) -> bool:
    """True for symlinks and Windows junctions (both must be rejected)."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


class Store:
    def __init__(
        self,
        db_path: str | Path,
        storage_dir: str | Path,
        *,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_files: int = DEFAULT_MAX_FILES,
        link_days: int = DEFAULT_LINK_DAYS,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        request_limit_per_client: int = DEFAULT_REQUEST_LIMIT_PER_CLIENT,
        request_limit_per_bundle: int = DEFAULT_REQUEST_LIMIT_PER_BUNDLE,
        request_window_seconds: int = DEFAULT_REQUEST_WINDOW_SECONDS,
        vault: LinkVault | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.storage_dir = Path(storage_dir)
        self.bundles_dir = self.storage_dir / "bundles"
        self.staging_dir = self.storage_dir / ".staging"
        self.vault = vault
        self.max_total_bytes = max_total_bytes
        self.max_files = max_files
        self.link_days = link_days
        self.retention_days = retention_days
        self.request_limit_per_client = request_limit_per_client
        self.request_limit_per_bundle = request_limit_per_bundle
        self.request_window_seconds = request_window_seconds

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.bundles_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            from .video_store import SCHEMA as video_schema
            conn.executescript(video_schema)
            from .embeds import SCHEMA as embed_schema
            conn.executescript(embed_schema)
            conn.execute("PRAGMA journal_mode=WAL")
            self._ensure_secret(conn)
            self._migrate(conn)
            from .video_stats import migrate_progress
            migrate_progress(conn)
        audit.ensure_schema(self.db_path)

    # --- infrastructure ------------------------------------------------------

    def _connect(self, timeout: float = 10.0) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=timeout)
        conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        # The column check and the ALTER share one write lock, so two starting
        # processes cannot both try to add the column.
        conn.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(links)")}
        if "key_ciphertext" not in columns:
            conn.execute("ALTER TABLE links ADD COLUMN key_ciphertext BLOB")
        request_columns = {row["name"] for row in conn.execute("PRAGMA table_info(access_requests)")}
        if "seen_count" not in request_columns:
            conn.execute("ALTER TABLE access_requests ADD COLUMN seen_count INTEGER NOT NULL DEFAULT 0")
        bundle_columns = {row["name"] for row in conn.execute("PRAGMA table_info(bundles)")}
        if "content_dir" not in bundle_columns:
            conn.execute("ALTER TABLE bundles ADD COLUMN content_dir TEXT")
        conn.execute(
            "INSERT OR IGNORE INTO meta(key,value) VALUES('daily_tracking_since',?)",
            (_moscow_day(_to_ts(None)),),
        )
        conn.commit()

    def _ensure_secret(self, conn: sqlite3.Connection) -> None:
        row = conn.execute("SELECT value FROM meta WHERE key='fingerprint_secret'").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('fingerprint_secret', ?)",
                (secrets.token_hex(32),),
            )
            conn.commit()

    def _secret(self, conn: sqlite3.Connection) -> bytes:
        row = conn.execute("SELECT value FROM meta WHERE key='fingerprint_secret'").fetchone()
        return bytes.fromhex(row["value"])

    def _fingerprint(self, conn: sqlite3.Connection, value: str) -> str:
        return hmac.new(self._secret(conn), value.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def hash_key(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    # --- publish -------------------------------------------------------------

    def publish(self, source: str | Path, title: str, *, now: datetime | None = None) -> IssuedLink:
        if not title or not title.strip():
            raise ValidationError("title is required")
        source = Path(source)
        if not source.exists() or _is_link(source):
            raise ValidationError("source is missing or a symlink")

        now_ts = _to_ts(now)
        bundle_id = uuid.uuid4().hex
        staging = self.staging_dir / bundle_id
        final = self.bundles_dir / bundle_id
        moved = False
        try:
            main_file = self._stage(source, staging)
            os.rename(staging, final)
            moved = True
            with self._connect() as conn:
                issued = self._issue_with_conn(
                    conn,
                    bundle_id,
                    title.strip(),
                    main_file,
                    now_ts,
                    first_publish=True,
                    operation="publication.publish",
                )
        except Exception:
            if moved:
                shutil.rmtree(final, ignore_errors=True)
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return issued

    def _stage(self, source: Path, staging: Path) -> str:
        staging.mkdir(parents=True, exist_ok=True)
        total = 0
        count = 0
        if source.is_dir():
            for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
                dirpath_p = Path(dirpath)
                for name in list(dirnames):
                    if _is_link(dirpath_p / name):
                        raise ValidationError("symlinks are not allowed")
                for name in filenames:
                    src_file = dirpath_p / name
                    if _is_link(src_file) or not src_file.is_file():
                        raise ValidationError("symlinks and special files are not allowed")
                    rel = src_file.relative_to(source).as_posix()
                    parts = _norm_rel(rel)
                    if parts is None:
                        raise ValidationError("unsafe file name")
                    count += 1
                    total += src_file.stat().st_size
                    if count > self.max_files:
                        raise ValidationError("too many files")
                    if total > self.max_total_bytes:
                        raise ValidationError("source is too large")
                    dest = staging.joinpath(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src_file, dest)
            if not (staging / "index.html").is_file():
                raise ValidationError("folder must contain index.html")
            return "index.html"
        if source.is_file():
            name = source.name
            if _norm_rel(name) is None:
                raise ValidationError("unsafe file name")
            total = source.stat().st_size
            if total > self.max_total_bytes:
                raise ValidationError("source is too large")
            shutil.copyfile(source, staging / name)
            return name
        raise ValidationError("source must be a file or a folder")

    def _issue_with_conn(
        self,
        conn: sqlite3.Connection,
        bundle_id: str,
        title: str,
        main_file: str,
        now_ts: float,
        *,
        operation: str,
        first_publish: bool = False,
        embed_allowed: bool = False,
    ) -> IssuedLink:
        key = public_keys.new_key()
        link_id = uuid.uuid4().hex
        active_until = now_ts + self.link_days * 86400
        retention_until = active_until + self.retention_days * 86400
        ciphertext = self.vault.encrypt(key) if self.vault is not None else None
        if first_publish:
            from .embeds import bind
            bind(conn, bundle_id, self.bundles_dir / bundle_id, now_ts, embed_allowed)
            conn.execute(
                "INSERT INTO bundles(id, title, main_file, created_ts) VALUES(?,?,?,?)",
                (bundle_id, title, main_file, now_ts),
            )
        conn.execute(
            "INSERT INTO links(id, bundle_id, key_hash, created_ts, active_until_ts,"
            " retention_until_ts, key_ciphertext) VALUES(?,?,?,?,?,?,?)",
            (
                link_id,
                bundle_id,
                self.hash_key(key),
                now_ts,
                active_until,
                retention_until,
                ciphertext,
            ),
        )
        audit.record(
            conn,
            operation=operation,
            target_type="publication",
            target_id=bundle_id,
            now=_from_ts(now_ts),
        )
        return IssuedLink(
            bundle_id=bundle_id,
            link_id=link_id,
            key=key,
            title=title,
            main_file=main_file,
            active_until=_from_ts(active_until),
            retention_until=_from_ts(retention_until),
        )

    # --- resolve -------------------------------------------------------------

    def resolve(self, key: str, *, now: datetime | None = None) -> Resolved:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT l.*, b.title, b.main_file, b.content_dir FROM links l"
                " JOIN bundles b ON b.id = l.bundle_id WHERE l.key_hash = ?",
                (self.hash_key(key),),
            ).fetchone()
        if row is None:
            return Resolved(state="missing")
        state = self._link_state(row, now_ts)
        return Resolved(
            state=state,
            bundle_id=row["bundle_id"],
            link_id=row["id"],
            title=row["title"],
            main_file=row["main_file"],
            active_until=_from_ts(row["active_until_ts"]),
            retention_until=_from_ts(row["retention_until_ts"]),
            content_dir=row["content_dir"],
        )

    @staticmethod
    def _link_state(row: sqlite3.Row, now_ts: float) -> str:
        if row["revoked_ts"] is not None:
            return "closed"
        if now_ts < row["active_until_ts"]:
            return "active"
        if now_ts < row["retention_until_ts"]:
            return "expired"
        return "closed"

    def safe_path(self, bundle_id: str, rel: str) -> Path | None:
        parts = _norm_rel(rel)
        if parts is None:
            return None
        base = self.bundles_dir / bundle_id
        try:
            base_r = base.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        candidate = base.joinpath(*parts)
        if _is_link(candidate):
            return None
        try:
            cand_r = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if cand_r != base_r and base_r not in cand_r.parents:
            return None
        if not cand_r.is_file():
            return None
        return candidate

    # --- lifecycle -----------------------------------------------------------

    def _revoke_link(self, conn: sqlite3.Connection, identifier: str, now_ts: float) -> int:
        retention_until = now_ts + self.retention_days * 86400
        cur = conn.execute(
            "UPDATE links SET revoked_ts = ?, retention_until_ts = ?,"
            " key_ciphertext = NULL"
            " WHERE id = ? AND revoked_ts IS NULL",
            (now_ts, retention_until, identifier),
        )
        conn.execute("DELETE FROM access_requests WHERE link_id = ?", (identifier,))
        audit.record(
            conn,
            operation="link.revoke",
            target_type="link",
            target_id=identifier,
            result="ok" if cur.rowcount else "repeated",
            reason=None if cur.rowcount else "already_revoked",
            now=_from_ts(now_ts),
        )
        return cur.rowcount

    def revoke(self, identifier: str, *, now: datetime | None = None) -> int:
        now_ts = _to_ts(now)
        retention_until = now_ts + self.retention_days * 86400
        with self._connect() as conn:
            link = conn.execute("SELECT id FROM links WHERE id = ?", (identifier,)).fetchone()
            if link is not None:
                return self._revoke_link(conn, identifier, now_ts)
            bundle = conn.execute("SELECT id FROM bundles WHERE id = ?", (identifier,)).fetchone()
            if bundle is None:
                raise NotFound(identifier)
            link_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM links WHERE bundle_id = ? AND revoked_ts IS NULL", (identifier,)
            )]
            if not link_ids:
                audit.record(
                    conn,
                    operation="publication.revoke",
                    target_type="publication",
                    target_id=identifier,
                    result="repeated",
                    reason="already_revoked",
                    now=now,
                )
                conn.commit()
                return 0
            cur = conn.execute(
                "UPDATE links SET revoked_ts = ?, retention_until_ts = ?,"
                " key_ciphertext = NULL"
                " WHERE bundle_id = ? AND revoked_ts IS NULL",
                (now_ts, retention_until, identifier),
            )
            conn.executemany(
                "DELETE FROM access_requests WHERE link_id = ?",
                [(lid,) for lid in link_ids],
            )
            audit.record(
                conn,
                operation="publication.revoke",
                target_type="publication",
                target_id=identifier,
                now=now,
            )
            conn.commit()
            return cur.rowcount

    def reissue(self, bundle_id: str, *, now: datetime | None = None) -> IssuedLink:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            bundle = conn.execute("SELECT * FROM bundles WHERE id = ?", (bundle_id,)).fetchone()
            if bundle is None:
                raise NotFound(bundle_id)
            return self._issue_with_conn(
                conn,
                bundle["id"],
                bundle["title"],
                bundle["main_file"],
                now_ts,
                operation="publication.reissue",
            )

    def import_key(self, key: str, *, now: datetime | None = None) -> tuple[str, str | None]:
        """Attach an encrypted copy of a known key to its existing link row.

        Only the ciphertext changes: deadlines, state and the hash stay as they
        are. Repeating the same address is idempotent.
        """
        from .link_vault import VaultError

        if self.vault is None:
            raise VaultError("link vault is unavailable")
        ciphertext = self.vault.encrypt(key)
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, revoked_ts, active_until_ts, key_ciphertext FROM links"
                " WHERE key_hash = ?",
                (self.hash_key(key),),
            ).fetchone()
            if row is None:
                conn.rollback()
                return "not_found", None
            if row["revoked_ts"] is not None or row["active_until_ts"] <= now_ts:
                conn.rollback()
                return "not_active", row["id"]
            if row["key_ciphertext"] is not None:
                same = self.vault.decrypt(row["key_ciphertext"]) == key
                conn.rollback()
                if not same:
                    raise VaultError("stored key does not match")
                return "already_present", row["id"]
            conn.execute(
                "UPDATE links SET key_ciphertext = ? WHERE id = ? AND key_ciphertext IS NULL",
                (ciphertext, row["id"]),
            )
            audit.record(
                conn,
                operation="link.import",
                target_type="link",
                target_id=row["id"],
                now=now,
            )
            conn.commit()
        return "imported", row["id"]

    @staticmethod
    def _drop_bundle(conn: sqlite3.Connection, bundle_id: str, now_ts: float) -> None:
        # Previous versions already entered this queue when switched out.
        conn.execute(
            "INSERT OR IGNORE INTO content_cleanup(content_dir, queued_ts)"
            " SELECT COALESCE(content_dir,id), ? FROM bundles WHERE id=?",
            (now_ts, bundle_id),
        )
        for table in ("link_visitors", "link_visits", "daily_visits"):
            conn.execute(
                f"DELETE FROM {table} WHERE link_id IN (SELECT id FROM links WHERE bundle_id=?)",
                (bundle_id,),
            )
        conn.execute("DELETE FROM access_requests WHERE bundle_id=?", (bundle_id,))
        conn.execute("DELETE FROM rate_events WHERE scope='bundle' AND scope_key=?", (bundle_id,))
        conn.execute("DELETE FROM links WHERE bundle_id=?", (bundle_id,))
        conn.execute("DELETE FROM landing_players WHERE bundle_id=?", (bundle_id,))
        conn.execute("DELETE FROM landing_grants WHERE bundle_id=?", (bundle_id,))
        conn.execute("DELETE FROM bundles WHERE id=?", (bundle_id,))

    def purge(self, *, now: datetime | None = None) -> int:
        now_ts = _to_ts(now)
        purged = 0
        with self._connect() as conn:
            # Re-check every link's expiry under one write transaction so a
            # concurrent reissue cannot resurrect a bundle being purged.
            conn.execute("BEGIN IMMEDIATE")
            # Visit counters follow the link's own retention window, even when
            # another link keeps the bundle and its files alive.
            for table in ("link_visitors", "link_visits", "daily_visits"):
                conn.execute(
                    f"DELETE FROM {table} WHERE link_id IN"
                    " (SELECT id FROM links WHERE retention_until_ts <= ?)",
                    (now_ts,),
                )
            rows = conn.execute(
                "SELECT bundle_id FROM links GROUP BY bundle_id"
                " HAVING MAX(retention_until_ts) <= ?",
                (now_ts,),
            ).fetchall()
            for row in rows:
                self._drop_bundle(conn, row["bundle_id"], now_ts)
                purged += 1
            conn.execute(
                "DELETE FROM owner_actions WHERE created_ts < ?"
                " AND NOT EXISTS (SELECT 1 FROM bundles WHERE id=owner_actions.bundle_id)",
                (now_ts - audit.RETENTION_DAYS * 86400,),
            )

            # A link whose form window closed drops its stored nickname and
            # fingerprint even when another link keeps the bundle alive.
            conn.execute(
                "DELETE FROM access_requests WHERE link_id IN"
                " (SELECT id FROM links WHERE retention_until_ts <= ? OR revoked_ts IS NOT NULL)",
                (now_ts,),
            )
            # A key no longer grants access as soon as active_until passes, or
            # when revoked; drop it even if another link keeps the bundle.
            conn.execute(
                "UPDATE links SET key_ciphertext = NULL"
                " WHERE key_ciphertext IS NOT NULL"
                " AND (active_until_ts <= ? OR revoked_ts IS NOT NULL)",
                (now_ts,),
            )
            conn.execute(
                "DELETE FROM rate_events WHERE ts < ?",
                (now_ts - max(self.request_window_seconds * 2, 86400),),
            )
            conn.commit()
        if purged:
            self.cleanup_content_dirs()
        return purged

    # --- content replacement -------------------------------------------------

    def content_dir_for(self, bundle_id: str) -> str:
        """The directory that currently holds this publication's files."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT content_dir FROM bundles WHERE id = ?", (bundle_id,)
            ).fetchone()
        if row is None:
            raise NotFound(bundle_id)
        return row["content_dir"] or bundle_id

    def switch_content(
        self,
        bundle_id: str,
        *,
        content_dir: str,
        main_file: str,
        expected_dir: str,
        now: datetime | None = None,
    ) -> str:
        """Point a publication at new files and queue the previous directory."""
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = self._switch_content_with_conn(
                conn,
                bundle_id,
                content_dir=content_dir,
                main_file=main_file,
                expected_dir=expected_dir,
                now_ts=now_ts,
            )
            conn.commit()
        return previous

    def _switch_content_with_conn(
        self,
        conn: sqlite3.Connection,
        bundle_id: str,
        *,
        content_dir: str,
        main_file: str,
        expected_dir: str,
        now_ts: float,
        embed_allowed: bool = False,
    ) -> str:
        bundle = conn.execute(
            "SELECT id, content_dir FROM bundles WHERE id = ?", (bundle_id,)
        ).fetchone()
        if bundle is None:
            raise NotFound(bundle_id)
        active = conn.execute(
            "SELECT 1 FROM links WHERE bundle_id = ? AND revoked_ts IS NULL"
            " AND active_until_ts > ? LIMIT 1",
            (bundle_id, now_ts),
        ).fetchone()
        if active is None:
            raise NotFound(bundle_id)
        previous = bundle["content_dir"] or bundle["id"]
        if previous != expected_dir:
            raise ContentConflict(bundle_id)
        conn.execute(
            "UPDATE bundles SET content_dir = ?, main_file = ? WHERE id = ?",
            (content_dir, main_file, bundle_id),
        )
        from .embeds import bind
        bind(conn, bundle_id, self.bundles_dir / content_dir, now_ts, embed_allowed)
        if previous != content_dir:
            conn.execute(
                "INSERT OR IGNORE INTO content_cleanup(content_dir, queued_ts) VALUES(?,?)",
                (previous, now_ts),
            )
        return previous

    def cleanup_content_dirs(self) -> int:
        """Delete queued old directories that no publication points at."""
        removed = 0
        with self._connect() as conn:
            names = [
                row["content_dir"]
                for row in conn.execute("SELECT content_dir FROM content_cleanup")
            ]
        for name in names:
            with self._connect() as conn:
                in_use = conn.execute(
                    "SELECT 1 FROM bundles WHERE COALESCE(content_dir, id) = ? LIMIT 1",
                    (name,),
                ).fetchone()
            if in_use is not None:
                continue
            path = self.bundles_dir / name
            try:
                shutil.rmtree(path, ignore_errors=True)
            except OSError:
                continue
            # Only actual absence confirms removal. exists() can hide I/O errors.
            try:
                path.lstat()
            except FileNotFoundError:
                pass
            except OSError:
                continue
            else:
                continue
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM content_cleanup WHERE content_dir = ?", (name,)
                )
                conn.commit()
            removed += 1
        return removed

    # --- visit statistics ----------------------------------------------------

    def record_visit(
        self, link_id: str, visitor_id: str, *, now: datetime | None = None
    ) -> bool:
        """Count one successful entry; False when the link does not grant access.

        Both counters move in one transaction. The per-link fingerprint keeps
        the same browser apart across links, and the short busy timeout keeps a
        contended stats write from delaying the public response.
        """
        now_ts = _to_ts(now)
        with self._connect(timeout=2) as conn:
            conn.execute("BEGIN IMMEDIATE")
            link = conn.execute(
                "SELECT revoked_ts, active_until_ts FROM links WHERE id = ?", (link_id,)
            ).fetchone()
            if (
                link is None
                or link["revoked_ts"] is not None
                or now_ts >= link["active_until_ts"]
            ):
                conn.rollback()
                return False
            fingerprint = self._fingerprint(conn, f"link:{link_id}:{visitor_id}")
            new_visitor = conn.execute(
                "INSERT OR IGNORE INTO link_visitors(link_id, visitor_fingerprint)"
                " VALUES(?,?)",
                (link_id, fingerprint),
            ).rowcount
            conn.execute(
                "INSERT INTO link_visits(link_id, visits, unique_visitors) VALUES(?,1,?)"
                " ON CONFLICT(link_id) DO UPDATE SET visits = visits + 1,"
                " unique_visitors = unique_visitors + excluded.unique_visitors",
                (link_id, 1 if new_visitor else 0),
            )
            conn.execute(
                "INSERT INTO daily_visits(link_id, day, visits) VALUES(?,?,1)"
                " ON CONFLICT(link_id, day) DO UPDATE SET visits=visits+1",
                (link_id, _moscow_day(now_ts)),
            )
            conn.commit()
        return True

    def visit_stats(self, bundle_id: str, *, now: datetime | None = None) -> BundleStats:
        """Per-link counters for one publication, for links still stored."""
        now_ts = _to_ts(now)
        with self._connect() as conn:
            bundle = conn.execute(
                "SELECT id, title FROM bundles WHERE id = ?", (bundle_id,)
            ).fetchone()
            if bundle is None:
                raise NotFound(bundle_id)
            rows = conn.execute(
                "SELECT l.id, l.revoked_ts, l.active_until_ts, l.retention_until_ts,"
                " COALESCE(v.visits, 0) AS visits,"
                " COALESCE(v.unique_visitors, 0) AS unique_visitors"
                " FROM links l LEFT JOIN link_visits v ON v.link_id = l.id"
                " WHERE l.bundle_id = ? AND l.retention_until_ts > ?"
                " ORDER BY l.created_ts, l.id",
                (bundle_id, now_ts),
            ).fetchall()
        return BundleStats(
            bundle_id=bundle["id"],
            title=bundle["title"],
            links=[
                LinkVisits(
                    link_id=row["id"],
                    state=self._link_state(row, now_ts),
                    visits=row["visits"],
                    unique_visitors=row["unique_visitors"],
                )
                for row in rows
            ],
        )

    # --- access requests -----------------------------------------------------

    def request_access(
        self,
        link_id: str,
        username: str,
        *,
        now: datetime | None = None,
        client: str | None = None,
    ) -> AccessResult:
        now_ts = _to_ts(now)
        normalized = username.strip()
        if normalized.startswith("@"):
            normalized = normalized[1:]
        if not USERNAME_RE.match(normalized):
            raise ValidationError("invalid or empty nickname")

        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            link = conn.execute(
                "SELECT l.*, b.title FROM links l JOIN bundles b ON b.id = l.bundle_id"
                " WHERE l.id = ?",
                (link_id,),
            ).fetchone()
            if link is None:
                raise NotFound(link_id)
            if link["revoked_ts"] is not None:
                raise NotInFormWindow(link_id)
            if now_ts < link["active_until_ts"] or now_ts >= link["retention_until_ts"]:
                raise NotInFormWindow(link_id)

            self._check_rate(conn, link["bundle_id"], client, now_ts)

            fingerprint = self._fingerprint(conn, normalized.lower())
            existing = conn.execute(
                "SELECT * FROM access_requests WHERE link_id = ? AND fingerprint = ?",
                (link_id, fingerprint),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    "UPDATE access_requests SET last_seen_ts = ?, count = count + 1 WHERE id = ?",
                    (now_ts, existing["id"]),
                )
                conn.commit()
                return AccessResult(
                    request_id=existing["id"],
                    event_id=existing["event_id"],
                    username_public=normalized,
                    deduped=True,
                )

            request_id = uuid.uuid4().hex
            event_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO access_requests(id, bundle_id, link_id, fingerprint, username,"
                " created_ts, last_seen_ts, count, event_id, status, attempts, next_attempt_ts)"
                " VALUES(?,?,?,?,?,?,?,1,?,'pending',0,?)",
                (
                    request_id,
                    link["bundle_id"],
                    link_id,
                    fingerprint,
                    normalized,
                    now_ts,
                    now_ts,
                    event_id,
                    now_ts,
                ),
            )
            conn.commit()
            return AccessResult(request_id, event_id, normalized, deduped=False)

    def _check_rate(
        self,
        conn: sqlite3.Connection,
        bundle_id: str,
        client: str | None,
        now_ts: float,
    ) -> None:
        window_start = now_ts - self.request_window_seconds
        if client:
            client_key = self._fingerprint(conn, f"ip:{client}")
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM rate_events"
                " WHERE scope='client' AND scope_key=? AND ts >= ?",
                (client_key, window_start),
            ).fetchone()["n"]
            if count >= self.request_limit_per_client:
                raise RateLimited(self.request_window_seconds)
            conn.execute(
                "INSERT INTO rate_events(scope, scope_key, ts) VALUES('client', ?, ?)",
                (client_key, now_ts),
            )
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM rate_events"
            " WHERE scope='bundle' AND scope_key=? AND ts >= ?",
            (bundle_id, window_start),
        ).fetchone()["n"]
        if count >= self.request_limit_per_bundle:
            raise RateLimited(self.request_window_seconds)
        conn.execute(
            "INSERT INTO rate_events(scope, scope_key, ts) VALUES('bundle', ?, ?)",
            (bundle_id, now_ts),
        )

    def pending_notifications(self, *, now: datetime | None = None) -> list[PendingNotification]:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT r.*, b.title FROM access_requests r JOIN bundles b ON b.id = r.bundle_id"
                " WHERE r.status = 'pending' AND r.username IS NOT NULL AND r.next_attempt_ts <= ?"
                " ORDER BY r.next_attempt_ts, r.created_ts",
                (now_ts,),
            ).fetchall()
        return [
            PendingNotification(
                request_id=row["id"],
                event_id=row["event_id"],
                bundle_id=row["bundle_id"],
                link_id=row["link_id"],
                title=row["title"],
                username=row["username"],
                created_at=_from_ts(row["created_ts"]),
                attempts=row["attempts"],
            )
            for row in rows
        ]

    def request_window_open(self, link_id: str, *, now: datetime | None = None) -> bool:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM links WHERE id = ?", (link_id,)).fetchone()
        if row is None:
            return False
        return (
            row["revoked_ts"] is None
            and row["active_until_ts"] <= now_ts < row["retention_until_ts"]
        )

    def mark_sent(self, request_id: str, *, now: datetime | None = None) -> None:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            conn.execute(
                "UPDATE access_requests SET status='sent', username=NULL, sent_ts=?,"
                " attempts=attempts+1 WHERE id=?",
                (now_ts, request_id),
            )
            conn.commit()

    def mark_retry(
        self, request_id: str, *, now: datetime | None = None, next_attempt: datetime | None = None
    ) -> None:
        now_ts = _to_ts(now)
        next_ts = _to_ts(next_attempt) if next_attempt is not None else now_ts + 60
        with self._connect() as conn:
            conn.execute(
                "UPDATE access_requests SET attempts=attempts+1, last_error_ts=?,"
                " next_attempt_ts=? WHERE id=?",
                (now_ts, next_ts, request_id),
            )
            conn.commit()

    def drop_request(self, request_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE access_requests SET status='dropped', username=NULL WHERE id=?",
                (request_id,),
            )
            conn.commit()

    # --- status / metrics ----------------------------------------------------

    def status(self, bundle_id: str, *, now: datetime | None = None) -> BundleStatus:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            bundle = conn.execute("SELECT * FROM bundles WHERE id = ?", (bundle_id,)).fetchone()
            if bundle is None:
                raise NotFound(bundle_id)
            links = conn.execute(
                "SELECT * FROM links WHERE bundle_id = ? ORDER BY created_ts", (bundle_id,)
            ).fetchall()
        return BundleStatus(
            bundle_id=bundle["id"],
            title=bundle["title"],
            main_file=bundle["main_file"],
            created_at=_from_ts(bundle["created_ts"]),
            links=[
                LinkStatus(
                    link_id=row["id"],
                    state=self._link_state(row, now_ts),
                    created_at=_from_ts(row["created_ts"]),
                    active_until=_from_ts(row["active_until_ts"]),
                    retention_until=_from_ts(row["retention_until_ts"]),
                    revoked_at=_from_ts(row["revoked_ts"]),
                )
                for row in links
            ],
        )

    def list_publications(self, *, now: datetime | None = None) -> list[PublicationSummary]:
        """Aggregate stored bundles into one row per bundle, newest first.

        A bundle takes part while at least one of its links still has storage
        time left, so a bundle that only waits for purge is not listed. States,
        the latest access deadline and the link count are computed in one
        statement against a single ``now``.
        """
        now_ts = _to_ts(now)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT"
                "  b.id, b.title, b.main_file, b.created_ts,"
                "  MIN(CASE WHEN l.revoked_ts IS NULL AND l.active_until_ts > ?"
                "      THEN 0 ELSE 1 END) AS any_active,"
                "  MIN(CASE WHEN l.revoked_ts IS NULL AND l.active_until_ts <= ?"
                "      AND l.retention_until_ts > ? THEN 0 ELSE 1 END) AS any_expired,"
                "  MAX(CASE WHEN l.revoked_ts IS NULL AND l.retention_until_ts > ?"
                "      THEN l.active_until_ts END) AS active_until_ts,"
                "  MAX(l.retention_until_ts) AS retention_until_ts,"
                "  COUNT(l.id) AS link_count"
                " FROM bundles b JOIN links l ON l.bundle_id = b.id"
                " GROUP BY b.id"
                " HAVING MAX(l.retention_until_ts) > ?"
                " ORDER BY b.created_ts DESC, b.id",
                (now_ts, now_ts, now_ts, now_ts, now_ts),
            ).fetchall()

        summaries: list[PublicationSummary] = []
        for row in rows:
            if row["any_active"] == 0:
                state = "active"
            elif row["any_expired"] == 0:
                state = "expired"
            else:
                state = "closed"
            summaries.append(
                PublicationSummary(
                    bundle_id=row["id"],
                    title=row["title"],
                    main_file=row["main_file"],
                    created_at=_from_ts(row["created_ts"]),
                    state=state,
                    active_until=_from_ts(row["active_until_ts"]),
                    retention_until=_from_ts(row["retention_until_ts"]),
                    links=row["link_count"],
                )
            )
        return summaries

    def list_active_links(self, *, now: datetime | None = None) -> list[ActiveLink]:
        """Links that still grant access, oldest publication and link first."""
        now_ts = _to_ts(now)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT l.id, l.bundle_id, l.key_hash, l.created_ts, l.active_until_ts,"
                " l.retention_until_ts, l.key_ciphertext, b.title,"
                " COALESCE(v.visits, 0) AS visits,"
                " COALESCE(v.unique_visitors, 0) AS unique_visitors"
                " FROM links l JOIN bundles b ON b.id = l.bundle_id"
                " LEFT JOIN link_visits v ON v.link_id = l.id"
                " WHERE l.revoked_ts IS NULL AND l.active_until_ts > ?"
                " ORDER BY b.created_ts, b.id, l.created_ts, l.id",
                (now_ts,),
            ).fetchall()
        return [
            ActiveLink(
                bundle_id=row["bundle_id"],
                title=row["title"],
                link_id=row["id"],
                key_hash=row["key_hash"],
                created_at=_from_ts(row["created_ts"]),
                active_until=_from_ts(row["active_until_ts"]),
                retention_until=_from_ts(row["retention_until_ts"]),
                key_ciphertext=row["key_ciphertext"],
                visits=row["visits"],
                unique_visitors=row["unique_visitors"],
            )
            for row in rows
        ]

    def beat(self, name: str, *, now: datetime | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO heartbeat(name, beat_ts) VALUES(?, ?)"
                " ON CONFLICT(name) DO UPDATE SET beat_ts=excluded.beat_ts",
                (name, _to_ts(now)),
            )
            conn.commit()

    def heartbeat_age(self, name: str, *, now: datetime | None = None) -> float | None:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            row = conn.execute("SELECT beat_ts FROM heartbeat WHERE name = ?", (name,)).fetchone()
        if row is None:
            return None
        return now_ts - row["beat_ts"]

    def db_ok(self) -> bool:
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except Exception:
            return False

    def queue_stats(self, *, now: datetime | None = None) -> dict:
        now_ts = _to_ts(now)
        with self._connect() as conn:
            stuck = conn.execute(
                "SELECT COUNT(*) AS n FROM access_requests"
                " WHERE status='pending' AND next_attempt_ts <= ?",
                (now_ts - 300,),
            ).fetchone()["n"]
            failed = conn.execute(
                "SELECT COUNT(*) AS n FROM access_requests"
                " WHERE last_error_ts IS NOT NULL AND last_error_ts >= ?",
                (now_ts - 86400,),
            ).fetchone()["n"]
        return {"stuck": stuck, "failed_24h": failed}

    def storage_used_bytes(self) -> int:
        total = 0
        for dirpath, _dirnames, filenames in os.walk(self.bundles_dir):
            for name in filenames:
                try:
                    total += (Path(dirpath) / name).stat().st_size
                except OSError:
                    pass
        return total
