"""Staged uploads: receive a tar.gz, publish it later by ``upload_id``.

An upload lives on the shared volume and in SQLite. Quota is reserved before a
single body byte is read, so parallel unfinished requests cannot overshoot.
``publish`` claims the upload atomically, extracts and stages the files outside
the SQLite lock, then verifies the claim against a fresh clock and commits the
rename, bundle row and link in one short transaction. Each attempt owns its
staging paths, so a stale attempt can only clean its own artifacts.

The reservation is released only when the archive is actually gone. A failed
unlink keeps the row, so the worker retries and the quota stays honest. The
worker removes archives, staging and orphan bundle directories before deleting
their service row, and a late upload can no longer return an id the worker has
already reclaimed.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import stat
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterable, Callable

import anyio

from . import audit
from .store import (
    ContentConflict,
    IssuedLink,
    NotFound,
    ShareError,
    Store,
    ValidationError,
    _to_ts,
)
from .upload import DEFAULT_MAX_UPLOAD_BYTES, extract_archive, inspect_archive

UTC = timezone.utc

DEFAULT_TTL_SECONDS = 3600
DEFAULT_CLAIM_SECONDS = 300
DEFAULT_QUOTA_PER_TOKEN_COUNT = 2
DEFAULT_QUOTA_PER_TOKEN_BYTES = 120 * 1024 * 1024
DEFAULT_QUOTA_SERVICE_COUNT = 16
DEFAULT_QUOTA_SERVICE_BYTES = 960 * 1024 * 1024

_STAGING_NAME = re.compile(r"^(?:extract|validate|upload)-([0-9a-f]{32})(?:-[0-9a-f]+)?$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_uploads (
    id                  TEXT PRIMARY KEY,
    token_id            TEXT NOT NULL,
    state               TEXT NOT NULL,
    size_bytes          INTEGER NOT NULL,
    archive_path        TEXT NOT NULL,
    bundle_id           TEXT NOT NULL,
    created_ts          REAL NOT NULL,
    expires_ts          REAL NOT NULL,
    claim_owner         TEXT,
    claimed_until_ts    REAL,
    published_bundle_id TEXT,
    published_ts        REAL,
    archive_removed_ts  REAL,
    update_target_id    TEXT,
    update_main_file    TEXT
);
CREATE INDEX IF NOT EXISTS mcp_uploads_by_token ON mcp_uploads(token_id, state);
CREATE INDEX IF NOT EXISTS mcp_uploads_by_bundle ON mcp_uploads(bundle_id);
"""


class UploadError(ShareError):
    """A staged upload could not be received or published."""

    code = "upload_error"


class UploadNotFound(UploadError):
    code = "upload_not_found"


class UploadInProgress(UploadError):
    code = "upload_in_progress"


class UploadQuotaExceeded(UploadError):
    code = "upload_quota_exceeded"


class UploadTooLarge(UploadError):
    code = "upload_too_large"


class InvalidArchive(UploadError):
    code = "invalid_archive"


class AlreadyPublished(UploadError):
    code = "already_published"

    def __init__(self, bundle_id: str) -> None:
        super().__init__("upload is already published")
        self.bundle_id = bundle_id


class UpdateConflict(UploadError):
    code = "update_conflict"


class UpdateTargetNotFound(UploadError):
    code = "not_found"


@dataclass(frozen=True)
class UpdateResult:
    bundle_id: str
    main_file: str
    # A repeat returns the saved result; equality stays about the result itself.
    repeated: bool = field(default=False, compare=False)


def _remove(path: Path) -> bool:
    """Remove a file or a directory tree; True when nothing is left behind."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if stat.S_ISDIR(mode):
            shutil.rmtree(path)
        else:
            path.unlink()
        return True
    except OSError:
        return False


class Uploads:
    def __init__(
        self,
        store: Store,
        *,
        uploads_dir: str | Path | None = None,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        claim_seconds: int = DEFAULT_CLAIM_SECONDS,
        quota_per_token_count: int = DEFAULT_QUOTA_PER_TOKEN_COUNT,
        quota_per_token_bytes: int = DEFAULT_QUOTA_PER_TOKEN_BYTES,
        quota_service_count: int = DEFAULT_QUOTA_SERVICE_COUNT,
        quota_service_bytes: int = DEFAULT_QUOTA_SERVICE_BYTES,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.uploads_dir = Path(uploads_dir or store.storage_dir / ".uploads")
        self.staging_dir = self.uploads_dir / "staging"
        self.max_upload_bytes = max_upload_bytes
        self.ttl_seconds = ttl_seconds
        self.claim_seconds = claim_seconds
        self.quota_per_token_count = quota_per_token_count
        self.quota_per_token_bytes = quota_per_token_bytes
        self.quota_service_count = quota_service_count
        self.quota_service_bytes = quota_service_bytes
        self.now_fn = now_fn or (lambda: datetime.now(UTC))

        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._migrate(conn)
            conn.commit()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(mcp_uploads)")}
        if "archive_removed_ts" not in columns:
            conn.execute("ALTER TABLE mcp_uploads ADD COLUMN archive_removed_ts REAL")
        if "update_target_id" not in columns:
            conn.execute("ALTER TABLE mcp_uploads ADD COLUMN update_target_id TEXT")
        if "update_main_file" not in columns:
            conn.execute("ALTER TABLE mcp_uploads ADD COLUMN update_main_file TEXT")

    # --- infrastructure ------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.store.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def now_ts(self, now: datetime | None = None) -> float:
        return _to_ts(now if now is not None else self.now_fn())

    def _archive_path(self, upload_id: str) -> Path:
        return self.uploads_dir / f"{upload_id}.tar.gz"

    def _row(self, upload_id: str) -> sqlite3.Row | None:
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM mcp_uploads WHERE id = ?", (upload_id,)
            ).fetchone()

    def bundle_id_for(self, upload_id: str) -> str:
        row = self._row(upload_id)
        if row is None:
            raise UploadNotFound(upload_id)
        return row["bundle_id"]

    # --- receiving -----------------------------------------------------------

    def usage(self, token_id: str, *, now: datetime | None = None) -> tuple[int, int]:
        """Count reserved uploads and bytes for a token.

        A row holds its reservation until its archive is actually deleted, so a
        failed unlink keeps counting and the worker can still reclaim it.
        """
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS total"
                " FROM mcp_uploads WHERE (token_id = ? OR token_id GLOB ?)"
                " AND archive_removed_ts IS NULL",
                (token_id.split(":")[0], token_id.split(":")[0] + ":owner:*"),
            ).fetchone()
        return row["n"], row["total"]

    def _reserve(self, token_id: str, now_ts: float) -> str:
        upload_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            token = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS total"
                " FROM mcp_uploads WHERE (token_id = ? OR token_id GLOB ?)"
                " AND archive_removed_ts IS NULL",
                (token_id.split(":")[0], token_id.split(":")[0] + ":owner:*"),
            ).fetchone()
            service = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(size_bytes), 0) AS total"
                " FROM mcp_uploads WHERE archive_removed_ts IS NULL",
            ).fetchone()
            reserve = self.max_upload_bytes
            if (
                token["n"] + 1 > self.quota_per_token_count
                or token["total"] + reserve > self.quota_per_token_bytes
                or service["n"] + 1 > self.quota_service_count
                or service["total"] + reserve > self.quota_service_bytes
            ):
                raise UploadQuotaExceeded("upload quota is exhausted")

            conn.execute(
                "INSERT INTO mcp_uploads(id, token_id, state, size_bytes, archive_path,"
                " bundle_id, created_ts, expires_ts) VALUES(?,?,?,?,?,?,?,?)",
                (
                    upload_id,
                    token_id,
                    "receiving",
                    reserve,
                    str(self._archive_path(upload_id)),
                    uuid.uuid4().hex,
                    now_ts,
                    now_ts + self.ttl_seconds,
                ),
            )
            conn.commit()
        return upload_id

    def discard_private(self, upload_id: str, owner: str) -> None:
        """Release a failed dashboard attempt, never a live claim or committed update."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if ":owner:" not in owner:
                return
            row = conn.execute(
                "SELECT id FROM mcp_uploads WHERE id=? AND token_id=? AND state='uploaded'"
                " AND published_bundle_id IS NULL", (upload_id, owner)
            ).fetchone()
            if row and _remove(self._archive_path(upload_id)):
                conn.execute("DELETE FROM mcp_uploads WHERE id=?", (upload_id,))

    def _drop_receiving(self, upload_id: str) -> None:
        """Drop a failed receive without touching any other attempt."""
        if not _remove(self._archive_path(upload_id)):
            return  # Keep the quota and let the worker retry after expiry.
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM mcp_uploads WHERE id = ? AND state = 'receiving'",
                (upload_id,),
            )
            conn.commit()

    def _validate_archive(self, upload_id: str) -> None:
        path = self._archive_path(upload_id)
        try:
            try:
                archive = open(path, "rb")
            except FileNotFoundError as exc:
                # The worker may reclaim the archive while the body is arriving.
                raise UploadNotFound(upload_id) from exc
            with archive as archived:
                inspect_archive(
                    archived,
                    max_files=self.store.max_files,
                    max_bytes=self.store.max_total_bytes,
                )
        except ValidationError as exc:
            raise InvalidArchive(str(exc)) from exc

    async def receive(
        self,
        token_id: str,
        chunks: AsyncIterable[bytes],
        *,
        now: datetime | None = None,
    ) -> str:
        started = self.now_ts(now)
        upload_id = await anyio.to_thread.run_sync(self._reserve, token_id, started)
        path = self._archive_path(upload_id)
        written = 0
        try:
            async with await anyio.open_file(path, "wb") as out:
                async for block in chunks:
                    if not block:
                        continue
                    written += len(block)
                    if written > self.max_upload_bytes:
                        raise UploadTooLarge("upload body is too large")
                    await out.write(block)
            if written == 0:
                raise InvalidArchive("upload body is empty")
            await anyio.to_thread.run_sync(self._finish_receive, upload_id, written, now)
        except BaseException:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(self._drop_receiving, upload_id)
            raise
        return upload_id

    def _finish_receive(self, upload_id: str, written: int, now: datetime | None) -> None:
        self._validate_archive(upload_id)
        with self._connect() as conn:
            # The worker may have reclaimed this upload while the body was
            # still arriving; only a live receiving row may become usable.
            cur = conn.execute(
                "UPDATE mcp_uploads SET state='uploaded', size_bytes=?"
                " WHERE id=? AND state='receiving' AND expires_ts > ?"
                " AND archive_removed_ts IS NULL",
                (written, upload_id, self.now_ts()),
            )
            if cur.rowcount == 1:
                audit.record(
                    conn,
                    operation="upload.receive",
                    target_type="upload",
                    target_id=upload_id,
                    now=now,
                )
            conn.commit()
        if cur.rowcount != 1:
            raise UploadNotFound(upload_id)

    def _claim(self, upload_id: str, token_id: str, now_ts: float) -> str:
        owner = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM mcp_uploads WHERE id = ?", (upload_id,)
            ).fetchone()
            if row is None or row["token_id"] != token_id or row["expires_ts"] <= now_ts:
                raise UploadNotFound(upload_id)
            if row["published_bundle_id"]:
                raise AlreadyPublished(row["published_bundle_id"])
            if (
                row["state"] == "publishing"
                and row["claimed_until_ts"] is not None
                and row["claimed_until_ts"] > now_ts
            ):
                raise UploadInProgress(upload_id)
            cur = conn.execute(
                "UPDATE mcp_uploads SET state='publishing', claim_owner=?, claimed_until_ts=?"
                " WHERE id=? AND published_bundle_id IS NULL"
                " AND (state='uploaded' OR (state='publishing' AND claimed_until_ts <= ?))",
                (owner, now_ts + self.claim_seconds, upload_id, now_ts),
            )
            if cur.rowcount != 1:
                raise UploadInProgress(upload_id)
            conn.commit()
        return owner

    def claim(self, upload_id: str, *, now: datetime | None = None) -> str | None:
        """Claim an upload for an external publisher; ``None`` when not claimable."""
        try:
            row = self._row(upload_id)
        except sqlite3.Error:
            return None
        if row is None:
            return None
        try:
            return self._claim(upload_id, row["token_id"], self.now_ts(now))
        except UploadError:
            return None

    def release(self, upload_id: str, *, state: str = "uploaded") -> None:
        """Release any claim; only used for explicit maintenance, not rollback."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE mcp_uploads SET state=?, claim_owner=NULL, claimed_until_ts=NULL"
                " WHERE id=? AND published_bundle_id IS NULL",
                (state, upload_id),
            )
            conn.commit()

    def _release_own(self, upload_id: str, owner: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE mcp_uploads SET state='uploaded', claim_owner=NULL,"
                " claimed_until_ts=NULL WHERE id=? AND claim_owner=?"
                " AND published_bundle_id IS NULL",
                (upload_id, owner),
            )
            conn.commit()

    @staticmethod
    def _protected(conn, upload_id: str, name: str) -> bool:
        # A replacement has a new directory but keeps the original bundle ID.
        # Its upload receipt may already have expired when a late rollback runs.
        return conn.execute(
            "SELECT 1 FROM mcp_uploads WHERE id=? AND published_bundle_id IS NOT NULL"
            " UNION ALL SELECT 1 FROM bundles WHERE id=? OR content_dir=? LIMIT 1",
            (upload_id, name, name),
        ).fetchone() is not None

    def _cleanup_failed_move(self, upload_id: str, final: Path) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not self._protected(conn, upload_id, final.name):
                _remove(final)

    def _mark_archive_removed(self, upload_id: str, now_ts: float) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE mcp_uploads SET archive_removed_ts=? WHERE id=?",
                (now_ts, upload_id),
            )
            conn.commit()

    def _prepare(self, upload_id: str, extract_dir: Path, staging: Path) -> str:
        """Extract and stage one upload into private, attempt-owned staging."""
        try:
            with open(self._archive_path(upload_id), "rb") as archived:
                source = extract_archive(
                    archived,
                    extract_dir,
                    max_files=self.store.max_files,
                    max_bytes=self.store.max_total_bytes,
                )
            return self.store._stage(source, staging)
        except ValidationError as exc:
            raise InvalidArchive(str(exc)) from exc

    def publish(
        self,
        token_id: str,
        upload_id: str,
        title: str,
        *,
        now: datetime | None = None,
        embed_allowed: bool = False,
        validate: Callable[[Path], None] | None = None,
        owner_request: str | None = None,
    ) -> IssuedLink:
        if not title or not title.strip():
            raise ValidationError("title is required")
        owner = self._claim(upload_id, token_id, self.now_ts(now))
        bundle_id = self.bundle_id_for(upload_id)

        final = self.store.bundles_dir / bundle_id
        extract_dir = self.staging_dir / f"extract-{upload_id}-{owner}"
        staging = self.store.staging_dir / f"upload-{upload_id}-{owner}"
        moved = False
        committed = False
        try:
            main_file = self._prepare(upload_id, extract_dir, staging)
            if validate is not None:
                validate(staging)

            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current = self.now_ts()
                row = conn.execute(
                    "SELECT * FROM mcp_uploads WHERE id = ?", (upload_id,)
                ).fetchone()
                if (
                    row is None
                    or row["token_id"] != token_id
                    or row["expires_ts"] <= current
                ):
                    raise UploadNotFound(upload_id)
                if row["published_bundle_id"]:
                    raise AlreadyPublished(row["published_bundle_id"])
                if (
                    row["state"] != "publishing"
                    or row["claim_owner"] != owner
                    or row["claimed_until_ts"] is None
                    or row["claimed_until_ts"] <= current
                ):
                    raise UploadInProgress(upload_id)
                if owner_request:
                    try:
                        conn.execute(
                            "INSERT INTO owner_actions(request_hash,action,bundle_id,created_ts)"
                            " VALUES(?, 'publish', ?, ?)", (owner_request, bundle_id, current)
                        )
                    except sqlite3.IntegrityError as exc:
                        raise UpdateConflict("duplicate publish request") from exc
                # A crashed attempt can leave an unregistered directory under
                # this bundle id; it belongs to no committed bundle, so replace
                # it under the same claim check.
                if not _remove(final):
                    raise UploadInProgress(upload_id)
                # The rename and the commit happen under the same claim check.
                os.replace(staging, final)
                moved = True
                issued = self.store._issue_with_conn(
                    conn,
                    bundle_id,
                    title.strip(),
                    main_file,
                    current,
                    first_publish=True,
                    embed_allowed=embed_allowed,
                    operation="publication.publish",
                )
                conn.execute(
                    "UPDATE mcp_uploads SET state='published', published_bundle_id=?,"
                    " published_ts=?, claim_owner=NULL, claimed_until_ts=NULL WHERE id=?",
                    (bundle_id, current, upload_id),
                )
                conn.commit()
            committed = True
        except BaseException:
            if moved and not committed:
                self._cleanup_failed_move(upload_id, final)
            if not committed:
                try:
                    self._release_own(upload_id, owner)
                except sqlite3.Error:
                    pass
            raise
        finally:
            _remove(extract_dir)
            _remove(staging)

        if _remove(self._archive_path(upload_id)):
            try:
                self._mark_archive_removed(upload_id, self.now_ts())
            except sqlite3.Error:
                # The publication is committed; the worker will clear the row
                # at TTL even if the marker could not be written now.
                pass
        return issued

    def _owned_row(
        self, upload_id: str, token_id: str, now_ts: float
    ) -> sqlite3.Row:
        """The upload row, only when it belongs to this token and is not stale."""
        row = self._row(upload_id)
        if (
            row is None
            or row["token_id"] != token_id
            or row["expires_ts"] <= now_ts
        ):
            raise UploadNotFound(upload_id)
        return row

    def update(
        self,
        token_id: str,
        upload_id: str,
        bundle_id: str,
        *,
        now: datetime | None = None,
        validate: Callable[[Path], None] | None = None,
        owner_request: str | None = None,
        embed_allowed: bool = False,
    ) -> UpdateResult:
        """Point an existing publication at the files in this upload.

        The publication id, links, deadlines and counters are untouched. A
        repeat for the same publication returns the saved result; using one
        upload for anything else is a conflict.
        """
        now_ts = self.now_ts(now)
        row = self._owned_row(upload_id, token_id, now_ts)
        if row["update_target_id"] is not None:
            if row["update_target_id"] == bundle_id and row["update_main_file"]:
                return UpdateResult(bundle_id, row["update_main_file"], repeated=True)
            raise UpdateConflict(upload_id)
        if row["published_bundle_id"]:
            raise UpdateConflict(upload_id)

        try:
            owner = self._claim(upload_id, token_id, now_ts)
        except AlreadyPublished:
            row = self._owned_row(upload_id, token_id, now_ts)
            if (
                row["update_target_id"] == bundle_id
                and row["update_main_file"]
            ):
                return UpdateResult(bundle_id, row["update_main_file"], repeated=True)
            raise UpdateConflict(upload_id) from None

        try:
            expected_dir = self.store.content_dir_for(bundle_id)
        except NotFound as exc:
            self._release_own(upload_id, owner)
            raise UpdateTargetNotFound("publication cannot be updated") from exc

        content_name = self.bundle_id_for(upload_id)
        final = self.store.bundles_dir / content_name
        extract_dir = self.staging_dir / f"extract-{upload_id}-{owner}"
        staging = self.store.staging_dir / f"upload-{upload_id}-{owner}"
        moved = False
        committed = False
        saved: UpdateResult | None = None
        try:
            main_file = self._prepare(upload_id, extract_dir, staging)
            if validate is not None:
                validate(staging)
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                current = self.now_ts()
                row = conn.execute(
                    "SELECT * FROM mcp_uploads WHERE id = ?", (upload_id,)
                ).fetchone()
                if (
                    row is None
                    or row["token_id"] != token_id
                    or row["expires_ts"] <= current
                ):
                    raise UploadNotFound(upload_id)
                if row["published_bundle_id"]:
                    if row["update_target_id"] == bundle_id:
                        saved = UpdateResult(
                            bundle_id, row["update_main_file"], repeated=True
                        )
                        conn.rollback()
                    else:
                        raise UpdateConflict(upload_id)
                else:
                    if (
                        row["state"] != "publishing"
                        or row["claim_owner"] != owner
                        or row["claimed_until_ts"] is None
                        or row["claimed_until_ts"] <= current
                    ):
                        raise UploadInProgress(upload_id)
                    if owner_request:
                        try:
                            conn.execute(
                                "INSERT INTO owner_actions(request_hash,action,bundle_id,created_ts)"
                                " VALUES(?, 'update', ?, ?)",
                                (owner_request, bundle_id, current),
                            )
                        except sqlite3.IntegrityError as exc:
                            raise UpdateConflict("duplicate update request") from exc
                    if not _remove(final):
                        raise UploadInProgress(upload_id)
                    os.replace(staging, final)
                    moved = True
                    try:
                        self.store._switch_content_with_conn(
                            conn,
                            bundle_id,
                            content_dir=content_name,
                            main_file=main_file,
                            expected_dir=expected_dir,
                            embed_allowed=embed_allowed or bool(owner_request),
                            now_ts=current,
                        )
                        audit.record(
                            conn,
                            operation="publication.update",
                            target_type="publication",
                            target_id=bundle_id,
                            now=now,
                        )
                    except NotFound as exc:
                        raise UpdateTargetNotFound("publication cannot be updated") from exc
                    except ContentConflict as exc:
                        raise UpdateConflict(upload_id) from exc
                    conn.execute(
                        "UPDATE mcp_uploads SET state='published', published_bundle_id=?,"
                        " update_target_id=?, update_main_file=?, published_ts=?,"
                        " claim_owner=NULL, claimed_until_ts=NULL WHERE id=?",
                        (bundle_id, bundle_id, main_file, current, upload_id),
                    )
                    conn.commit()
            committed = saved is not None
        except BaseException:
            if moved and not committed:
                self._cleanup_failed_move(upload_id, final)
            if not committed:
                try:
                    self._release_own(upload_id, owner)
                except sqlite3.Error:
                    pass
            raise
        finally:
            _remove(extract_dir)
            _remove(staging)

        if saved is not None:
            return saved

        if _remove(self._archive_path(upload_id)):
            try:
                self._mark_archive_removed(upload_id, self.now_ts())
            except sqlite3.Error:
                pass
        # A committed update can delete the replaced directory right away;
        # the worker retries if this removal fails.
        self.store.cleanup_content_dirs()
        return UpdateResult(bundle_id, main_file)

    # --- cleanup -------------------------------------------------------------

    def _owned_staging(self, upload_id: str) -> list[Path]:
        candidates = [
            self.staging_dir / f"extract-{upload_id}",
            self.staging_dir / f"validate-{upload_id}",
            self.store.staging_dir / f"upload-{upload_id}",
        ]
        if self.staging_dir.is_dir():
            candidates.extend(self.staging_dir.glob(f"extract-{upload_id}-*"))
            candidates.extend(self.staging_dir.glob(f"validate-{upload_id}-*"))
        if self.store.staging_dir.is_dir():
            candidates.extend(self.store.staging_dir.glob(f"upload-{upload_id}-*"))
        return candidates

    def purge_expired(self, *, now: datetime | None = None) -> dict[str, int]:
        now_ts = self.now_ts(now)
        report = {"uploads": 0, "staging": 0, "bundles": 0}
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM mcp_uploads").fetchall()

        for row in rows:
            upload_id = row["id"]
            active_claim = (
                row["state"] == "publishing"
                and row["claimed_until_ts"] is not None
                and row["claimed_until_ts"] > now_ts
            )
            if active_claim or row["expires_ts"] > now_ts:
                continue

            # Remove every artifact before the row, so a failure leaves the
            # mapping in place and the next run retries.
            if not _remove(self._archive_path(upload_id)):
                continue
            if not all(_remove(path) for path in self._owned_staging(upload_id)):
                continue
            with self._connect() as conn:
                # An update may have committed since the initial cleanup snapshot.
                conn.execute("BEGIN IMMEDIATE")
                orphan = self.store.bundles_dir / row["bundle_id"]
                if not self._protected(conn, upload_id, orphan.name):
                    existed = orphan.exists()
                    if not _remove(orphan):
                        continue
                    report["bundles"] += int(existed)
                conn.execute("DELETE FROM mcp_uploads WHERE id = ?", (upload_id,))
            report["uploads"] += 1

        # Look up each candidate after seeing it. A snapshot taken before the
        # directory walk would miss uploads that started during the sweep.
        for root in (self.staging_dir, self.store.staging_dir):
            if not root.is_dir():
                continue
            for child in root.iterdir():
                if not child.is_dir():
                    continue
                match = _STAGING_NAME.match(child.name)
                if match is None:
                    continue
                if self._row(match.group(1)) is not None:
                    continue
                if _remove(child):
                    report["staging"] += 1
        return report
