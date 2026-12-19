"""Encrypted copy of link keys for the owner-facing MCP tool.

The public web still only compares SHA-256 hashes. A key issued by the remote
MCP is also written to ``links.key_ciphertext`` so the owner can be shown the
original URL later. The Fernet key lives outside the database, in a separate
Docker volume mounted read-only into the MCP container.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from .public_keys import PUBLICATION_PATH
from .store import ShareError


class VaultError(ShareError):
    """The key vault is missing, unreadable or does not match the data."""


class LinkAddressError(ShareError):
    """The address is not a shape this service accepts."""


class LinkVault:
    def __init__(self, key: bytes) -> None:
        try:
            self._fernet = Fernet(key)
        except (ValueError, TypeError) as exc:
            raise VaultError("link vault key is invalid") from exc

    @classmethod
    def from_file(cls, path: str) -> LinkVault:
        try:
            data = Path(path).read_bytes().strip()
        except OSError as exc:
            raise VaultError("link vault key is unavailable") from exc
        return cls(data)

    def encrypt(self, key: str) -> bytes:
        return self._fernet.encrypt(key.encode())

    def decrypt(self, data: bytes) -> str:
        try:
            return self._fernet.decrypt(data).decode()
        except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
            raise VaultError("link vault data cannot be decrypted") from exc


def parse_link_address(raw: str, base_url: str) -> str:
    """Return the current or legacy key of one exact link address."""
    base = urlsplit(base_url)
    try:
        parts = urlsplit(raw.strip())
    except ValueError as exc:
        raise LinkAddressError("link address is not recognized") from exc
    match = PUBLICATION_PATH.fullmatch(parts.path)
    if (
        not base.netloc
        or parts.scheme != "https"
        or parts.netloc != base.netloc
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or match is None
    ):
        raise LinkAddressError("link address is not recognized")
    return match.group(1)


def _init_key(path: str) -> int:
    """Create the key file once; the value is never printed."""
    target = Path(path)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
    except FileExistsError:
        print(json.dumps({"ok": False, "error": "key file already exists"}))
        return 1
    except OSError:
        print(json.dumps({"ok": False, "error": "cannot create key file"}))
        return 1
    with os.fdopen(fd, "wb") as out:
        out.write(Fernet.generate_key())
    try:
        os.chmod(target, 0o400)
        # The container runs as this user; the one-shot init runs as root.
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            os.chown(target, 10001, 10001)
    except OSError:
        print(json.dumps({"ok": False, "error": "cannot set key file permissions"}))
        return 1
    print(json.dumps({"ok": True, "path": str(target)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="share.link_vault")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "import-link",
        help="store the key of one active link whose address is read from stdin",
    )
    init = sub.add_parser("init-key", help="create the key file once, without printing it")
    init.add_argument("--path", required=True)
    args, extra = parser.parse_known_args(argv)
    if extra:
        # Never echo the tail: an owner may paste an address by mistake.
        print(json.dumps({"ok": False, "error": "unexpected arguments"}))
        return 1

    if args.command == "init-key":
        return _init_key(args.path)

    from .config import load_settings

    settings = load_settings()
    try:
        key = parse_link_address(sys.stdin.read(), settings.public_base_url)
        status, link_id = settings.open_store().import_key(key)
    except ShareError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps({"ok": True, "status": status, "link_id": link_id}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
