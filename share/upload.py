"""Archives for publication transfers.

Two transports share the same validation:

* the legacy SSH frame — one line of JSON header (``{"title": ..., "name":
  ...}``) followed by a gzipped tar of exactly one root entry named ``name``;
* the HTTP upload — a bare gzipped tar of exactly one root entry, staged on the
  server volume and published later through an MCP ``publish`` call.

Both accept only regular files and directories, one root, safe relative paths,
no duplicate names, and enforce the file count and unpacked size limits before
anything is extracted. Extraction counts the bytes actually written.
"""

from __future__ import annotations

import io
import json
import os
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .store import ValidationError, _is_link, _norm_rel

DEFAULT_MAX_UPLOAD_BYTES = 60 * 1024 * 1024
_CHUNK = 64 * 1024


@dataclass(frozen=True)
class ArchiveInfo:
    root: str
    files: int
    total_bytes: int


def _open_archive(source: bytes | BinaryIO) -> tarfile.TarFile:
    fileobj = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    try:
        fileobj.seek(0)
    except (AttributeError, OSError, io.UnsupportedOperation):
        pass
    try:
        return tarfile.open(fileobj=fileobj, mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValidationError("invalid archive") from exc


def _scan_source(source: Path) -> int:
    """Reject symlinks/junctions and return the total uncompressed size."""
    total = 0
    if _is_link(source):
        raise ValidationError("source is a symlink")
    if source.is_file():
        return source.stat().st_size
    if not source.is_dir():
        raise ValidationError("source must be a file or a folder")
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        base = Path(dirpath)
        for name in list(dirnames):
            if _is_link(base / name):
                raise ValidationError("symlinks are not allowed")
        for name in filenames:
            file = base / name
            if _is_link(file) or not file.is_file():
                raise ValidationError("symlinks and special files are not allowed")
            total += file.stat().st_size
    return total


def build_payload(
    source: str | Path,
    title: str,
    *,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> bytes:
    """Package one file or folder into the SSH frame (header line + tar.gz)."""
    source = Path(source)
    if not source.exists():
        raise ValidationError("source is missing")
    if not title or not title.strip():
        raise ValidationError("title is required")
    total = _scan_source(source)
    if total > max_bytes:
        raise ValidationError("source is too large")

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        tar.add(source, arcname=source.name, recursive=True)
    tar_bytes = buffer.getvalue()
    if len(tar_bytes) > max_bytes:
        raise ValidationError("source is too large")
    header = json.dumps({"title": title.strip(), "name": source.name}).encode()
    return header + b"\n" + tar_bytes


def read_payload(payload: bytes) -> tuple[dict, bytes]:
    split = payload.find(b"\n")
    if split <= 0:
        raise ValidationError("invalid upload frame")
    try:
        header = json.loads(payload[:split].decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError("invalid upload header") from exc
    if not isinstance(header, dict) or "title" not in header or "name" not in header:
        raise ValidationError("invalid upload header")
    return header, payload[split + 1 :]


def inspect_archive(
    source: bytes | BinaryIO,
    *,
    max_files: int,
    max_bytes: int,
) -> ArchiveInfo:
    """Validate a raw tar.gz without writing anything to disk."""
    total = 0
    files = 0
    entries = 0
    root: str | None = None
    seen: set[str] = set()
    entry_cap = max_files + 64

    with _open_archive(source) as tar:
        for member in tar:
            entries += 1
            if entries > entry_cap:
                raise ValidationError("too many archive entries")
            parts = _norm_rel(member.name.rstrip("/"))
            if parts is None:
                raise ValidationError("unsafe path in archive")
            name = "/".join(parts)
            if name in seen:
                raise ValidationError("duplicate path in archive")
            seen.add(name)
            if root is None:
                root = parts[0]
            elif parts[0] != root:
                raise ValidationError("archive must contain exactly one root")
            if member.isdir():
                continue
            if not member.isreg():
                raise ValidationError("archive may contain only files and folders")
            files += 1
            if files > max_files:
                raise ValidationError("too many files")
            if member.size < 0:
                raise ValidationError("invalid archive entry size")
            total += member.size
            if total > max_bytes:
                raise ValidationError("source is too large")
    if root is None:
        raise ValidationError("archive is empty")
    return ArchiveInfo(root=root, files=files, total_bytes=total)


def extract_archive(
    source: bytes | BinaryIO,
    dest: Path,
    *,
    max_files: int,
    max_bytes: int,
    expected_root: str | None = None,
) -> Path:
    """Extract a validated raw tar.gz into a new private directory."""
    info = inspect_archive(source, max_files=max_files, max_bytes=max_bytes)
    if expected_root is not None and info.root != expected_root:
        raise ValidationError("archive root does not match the declared name")

    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    written = 0
    try:
        with _open_archive(source) as tar:
            for member in tar:
                parts = _norm_rel(member.name.rstrip("/"))
                assert parts is not None
                target = dest.joinpath(*parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = tar.extractfile(member)
                if stream is None:
                    raise ValidationError("invalid archive entry")
                with open(target, "wb") as out:
                    while True:
                        block = stream.read(_CHUNK)
                        if not block:
                            break
                        written += len(block)
                        if written > max_bytes:
                            raise ValidationError("source is too large")
                        out.write(block)
    except ValidationError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValidationError("invalid archive") from exc
    return dest / info.root


def extract_payload(payload: bytes, dest: Path) -> tuple[Path, dict]:
    header, tar_bytes = read_payload(payload)
    # The SSH frame keeps its own limits; ingest passes the store limits in.
    info = inspect_archive(
        tar_bytes,
        max_files=10_000,
        max_bytes=DEFAULT_MAX_UPLOAD_BYTES,
    )
    source = extract_archive(
        tar_bytes,
        dest,
        max_files=10_000,
        max_bytes=DEFAULT_MAX_UPLOAD_BYTES,
        expected_root=header["name"],
    )
    if info.root != header["name"]:
        raise ValidationError("archive root does not match the declared name")
    return source, header
