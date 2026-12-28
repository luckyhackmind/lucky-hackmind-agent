"""Facebook Page publisher (Meta Graph API, Pages API).

Posts the card image with the full text as one photo post:
  POST /{page-id}/photos  url=<public image url>, message=<text>
Needs a Page access token with pages_manage_posts (+ pages_read_engagement).
The token is either given directly (META_PAGE_ACCESS_TOKEN) or derived from
the system-user / user token: GET /{page-id}?fields=access_token
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from .. import http
from ..models import PublishResult

log = logging.getLogger(__name__)


def get_page_token(graph: str, page_id: str, user_token: str) -> str:
    resp = http.request("GET", f"{graph}/{page_id}", params={"fields": "access_token", "access_token": user_token})
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("Could not get a Page access token: the token is missing pages_* permissions "
                           "or has no access to this Page")
    return token


def publish(*, graph_version: str, page_id: str, text: str, image_url: str,
            user_token: str | None = None, page_token: str | None = None) -> PublishResult:
    graph = f"https://graph.facebook.com/{graph_version}"
    try:
        if not page_token:
            if not user_token:
                raise RuntimeError("META_ACCESS_TOKEN (or META_PAGE_ACCESS_TOKEN) is not set")
            page_token = get_page_token(graph, page_id, user_token)
        resp = http.request(
            "POST", f"{graph}/{page_id}/photos",
            data={"url": image_url, "message": text, "published": "true", "access_token": page_token},
            timeout=60, idempotent=False,
        )
        data = resp.json()
        post_id = data.get("post_id") or data.get("id", "")
        return PublishResult("facebook", True, post_id=post_id,
                             url=f"https://www.facebook.com/{post_id}" if post_id else "")
    except Exception as exc:
        log.error("facebook publish failed: %s", exc)
        return PublishResult("facebook", False, error=str(exc)[:800])


def publish_reel(*, graph_version: str, page_id: str, video_path: Path, description: str, title: str = "",
                 user_token: str | None = None, page_token: str | None = None,
                 poll_seconds: int = 300) -> PublishResult:
    """Publish a vertical video as a Facebook Page Reel (Reels Publishing API).

      1. POST /{page-id}/video_reels  upload_phase=start                 -> video_id, upload_url
      2. POST <upload_url> (rupload.facebook.com)  headers offset, file_size, body = the MP4 bytes
      3. POST /{page-id}/video_reels  upload_phase=finish, video_state=PUBLISHED, description
    Reels: 9:16, 3-90 s, H.264 + AAC 48 kHz. Needs a Page token with pages_manage_posts.
    """
    graph = f"https://graph.facebook.com/{graph_version}"
    try:
        if not page_token:
            if not user_token:
                raise RuntimeError("META_ACCESS_TOKEN (or META_PAGE_ACCESS_TOKEN) is not set")
            page_token = get_page_token(graph, page_id, user_token)
        data = video_path.read_bytes()
        start = http.request("POST", f"{graph}/{page_id}/video_reels",
                             data={"upload_phase": "start", "access_token": page_token}).json()
        video_id = start["video_id"]
        upload_url = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{graph_version}/{video_id}"
        http.request("POST", upload_url, data=data, timeout=300, headers={
            "Authorization": f"OAuth {page_token}", "offset": "0", "file_size": str(len(data)),
            "Content-Type": "application/octet-stream"})
        fields = {"upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                  "description": description, "access_token": page_token}
        if title:
            fields["title"] = title
        http.request("POST", f"{graph}/{page_id}/video_reels", data=fields, timeout=60, idempotent=False)

        # Processing continues after "finish"; report a failure if Meta rejects the video.
        deadline = time.time() + poll_seconds
        while time.time() < deadline:
            st = http.request("GET", f"{graph}/{video_id}", retries=2,
                              params={"fields": "status", "access_token": page_token}).json().get("status", {})
            phases = [st.get(k, {}) for k in ("uploading_phase", "processing_phase", "publishing_phase")]
            errors = [ph.get("error", {}).get("message") for ph in phases if ph.get("status") == "error"]
            if errors or st.get("video_status") == "error":
                raise RuntimeError(f"Facebook rejected the reel: {errors or st}")
            if phases[2].get("status") == "complete" or st.get("video_status") == "ready":
                break
            time.sleep(10)
        return PublishResult("facebook", True, post_id=video_id, url=f"https://www.facebook.com/reel/{video_id}")
    except Exception as exc:
        log.error("facebook reel publish failed: %s", exc)
        return PublishResult("facebook", False, error=str(exc)[:800])
