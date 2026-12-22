"""Public viewer. No vault or provider credentials in this process."""

import re
import secrets
from pathlib import Path

from flask import abort, render_template, request, send_file
from urllib.parse import urlsplit

from . import embeds, public_keys, social, video_notes
from .owner_auth import VIEW_COOKIE, owner_view
from .store import ValidationError
from .video_stats import day, record_event
from .video_store import JOIN, link_state, require, uid

COOKIE = "__Secure-share-video"
CSP = (
    "default-src 'none'; img-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "frame-src https://kinescope.io; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def register(app, store, now, origin, client_ip, limiter, shared_owner=False, *, public=True):
    @app.get("/video-ui/<name>")
    def player_asset(name):
        if not public or name not in ("player.js", "player.css", "project.css"):
            abort(404)
        return send_file(Path(app.root_path) / "video_ui" / name)

    @app.route("/s/<key>/_embed/<slot>", methods=["GET", "POST"])
    @app.route("/v/<key>/", methods=["GET", "POST"])
    @app.route("/v/<key>.mp4", methods=["GET", "POST"])
    def video(key, slot=None):
        embedded = slot is not None
        if embedded and not embeds.SLOT.fullmatch(slot):
            abort(404)
        if not embedded and (not public or not public_keys.VIDEO_KEY.fullmatch(key)):
            abort(404)
        ts = now().timestamp()
        cookie = request.cookies.get(COOKIE, "")
        if not re.fullmatch("[A-Za-z0-9_-]{43}", cookie):
            cookie = secrets.token_urlsafe(32)
        data = None
        if request.method == "POST":
            if (
                not origin
                or request.headers.get("Origin") != origin.rstrip("/")
                or request.mimetype != "application/json"
            ):
                abort(403)
            if not request.content_length or request.content_length > 2048:
                abort(413)
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                abort(400)
            action = data.get("action")
            bucket = (
                "playback"
                if action == "event"
                else "access"
                if action in ("poll", "open")
                else "changes"
            )
            if limiter.hit(bucket + ":" + client_ip()):
                abort(429)
        with store._connect() as db:
            db.execute("BEGIN IMMEDIATE" if data is not None else "BEGIN")
            if embedded:
                binding = embeds.resolve(db, store.hash_key(key), slot, ts)
                if not binding:
                    abort(404)
                if binding["external"]:
                    if data is not None:
                        abort(405)
                    url = binding["external"]
                    host = urlsplit(url).netloc
                    return app.make_response((render_template("external.html", url=url), 200, {
                        "Cache-Control": "no-store",
                        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                            f"frame-src https://{host}; frame-ancestors 'self'; base-uri 'none'",
                        "Referrer-Policy": "origin",
                        "X-Content-Type-Options": "nosniff",
                    }))
                if not public:
                    abort(404)
                video_id = binding["video_id"]
                page = binding["page_link"]
                source = digest(page + ":" + video_id)
                row = db.execute(
                    f"SELECT *,? AS link_id FROM {JOIN} WHERE video_id=? AND deleted IS NULL AND state='ready'",
                    (source, video_id),
                ).fetchone()
                if row and data and data.get("action") == "open":
                    db.execute("INSERT OR IGNORE INTO landing_views VALUES(?,?,?)", (source, video_id, page))
            else:
                row = db.execute(
                    f"SELECT * FROM {JOIN} JOIN video_links USING(video_id) WHERE hash=?",
                    (store.hash_key(key),),
                ).fetchone()
            if not row:
                abort(404)
            state = "active" if embedded else link_state(row, ts)
            if state == "revoked":
                state = "closed"
            elif state == "active":
                state = "ready"
            elif state == "waiting" and row["state"] in (
                "review",
                "error",
                "cancelled",
            ):
                state = "error"
            private = shared_owner and owner_view(
                db, request.cookies.get(VIEW_COOKIE), ts
            )
            changes = {}
            if (not embedded and state == "ready" and data is not None
                    and action in ("open", "poll") and "notes_revision" in data):
                changes = video_notes.changes(db, row["video_id"], data["notes_revision"])
            if changes.get("notes"):
                changes.update(duration=row["duration"], created=row["created"])
            if data is None:
                title = row["title"] if state in ("waiting", "ready") else "Видео"
                tags = ""
                notes = None
                if not embedded and state in ("waiting", "ready"):
                    notes = video_notes.preview(db, row["video_id"]) if state == "ready" else None
                    image = social.image_path("v", row["link_id"], row["hash"], store, row["video_id"],
                                              notes["revision"] if notes else "")
                    tags = social.metadata(origin, social.video(row, notes), image)
                    if social.crawler():
                        return social.document(notes["title"] if notes else title, tags)
                response = app.make_response(
                    render_template("video.html", title=title, state=state, social_tags=tags, embedded=embedded, notes=notes)
                )
                response.vary.add("User-Agent")
            elif private and state == "ready":
                if action in ("open", "poll"):
                    response = app.json.response(
                        {"state": "ready", "owner": True, "embed_id": row["embed_id"],
                         **changes}
                    )
                elif action == "event":
                    response = app.json.response({"ok": True})
                else:
                    abort(403)
            else:
                visitor = store._fingerprint(db, "video:" + cookie)
                try:
                    result = dispatch(
                        db,
                        row,
                        visitor,
                        state,
                        data,
                        ts,
                        store._fingerprint(db, client_ip()),
                    )
                except (ValidationError, ValueError, RecursionError):
                    abort(403)
                if changes and result.get("state") == "ready":
                    result.update(changes)
                response = app.json.response(result)
        if not private and state == "ready" and request.cookies.get(COOKIE) != cookie:
            response.set_cookie(
                COOKIE,
                cookie,
                max_age=365 * 86400,
                secure=True,
                httponly=True,
                samesite="Lax",
                path="/s/" if embedded else "/v/",
            )
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'") if embedded else CSP,
                "X-Robots-Tag": "noindex",
            }
        )
        return response


def dispatch(db, row, visitor, state, data, ts, client):
    action = data.get("action")
    video, link = row["video_id"], row["link_id"]
    if action == "renew":
        contact = data.get("contact")
        require(
            state == "expired"
            and isinstance(contact, str)
            and 0 < len(contact.strip()) <= 100
            and contact.isprintable()
        )
        counts = db.execute(
            "SELECT count(*) FILTER(WHERE client=?),count(*) FILTER(WHERE video_id=?) FROM video_requests WHERE created>?",
            (client, video, ts - 600),
        ).fetchone()
        require(counts[0] < 5 and counts[1] < 20)
        db.execute(
            "INSERT INTO video_requests(id,video_id,link_id,contact,created,client) VALUES(?,?,?,?,?,?)",
            (uid(), video, link, contact.strip(), ts, client),
        )
        return {"ok": True}
    if state != "ready":
        require(action in ("open", "poll"))
        return {"state": state}
    session = data.get("session")
    if action == "open":
        session = secrets.token_urlsafe(32)
        db.execute(
            "INSERT INTO video_sessions(session,link_id,visitor,created,last) VALUES(?,?,?,?,?)",
            (digest(session), link, visitor, ts, ts),
        )
        db.execute(
            "INSERT INTO video_metrics(link_id,day,entries) VALUES(?,?,1) ON CONFLICT(link_id,day) DO UPDATE SET entries=entries+1",
            (link, day(ts).isoformat()),
        )
    else:
        require(isinstance(session, str))
        s = db.execute(
            "SELECT * FROM video_sessions WHERE session=? AND link_id=? AND visitor=? AND created>?",
            (digest(session), link, visitor, ts - 86400),
        ).fetchone()
        require(s)
        if action == "event":
            record_event(db, s, data, row["duration"], ts)
            return {"ok": True}
        if action == "heart":
            require(type(data.get("liked")) is bool)
            if data["liked"]:
                db.execute(
                    "INSERT OR IGNORE INTO video_hearts VALUES(?,?)", (video, visitor)
                )
            else:
                db.execute(
                    "DELETE FROM video_hearts WHERE video_id=? AND visitor=?",
                    (video, visitor),
                )
        else:
            require(action == "poll")
    count, liked = db.execute(
        "SELECT count(*),max(visitor=?) FROM video_hearts WHERE video_id=?",
        (visitor, video),
    ).fetchone()
    result = {"hearts": count, "liked": bool(liked)}
    if action != "heart":
        result.update(
            state=state,
            session=session,
            duration=row["duration"],
            embed_id=row["embed_id"],
        )
    return result


def digest(value):
    from hashlib import sha256

    return sha256(value.encode()).hexdigest()
