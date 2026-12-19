"""Private per-revision JPEG cache shared by the owner UI and signed social cards."""
import hashlib
import io
import logging
import re
import socket
import tarfile
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .video_store import JOIN

SOCKET = Path("/socket/render")
LIMIT = 8 * 1024 * 1024
SUPPORTED = {".html", ".htm", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".pdf"}


def cached(store, kind, revision):
    try:
        return (store.storage_dir / ".previews" / f"{kind}{revision}.jpg").read_bytes()
    except OSError:
        return None


class PosterRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != "https" or not re.fullmatch(
            r"(?:[a-z0-9-]+\.)*(?:kinescope\.io|kinescopecdn\.net)", url.netloc
        ):
            raise ValueError("unexpected poster host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def poster(embed, origin):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", embed):
        raise ValueError("invalid embed")
    req = urllib.request.Request(f"https://kinescope.io/{embed}/poster.jpg",
                                 headers={"Referer": origin.rstrip("/") + "/", "Cache-Control": "no-cache"})
    with urllib.request.build_opener(PosterRedirect()).open(req, timeout=5) as response:
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT or not response.headers.get_content_type().startswith("image/"):
            raise ValueError("unexpected poster")
        return data


def render(main, root=None, data=None):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(20)
        sock.connect(str(SOCKET))
        sock.sendall(main.encode() + b"\n")
        with sock.makefile("wb") as stream, tarfile.open(fileobj=stream, mode="w|") as archive:
            if data is not None:
                info = tarfile.TarInfo(main)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
            else:
                for path in root.rglob("*"):
                    if path.is_file() and not path.is_symlink() and "_embed" not in path.relative_to(root).parts:
                        archive.add(path, arcname=str(path.relative_to(root)), recursive=False)
        sock.shutdown(socket.SHUT_WR)
        with sock.makefile("rb") as stream:
            image = stream.read(2_000_001)
        if len(image) > 2_000_000 or not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
            raise ValueError("renderer failed")
        return image


def refresh(store, origin, videos, schedule):
    folder = store.storage_dir / ".previews"
    folder.mkdir(exist_ok=True)
    with store._connect() as db:
        jobs = {"s" + row[0]: row[1] for row in db.execute(
            "SELECT coalesce(content_dir,id), main_file FROM bundles")
            if Path(row[1]).suffix.lower() in SUPPORTED}
        if videos:
            jobs.update({"v" + row[0]: row[1] for row in db.execute(
                f"SELECT video_id, embed_id FROM {JOIN} WHERE deleted IS NULL AND state='ready'")})
    for path in folder.glob("*.jpg"):
        if path.stem not in jobs:
            path.unlink(missing_ok=True)
    for old in schedule.keys() - jobs.keys():
        del schedule[old]
    for key, source in jobs.items():
        dest = folder / (key + ".jpg")
        video = key.startswith("v")
        due, previous = schedule.get(key, (0, None))
        if due > time.monotonic() or (not video and dest.exists()):
            continue
        schedule[key] = (time.monotonic() + (60 if video else 900), previous)
        try:
            tmp = dest.with_suffix(".tmp")
            if video:
                data = poster(source, origin)
                digest = hashlib.sha256(data).digest()
                if digest != previous or not dest.exists():
                    tmp.write_bytes(render("poster.jpg", data=data))
                    tmp.replace(dest)
                schedule[key] = (time.monotonic() + 300, digest)
            else:
                root = store.bundles_dir / key[1:]
                if root.is_dir() and not root.is_symlink() and root.resolve().parent == store.bundles_dir.resolve():
                    tmp.write_bytes(render(source, root=root))
                    tmp.replace(dest)
        except Exception:
            logging.warning("Thumbnail unavailable, will retry (video=%s)", video)


def run(store, origin, enabled):
    schedule = {}
    while True:
        try:
            if SOCKET.is_socket():
                refresh(store, origin, enabled(), schedule)
        except Exception:
            logging.warning("Thumbnail refresh failed")
        time.sleep(1)
