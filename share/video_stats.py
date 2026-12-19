"""Daily playback counters and unique coverage across sessions of one link."""

import json
import math
import re
import time
from collections import Counter
from datetime import datetime, timedelta

from .video_store import MSK, require


def day(ts):
    return datetime.fromtimestamp(ts, MSK).date()


def _merge(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    if len(merged) > 1024:
        merged = sorted(
            sorted(merged, key=lambda ab: ab[1] - ab[0], reverse=True)[:1024]
        )
    return merged


def _progress(db, link, visitor, stamp, pos, extra, duration, *, legacy=False):
    old = db.execute(
        "SELECT * FROM video_progress WHERE link_id=? AND visitor=?", (link, visitor)
    ).fetchone()
    intervals = _merge((json.loads(old["intervals"]) if old else []) + extra)
    covered = sum(b - a for a, b in intervals)
    was_done = bool(old and old["completed"])
    done = was_done or covered >= duration * 0.95
    db.execute(
        """INSERT OR REPLACE INTO video_progress VALUES(?,?,?,?,?,?,?)""",
        (link, visitor, stamp, pos, json.dumps(intervals), covered, done),
    )
    return done and not was_done and not legacy


def migrate_progress(db):
    if db.execute("SELECT 1 FROM meta WHERE key='video_progress_v1'").fetchone():
        return
    with db:
        if not db.execute(
            "INSERT OR IGNORE INTO meta(key,value) VALUES('video_progress_v1','1')"
        ).rowcount:
            return
        rows = db.execute("""SELECT s.*,a.duration FROM video_sessions s
            JOIN video_links l USING(link_id) JOIN video_assets a USING(video_id)
            WHERE s.position IS NOT NULL AND a.deleted IS NULL AND l.revoked IS NULL
            ORDER BY s.last""")
        for r in rows:
            _progress(
                db,
                r["link_id"],
                r["visitor"],
                r["last"],
                r["position"],
                json.loads(r["intervals"]),
                r["duration"],
                legacy=True,
            )


def record_event(db, s, event, duration, now):
    seq, pos, playing, buffering = (
        event.get(k) for k in ("seq", "position", "playing", "buffering")
    )
    require(
        type(seq) is int
        and 0 < seq < 2**31
        and type(pos) in (float, int)
        and 0 <= pos <= duration + 1
        and math.isfinite(pos)
    )
    require(type(playing) is bool and type(buffering) is bool)
    if seq <= s["seq"]:
        return
    pos = min(pos, duration)
    elapsed = now - s["last"]
    delta = pos - s["position"] if s["position"] is not None else 0
    intervals = []
    seconds = 0
    if (
        s["playing"]
        and not s["buffering"]
        and 0 < delta <= min(6, elapsed * 2 + 0.35)
        and 0 <= elapsed <= 10
    ):
        intervals.append([s["position"], pos])
        seconds = delta
    completed = _progress(db, s["link_id"], s["visitor"], now, pos, intervals, duration)
    started = s["watched"] < 5 <= s["watched"] + seconds
    db.execute(
        """UPDATE video_sessions SET seq=?,position=?,playing=?,buffering=?,last=?,
     watched=watched+? WHERE session=?""",
        (
            seq,
            pos,
            playing,
            buffering,
            now,
            seconds,
            s["session"],
        ),
    )
    pair = (s["link_id"], day(now).isoformat())
    db.execute("INSERT OR IGNORE INTO video_metrics(link_id,day) VALUES(?,?)", pair)
    qualities = json.loads(
        db.execute(
            "SELECT qualities FROM video_metrics WHERE link_id=? AND day=?", pair
        ).fetchone()[0]
    )
    q = event.get("quality")
    if seconds and isinstance(q, str) and re.fullmatch("[1-9][0-9]{1,3}p?", q):
        label = q.rstrip("p") + "p"
        qualities[label] = qualities.get(label, 0) + seconds
    db.execute(
        """UPDATE video_metrics SET starts=starts+?,completions=completions+?,seconds=seconds+?,
        buffers=buffers+?,qualities=? WHERE link_id=? AND day=?""",
        (
            started,
            completed,
            seconds,
            buffering and not s["buffering"],
            json.dumps(qualities),
            *pair,
        ),
    )


def stats(store, video_id, days, link_id=None, now=None):
    require(
        type(days) is int
        and days in (7, 14, 30)
        and isinstance(video_id, str)
        and (link_id is None or isinstance(link_id, str))
    )
    today = day(time.time() if now is None else now)
    columns = ("entries", "starts", "completions", "seconds", "buffers")
    daily = {
        (today - timedelta(days=i)).isoformat(): dict.fromkeys(columns, 0)
        for i in reversed(range(days))
    }
    qualities = Counter()
    with store._connect() as db:
        params = (video_id, link_id, link_id)
        where = "video_id=? AND (? IS NULL OR link_id=?)"
        require(
            db.execute(
                "SELECT 1 FROM video_sources JOIN video_assets USING(video_id) WHERE deleted IS NULL AND "
                + where,
                params,
            ).fetchone()
        )
        for row in db.execute(
            "SELECT * FROM video_metrics JOIN video_sources USING(link_id) WHERE "
            + where
            + " AND day>=? AND day<=?",
            (*params, min(daily), max(daily)),
        ):
            for col in columns:
                daily[row["day"]][col] += row[col]
            qualities.update(json.loads(row["qualities"]))
        progress = db.execute(
            """SELECT p.covered,p.position,a.duration FROM video_progress p
            JOIN video_sources l USING(link_id) JOIN video_assets a USING(video_id)
            WHERE a.video_id=? AND (? IS NULL OR p.link_id=?) ORDER BY p.last DESC""",
            params,
        ).fetchall()
        depth = [round(100 * r["covered"] / r["duration"], 1) for r in progress]
    return dict(
        progress={
            "count": len(depth),
            "mean": round(sum(depth) / len(depth), 1) if depth else None,
            "recent": [
                {"percent": d, "position": r["position"]}
                for d, r in zip(depth[:5], progress[:5], strict=True)
            ],
        },
        **{c: sum(d[c] for d in daily.values()) for c in columns},
        qualities=dict(qualities),
        daily=[dict(date=date, **d) for date, d in daily.items()],
    )
