"""Approved landing players. Uploaded HTML references only relative _embed/<slot>."""
import re
from urllib.parse import parse_qs, urlsplit

from .store import ValidationError

SCHEMA = """
CREATE TABLE IF NOT EXISTS landing_players(
 bundle_id TEXT NOT NULL, slot TEXT NOT NULL, video_id TEXT, external TEXT,
 PRIMARY KEY(bundle_id,slot));
CREATE TABLE IF NOT EXISTS landing_grants(
 bundle_id TEXT NOT NULL, video_id TEXT NOT NULL, until_ts REAL NOT NULL,
 PRIMARY KEY(bundle_id,video_id));
CREATE TABLE IF NOT EXISTS landing_views(
 link_id TEXT PRIMARY KEY, video_id TEXT NOT NULL, page_link TEXT NOT NULL,
 UNIQUE(video_id,page_link));
CREATE VIEW IF NOT EXISTS video_sources AS
 SELECT link_id, video_id FROM video_links UNION ALL SELECT link_id, video_id FROM landing_views;
"""
SLOT = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")


def external_url(value):
    """Build from IDs only. Never fetch, forward arbitrary query strings or accept HTML."""
    try:
        u = urlsplit(value)
        q = parse_qs(u.query, max_num_fields=24)
    except ValueError:
        raise ValidationError("invalid player URL") from None
    if u.scheme != "https":
        raise ValidationError("HTTPS video URL required")
    host = u.netloc.lower().removeprefix("www.")
    path = u.path.rstrip("/")
    if host in ("youtube.com", "youtube-nocookie.com", "youtu.be"):
        vid = path[1:] if host == "youtu.be" else q.get("v", [""])[0] if path == "/watch" else re.sub(r"^/(embed|shorts|live)/", "", path)
        if re.fullmatch(r"[a-zA-Z0-9_-]{11}", vid):
            return "https://www.youtube-nocookie.com/embed/" + vid
    if host == "rutube.ru":
        match = re.fullmatch(r"/(?:video|play/embed|shorts)/([a-fA-F0-9]{32})", path)
        if match:
            return "https://rutube.ru/play/embed/" + match[1]
    if host == "kinescope.io":
        match = re.fullmatch(r"/(?:embed/)?([a-zA-Z0-9_-]{6,64})", path)
        if match:
            return "https://kinescope.io/embed/" + match[1]
    if host in ("vk.com", "vkvideo.ru"):
        match = re.fullmatch(r"/video(-?\d{1,15})_(\d{1,15})", path)
        if match or path == "/video_ext.php":
            oid, vid = match.groups() if match else (q.get("oid", [""])[0], q.get("id", [""])[0])
            digest = q.get("hash", [""])[0]
            if re.fullmatch(r"-?\d{1,15}", oid) and re.fullmatch(r"\d{1,15}", vid) and re.fullmatch(r"[\w-]{0,128}", digest, re.ASCII):
                return f"https://{host}/video_ext.php?oid={oid}&id={vid}" + ("&hash=" + digest if digest else "")
    raise ValidationError("unsupported player URL")


def bind(db, bundle, directory, now, privileged):
    """Run inside the publication transaction, including replacement and removal."""
    root = directory / "_embed"
    prior = {r[0] for r in db.execute("SELECT video_id FROM landing_players WHERE bundle_id=?", (bundle,))}
    db.execute("DELETE FROM landing_players WHERE bundle_id=?", (bundle,))
    if not root.is_dir():
        return
    slots = list(root.iterdir())
    if len(slots) > 20:
        raise ValidationError("too many embedded players")
    for path in slots:
        if not SLOT.fullmatch(path.name) or not path.is_file() or path.stat().st_size > 2048:
            raise ValidationError("invalid _embed slot")
        try:
            value = path.read_text(encoding="utf-8").strip()
        except UnicodeError:
            raise ValidationError("invalid player source") from None
        video = url = None
        if value.startswith("share:"):
            video = value[6:]
            if not re.fullmatch("[a-f0-9]{32}", video) or not db.execute(
                """SELECT 1 FROM video_assets WHERE video_id=? AND ready IS NOT NULL AND deleted IS NULL
                AND NOT EXISTS(SELECT 1 FROM video_removals WHERE video_id=?)""", (video, video)
            ).fetchone():
                raise ValidationError("video unavailable")
            if not privileged and video not in prior:
                if not db.execute("DELETE FROM landing_grants WHERE bundle_id=? AND video_id=? AND until_ts>?",
                                  (bundle, video, now)).rowcount:
                    raise ValidationError("embedding a library video requires reissue or an owner grant")
            prior.add(video)
        else:
            url = external_url(value)
        db.execute("INSERT INTO landing_players VALUES(?,?,?,?)", (bundle, path.name, video, url))


def resolve(db, digest, slot, ts):
    return db.execute("""SELECT p.*, l.id page_link FROM links l JOIN landing_players p USING(bundle_id)
        WHERE l.key_hash=? AND p.slot=? AND l.revoked_ts IS NULL AND l.active_until_ts>?""",
        (digest, slot, ts)).fetchone()
