"""LinkedIn personal profile publisher (Posts API + Images API).

  1. POST /rest/images?action=initializeUpload  owner=urn:li:person:...  -> uploadUrl, image urn
  2. PUT  <uploadUrl>  (the JPEG bytes)
  3. POST /rest/posts  author, commentary, visibility, distribution, content.media.id
Every call sends LinkedIn-Version: YYYYMM and X-Restli-Protocol-Version: 2.0.0.
Needs the w_member_social scope ("Share on LinkedIn" product).

`commentary` uses LinkedIn's "little text" format, where | { } @ [ ] ( ) < > # \\ * _ ~
are markup. Our text is escaped so it publishes exactly as written, and the
hashtags are added with LinkedIn's hashtag template so they stay clickable.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from urllib.parse import quote

from .. import http
from ..models import PublishResult

log = logging.getLogger(__name__)
API = "https://api.linkedin.com/rest"
RESERVED = re.compile(r"[\\|{}@\[\]()<>#*_~]")


def escape_little_text(text: str) -> str:
    return RESERVED.sub(lambda m: "\\" + m.group(0), text)


def hashtag_markup(tag: str) -> str:
    word = re.sub(r"[^A-Za-z0-9_]", "", tag.lstrip("#"))
    word = word.replace("_", "\\_")
    return "{hashtag|\\#|" + word + "}"


def build_commentary(body: str, hashtags: list[str]) -> str:
    text = escape_little_text(body)
    if hashtags:
        text += "\n\n" + " ".join(hashtag_markup(t) for t in hashtags)
    return text


def _headers(token: str, version: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "LinkedIn-Version": version,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }


def publish(*, token: str | None, person_urn: str | None, version: str, body: str, hashtags: list[str],
            image_path: Path | None, alt_text: str = "") -> PublishResult:
    try:
        if not token or not person_urn:
            raise RuntimeError("LINKEDIN_ACCESS_TOKEN and LINKEDIN_PERSON_URN must be set")
        if not person_urn.startswith("urn:li:person:"):
            raise RuntimeError("LINKEDIN_PERSON_URN must look like urn:li:person:XXXX")
        headers = _headers(token, version)

        post: dict = {
            "author": person_urn,
            "commentary": build_commentary(body, hashtags),
            "visibility": "PUBLIC",
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }

        if image_path and image_path.exists():
            init = http.request("POST", f"{API}/images?action=initializeUpload", headers=dict(headers),
                                json={"initializeUploadRequest": {"owner": person_urn}}).json()["value"]
            http.request("PUT", init["uploadUrl"], data=image_path.read_bytes(),
                         headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
                         expected=(200, 201), timeout=90)
            media = {"id": init["image"]}
            if alt_text:
                media["altText"] = alt_text[:300]
            post["content"] = {"media": media}

        resp = http.request("POST", f"{API}/posts", headers=dict(headers), json=post, expected=(201,),
                            idempotent=False)
        urn = resp.headers.get("x-restli-id", "")
        url = f"https://www.linkedin.com/feed/update/{quote(urn, safe=':')}/" if urn else ""
        return PublishResult("linkedin", True, post_id=urn, url=url)
    except Exception as exc:
        log.error("linkedin publish failed: %s", exc)
        return PublishResult("linkedin", False, error=str(exc)[:800])
