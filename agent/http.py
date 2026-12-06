"""HTTP helper with retries and exponential backoff."""
from __future__ import annotations

import logging
import random
import time
from typing import Any

import requests

log = logging.getLogger(__name__)

USER_AGENT = "LuckyHackmindAgent/1.0 (+https://github.com; daily security digest bot)"
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


def request(
    method: str,
    url: str,
    *,
    retries: int = 4,
    backoff: float = 2.0,
    timeout: float = 30.0,
    expected: tuple[int, ...] = (200, 201, 202, 204),
    session: requests.Session | None = None,
    idempotent: bool = True,
    **kwargs: Any,
) -> requests.Response:
    """Send a request, retrying network errors and 408/429/5xx with backoff.

    Non-retryable errors (e.g. 400, 401, 403) raise HttpError immediately so a
    bad token fails fast instead of hammering the API.

    idempotent=False is used for the final "create the post" calls. Those are
    only retried when we know the request did NOT go through (could not
    connect, 429 rate limit, 503 unavailable), so a slow response never turns
    into a duplicate post.
    """
    sess = session or requests
    headers = kwargs.pop("headers", None) or {}
    headers.setdefault("User-Agent", USER_AGENT)
    retry_statuses = RETRY_STATUSES if idempotent else {429, 503}
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            resp = sess.request(method, url, headers=headers, timeout=timeout, **kwargs)
        except requests.RequestException as exc:  # network problem -> retry
            last_exc = exc
            log.warning("%s %s failed (attempt %d/%d): %s", method, _safe(url), attempt, retries, exc)
            if not idempotent and not isinstance(exc, requests.ConnectionError):
                break  # it may have been sent; don't risk a duplicate post
            if not idempotent and isinstance(exc, requests.ConnectionError) and "timed out" in str(exc).lower():
                break
        else:
            if resp.status_code in expected:
                return resp
            if resp.status_code in retry_statuses and attempt < retries:
                wait = _retry_after(resp) or backoff ** attempt + random.uniform(0, 1)
                log.warning("%s %s -> HTTP %s, retrying in %.1fs", method, _safe(url), resp.status_code, wait)
                time.sleep(wait)
                continue
            raise HttpError(
                f"{method} {_safe(url)} -> HTTP {resp.status_code}: {resp.text[:500]}",
                status=resp.status_code,
                body=resp.text,
            )
        if attempt < retries:
            time.sleep(backoff ** attempt + random.uniform(0, 1))
    raise HttpError(f"{method} {_safe(url)} failed after {retries} attempts: {last_exc}")


def _retry_after(resp: requests.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    try:
        return min(float(value), 120.0) if value else None
    except ValueError:
        return None


def _safe(url: str) -> str:
    """Strip query strings from logged URLs so tokens never reach the logs."""
    return url.split("?", 1)[0]
