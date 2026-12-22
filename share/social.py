"""Messenger previews. Image URLs grant no access to the underlying file."""
import hmac
import logging
import time
import re
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path

from flask import Response, abort, request
from markupsafe import Markup
from PIL import Image, ImageDraw, ImageFont

from .thumbnails import SUPPORTED, cached
from .video_store import JOIN, link_state
from . import video_notes

BOTS = ("telegrambot", "whatsapp", "facebookexternalhit", "facebot", "twitterbot",
        "slackbot", "discordbot", "linkedinbot", "skypeuripreview", "vkshare",
        "vkbot", "viber", "mattermost", "teamsbot", "google-chat")
ABOUT = ("SelfShare MCP", "Шаринг проектов и файлов через MCP",
         "Попросите Codex или Claude Code опубликовать результат на вашем сервере. Коллеги откроют ссылку без доступа к чату.")


def crawler():
    agent = request.headers.get("User-Agent", "").lower()
    return any(bot in agent for bot in BOTS)


def _signature(kind, identifier, digest):
    return hmac.digest(digest.encode(), f"preview:{kind}:{identifier}".encode(), "sha256").hex()[:32]


def image_path(kind, identifier, digest, store, revision, notes_revision=""):
    data = cached(store, kind, revision)
    version = hmac.digest(digest.encode(), (data or revision.encode()) + notes_revision.encode(), "sha256").hex()[:16]
    return f"/preview/{kind}{identifier}{version}{_signature(kind + version, identifier, digest)}.jpg"


def metadata(base, card, path):
    kind, title, description = card
    image = base.rstrip("/") + path
    tags = {"og:type": "website", "og:locale": "ru_RU", "og:site_name": "SelfShare MCP",
            "og:title": title, "og:description": description, "og:image": image,
            "og:image:type": "image/jpeg", "og:image:width": "1200", "og:image:height": "630",
            "og:image:alt": f"{kind} · {title}", "twitter:card": "summary_large_image",
            "twitter:title": title, "twitter:description": description, "twitter:image": image,
            "description": description}
    if path == "/preview/about.jpg":
        tags["og:url"] = base.rstrip("/") + "/about/"
    result = []
    for key, value in tags.items():
        attr = "property" if key.startswith("og:") else "name"
        result.append(f'<meta {attr}="{key}" content="{escape(value)}">')
    return Markup("\n".join(result))


class Description(HTMLParser):
    text = ""

    def handle_starttag(self, tag, attrs):
        if tag == "meta" and not self.text:
            values = dict(attrs)
            if (values.get("name") or values.get("property") or "").lower() in ("description", "og:description"):
                self.text = " ".join((values.get("content") or "").split())[:220]


def publication(title, path):
    ext = path.suffix.lower()
    if ext in (".html", ".htm"):
        parser = Description()
        try:
            with path.open("rb") as src:
                parser.feed(src.read(32768).decode("utf8", "replace"))
        except (ValueError, AssertionError, OSError):
            pass
        return ("Мини-сайт", title, parser.text or "Откройте проект в браузере без регистрации.")
    size = path.stat().st_size
    label = f"{size / 1048576:.1f} МБ" if size >= 1048576 else f"{max(1, round(size / 1024))} КБ"
    suffix = ext[1:].upper()
    kind = suffix if re.fullmatch("[A-Z0-9]{1,8}", suffix) else "Файл"
    return kind, title, f"{kind} · {label} · Открыть файл по ссылке"


def video(row, notes=None):
    seconds = int(row["duration"] or 0)
    detail = f"{seconds // 60}:{seconds % 60:02}" if seconds else "Обрабатывается"
    if notes:
        if not seconds:
            detail = "Смотреть"
        return "Видео", notes["title"], f"Видео · {detail} · {notes['description']}"
    return "Видео", row["title"], f"Видео · {detail} · Смотреть в браузере"


def document(title, tags):
    return Response(f'<!doctype html><html lang="ru"><head><meta charset="utf-8">{tags}'
                    f'<title>{escape(title)}</title></head><body></body></html>',
                    headers={"Cache-Control": "no-store", "Vary": "User-Agent",
                             "Content-Security-Policy": "default-src 'none'", "Referrer-Policy": "no-referrer"})


@lru_cache(maxsize=24)
def render(kind, title, detail):
    # Inter (OFL), see owner_ui/LICENSES.txt. Only render text, never decode uploads.
    img = Image.new("RGB", (1200, 630), "#11213e")
    d = ImageDraw.Draw(img)
    def font(n):
        return ImageFont.truetype(str(Path(__file__).with_name("preview.ttf")), n)
    d.ellipse((748, -94, 1390, 548), fill="#274bff")
    for radius in range(197, 315, 22):
        d.ellipse((1069-radius, 227-radius, 1069+radius, 227+radius), outline="#5071ff", width=2)
    if kind == "Видео":
        d.polygon([(1005, 147), (1005, 307), (1140, 227)], fill="white")
    else:
        d.line([(982, 300), (1133, 149)], fill="white", width=23)
        d.line([(996, 149), (1133, 149), (1133, 286)], fill="white", width=23)
    d.text((65, 53), "SelfShare MCP", font=font(36), fill="white")
    title = " ".join(title.split())[:180]
    f = font(64 if len(title) < 38 else 52)
    lines = []
    while title and len(lines) < 3:
        n = min(len(title), 36)
        while n > 1 and d.textlength(title[:n], font=f) > 632:
            n -= 1
        if n < len(title) and " " in title[:n]:
            n = title.rfind(" ", 0, n)
        lines.append(title[:n] + ("…" if len(lines) == 2 and n < len(title) else ""))
        title = title[n:].lstrip()
    d.multiline_text((62, 305), "\n".join(lines), font=f, anchor="lm", fill="white", spacing=12)
    badge = kind if not detail else f"{kind}   /   {detail}"
    f = font(29)
    d.rounded_rectangle((64, 500, 122+d.textlength(badge, font=f), 566), radius=33, fill="#aff7dc")
    d.text((93, 531), badge, font=f, anchor="lm", fill="#11213e")
    out = BytesIO()
    img.save(out, "JPEG", quality=89)
    return out.getvalue()


def register(app, store, now, videos):
    @app.after_request
    def telegram_probe(response):
        # Aggregate diagnostics only. Never log the user agent, link, IP, ID or query.
        telegram = "telegrambot" in request.headers.get("User-Agent", "").lower()
        check = request.path in {"/about", "/preview/about.jpg", "/robots.txt"}
        if request.method in ("GET", "HEAD") and (telegram or check):
            logging.getLogger("gunicorn.error").info(
                "link_preview endpoint=%s status=%d method=%s telegram=%d",
                request.endpoint, response.status_code, request.method, telegram)
        return response

    @app.get("/preview/<token>.jpg")
    def preview(token, wait=True):
        data = None
        if token == "about":
            card = ABOUT
        else:
            if not re.fullmatch("[sv][a-f0-9]{64}(?:[a-f0-9]{16})?", token):
                abort(404)
            kind, identifier, signature = token[0], token[1:33], token[-32:]
            version = token[33:-32]
            ts = now().timestamp()
            with store._connect() as db:
                if kind == "s":
                    row = db.execute("""SELECT l.*, b.title, b.main_file, b.content_dir FROM links l
                                      JOIN bundles b ON b.id=l.bundle_id WHERE l.id=?""", (identifier,)).fetchone()
                    if not row or store._link_state(row, ts) != "active":
                        abort(404)
                    digest = row["key_hash"]
                elif videos:
                    row = db.execute(f"SELECT * FROM {JOIN} JOIN video_links USING(video_id) WHERE link_id=?",
                                     (identifier,)).fetchone()
                    if not row or row["deleted"] or link_state(row, ts) not in ("waiting", "active") or row["state"] in ("review", "error", "cancelled"):
                        abort(404)
                    digest = row["hash"]
                    notes = video_notes.preview(db, row["video_id"])
                else:
                    abort(404)
                if not hmac.compare_digest(signature, _signature(kind + version, identifier, digest)):
                    abort(404)
            if kind == "s":
                path = store.safe_path(row["content_dir"] or row["bundle_id"], row["main_file"])
                if not path:
                    abort(404)
                try:
                    card = publication(row["title"], path)
                    fresh = path.suffix.lower() in SUPPORTED and time.time() - path.stat().st_ctime < 30
                except FileNotFoundError:
                    abort(404)
            else:
                card = video(row, notes)
                fresh = row["state"] == "ready" and ts - (row["ready"] or 0) < 30
            revision = (row["content_dir"] or row["bundle_id"]) if kind == "s" else row["video_id"]
            data = cached(store, kind, revision)
            # A messenger can request the cover immediately after publication.
            if wait and not data and fresh and (store.storage_dir / ".previews").is_dir():
                for _ in range(20):
                    time.sleep(0.1)
                    if cached(store, kind, revision):
                        break
                return preview(token, wait=False)  # Recheck access after waiting.
        kind, title, desc = card
        detail = desc.split(" · ")[1] if kind not in ("Мини-сайт", "SelfShare MCP") else ""
        return Response(data or render(kind, title, detail), mimetype="image/jpeg",
                        headers={"Cache-Control": "public, max-age=600" if token == "about" else "no-store",
                                 "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer"})
