#!/usr/bin/env python3
"""Resume an existing Share MCP job. Never print tokens, filenames or addresses."""

import hashlib
import json
import os
import re
import sys
from contextlib import closing
from http.client import HTTPSConnection
from urllib.parse import urlsplit

API = "https://share.example.org/v1/video"
RESOURCE = re.compile(
    r"https://(?:[a-z0-9-]+-)?uploader(?:-[0-9]+)?\.kinescope\.io/v2/upload/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?:\?id=[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})?"
)


def request(url, method, headers, body):
    target = urlsplit(url)
    with closing(HTTPSConnection(target.hostname, timeout=90)) as conn:
        conn.request(
            method,
            target.path + ("?" + target.query if target.query else ""),
            body,
            headers,
        )
        response = conn.getresponse()
        if url == API:
            if response.status != 200:
                raise ValueError()
            return json.loads(response.read(16384))
        return response.status, {k.lower(): v for k, v in response.getheaders()}


def send_file(file, size, url, transport=request):
    if not RESOURCE.fullmatch(url):
        raise ValueError()
    tus = {"Tus-Resumable": "1.0.0"}
    status, headers = transport(url, "HEAD", tus, None)
    offset = int(headers.get("upload-offset", -1))
    if (
        status not in (200, 204)
        or not 0 <= offset <= size
        or int(headers.get("upload-length", size)) != size
    ):
        raise ValueError()
    file.seek(offset)
    while offset < size:
        body = file.read(min(size - offset, 8 * 1024 * 1024))
        if not body:
            raise ValueError()
        status, headers = transport(
            url,
            "PATCH",
            {
                **tus,
                "Content-Type": "application/offset+octet-stream",
                "Upload-Offset": str(offset),
            },
            body,
        )
        offset += len(body)
        if status != 204 or int(headers["upload-offset"]) != offset:
            raise ValueError()


def main(job, path):
    if not re.fullmatch("[0-9a-f]{32}", job):
        raise ValueError()

    def api(action):
        return request(
            API,
            "POST",
            {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + (os.getenv("SHARE_VIDEO_TOKEN") or os.environ["SHARE_MCP_TOKEN"]),
            },
            json.dumps({"action": action, "job_id": job, "sha256": digest}).encode(),
        )

    with open(path, "rb") as file:
        size = os.fstat(file.fileno()).st_size
        if not 16 <= size <= 2**30 or file.read(12)[4:8] != b"ftyp":
            raise ValueError()
        file.seek(0)
        digest = hashlib.file_digest(file, "sha256").hexdigest()
        ticket = api("ticket")
        if ticket["size"] != size:
            raise ValueError()
        send_file(file, size, ticket["upload_url"])
    if api("finish")["state"] not in ("processing", "ready"):
        raise ValueError()


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception:  # noqa: BLE001 - never disclose provider errors or credentials
        sys.exit("Передача не подтверждена. Проверьте статус задания перед повтором.")
    print("Файл передан. Готовность подтвердит Share.")
