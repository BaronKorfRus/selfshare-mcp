"""Private, metadata-only Kinescope broker and its two Unix sockets."""

import json
import math
import os
import re
import socket
import socketserver
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path
from uuid import UUID

SOCKET = "/run/share-video/provider.sock"
STATUS_SOCKET = "/run/share-video/status/status.sock"
API = "api.kinescope.io"
UPLOADER = "uploader.kinescope.io"
MAX_MESSAGE = 8192
UPLOAD = re.compile(
    r"https://(?:[a-z0-9-]+-)?uploader(?:-[0-9]+)?\.kinescope\.io/v2/upload/([a-f0-9-]+)(?:\?id=([a-f0-9-]+))?"
)


class ProviderError(Exception):
    """Opaque failure. A failed initialization must never be retried blindly."""


def _check(condition):
    if not condition:
        raise ProviderError()


def _uuid(value):
    try:
        _check(isinstance(value, str) and str(UUID(value)) == value and UUID(value).int)
    except ValueError:
        raise ProviderError() from None
    return value


def _read(stream):
    line = stream.readline(MAX_MESSAGE + 1)
    _check(len(line) <= MAX_MESSAGE and line.endswith(b"\n"))
    obj = json.loads(line)
    _check(isinstance(obj, dict))
    return obj


def _call(payload):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(25)
            sock.connect(STATUS_SOCKET if payload["op"] == "status" else SOCKET)
            sock.sendall(json.dumps(payload).encode() + b"\n")
            with sock.makefile("rb") as stream:
                reply = _read(stream)
            _check(reply)
            return reply
    except (OSError, ValueError, RecursionError):
        raise ProviderError() from None


def init_upload(job_id: str, title: str, size: int) -> dict:
    return _call({"op": "init", "job_id": job_id, "title": title, "size": size})


def get_status(job_id: str) -> dict:
    return _call({"op": "status", "job_id": job_id})


def analytics(job_id, days):
    return _call({"op": "analytics", "job_id": job_id, "days": days})


def delete_video(job_id, provider_id):
    reply = _call({"op": "delete", "job_id": job_id, "provider_id": provider_id})
    _check(reply.get("deleted") is True)


class Kinescope:
    def __init__(self, token):
        self._token = _uuid(token)

    def __call__(self, host, path, body=None):
        data = self._fetch(host, path, body)
        _check(isinstance(data, dict) and self._token not in json.dumps(data).lower())
        if path == "/v2/init":
            match = UPLOAD.fullmatch(data.get("endpoint", ""))
            _check(match)
            _uuid(match[1])
            if match[2]:
                _check(_uuid(match[2]) == data["id"])
        return data

    def delete(self, video):
        data = self._fetch(API, "/v1/videos/" + _uuid(video), None, delete=True)
        _check(isinstance(data, dict) and data.get("success") is True)

    def _fetch(self, host, path, body, *, delete=False):
        # No proxy discovery, retries, redirects, request logging or file bodies.
        headers = {"Authorization": "Bearer " + self._token}
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body).encode()
        with closing(HTTPSConnection(host, timeout=8)) as conn:
            method = "GET" if body is None else "POST"
            conn.request("DELETE" if delete else method, path, body, headers)
            response = conn.getresponse()
            _check(response.status == 200 if delete else response.status in (200, 201))
            raw = response.read(1048577)
            _check(len(raw) <= 1048576)
            return json.loads(raw)["data"]


def _restricted(data):
    return data.get("privacy_type") == "custom" and data.get("privacy_domains") == [
        os.getenv("SHARE_VIDEO_DOMAIN", "share.example.org")
    ]


def _versions_size(assets):
    if not isinstance(assets, list):
        return None
    total = 0
    for asset in assets:
        if not isinstance(asset, dict) or not asset.get("quality"):
            return None
        if asset["quality"] != "original":
            size = asset.get("file_size")
            if type(size) is not int or size < 0:
                return None
            total += size
    return total or None


class Broker:
    def __init__(self, path, project, request):
        self.path = path
        self.project = _uuid(project)
        self.request = request
        self.cache = {}
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS bindings (
                job TEXT PRIMARY KEY, project TEXT NOT NULL, video TEXT UNIQUE)""")

            db.execute("CREATE TABLE IF NOT EXISTS deleted_jobs(job TEXT PRIMARY KEY)")

    def delete_video(self, job_id, provider_id):
        video = _uuid(provider_id)
        # The command socket serializes mutations. Keep receipts across restarts
        # so a lost reply can be recovered without a second provider DELETE.
        with closing(sqlite3.connect(self.path)) as db:
            _check(
                db.execute(
                    "SELECT 1 FROM bindings WHERE job=? AND project=? AND video=?",
                    (job_id, self.project, video),
                ).fetchone()
            )
            if not db.execute(
                "SELECT 1 FROM deleted_jobs WHERE job=?", (job_id,)
            ).fetchone():
                info = self.get_status(job_id)
                _check(info["state"] == "ready" and info["provider_id"] == video)
                self.request.delete(video)
                with db:
                    db.execute("INSERT INTO deleted_jobs VALUES (?)", (job_id,))
        return {"deleted": True}

    def init_upload(self, job_id, title, size):
        _check(isinstance(job_id, str) and re.fullmatch("[0-9a-f]{32}", job_id))
        _check(isinstance(title, str) and title.strip() and len(title) <= 255)
        _check(type(size) is int and 0 < size <= 2**30)
        try:
            with closing(sqlite3.connect(self.path)) as db:
                # A NULL video is a durable fence even if /init times out or we crash.
                with db:
                    db.execute(
                        "INSERT INTO bindings(job, project) VALUES (?, ?)",
                        (job_id, self.project),
                    )
                project = self.request(API, "/v1/projects/" + self.project)
                _check(
                    project["id"] == self.project
                    and project["name"] == os.getenv("SHARE_VIDEO_PROJECT_NAME", "SelfShare")
                    and _restricted(project)
                )
                result = self.request(
                    UPLOADER,
                    "/v2/init",
                    {
                        "filesize": size,
                        "type": "video",
                        "title": title,
                        "parent_id": self.project,
                        "filename": "video.mp4",
                    },
                )
                video = _uuid(result["id"])
                with db:
                    db.execute(
                        "UPDATE bindings SET video=? WHERE job=?", (video, job_id)
                    )
                return {"provider_id": video, "upload_url": result["endpoint"]}
        except Exception:  # noqa: BLE001 - never disclose provider errors or credentials
            raise ProviderError() from None

    def analytics(self, job_id, days):
        _check(type(days) is int and days in (7, 14, 30))
        today = datetime.now(timezone(timedelta(hours=3))).date()
        start = today - timedelta(days=days - 1)
        end = today + timedelta(days=1)
        key = (job_id, days, today)
        now = time.monotonic()
        self.cache = {k: v for k, v in self.cache.items() if now - v[0] < 300}
        if key in self.cache:
            return self.cache[key][1]
        status = self.get_status(job_id, analytics_only=True)
        _check(status["state"] == "ready")
        video = status["provider_id"]
        raw = self.request(
            API, f"/v1/analytics/overview?video_id={video}&from={start}&to={end}"
        )
        total = raw["total"]
        result = {"from": str(start), "through": str(today)}
        for field in ("player_loads", "views", "unique_views", "watch_time"):
            value = total.get(field)
            _check(type(value) in (float, int) and math.isfinite(value) and value >= 0)
            result[field] = value
        result["top"] = {}
        for group in ("countries", "devices", "browsers", "oses"):
            result["top"][group] = [
                {"name": item["name"][:40], "views": item["views"]}
                for item in (raw.get("top", {}).get(group) or [])[:3]
                if isinstance(item.get("name"), str) and type(item.get("views")) is int
            ]
        if len(self.cache) < 128:
            self.cache[key] = (now, result)
        return result

    def get_status(self, job_id, *, analytics_only=False):
        _check(isinstance(job_id, str) and re.fullmatch("[0-9a-f]{32}", job_id))
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT video FROM bindings WHERE job=? AND project=?",
                (job_id, self.project),
            ).fetchone()
        _check(row and row[0])
        video = _uuid(row[0])
        data = self.request(API, "/v1/videos/" + video)
        result = {
            "provider_id": video,
            "state": "review",
            "duration": None,
            "embed_id": None,
            "versions_size": None,
        }
        if (
            data.get("id") != video
            or data.get("project_id") != self.project
            or data.get("folder_id", False) is not None
            # Read-only metrics require a bound video in our project. A domain
            # change must still block upload, playback approval and deletion.
            or (not analytics_only and not _restricted(data))
        ):
            return result
        status = data.get("status")
        if status in ("pending", "uploading", "pre-processing", "processing"):
            result.update(state="processing")
        elif status in ("aborted", "error"):
            result.update(state="error")
        elif status == "done":
            embed = re.fullmatch(
                r"https://kinescope\.io/embed/([A-Za-z0-9_-]{1,64})",
                data.get("embed_link") or "",
            )
            duration = data.get("duration")
            if (
                embed
                and type(duration) in (float, int)
                and math.isfinite(duration)
                and duration > 0
            ):
                result.update(
                    state="ready",
                    embed_id=embed[1],
                    duration=duration,
                    versions_size=_versions_size(data.get("assets")),
                )
        return result


class _Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            msg = _read(self.rfile)
            op = msg.pop("op")
            broker = self.server.broker
            if (
                op == "init"
                and not self.server.status_only
                and msg.keys() == {"job_id", "title", "size"}
            ):
                result = broker.init_upload(**msg)
            elif (
                op == "delete"
                and not self.server.status_only
                and msg.keys() == {"job_id", "provider_id"}
            ):
                result = broker.delete_video(**msg)
            elif (
                op == "analytics"
                and not self.server.status_only
                and msg.keys() == {"job_id", "days"}
            ):
                result = broker.analytics(**msg)
            elif op == "status" and msg.keys() == {"job_id"}:
                result = broker.get_status(**msg)
            else:
                raise ProviderError()
        except Exception:  # noqa: BLE001 - never disclose provider errors or credentials
            result = {}
        self.wfile.write(json.dumps(result, allow_nan=False).encode() + b"\n")


class Server(socketserver.UnixStreamServer):
    def __init__(self, path, broker, *, status_only=False):
        self.status_only = status_only
        self.broker = broker
        super().__init__(path, _Handler)
        os.chmod(path, 0o660)

    def handle_error(self, request, client_address):
        # Client disconnects and provider exceptions must not print tracebacks.
        pass


def main():
    os.umask(0o077)
    credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "share-kinescope-write"
    request = Kinescope(credential.read_text().strip())
    broker = Broker(
        Path(os.environ["STATE_DIRECTORY"]) / "jobs.db",
        os.environ["SHARE_VIDEO_PROJECT_ID"],
        request,
    )
    status_dir = Path(STATUS_SOCKET).parent
    status_dir.mkdir(exist_ok=True)
    status_dir.chmod(0o750)
    for path in (Path(SOCKET), Path(STATUS_SOCKET)):
        if path.is_socket():
            path.unlink()
    with (
        Server(SOCKET, broker) as server,
        Server(STATUS_SOCKET, broker, status_only=True) as status,
    ):
        thread = threading.Thread(target=status.serve_forever, daemon=True)
        thread.start()
        try:
            server.serve_forever()
        finally:
            status.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
