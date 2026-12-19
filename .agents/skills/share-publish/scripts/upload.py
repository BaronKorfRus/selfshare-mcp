#!/usr/bin/env python3
"""Send one file or folder to share.example.org and print the upload id.

Standard library only. The token is read from ``SHARE_MCP_TOKEN`` and never
appears in arguments, output or errors. Redirects are not followed, so the
Authorization header cannot be resent to another origin.

Usage:
    python upload.py <path> [--check-only] [--url URL]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tarfile
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

DEFAULT_URL = "https://share.example.org/v1/upload"
MAX_BYTES = 60 * 1024 * 1024


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


class PackagingError(Exception):
    pass


def _fail(message: str) -> None:
    raise PackagingError(message)


class SiteCheck(HTMLParser):
    """Check resources against the exact names that will be unpacked on Linux."""

    def __init__(self, path: Path, files: set[Path]):
        super().__init__()
        self.path = path
        self.files = files

    def resource(self, value: str) -> None:
        value = value.strip()
        if value.startswith("#"):
            return
        url = urlsplit(value)
        name = unquote(url.path)
        if url.scheme or url.netloc or name.startswith("/") or "\\" in name:
            _fail(f"{self.path}: use relative resource paths")
        target = Path(os.path.normpath(self.path.parent / name))
        if not name or target not in self.files:
            _fail(f"{self.path}: missing resource {name}")

    def css(self, text: str) -> None:
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        for match in re.finditer(
            r"""(?:url\(\s*|@import\s+)(?:"([^"]*)"|'([^']*)'|([^\s)]+))""", text, re.I
        ):
            self.resource(next(part for part in match.groups() if part is not None))

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" or (tag == "base" and "href" in attributes):
            _fail(f"{self.path}: static sites cannot use <{tag}>")
        for key in ("src", "poster"):
            if attributes.get(key):
                self.resource(attributes[key])
        if tag == "link" and attributes.get("href"):
            relations = (attributes.get("rel") or "").lower().split()
            if (
                "stylesheet" in relations
                or "preload" in relations
                or "icon" in relations
            ):
                self.resource(attributes["href"])
        if attributes.get("style"):
            self.css(attributes["style"])
        if attributes.get("srcset"):
            for candidate in attributes["srcset"].split(","):
                if candidate.strip():
                    self.resource(candidate.split()[0])

    def handle_data(self, data):
        if self.cdata_elem == "style":
            self.css(data)


def check_site(source: Path) -> None:
    if source.is_file():
        paths = {Path(source.name)}
        root = source.parent
    else:
        root = source
        paths = {item.relative_to(root) for item in root.rglob("*") if item.is_file()}
    for path in sorted(paths):
        suffix = path.suffix.lower()
        if suffix not in (".html", ".htm", ".css"):
            continue
        check = SiteCheck(path, paths)
        text = (root / path).read_text(encoding="utf-8-sig")
        if suffix == ".css":
            check.css(text)
        else:
            check.feed(text)
            check.close()


def _pack(source: Path) -> bytes:
    if not source.exists():
        _fail("source is missing")
    if _is_link(source):
        _fail("source is a symlink")
    if source.is_dir():
        for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
            base = Path(dirpath)
            for name in list(dirnames) + list(filenames):
                if _is_link(base / name):
                    _fail("symlinks are not allowed")
        if not (source / "index.html").is_file():
            _fail("folder must contain index.html")
    elif not source.is_file():
        _fail("source must be a file or folder")

    if source.is_dir() or source.suffix.lower() in (".html", ".htm"):
        check_site(source)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.add(source, arcname=source.name, recursive=True)
    payload = buffer.getvalue()
    if len(payload) > MAX_BYTES:
        _fail("source is too large")
    return payload


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="upload.py")
    parser.add_argument("path")
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument(
        "--url", default=os.environ.get("SHARE_UPLOAD_URL", DEFAULT_URL)
    )
    args = parser.parse_args(argv)

    token = os.environ.get("SHARE_MCP_TOKEN", "").strip()
    if not token and not args.check_only:
        print(json.dumps({"ok": False, "error": "SHARE_MCP_TOKEN is not set"}))
        return 2

    try:
        payload = _pack(Path(args.path))
    except (PackagingError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    if args.check_only:
        print(json.dumps({"ok": True}))
        return 0
    request = urllib.request.Request(
        args.url,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/gzip",
            "User-Agent": "share-upload/1",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=180) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        body = exc.read()
        status = exc.code
    except (urllib.error.URLError, OSError) as exc:
        print(json.dumps({"ok": False, "error": f"request failed: {exc}"}))
        return 1

    try:
        parsed = json.loads(body.decode() or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = {"ok": False, "error": f"unexpected response ({status})"}
    if status != 200 or not parsed.get("ok"):
        parsed.setdefault("ok", False)
        print(json.dumps(parsed, ensure_ascii=False))
        return 1
    print(json.dumps(parsed, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
