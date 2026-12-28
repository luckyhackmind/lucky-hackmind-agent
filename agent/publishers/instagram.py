"""Instagram publisher (Instagram API with Facebook Login, Content Publishing).

Flow (per Meta's Content Publishing guide):
  1. POST /{ig-user-id}/media         image_url, caption, alt_text -> container id
  2. GET  /{container-id}?fields=status_code   wait for FINISHED
  3. POST /{ig-user-id}/media_publish creation_id=<container id>  -> media id
Needs a USER access token (a Meta system-user token works) with
instagram_basic + instagram_content_publish (+ pages_read_engagement).
The image must be a public JPEG; Meta downloads it at step 1.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .. import http
from ..models import PublishResult

log = logging.getLogger(__name__)


def publish(*, graph_version: str, ig_user_id: str, token: str | None, caption: str,
            image_url: str, alt_text: str = "", poll_seconds: int = 90) -> PublishResult:
    graph = f"https://graph.facebook.com/{graph_version}"
    try:
        if not token:
            raise RuntimeError("META_ACCESS_TOKEN is not set")
        data = {"image_url": image_url, "caption": caption, "access_token": token}
        if alt_text:
            data["alt_text"] = alt_text[:1000]
        container = http.request("POST", f"{graph}/{ig_user_id}/media", data=data, timeout=60).json()["id"]

        deadline = time.time() + poll_seconds
        status = ""
        while time.time() < deadline:
            status = http.request("GET", f"{graph}/{container}",
                                  params={"fields": "status_code,status", "access_token": token}).json().get("status_code", "")
            if status == "FINISHED":
                break
            if status in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram container {status}")
            time.sleep(5)
        if status != "FINISHED":
            raise RuntimeError(f"Instagram container not ready after {poll_seconds}s (status={status or 'unknown'})")

        media_id = http.request("POST", f"{graph}/{ig_user_id}/media_publish",
                                data={"creation_id": container, "access_token": token}, timeout=60,
                                idempotent=False).json()["id"]
        permalink = ""
        try:
            permalink = http.request("GET", f"{graph}/{media_id}",
                                     params={"fields": "permalink", "access_token": token}, retries=2).json().get("permalink", "")
        except Exception:
            pass
        return PublishResult("instagram", True, post_id=media_id, url=permalink)
    except Exception as exc:
        log.error("instagram publish failed: %s", exc)
        return PublishResult("instagram", False, error=str(exc)[:800])


def _wait_finished(graph: str, container: str, token: str, poll_seconds: int) -> None:
    deadline = time.time() + poll_seconds
    status = ""
    while time.time() < deadline:
        status = http.request("GET", f"{graph}/{container}", retries=2,
                              params={"fields": "status_code,status", "access_token": token}).json().get("status_code", "")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram container {status}")
        time.sleep(10)
    raise RuntimeError(f"Instagram video not ready after {poll_seconds}s (status={status or 'unknown'})")


def _container_from_url(graph: str, ig_user_id: str, fields: dict, video_url: str) -> str:
    return http.request("POST", f"{graph}/{ig_user_id}/media", data=dict(fields, video_url=video_url),
                        timeout=60).json()["id"]


def _container_resumable(graph: str, graph_version: str, ig_user_id: str, fields: dict, token: str,
                         video_path: Path) -> str:
    data = video_path.read_bytes()
    created = http.request("POST", f"{graph}/{ig_user_id}/media", data=dict(fields, upload_type="resumable"),
                           timeout=60).json()
    container = created["id"]
    upload_uri = created.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{graph_version}/{container}"
    http.request("POST", upload_uri, data=data, timeout=300, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data))})
    return container


def publish_reel(*, graph_version: str, ig_user_id: str, token: str | None, caption: str, video_path: Path | None,
                 video_url: str = "", thumb_offset_ms: int | None = None, poll_seconds: int = 600) -> PublishResult:
    """Publish an MP4 as a Reel.

    Preferred: Instagram downloads the video from a public URL (video_url, our
    GitHub Pages site). Fallback: resumable upload of the local file to
    rupload.facebook.com (Meta's upload host sometimes answers it with
    ProcessingFailedError, so it is only the backup).
      1. POST /{ig-user-id}/media  media_type=REELS, caption, video_url  (or upload_type=resumable + upload)
      2. GET  /{id}?fields=status_code  until FINISHED, then POST /{ig-user-id}/media_publish
    """
    graph = f"https://graph.facebook.com/{graph_version}"
    try:
        if not token:
            raise RuntimeError("META_ACCESS_TOKEN is not set")
        fields = {"media_type": "REELS", "caption": caption, "share_to_feed": "true", "access_token": token}
        if thumb_offset_ms is not None:
            fields["thumb_offset"] = str(int(thumb_offset_ms))
        errors = []
        container = ""
        if video_url:
            try:
                container = _container_from_url(graph, ig_user_id, fields, video_url)
                _wait_finished(graph, container, token, poll_seconds)
            except Exception as exc:
                errors.append(f"from URL: {exc}")
                log.warning("instagram reel from URL failed (%s); trying direct upload", exc)
                container = ""
        if not container:
            if not video_path or not video_path.exists():
                raise RuntimeError("; ".join(errors) or "no video file or URL")
            try:
                container = _container_resumable(graph, graph_version, ig_user_id, fields, token, video_path)
                _wait_finished(graph, container, token, poll_seconds)
            except Exception as exc:
                errors.append(f"direct upload: {exc}")
                raise RuntimeError(" | ".join(errors))
        media_id = http.request("POST", f"{graph}/{ig_user_id}/media_publish",
                                data={"creation_id": container, "access_token": token}, timeout=60,
                                idempotent=False).json()["id"]
        permalink = ""
        try:
            permalink = http.request("GET", f"{graph}/{media_id}",
                                     params={"fields": "permalink", "access_token": token}, retries=2).json().get("permalink", "")
        except Exception:
            pass
        return PublishResult("instagram", True, post_id=media_id, url=permalink)
    except Exception as exc:
        log.error("instagram reel publish failed: %s", exc)
        return PublishResult("instagram", False, error=str(exc)[:800])
