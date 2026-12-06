"""Check your Meta token and find your Page ID and Instagram account ID.

    python scripts/meta_check.py

Needs META_ACCESS_TOKEN in .env (or the environment). Prints:
  * whether the token is valid, when it expires, and its permissions
  * the Facebook Pages it can manage (with their IDs)
  * the Instagram professional account linked to each Page (META_IG_USER_ID)
Nothing is posted.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import load_config  # noqa: E402


def main() -> int:
    cfg = load_config()
    token = os.environ.get("META_ACCESS_TOKEN")
    if not token:
        print("Set META_ACCESS_TOKEN in .env first.")
        return 1
    graph = f"https://graph.facebook.com/{cfg.get('apis.graph_api_version', 'v27.0')}"
    app = (os.environ.get("META_APP_ID"), os.environ.get("META_APP_SECRET"))
    inspector = f"{app[0]}|{app[1]}" if all(app) else token

    dbg = requests.get(f"{graph}/debug_token", params={"input_token": token, "access_token": inspector}, timeout=30).json()
    data = dbg.get("data", {})
    print("Token valid:   ", data.get("is_valid"), (data.get("error") or {}).get("message", ""))
    exp = int(data.get("expires_at") or 0)
    print("Expires:       ", "never" if exp == 0 else datetime.fromtimestamp(exp, tz=timezone.utc).isoformat())
    print("Token type:    ", data.get("type"))
    print("Permissions:   ", ", ".join(sorted(data.get("scopes", []))))
    need = {"pages_show_list", "pages_manage_posts", "pages_read_engagement", "instagram_basic", "instagram_content_publish"}
    missing = need - set(data.get("scopes", []))
    if missing:
        print("MISSING:       ", ", ".join(sorted(missing)))

    pages = requests.get(f"{graph}/me/accounts", params={"fields": "id,name,instagram_business_account{id,username}",
                                                         "access_token": token}, timeout=30).json()
    if "error" in pages:
        print("\nCould not list Pages:", pages["error"].get("message"))
        return 1
    print("\nPages this token can manage:")
    for p in pages.get("data", []):
        ig = p.get("instagram_business_account") or {}
        print(f"  {p['name']}\n    META_PAGE_ID    = {p['id']}")
        if ig:
            print(f"    META_IG_USER_ID = {ig['id']}   (@{ig.get('username', '?')})")
        else:
            print("    (no Instagram professional account linked to this Page)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
