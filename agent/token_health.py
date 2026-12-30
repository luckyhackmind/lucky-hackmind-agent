"""Token health check: warn ~7 days before LinkedIn's token expires, as soon as
the Meta token is invalid or close to expiry, and when Buffer (TikTok/YouTube)
refuses its key or loses its connection to a channel."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import http
from .config import Config
from .publishers import buffer

log = logging.getLogger(__name__)


META_BLOCKED_MSG = (
    "Meta has BLOCKED API access for your app (error 200 / subcode 5258005), so Facebook and Instagram "
    "posts will fail. This is a block on the Meta developer account, not a bad token: sign in at "
    "https://developers.facebook.com with the account that owns the app, look for a banner, 'Required actions' "
    "or 'Alert Inbox' item, and confirm your account details (usually your phone number). Do not create a new "
    "app or token; the current one starts working again once the block is lifted."
)


def _days_left(expires: datetime, now: datetime) -> float:
    return (expires - now).total_seconds() / 86400


def check_meta(cfg: Config, now: datetime, warn_days: int = 7) -> list[str]:
    token = cfg.secret("META_ACCESS_TOKEN") or cfg.secret("META_PAGE_ACCESS_TOKEN")
    if not token:
        return ["Meta: no META_ACCESS_TOKEN set (Facebook/Instagram will be skipped)."] if (
            cfg.platform_enabled("facebook") or cfg.platform_enabled("instagram")) else []
    graph = f"https://graph.facebook.com/{cfg.get('apis.graph_api_version', 'v27.0')}"
    app_id, app_secret = cfg.secret("META_APP_ID"), cfg.secret("META_APP_SECRET")
    inspector = f"{app_id}|{app_secret}" if app_id and app_secret else token
    try:
        data = http.request("GET", f"{graph}/debug_token",
                            params={"input_token": token, "access_token": inspector}, retries=3).json().get("data", {})
    except Exception as exc:
        if "5258005" in str(exc) or "API access blocked" in str(exc):
            return [META_BLOCKED_MSG]
        # fall back to a simple call; error 190 means the token is dead
        try:
            http.request("GET", f"{graph}/me", params={"fields": "id", "access_token": token}, retries=2)
            return []
        except Exception as exc2:
            if "5258005" in str(exc2) or "API access blocked" in str(exc2):
                return [META_BLOCKED_MSG]
            return [f"Meta token looks INVALID: {exc2}"[:400] if "190" in str(exc2) else f"Meta token check failed: {exc}"[:400]]
    warnings: list[str] = []
    if not data.get("is_valid", False):
        msg = (data.get("error") or {}).get("message", "is_valid=false")
        warnings.append(f"Meta token is INVALID: {msg}. Generate a new one (README, step 2).")
    expires = int(data.get("expires_at") or 0)
    if expires:  # 0 means never expires (system user token)
        left = _days_left(datetime.fromtimestamp(expires, tz=timezone.utc), now)
        if left <= warn_days:
            warnings.append(f"Meta token expires in {left:.1f} days. Renew it (README, step 2).")
    needed = {"pages_manage_posts", "instagram_content_publish"}
    scopes = set(data.get("scopes") or [])
    if scopes and not needed <= scopes:
        warnings.append(f"Meta token is missing permissions: {sorted(needed - scopes)}")
    return warnings


def check_linkedin(cfg: Config, now: datetime, warn_days: int = 7) -> list[str]:
    if not cfg.platform_enabled("linkedin"):
        return []
    token = cfg.secret("LINKEDIN_ACCESS_TOKEN")
    if not token:
        return ["LinkedIn: no LINKEDIN_ACCESS_TOKEN set (LinkedIn will be skipped)."]
    expires_at: datetime | None = None
    cid, secret = cfg.secret("LINKEDIN_CLIENT_ID"), cfg.secret("LINKEDIN_CLIENT_SECRET")
    if cid and secret:
        try:
            data = http.request("POST", "https://www.linkedin.com/oauth/v2/introspectToken",
                                data={"token": token, "client_id": cid, "client_secret": secret}, retries=3).json()
            if data.get("active") is False:
                return ["LinkedIn token is NOT active (expired or revoked). Run scripts/linkedin_auth.py (README, step 3)."]
            if data.get("expires_at"):
                expires_at = datetime.fromtimestamp(int(data["expires_at"]), tz=timezone.utc)
        except Exception as exc:
            log.warning("LinkedIn introspection failed: %s", exc)
    if expires_at is None:
        raw = cfg.secret("LINKEDIN_TOKEN_EXPIRES_AT")
        if raw:
            try:
                expires_at = datetime.fromisoformat(raw).replace(tzinfo=timezone.utc) if len(raw) == 10 else \
                    datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                return [f"LINKEDIN_TOKEN_EXPIRES_AT is not a date (use YYYY-MM-DD): {raw!r}"]
    if expires_at is None:
        return ["LinkedIn token expiry unknown: set LINKEDIN_CLIENT_ID/SECRET or LINKEDIN_TOKEN_EXPIRES_AT."]
    left = _days_left(expires_at, now)
    if left <= 0:
        return [f"LinkedIn token EXPIRED on {expires_at.date()}. Run scripts/linkedin_auth.py (README, step 3)."]
    if left <= warn_days:
        return [f"LinkedIn token expires in {left:.1f} days ({expires_at.date()}). "
                "Run scripts/linkedin_auth.py and update the GitHub secrets (README, step 3)."]
    return []


def check_buffer(cfg: Config) -> list[str]:
    """TikTok and YouTube. Silent until BUFFER_API_KEY is set: they are optional."""
    key = cfg.secret("BUFFER_API_KEY")
    wanted = [p for p in ("youtube", "tiktok") if cfg.platform_enabled(p)]
    if not key or not wanted:
        return []
    try:
        channels = buffer.list_channels(key)
    except Exception as exc:
        return [f"TikTok/YouTube: {exc}"[:400]]
    warnings = []
    for p in wanted:
        try:
            buffer.pick_channel(channels, p, str(cfg.get(f"buffer.channels.{p}", "") or ""))
        except buffer.BufferError as exc:
            warnings.append(str(exc))
    return warnings


def run_health(cfg: Config, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(timezone.utc)
    return check_meta(cfg, now) + check_linkedin(cfg, now) + check_buffer(cfg)


def expires_on(days: int, now: datetime | None = None) -> str:
    return ((now or datetime.now(timezone.utc)) + timedelta(days=days)).date().isoformat()
