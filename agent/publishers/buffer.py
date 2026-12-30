"""TikTok and YouTube Shorts, posted through Buffer (https://buffer.com).

Why not directly?
  TikTok   only shows posts to the public when they come from an app TikTok has
           reviewed, and its review rules turn away apps made for personal use.
           Buffer is an approved app, and its API is part of the free plan.
  YouTube  could be done directly, but needs a Google Cloud project. Going
           through Buffer too means one sign-up and one key for both.

API: GraphQL, POST https://api.buffer.com, header "Authorization: Bearer <key>".
  1. account { organizations } -> channels(organizationId)   find the channel
  2. createPost  mode=shareNow, schedulingType=automatic     Buffer downloads the
     video from our public GitHub Pages link
  3. post(id) until its status is "sent" or "error"

Nothing here runs until the BUFFER_API_KEY secret exists.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from .. import http
from ..models import PublishResult

log = logging.getLogger(__name__)

API = "https://api.buffer.com"
DASHBOARD = "https://publish.buffer.com"
NAMES = {"youtube": "YouTube", "tiktok": "TikTok"}
YOUTUBE_TITLE_LIMIT = 100
YOUTUBE_TEXT_LIMIT = 4900      # YouTube allows 5,000 bytes
TIKTOK_TEXT_LIMIT = 2200

POST_FIELDS = "id status externalLink error { message }"

# The input fields this module sends; checked against Buffer's live schema by
# "python -m agent.main check-buffer" so a change at Buffer is found before a post fails.
USED_FIELDS = {
    "CreatePostInput": {"text", "channelId", "schedulingType", "mode", "assets", "metadata"},
    "YoutubePostMetadataInput": {"title", "categoryId", "privacy", "madeForKids", "isAiGenerated"},
    "TikTokPostMetadataInput": {"isAiGenerated"},
    "PostInput": {"id"},
}


class BufferError(RuntimeError):
    """A problem with a message the owner can act on."""


@dataclass
class Channel:
    id: str
    name: str
    service: str
    connected: bool = True
    locked: bool = False
    organization: str = ""


def _gql(api_key: str | None, query: str, variables: dict[str, Any] | None = None, *,
         idempotent: bool = True, timeout: float = 45) -> dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        body = http.request("POST", API, headers=headers, json={"query": query, "variables": variables or {}},
                            timeout=timeout, idempotent=idempotent).json()
    except http.HttpError as exc:
        if exc.status in (401, 403):
            raise BufferError(
                f"Buffer refused the API key (HTTP {exc.status}). Make a new key at {DASHBOARD}/settings/api and "
                "update the BUFFER_API_KEY secret on GitHub.") from exc
        raise
    if body.get("errors"):
        first = body["errors"][0]
        code = str((first.get("extensions") or {}).get("code", ""))
        message = first.get("message", "unknown error")
        if code.upper() in ("UNAUTHENTICATED", "UNAUTHORIZED", "FORBIDDEN"):
            raise BufferError(f"Buffer refused the API key ({message}). Make a new key at {DASHBOARD}/settings/api "
                              "and update the BUFFER_API_KEY secret on GitHub.")
        raise BufferError(f"Buffer answered with an error: {message}")
    return body.get("data") or {}


def list_channels(api_key: str) -> list[Channel]:
    """Every social account connected to this Buffer account."""
    orgs = (_gql(api_key, "query Orgs { account { organizations { id name } } }")
            .get("account") or {}).get("organizations") or []
    out: list[Channel] = []
    for org in orgs:
        data = _gql(api_key, "query Channels($input: ChannelsInput!) { channels(input: $input) "
                             "{ id name service isDisconnected isLocked } }",
                    {"input": {"organizationId": org["id"]}})
        for c in data.get("channels") or []:
            out.append(Channel(id=c["id"], name=c.get("name") or "", service=str(c.get("service", "")).lower(),
                               connected=not c.get("isDisconnected"), locked=bool(c.get("isLocked")),
                               organization=org.get("name") or ""))
    return out


def pick_channel(channels: list[Channel], service: str, wanted: str = "") -> Channel:
    """The channel to post to. `wanted` is a channel id or name, only needed when
    more than one account of the same service is connected."""
    label = NAMES.get(service, service)
    mine = [c for c in channels if c.service == service]
    if not mine:
        raise BufferError(f"No {label} account is connected in Buffer yet. Connect it at {DASHBOARD} (Channels), "
                          f"or turn {label} off in config/settings.yaml (platforms: {service}: enabled: false).")
    if wanted:
        key = wanted.strip().lstrip("@").lower()
        mine = [c for c in mine if c.id == wanted.strip() or c.name.lstrip("@").lower() == key]
        if not mine:
            raise BufferError(f"Buffer has no {label} account called '{wanted}' (config/settings.yaml, buffer: channels).")
    elif len(mine) > 1:
        names = ", ".join(c.name for c in mine)
        raise BufferError(f"Buffer has {len(mine)} {label} accounts ({names}). Put the name of the right one in "
                          f"config/settings.yaml (buffer: channels: {service}).")
    channel = mine[0]
    if not channel.connected:
        raise BufferError(f"Buffer lost its connection to {label} ({channel.name}). Open {DASHBOARD}, "
                          "go to Channels and reconnect it.")
    if channel.locked:
        raise BufferError(f"{label} ({channel.name}) is locked in Buffer (usually the plan's channel limit). "
                          f"Open {DASHBOARD}, go to Channels and unlock it or remove a channel you don't use.")
    return channel


def youtube_title(title: str) -> str:
    """YouTube: at most 100 characters and no angle brackets."""
    t = " ".join(title.replace("<", "").replace(">", "").split())
    if len(t) > YOUTUBE_TITLE_LIMIT:
        t = t[:YOUTUBE_TITLE_LIMIT - 1].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return t


def _fit(text: str, limit: int) -> str:
    """Shorten to the platform's limit at a line break, keeping the hashtags line."""
    if len(text) <= limit:
        return text
    body, _, last = text.rpartition("\n\n")
    tail = "\n\n" + last if last.startswith("#") else ""
    keep = (body if tail else text)[:limit - len(tail) - 1]
    return keep.rsplit("\n", 1)[0].rstrip() + "…" + tail


def build_input(service: str, channel_id: str, *, text: str, video_url: str, title: str, category_id: str,
                privacy: str, ai_generated: bool, cover_ms: int | None) -> dict[str, Any]:
    video: dict[str, Any] = {"url": video_url}
    if service == "youtube":
        text = _fit(text.replace("<", "").replace(">", ""), YOUTUBE_TEXT_LIMIT)
        metadata = {"youtube": {"title": youtube_title(title) or "Cybersecurity, made simple",
                                "categoryId": str(category_id), "privacy": privacy, "madeForKids": False,
                                "isAiGenerated": ai_generated}}
    elif service == "tiktok":
        text = _fit(text, TIKTOK_TEXT_LIMIT)
        metadata = {"tiktok": {"isAiGenerated": ai_generated}}
        if cover_ms is not None:                     # cover frame; Buffer ignores/refuses it for YouTube
            video["metadata"] = {"thumbnailOffset": int(cover_ms)}
    else:
        raise ValueError(f"unsupported service {service}")
    return {"text": text, "channelId": channel_id, "schedulingType": "automatic", "mode": "shareNow",
            "assets": [{"video": video}], "metadata": metadata}


def _wait(seconds: float) -> None:
    time.sleep(seconds)


def _follow(api_key: str, post: dict[str, Any], poll_seconds: int) -> dict[str, Any]:
    """Ask Buffer for the post until it is sent or failed. Errors while asking are
    ignored: Buffer already has the post, so it must never be sent again."""
    waited, step = 0, 10
    link_tries = 0
    while waited < poll_seconds:
        status = post.get("status")
        if status == "error":
            return post
        if status == "sent" and (post.get("externalLink") or link_tries >= 3):
            return post
        if status == "sent":
            link_tries += 1
        _wait(step)
        waited += step
        step = min(60, step + 10)
        try:
            data = _gql(api_key, f"query Post($input: PostInput!) {{ post(input: $input) {{ {POST_FIELDS} }} }}",
                        {"input": {"id": post["id"]}})
            post = data.get("post") or post
        except Exception as exc:
            log.warning("could not read the Buffer post status yet: %s", exc)
    return post


def publish_video(*, service: str, api_key: str | None, text: str, video_url: str, title: str = "",
                  category_id: str = "27", privacy: str = "public", ai_generated: bool = True,
                  cover_ms: int | None = None, channel: str = "", poll_seconds: int = 480) -> PublishResult:
    """Post one public video link to YouTube (as a Short) or TikTok, right away."""
    label = NAMES.get(service, service)
    try:
        if not api_key:
            raise BufferError("BUFFER_API_KEY is not set")
        if not video_url.startswith("https://"):
            raise BufferError("Buffer needs a public https link to the video (GitHub Pages)")
        try:
            http.request("HEAD", video_url, retries=3)
        except Exception as exc:
            raise BufferError(f"the video is not online at {video_url} ({exc})") from exc

        target = pick_channel(list_channels(api_key), service, channel)
        payload = build_input(service, target.id, text=text, video_url=video_url, title=title,
                              category_id=category_id, privacy=privacy, ai_generated=ai_generated, cover_ms=cover_ms)
        data = _gql(api_key,
                    "mutation CreatePost($input: CreatePostInput!) { createPost(input: $input) { __typename "
                    f"... on PostActionSuccess {{ post {{ {POST_FIELDS} }} }} "
                    "... on MutationError { message } } }",
                    {"input": payload}, idempotent=False, timeout=90)
        answer = data.get("createPost") or {}
        post = answer.get("post")
        if not post or not post.get("id"):
            raise BufferError(f"Buffer did not accept the video: {answer.get('message') or 'no reason given'}")
    except Exception as exc:
        log.error("%s publish failed: %s", service, exc)
        return PublishResult(service, False, error=str(exc)[:800])

    post = _follow(api_key, post, poll_seconds)
    status, link = post.get("status"), post.get("externalLink") or ""
    if status == "error":
        reason = (post.get("error") or {}).get("message") or "no reason given"
        log.error("%s publish failed in Buffer: %s", service, reason)
        return PublishResult(service, False, post_id=post["id"],
                             error=f"{label} refused the video: {reason} (see {DASHBOARD})"[:800])
    if status != "sent":
        note = f"Buffer has the video but was still working on it (status: {status}). Check {DASHBOARD}."
        log.warning("%s: %s", service, note)
        return PublishResult(service, True, post_id=post["id"], url=link, error=note)
    return PublishResult(service, True, post_id=post["id"], url=link)


def schema_problems(api_key: str | None = None) -> list[str]:
    """Compare the fields we send with Buffer's live schema (read only, posts nothing)."""
    problems: list[str] = []
    for type_name, used in USED_FIELDS.items():
        data = _gql(api_key, "query T($name: String!) { __type(name: $name) { inputFields { name } } }",
                    {"name": type_name})
        found = data.get("__type")
        if not found:
            problems.append(f"Buffer no longer has the type {type_name}")
            continue
        missing = used - {f["name"] for f in found.get("inputFields") or []}
        if missing:
            problems.append(f"{type_name} no longer has: {', '.join(sorted(missing))}")
    return problems
