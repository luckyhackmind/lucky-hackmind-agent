"""Get (or renew) your LinkedIn access token and person URN. Run on YOUR computer.

    python scripts/linkedin_auth.py

Before running:
  1. In your LinkedIn app (https://www.linkedin.com/developers/apps) > Auth tab,
     add this redirect URL:  http://localhost:8765/callback
  2. Put LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET in your .env file.

The script opens your browser, you click "Allow", and it prints the values to
copy into GitHub Secrets. LinkedIn access tokens last 60 days, so you will
repeat this about every 2 months (the agent emails you 7 days before).
"""
from __future__ import annotations

import http.server
import json
import secrets
import sys
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agent.config import load_dotenv  # noqa: E402

import os  # noqa: E402

REDIRECT = "http://localhost:8765/callback"
SCOPES = "openid profile w_member_social"


def main() -> int:
    load_dotenv()
    cid, secret = os.environ.get("LINKEDIN_CLIENT_ID"), os.environ.get("LINKEDIN_CLIENT_SECRET")
    if not cid or not secret:
        print("Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET in .env first.")
        return 1

    state = secrets.token_urlsafe(16)
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            result.update({k: v[0] for k, v in qs.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Done. You can close this tab and go back to the terminal.</h2>".encode())

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("localhost", 8765), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    url = "https://www.linkedin.com/oauth/v2/authorization?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": cid, "redirect_uri": REDIRECT, "state": state, "scope": SCOPES})
    print("Opening your browser to sign in to LinkedIn...\nIf it does not open, visit:\n" + url)
    webbrowser.open(url)

    for _ in range(600):
        if result:
            break
        threading.Event().wait(0.5)
    server.server_close()
    if result.get("state") != state or "code" not in result:
        print("Sign-in failed or was cancelled:", result.get("error_description") or result.get("error") or "no code")
        return 1

    tok = requests.post("https://www.linkedin.com/oauth/v2/accessToken", data={
        "grant_type": "authorization_code", "code": result["code"], "redirect_uri": REDIRECT,
        "client_id": cid, "client_secret": secret}, timeout=30)
    tok.raise_for_status()
    data = tok.json()
    access = data["access_token"]
    expires = datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expires_in", 0)))

    me = requests.get("https://api.linkedin.com/v2/userinfo", headers={"Authorization": f"Bearer {access}"}, timeout=30)
    me.raise_for_status()
    sub = me.json()["sub"]

    print("\nSuccess! Add/update these GitHub Secrets (Settings > Secrets and variables > Actions):\n")
    print(f"LINKEDIN_ACCESS_TOKEN      = {access}")
    print(f"LINKEDIN_PERSON_URN        = urn:li:person:{sub}")
    print(f"LINKEDIN_TOKEN_EXPIRES_AT  = {expires.date().isoformat()}")
    if data.get("refresh_token"):
        print(f"(refresh token returned, valid {int(data.get('refresh_token_expires_in', 0)) // 86400} days; "
              "keep it safe, you can use it to renew without signing in)")
    print("\nAlso put them in your local .env if you test locally. Never commit .env.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
