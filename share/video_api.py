"""Authenticated metadata API. Only device clients can exchange an upload ticket."""

import os
import re

from . import video_provider
from .video_store import Videos, require

SCOPES = {
    "video_upload_init": ("video_publish",),
    "video_notes": ("video_publish",),
    "video_publish": ("video_publish",),
    "video_status": ("status",),
    "video_list": ("list",),
    "video_revoke": ("revoke",),
    "video_reissue": ("reissue",),
    "video_stats": ("status",),
    "video_usage": ("status",),
}


def enabled():
    return os.getenv("SHARE_VIDEO_ENABLED") == "1"


def browser():
    return enabled() and os.getenv("SHARE_VIDEO_BROWSER") == "1"


def identifier(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value))
    return value


def cloud_stats(store, video_id, days):
    require(type(days) is int and days in (7, 14, 30))
    with store._connect() as db:
        row = db.execute(
            """SELECT job_id FROM video_uploads JOIN video_assets USING(video_id)
            WHERE video_id=? AND state='ready' AND deleted IS NULL""",
            (video_id,),
        ).fetchone()
    require(row)
    try:
        return video_provider.analytics(row["job_id"], days)
    except video_provider.ProviderError:
        return {"unavailable": True}


def execute(store, base, device, data, *, owner=False, update=False):
    require(enabled() and isinstance(data, dict) and not data.get("allow_download"))
    action = data.get("action")
    require(isinstance(action, str))
    service = Videos(store, base, video_provider)
    if action == "badge":
        require(not owner)
        return service.badge(device, identifier(data.get("job_id")), data)
    if action == "notes":
        require(not owner)
        return service.annotate(device, identifier(data.get("job_id")), data, update=update)
    if action == "begin":
        require(not owner or browser())
        source = "web" if owner else data.get("source", "mcp")
        require(owner or source in ("macshot", "mcp"))
        return service.reserve(device, source, data)
    if action in ("ticket", "finish", "status", "cancel"):
        require(not owner or action != "ticket" or browser())
        return service.job(
            device, identifier(data.get("job_id")), action, data.get("sha256")
        )
    require(owner)
    if action == "remove_notes":
        require(data.get("confirm") is True)
        return service.remove_notes(identifier(data.get("video_id")), data.get("revision"))
    if action == "watch":
        return service.owner_player(identifier(data.get("video_id")))
    if action == "list":
        return dict(service.catalog(True, True), browser_upload=browser())
    if action == "analytics":
        return cloud_stats(store, identifier(data.get("video_id")), data.get("days", 7))
    if action == "stats":
        from .video_stats import stats

        return stats(
            store,
            identifier(data.get("video_id")),
            data.get("days", 7),
            data.get("link_id"),
        )
    field = {
        "revoke": "link_id",
        "reissue": "video_id",
        "delete": "video_id",
        "dismiss": "id",
    }.get(action)
    require(field)
    # Older clients promised that Kinescope would keep the file.
    if action == "delete":
        require(type(data.get("keep_kinescope")) is bool)
    return service.manage(
        action,
        identifier(data.get(field)),
        data.get("confirm"),
        keep_kinescope=data.get("keep_kinescope", False),
    )


def register(server, store, base, token, run, translate):
    service = Videos(store, base, video_provider)

    async def call(fn, *args, **kwargs):
        try:
            return await run(fn, *args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - translate at MCP boundary
            raise translate(exc) from None

    @server.tool()
    async def video_upload_init(title: str, size: int, request_id: str) -> dict:
        """Reserve MP4 on explicit command. Use the same UUID for retries. Use video_upload.py. Send the link first, then ask consent for local transcription and video_notes."""
        result = await call(
            service.reserve,
            token().id,
            "mcp",
            {
                "title": title,
                "size": size,
                "request_id": request_id,
                "mime": "video/mp4",
            },
        )
        return result

    @server.tool()
    async def video_publish(job_id: str) -> dict:
        """Confirm completed direct upload. Only the provider can mark it ready."""
        return await call(service.job, token().id, job_id, "finish")

    @server.tool()
    async def video_notes(job_id: str, chunk: str, revision: str, part: int = 0,
                          final: bool = True, previous: str = "") -> dict:
        """After sending the link, ask permission before adding viewer-visible notes.
        Use share-publish/scripts/video_attach.py or send compact JSON text in chunks
        of up to 3000 chars, zero-based, same new UUID hex revision, final on last only.
        Fields: title, topic, description, main_point, summary [{start,heading,text}],
        transcript [{start,text}], times in seconds. Use previous=notes_revision from
        video_status only for an explicitly authorized replacement. No audio or URLs.
        """
        data = dict(chunk=chunk, revision=revision, part=part, final=final, previous=previous)
        return await call(service.annotate, token().id, job_id, data, update=token().allows("update"))

    @server.tool()
    async def video_status(video_id: str) -> dict:
        """Show processing state and deadlines for one video."""
        data = await call(service.catalog, False, False, video_id)
        return next(
            (v for v in data["videos"] if v["video_id"] == video_id),
            {"ok": False, "code": "not_found"},
        )

    @server.tool()
    async def video_list(include_links: bool = False) -> dict:
        """List videos. Only request secret addresses on explicit owner request."""
        if include_links and not token().allows("links_read"):
            return {"ok": False, "code": "forbidden"}
        result = await call(service.catalog, include_links)
        if not token().allows("status"):
            result.pop("usage")
            for video in result["videos"]:
                video.pop("hearts")
        return result

    @server.tool()
    async def video_revoke(link_id: str) -> dict:
        """Revoke one link without deleting the video."""
        return await call(service.manage, "revoke", link_id)

    @server.tool()
    async def video_reissue(video_id: str) -> dict:
        """Issue an additional six-month link on explicit owner request."""
        return await call(service.manage, "reissue", video_id)

    @server.tool()
    async def video_stats(
        video_id: str, days: int = 7, link_id: str | None = None
    ) -> dict:
        """Playback totals and daily data, Moscow time, for 7, 14 or 30 days."""
        from .video_stats import stats

        result = await call(stats, store, video_id, days, link_id)
        if link_id is None:
            result["kinescope"] = await call(cloud_stats, store, video_id, days)
        return result

    @server.tool()
    async def video_usage() -> dict:
        """Share-managed videos only. Byte estimates, not the workspace invoice."""
        return await call(service.usage)


def alerts(store):
    """The owner bell carries counts only. Contacts stay in the video view."""
    with store._connect() as db:
        return db.execute(
            """SELECT (SELECT count(*) FROM video_requests WHERE seen=0)
                  + (SELECT count(*) FROM video_uploads WHERE state IN ('review','error'))"""
        ).fetchone()[0]
