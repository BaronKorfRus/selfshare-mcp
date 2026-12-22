"""Attach consented notes from stdin without printing the transcript or credentials."""
import json
import os
import re
import sys
import uuid

from video_upload import API, request


def attach(job, previous=""):
    if not re.fullmatch("[0-9a-f]{32}", job):
        raise ValueError()
    token = os.getenv("SHARE_VIDEO_TOKEN") or os.environ["SHARE_MCP_TOKEN"]
    notes = json.load(sys.stdin)
    text = json.dumps(notes, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if not isinstance(notes, dict) or len(text) > 300000:
        raise ValueError()
    revision = uuid.uuid4().hex
    for part, offset in enumerate(range(0, len(text), 2400)):
        data = dict(action="notes", job_id=job, previous=previous, revision=revision,
                    part=part, chunk=text[offset:offset+2400], final=offset+2400 >= len(text))
        reply = request(API, "POST", {
            "Content-Type": "application/json", "Authorization": "Bearer " + token,
        }, json.dumps(data, ensure_ascii=False).encode())
        if reply.get("saved") and reply.get("revision") == revision:
            return
        if reply.get("next_part") != part+1:
            raise ValueError()
    raise ValueError()


if __name__ == "__main__":
    try:
        attach(*sys.argv[1:])
    except Exception:
        sys.exit("Сверьте статус и версию текста. Повторно загружать видео не нужно.")
    print("Текст опубликован.")
