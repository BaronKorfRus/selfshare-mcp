"""Viewer-visible notes received after publication. No audio or provider calls."""

import json
import re

from . import audit
from .video_store import require


def _text(value, limit):
    require(isinstance(value, str) and not re.search(r"[\ud800-\udfff]", value) and value.strip() and len(value) <= limit
            and value.isprintable()
            and not re.search(r"(?i)https?://|/(?:v|s|request-access)/[\w-]{20,}|bearer\s+\S+", value))


def validate_badge(data):
    title, description = data.get("title"), data.get("description")
    _text(title, 80)
    _text(description, 200)
    return title.strip(), description.strip()


def validate(body, duration):
    try:
        notes = json.loads(body)
    except (ValueError, RecursionError):
        require(False)
    limits = {"title": 80, "topic": 32, "description": 200, "main_point": 260}
    require(isinstance(notes, dict) and set(notes) == {*limits, "summary", "transcript"})
    for key, limit in limits.items():
        _text(notes[key], limit)
    for name in ("summary", "transcript"):
        rows = notes[name]
        brief = name == "summary"
        keys = {"start", "text", "heading"} if brief else {"start", "text"}
        require(isinstance(rows, list) and 1 <= len(rows) <= (5 if brief else 3000))
        last = -1
        for row in rows:
            require(isinstance(row, dict) and set(row) == keys)
            start = row["start"]
            require(type(start) in (int, float) and 0 <= start < duration and start > last)
            last = start
            _text(row["text"], 500 if brief else 2000)
            if brief:
                _text(row["heading"], 100)
    return json.dumps(notes, ensure_ascii=False, separators=(",", ":"))


def save(db, row, device, data, now):
    """Match the current revision even after removal. Never surface partial results."""
    vid = row["video_id"]
    part = data.get("part", 0)
    rev = data.get("revision")
    chunk = data.get("chunk")
    final = data.get("final", True)
    require(type(part) is int and 0 <= part < 160 and type(final) is bool)
    require(isinstance(rev, str) and re.fullmatch("[a-f0-9]{32}", rev))
    require(isinstance(chunk, str) and 0 < len(chunk) <= 3000
            and not re.search(r"[\ud800-\udfff]", chunk))
    current = db.execute("SELECT revision FROM video_notes WHERE video_id=?", (vid,)).fetchone()
    if current and current[0] == rev:
        return {"saved": True, "revision": rev}
    require((current[0] if current else "") == data.get("previous", ""))
    body = chunk
    if part:
        draft = db.execute(
            "SELECT body FROM video_note_drafts WHERE video_id=? AND revision=? "
            "AND next_part=? AND device=? AND updated>?",
            (vid, rev, part, device, now-86400),
        ).fetchone()
        require(draft)
        body = draft[0] + chunk
    require(len(body) <= 300000)
    if not final:
        db.execute("INSERT OR REPLACE INTO video_note_drafts VALUES(?,?,?,?,?,?)",
                   (vid, rev, part+1, body, now, device))
        return {"saved": False, "next_part": part+1}
    clean = validate(body, row["duration"])
    db.execute("INSERT OR REPLACE INTO video_notes VALUES(?,?,?)", (vid, rev, clean))
    db.execute("DELETE FROM video_note_drafts WHERE video_id=?", (vid,))
    db.execute("DELETE FROM video_badges WHERE video_id=?", (vid,))
    audit.record(db, operation="video.notes", target_type="video", target_id=vid)
    return {"saved": True, "revision": rev}


def preview(db, vid):
    return db.execute(
        "SELECT revision,json_extract(body,'$.title') AS title,"
        "json_extract(body,'$.description') AS description FROM video_notes "
        "WHERE video_id=? AND body IS NOT NULL UNION ALL "
        "SELECT revision,title,description FROM video_badges WHERE video_id=? LIMIT 1", (vid, vid),
    ).fetchone()


def changes(db, vid, known):
    row = db.execute("SELECT revision,body FROM video_notes WHERE video_id=? AND revision!=?", (vid, known if isinstance(known, str) else "")).fetchone()
    if not row:
        return {}
    return {"notes_revision": row["revision"], "notes": json.loads(row["body"]) if row["body"] else None}
