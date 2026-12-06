"""Facebook Page publisher (Meta Graph API, Pages API).

Posts the card image with the full text as one photo post:
  POST /{page-id}/photos  url=<public image url>, message=<text>
Needs a Page access token with pages_manage_posts (+ pages_read_engagement).
The token is either given directly (META_PAGE_ACCESS_TOKEN) or derived from
the system-user / user token: GET /{page-id}?fields=access_token
"""
from __future__ import annotations

import logging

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
