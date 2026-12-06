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
