"""Cloud videos have independent retention and never enter the file purger."""

import calendar
import hashlib
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone

from . import audit, public_keys
from .store import ValidationError
from .video_provider import ProviderError


class VideoRemovalError(ValidationError):
    pass


MSK = timezone(timedelta(hours=3))
SCHEMA = """
CREATE TABLE IF NOT EXISTS video_assets(
 video_id TEXT PRIMARY KEY, title TEXT NOT NULL, size INTEGER NOT NULL,
 created REAL NOT NULL, provider_id TEXT UNIQUE, ready REAL, duration REAL,
 versions_size INTEGER, embed_id TEXT, deleted REAL);
CREATE TABLE IF NOT EXISTS video_badges(
 video_id TEXT PRIMARY KEY, revision TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS video_notes(
 video_id TEXT PRIMARY KEY, revision TEXT NOT NULL, body TEXT);
CREATE TABLE IF NOT EXISTS video_note_drafts(
 video_id TEXT PRIMARY KEY, revision TEXT NOT NULL, next_part INTEGER NOT NULL,
 body TEXT NOT NULL, updated REAL NOT NULL, device TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS video_removals(
 video_id TEXT PRIMARY KEY, started REAL NOT NULL);
CREATE TABLE IF NOT EXISTS video_uploads(
 job_id TEXT PRIMARY KEY, video_id TEXT UNIQUE NOT NULL, device TEXT NOT NULL,
 request_id TEXT NOT NULL, digest TEXT NOT NULL, source TEXT NOT NULL,
 state TEXT NOT NULL, ticket BLOB, transfer_hash TEXT, next_poll REAL DEFAULT 0, attempts INTEGER DEFAULT 0,
 UNIQUE(device,request_id));
CREATE TABLE IF NOT EXISTS video_links(
 link_id TEXT PRIMARY KEY, video_id TEXT NOT NULL, hash TEXT UNIQUE NOT NULL,
 ciphertext BLOB, expires REAL, revoked REAL, allow_download INTEGER NOT NULL DEFAULT 0 CHECK(allow_download=0));
CREATE INDEX IF NOT EXISTS video_by_asset ON video_links(video_id);
CREATE TABLE IF NOT EXISTS video_requests(
 id TEXT PRIMARY KEY, video_id TEXT, link_id TEXT, contact TEXT, created REAL, client TEXT, seen INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS video_hearts(
 video_id TEXT, visitor TEXT, PRIMARY KEY(video_id,visitor));
CREATE TABLE IF NOT EXISTS video_sessions(
 session TEXT PRIMARY KEY, link_id TEXT, visitor TEXT, created REAL, last REAL,
 seq INTEGER DEFAULT 0, position REAL, playing INTEGER DEFAULT 0, buffering INTEGER DEFAULT 0,
 intervals TEXT DEFAULT '[]', watched REAL DEFAULT 0, completed INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS video_visits ON video_sessions(link_id,created);
CREATE TABLE IF NOT EXISTS video_progress(
 link_id TEXT, visitor TEXT, last REAL, position REAL, intervals TEXT, covered REAL,
 completed INTEGER, PRIMARY KEY(link_id,visitor));
CREATE TABLE IF NOT EXISTS video_metrics(
 link_id TEXT, day TEXT, entries INTEGER DEFAULT 0, starts INTEGER DEFAULT 0,
 completions INTEGER DEFAULT 0, seconds REAL DEFAULT 0, buffers INTEGER DEFAULT 0,
 qualities TEXT DEFAULT '{}', PRIMARY KEY(link_id,day));
"""
JOIN = "video_uploads JOIN video_assets USING(video_id)"


def expiry(ts):
    start = datetime.fromtimestamp(ts, MSK)
    year, month = divmod(start.month + 5, 12)
    year += start.year
    month += 1
    return start.replace(
        year=year, month=month, day=min(start.day, calendar.monthrange(year, month)[1])
    ).timestamp()


def iso(ts):
    return datetime.fromtimestamp(ts, MSK).isoformat() if ts is not None else None


def link_state(row, now):
    if row["revoked"] is not None:
        return "revoked"
    if row["expires"] is None:
        return "waiting"
    return "active" if now < row["expires"] else "expired"


def require(ok):
    if not ok:
        raise ValidationError("invalid video request or state")


def uid():
    return uuid.uuid4().hex


class Videos:
    def __init__(self, store, base_url, provider=None, clock=time.time):
        self.store, self.base, self.provider, self.clock = (
            store,
            base_url.rstrip("/"),
            provider,
            clock,
        )

    def _link(self, db, video, key=None, expires=None):
        key = key or public_keys.new_key()
        require(self.store.vault)
        link = uid()
        try:
            db.execute(
                "INSERT INTO video_links(link_id,video_id,hash,ciphertext,expires) VALUES (?,?,?,?,?)",
                (
                    link,
                    video,
                    self.store.hash_key(key),
                    self.store.vault.encrypt(key),
                    expires,
                ),
            )
        except sqlite3.IntegrityError:
            raise ValidationError("video address unavailable") from None
        return link

    def address(self, row):
        key = self.store.vault.decrypt(row["ciphertext"])
        require(self.store.hash_key(key) == row["hash"])
        return f"{self.base}/v/{key}/"

    def reserve(self, device, source, data):
        title, size, rid, key = (
            data.get(k) for k in ("title", "size", "request_id", "key")
        )
        require(
            source in ("macshot", "web", "mcp")
            and type(size) is int
            and 16 <= size <= 2**30
        )
        require(data.get("mime") == "video/mp4" and not data.get("allow_download"))
        require(
            isinstance(title, str)
            and 0 < len(title.strip()) <= 180
            and title.isprintable()
        )
        require(isinstance(rid, str) and re.fullmatch("[0-9a-fA-F-]{32,36}", rid))
        rid = uuid.UUID(rid).hex
        if source == "macshot":
            require(
                isinstance(key, str)
                and public_keys.MACSHOT_KEY.fullmatch(key)
                and len(set(key)) >= 10
            )
            require(
                isinstance(data.get("sha256"), str)
                and re.fullmatch("[0-9a-f]{64}", data["sha256"])
            )
            require(key not in title)
        else:
            require(key is None)
        digest = hashlib.sha256(
            json.dumps([source, title, size, key, data.get("sha256")]).encode()
        ).hexdigest()
        now = self.clock()
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT * FROM video_uploads WHERE device=? AND request_id=?",
                (device, rid),
            ).fetchone()
            if old:
                require(old["digest"] == digest)
                return self._summary(db, old["job_id"], device)
            count = db.execute(
                "SELECT count(*) FROM video_uploads WHERE device=? AND state IN ('accepted','uploading','processing')",
                (device,),
            ).fetchone()[0]
            require(count < 2)
            video, job = uid(), uid()
            db.execute(
                "INSERT INTO video_assets(video_id,title,size,created) VALUES(?,?,?,?)",
                (video, title.strip(), size, now),
            )
            self._link(db, video, key)
            db.execute(
                "INSERT INTO video_uploads(job_id,video_id,device,request_id,digest,source,state) VALUES(?,?,?,?,?,?,'accepted')",
                (job, video, device, rid, digest, source),
            )
            audit.record(
                db, operation="video.begin", target_type="video", target_id=video
            )
        # No network inside the reservation transaction. A lost init is never retried.
        try:
            info = self.provider.init_upload(job, title.strip(), size)
            ticket = self.store.vault.encrypt(info["upload_url"])
            with self.store._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "UPDATE video_assets SET provider_id=? WHERE video_id=?",
                    (info["provider_id"], video),
                )
                db.execute(
                    "UPDATE video_uploads SET ticket=?,state='uploading' WHERE job_id=? AND state='accepted'",
                    (ticket, job),
                )
        except Exception:  # noqa: BLE001 - never disclose provider errors or credentials
            with self.store._connect() as db:
                db.execute(
                    "UPDATE video_uploads SET state='review' WHERE job_id=? AND state='accepted'",
                    (job,),
                )
        with self.store._connect() as db:
            return self._summary(db, job, device, issued=True)

    def _summary(self, db, job, device, issued=False):
        row = db.execute(
            f"SELECT * FROM {JOIN} JOIN video_links USING(video_id) WHERE job_id=? AND device=? ORDER BY video_links.rowid LIMIT 1",
            (job, device),
        ).fetchone()
        require(row)
        result = {k: row[k] for k in ("job_id", "video_id", "link_id", "state", "size")}
        result["expires_at"] = iso(row["expires"])
        if (
            issued
            and row["state"] == "uploading"
            and row["revoked"] is None
            and row["ciphertext"]
            and self.store.vault
        ):
            result["url"] = self.address(row)
        return result

    def job(self, device, job, action, sha256=None):
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            summary = self._summary(db, job, device)
            state = summary["state"]
            if action == "ticket":
                row = db.execute(
                    f"SELECT ticket,created,source,transfer_hash FROM {JOIN} WHERE job_id=?",
                    (job,),
                ).fetchone()
                require(
                    state == "uploading"
                    and row["ticket"]
                    and self.clock() < row["created"] + 86400
                )
                if row["source"] == "mcp":
                    require(
                        isinstance(sha256, str) and re.fullmatch("[0-9a-f]{64}", sha256)
                    )
                    require(row["transfer_hash"] in (None, sha256))
                    db.execute(
                        "UPDATE video_uploads SET transfer_hash=? WHERE job_id=?",
                        (sha256, job),
                    )
                return {
                    "upload_url": self.store.vault.decrypt(row["ticket"]),
                    "size": summary["size"],
                }
            if action == "finish":
                require(state in ("uploading", "processing", "ready"))
                if state == "uploading":
                    db.execute(
                        "UPDATE video_uploads SET state='processing',ticket=NULL,next_poll=0 WHERE job_id=?",
                        (job,),
                    )
            elif action == "cancel":
                require(
                    state
                    in (
                        "accepted",
                        "uploading",
                        "processing",
                        "review",
                        "error",
                        "cancelled",
                    )
                )
                db.execute(
                    "UPDATE video_uploads SET state='cancelled',ticket=NULL WHERE job_id=?",
                    (job,),
                )
                db.execute(
                    "UPDATE video_links SET revoked=? WHERE video_id=?",
                    (self.clock(), summary["video_id"]),
                )
            else:
                require(action == "status")
                return summary
            audit.record(
                db,
                operation="video." + action,
                target_type="video",
                target_id=summary["video_id"],
            )
            return self._summary(db, job, device)

    def reconcile(self, job):
        info = self.provider.get_status(job)
        now = self.clock()
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT * FROM {JOIN} WHERE job_id=?", (job,)).fetchone()
            if (
                not row
                or row["state"] not in ("uploading", "processing")
                or row["deleted"]
            ):
                return
            state = info["state"]
            require(row["provider_id"] and row["provider_id"] == info["provider_id"])
            if state == "processing":
                return
            require(state in ("ready", "review", "error"))
            if state == "ready":
                require(
                    re.fullmatch("[a-zA-Z0-9_-]{1,128}", info["embed_id"])
                    and info["duration"] > 0
                )
                db.execute(
                    "UPDATE video_assets SET ready=?,duration=?,versions_size=?,embed_id=? WHERE video_id=?",
                    (
                        now,
                        info["duration"],
                        info.get("versions_size"),
                        info["embed_id"],
                        row["video_id"],
                    ),
                )
                db.execute(
                    "UPDATE video_links SET expires=? WHERE video_id=? AND revoked IS NULL AND expires IS NULL",
                    (expiry(now), row["video_id"]),
                )
            db.execute(
                "UPDATE video_uploads SET state=?,ticket=NULL WHERE job_id=?",
                (state, job),
            )
            audit.record(
                db,
                operation="video." + state,
                target_type="video",
                target_id=row["video_id"],
            )

    def tick(self):
        now = self.clock()
        with self.store._connect() as db:
            db.execute("DELETE FROM video_sessions WHERE last<?", (now - 86400,))
            db.execute("DELETE FROM video_badges WHERE video_id IN "
                       "(SELECT video_id FROM video_uploads WHERE state IN ('review','error','cancelled'))")
            db.execute("DELETE FROM video_note_drafts WHERE updated<?", (now-86400,))
            db.execute("DELETE FROM landing_grants WHERE until_ts<=?", (now,))
            db.execute("""DELETE FROM video_progress WHERE link_id IN (
                SELECT v.link_id FROM landing_views v WHERE NOT EXISTS (
                 SELECT 1 FROM links l JOIN landing_players p USING(bundle_id)
                 WHERE l.id=v.page_link AND p.video_id=v.video_id AND l.revoked_ts IS NULL AND l.active_until_ts>?))""", (now,))
            db.execute(
                "DELETE FROM video_progress WHERE link_id IN (SELECT link_id FROM video_links WHERE revoked IS NOT NULL OR expires<=?)",
                (now,),
            )
            db.execute(
                "UPDATE video_uploads SET state='review',ticket=NULL WHERE state IN ('accepted','uploading','processing') AND video_id IN (SELECT video_id FROM video_assets WHERE created<=?)",
                (now - 86400,),
            )
            jobs = db.execute(
                "SELECT job_id FROM video_uploads WHERE state IN ('uploading','processing') AND next_poll<=? ORDER BY next_poll LIMIT 8",
                (now,),
            ).fetchall()
            for row in jobs:
                db.execute(
                    "UPDATE video_uploads SET attempts=attempts+1,next_poll=?+min(600,15*(1<<min(attempts,6))) WHERE job_id=?",
                    (now, row[0]),
                )
        for row in jobs:
            try:
                self.reconcile(row[0])
            except (OSError, ValidationError, self.provider.ProviderError):
                continue

    def badge(self, device, job, data):
        """A MacShot upload can supply a card before the provider finishes encoding."""
        from .video_notes import validate_badge

        title, description = validate_badge(data)
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                f"SELECT * FROM {JOIN} WHERE job_id=? AND device=? AND source='macshot' "
                "AND deleted IS NULL AND state IN ('uploading','processing','ready')",
                (job, device),
            ).fetchone()
            require(row)
            vid = row["video_id"]
            require(db.execute(
                "SELECT 1 FROM video_links WHERE video_id=? AND revoked IS NULL "
                "AND (expires IS NULL OR expires>?)", (vid, self.clock()),
            ).fetchone())
            require(not db.execute("SELECT 1 FROM video_notes WHERE video_id=?", (vid,)).fetchone())
            if db.execute("INSERT OR IGNORE INTO video_badges VALUES(?,?,?,?)",
                          (vid, uid(), title, description)).rowcount:
                audit.record(db, operation="video.badge", target_type="video", target_id=vid)
            return {"saved": True}

    def annotate(self, device, job, data, *, update=False):
        from .video_notes import save

        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT * FROM {JOIN} WHERE job_id=?", (job,)).fetchone()
            require(row and row["deleted"] is None and (update or row["device"] == device)
                    and row["state"] == "ready")
            now = self.clock()
            require(db.execute(
                "SELECT 1 FROM video_links WHERE video_id=? AND revoked IS NULL AND expires>?",
                (row["video_id"], now),
            ).fetchone())
            return save(db, row, device, data, now)

    def remove_notes(self, video, revision):
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            require(isinstance(revision, str) and db.execute(
                "UPDATE video_notes SET body=NULL,revision=? WHERE video_id=? AND revision=? AND body IS NOT NULL",
                (uid(), video, revision),
            ).rowcount == 1)
            db.execute("DELETE FROM video_note_drafts WHERE video_id=?", (video,))
            audit.record(db, operation="video.notes.remove", target_type="video", target_id=video)
            return {"ok": True}

    def _remove_cloud(self, target, now):
        # Reserve the publication without holding a site-wide write lock over HTTP.
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                f"SELECT * FROM {JOIN} WHERE video_id=? AND deleted IS NULL",
                (target,),
            ).fetchone()
            require(row and row["state"] == "ready" and row["provider_id"])
            require(
                db.execute(
                    """INSERT INTO video_removals VALUES (?,?) ON CONFLICT(video_id)
                   DO UPDATE SET started=excluded.started WHERE started < ?""",
                    (target, now, now - 60),
                ).rowcount
            )
        try:
            self.provider.delete_video(row["job_id"], row["provider_id"])
        except ProviderError:
            with self.store._connect() as db:
                db.execute(
                    "DELETE FROM video_removals WHERE video_id=? AND started=?",
                    (target, now),
                )
            raise VideoRemovalError() from None

    def manage(self, action, target, confirm=False, *, keep_kinescope=False):
        now = self.clock()
        cloud = action == "delete" and not keep_kinescope
        if action == "delete":
            require(confirm is True and type(keep_kinescope) is bool)
            if cloud:
                self._remove_cloud(target, now)
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = {"ok": True}
            if action == "revoke":
                require(
                    db.execute(
                        "UPDATE video_links SET revoked=coalesce(revoked,?) WHERE link_id=?",
                        (now, target),
                    ).rowcount
                )
                db.execute("DELETE FROM video_progress WHERE link_id=?", (target,))
            elif action == "dismiss":
                require(
                    db.execute(
                        "UPDATE video_requests SET seen=1,contact='' WHERE id=?",
                        (target,),
                    ).rowcount
                )
            else:
                row = db.execute(
                    f"SELECT * FROM {JOIN} WHERE video_id=? AND deleted IS NULL",
                    (target,),
                ).fetchone()
                require(row)
                if cloud:
                    require(
                        db.execute(
                            "DELETE FROM video_removals WHERE video_id=? AND started=?",
                            (target, now),
                        ).rowcount
                    )
                    db.execute(
                        "UPDATE video_assets SET provider_id=NULL WHERE video_id=?",
                        (target,),
                    )
                else:
                    require(
                        not db.execute(
                            "SELECT 1 FROM video_removals WHERE video_id=?", (target,)
                        ).fetchone()
                    )
                if action == "reissue":
                    require(row["state"] == "ready")
                    link = self._link(db, target, expires=expiry(now))
                    result.update(
                        link_id=link,
                        url=self.address(
                            db.execute(
                                "SELECT * FROM video_links WHERE link_id=?", (link,)
                            ).fetchone()
                        ),
                        expires_at=iso(expiry(now)),
                    )
                else:
                    require(action == "delete" and confirm is True)
                    db.execute(
                        "UPDATE video_assets SET deleted=? WHERE video_id=?",
                        (now, target),
                    )
                    db.execute(
                        "UPDATE video_links SET revoked=coalesce(revoked,?),ciphertext=NULL WHERE video_id=?",
                        (now, target),
                    )
                    db.execute(
                        "UPDATE video_uploads SET state='cancelled',ticket=NULL WHERE video_id=?",
                        (target,),
                    )
                    db.execute("DELETE FROM video_badges WHERE video_id=?", (target,))
                    db.execute("DELETE FROM video_notes WHERE video_id=?", (target,))
                    db.execute("DELETE FROM video_note_drafts WHERE video_id=?", (target,))
                    db.execute("DELETE FROM landing_players WHERE video_id=?", (target,))
                    db.execute("DELETE FROM landing_grants WHERE video_id=?", (target,))
                    db.execute("DELETE FROM video_requests WHERE video_id=?", (target,))
                    db.execute("DELETE FROM video_hearts WHERE video_id=?", (target,))
                    for table in ("video_progress", "video_sessions", "video_metrics"):
                        db.execute(
                            f"DELETE FROM {table} WHERE link_id IN (SELECT link_id FROM video_sources WHERE video_id=?)",
                            (target,),
                        )
                    db.execute(
                        "UPDATE video_assets SET title='', embed_id=NULL WHERE video_id=?",
                        (target,),
                    )
            audit.record(
                db,
                operation="video." + action,
                target_type="video_link" if action == "revoke" else "video",
                target_id=target,
            )
            return result

    def owner_player(self, target):
        with self.store._connect() as db:
            row = db.execute(
                f"""SELECT embed_id FROM {JOIN} WHERE video_id=? AND deleted IS NULL
                    AND state='ready' AND ready IS NOT NULL""",
                (target,),
            ).fetchone()
            require(row and re.fullmatch("[a-zA-Z0-9_-]{1,128}", row["embed_id"] or ""))
            return {"embed_id": row["embed_id"]}

    def catalog(self, addresses=False, owner=False, target=None):
        now = self.clock()
        videos = []
        with self.store._connect() as db:
            db.execute("BEGIN")
            where = " WHERE deleted IS NULL" + (
                " AND video_id=?" if target is not None else ""
            )
            params = (target,) if target is not None else ()
            links = {}
            for link in db.execute(
                "SELECT l.* FROM video_links l JOIN video_assets USING(video_id)"
                + where
                + " ORDER BY l.rowid DESC",
                params,
            ):
                links.setdefault(link["video_id"], []).append(link)
            requests = {}
            placements = {}
            if owner:
                for r in db.execute("""SELECT DISTINCT p.video_id,b.title,b.id FROM landing_players p
                        JOIN bundles b ON b.id=p.bundle_id WHERE p.video_id IS NOT NULL"""):
                    placements.setdefault(r["video_id"], []).append(r["title"])
                for r in db.execute("SELECT * FROM video_requests WHERE seen=0"):
                    requests.setdefault(r["video_id"], []).append(
                        {
                            "id": r["id"],
                            "contact": r["contact"],
                            "created_at": iso(r["created"]),
                        }
                    )
            for row in db.execute(
                f"SELECT *, (SELECT count(*) FROM video_hearts h WHERE h.video_id=video_assets.video_id) AS hearts FROM {JOIN}"
                + where
                + " ORDER BY created DESC",
                params,
            ):
                item = {
                    k: row[k]
                    for k in (
                        "job_id",
                        "video_id",
                        "title",
                        "source",
                        "state",
                        "size",
                        "versions_size",
                        "duration",
                    )
                }
                vid = row["video_id"]
                if owner or target:
                    notes = db.execute(
                        "SELECT revision,json_extract(body,'$.title') AS heading,"
                        "json_extract(body,'$.description') AS description FROM video_notes WHERE video_id=?",
                        (vid,),
                    ).fetchone()
                    item["notes_revision"] = notes["revision"] if notes else ""
                    if notes and notes["heading"]:
                        item.update(heading=notes["heading"], description=notes["description"])
                item.update(created_at=iso(row["created"]), links=[])
                item["hearts"] = row["hearts"]
                if owner:
                    item["requests"] = requests.get(vid, [])
                    item["landings"] = placements.get(vid, [])
                for link in links.get(vid, []):
                    status = link_state(link, now)
                    if status == "waiting" and row["state"] in ("review", "error"):
                        status = "unavailable"
                    entry = {
                        "link_id": link["link_id"],
                        "status": status,
                        "expires_at": iso(link["expires"]),
                    }
                    if (
                        addresses
                        and status in ("active", "waiting")
                        and self.store.vault
                    ):
                        entry["url"] = self.address(link)
                    item["links"].append(entry)
                videos.append(item)
            return {
                "videos": videos,
                "usage": self._usage(db) if target is None else {},
            }

    def usage(self):
        with self.store._connect() as db:
            return self._usage(db)

    @staticmethod
    def _usage(db):
        # Include unpublished videos retained in Kinescope.
        totals = db.execute("""SELECT count(*) AS count,coalesce(sum(size),0) AS size,
                coalesce(sum(duration),0) AS duration,
                CASE WHEN count(*)=count(versions_size) THEN coalesce(sum(versions_size),0) END AS versions_size
                FROM video_assets WHERE ready IS NOT NULL AND provider_id IS NOT NULL""").fetchone()
        return dict(totals)
