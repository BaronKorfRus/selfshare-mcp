"""Server-side receiver for an uploaded publication (runs inside the VPS).

Invoked as ``python -m share.ingest`` with the framed payload on stdin. It
extracts into a private staging directory, publishes through the normal
store path, and removes the staging directory afterwards. Prints the same
structured JSON as ``share.admin publish``.
"""

from __future__ import annotations

import json
import shutil
import sys
import uuid

from . import admin, audit
from .config import load_settings
from .store import ShareError
from .upload import DEFAULT_MAX_UPLOAD_BYTES, extract_payload


def _failed(store, reason: str) -> None:
    """One event for a refused SSH publication; a broken log changes nothing."""
    try:
        audit.log(
            store.db_path,
            operation="publication.publish",
            result="failed",
            reason=audit.safe_code(reason) or "invalid_input",
        )
    except Exception:  # noqa: BLE001 - the answer must not depend on the log
        pass


def main() -> int:
    settings = load_settings()
    store = settings.open_store()
    max_bytes = settings.max_total_bytes + 10 * 1024 * 1024
    max_bytes = min(max_bytes, DEFAULT_MAX_UPLOAD_BYTES)

    reset_actor = audit.CURRENT_ACTOR.set(audit.local_actor("ssh"))
    try:
        payload = sys.stdin.buffer.read(max_bytes + 1)
        if len(payload) > max_bytes:
            _failed(store, "upload_too_large")
            print(json.dumps({"ok": False, "error": "upload is too large"}))
            return 1

        staging = store.storage_dir / ".staging" / f"ingest-{uuid.uuid4().hex}"
        try:
            source, header = extract_payload(payload, staging)
            result = admin.publish(
                store, str(source), header["title"], base_url=settings.public_base_url
            )
        except ShareError as exc:
            _failed(store, getattr(exc, "code", "invalid_input"))
            print(json.dumps({"ok": False, "error": str(exc)}))
            return 1
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    finally:
        audit.CURRENT_ACTOR.reset(reset_actor)


if __name__ == "__main__":
    raise SystemExit(main())
