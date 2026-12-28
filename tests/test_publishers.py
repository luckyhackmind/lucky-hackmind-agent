"""Publishers and the publish step, against a fake HTTP layer (no real API calls)."""
import json
import shutil
from types import SimpleNamespace

import pytest

from agent import http
from agent.publishers import facebook, instagram, linkedin
from conftest import ROOT


class FakeResp:
    def __init__(self, data=None, status=200, headers=None):
        self._data = data or {}
        self.status_code = status
        self.headers = headers or {}
        self.text = json.dumps(self._data)

    def json(self):
        return self._data


@pytest.fixture
def calls(monkeypatch):
    log = []
    routes = []

    def fake_request(method, url, **kw):
        log.append(SimpleNamespace(method=method, url=url, **kw))
        for m, needle, resp in routes:
            if m == method and needle in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"unexpected call {method} {url}")

    monkeypatch.setattr(http, "request", fake_request)
    return SimpleNamespace(log=log, routes=routes)


def test_facebook_gets_page_token_then_posts_photo(calls):
    calls.routes += [("GET", "/123", FakeResp({"access_token": "PAGE"})),
                     ("POST", "/123/photos", FakeResp({"id": "p1", "post_id": "123_9"}))]
    r = facebook.publish(graph_version="v27.0", page_id="123", text="hi", image_url="https://x/c.jpg", user_token="USER")
    assert r.ok and r.post_id == "123_9"
    post = calls.log[1]
    assert post.data["access_token"] == "PAGE" and post.data["url"] == "https://x/c.jpg" and post.data["message"] == "hi"
    assert post.idempotent is False                  # never retried in a way that could double-post


def test_instagram_container_status_publish(calls, monkeypatch):
    monkeypatch.setattr(instagram.time, "sleep", lambda s: None)
    calls.routes += [("POST", "/77/media_publish", FakeResp({"id": "M1"})),
                     ("POST", "/77/media", FakeResp({"id": "C1"})),
                     ("GET", "/C1", FakeResp({"status_code": "FINISHED"})),
                     ("GET", "/M1", FakeResp({"permalink": "https://instagram.com/p/x"}))]
    r = instagram.publish(graph_version="v27.0", ig_user_id="77", token="T", caption="cap",
                          image_url="https://x/c.jpg", alt_text="alt")
    assert r.ok and r.post_id == "M1" and r.url.startswith("https://instagram.com")
    create = calls.log[0]
    assert create.data["image_url"] == "https://x/c.jpg" and create.data["alt_text"] == "alt"


def test_instagram_failure_is_reported_not_raised(calls):
    calls.routes += [("POST", "/77/media", http.HttpError("bad token", 400))]
    r = instagram.publish(graph_version="v27.0", ig_user_id="77", token="T", caption="c", image_url="u")
    assert not r.ok and "bad token" in r.error


def test_linkedin_uploads_image_and_posts_with_version_headers(calls, tmp_path):
    img = tmp_path / "c.jpg"
    img.write_bytes(b"\xff\xd8jpeg")
    calls.routes += [("POST", "images?action=initializeUpload",
                      FakeResp({"value": {"uploadUrl": "https://upload.example/u", "image": "urn:li:image:I1"}})),
                     ("PUT", "upload.example", FakeResp(status=201)),
                     ("POST", "/rest/posts", FakeResp(status=201, headers={"x-restli-id": "urn:li:share:42"}))]
    r = linkedin.publish(token="T", person_urn="urn:li:person:abc", version="202611", body="Hello (world)",
                         hashtags=["#InfoSec"], image_path=img, alt_text="alt")
    assert r.ok and r.post_id == "urn:li:share:42" and "urn:li:share:42" in r.url
    post = calls.log[2]
    assert post.headers["LinkedIn-Version"] == "202611" and post.headers["X-Restli-Protocol-Version"] == "2.0.0"
    assert post.json["author"] == "urn:li:person:abc"
    assert post.json["content"]["media"]["id"] == "urn:li:image:I1"
    assert post.json["commentary"].startswith(r"Hello \(world\)") and "{hashtag|\\#|InfoSec}" in post.json["commentary"]


def test_linkedin_rejects_bad_urn():
    r = linkedin.publish(token="T", person_urn="12345", version="202611", body="x", hashtags=[], image_path=None)
    assert not r.ok and "urn:li:person" in r.error


# --------------------------------------------------------------------------
def test_publish_step_updates_state_once_and_isolates_failures(tmp_path, monkeypatch):
    """LIVE mode with fake publishers: one platform fails, the others still post,
    history + curriculum advance once, and a re-run only retries the failed one."""
    root = tmp_path / "repo"
    for d in ("config", "state", "assets"):
        shutil.copytree(ROOT / d, root / d)
    shutil.copytree(ROOT / "samples", root / "samples")
    # start from a clean state, whatever the real repo has already posted
    (root / "state" / "posted_history.json").write_text('{"items": []}')
    (root / "state" / "curriculum_progress.json").write_text('{"next_index": 0, "cycle": 1, "history": []}')
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("APPROVAL_MODE", "false")
    from agent import main as m
    from agent import config as config_mod
    monkeypatch.setattr(m, "load_config", lambda: config_mod.load_config(root))
    monkeypatch.setattr(m, "wait_for_url", lambda url, s: True)
    monkeypatch.setenv("PAGES_BASE_URL", "https://example.github.io/repo")
    sent = []
    monkeypatch.setattr(m.notify, "send_email", lambda *a, **k: sent.append(a[0]) or True)

    from agent.models import PublishResult
    calls = {"facebook": 0, "instagram": 0, "linkedin": 0}

    def fake(name, ok):
        def _pub(**kw):
            calls[name] += 1
            return PublishResult(name, ok, post_id=f"{name}-1", error="" if ok else "boom")
        return _pub

    monkeypatch.setattr(m, "make_daily_video", lambda cfg, draft, out: {"status": "off"})
    monkeypatch.setattr(m.facebook, "publish", fake("facebook", True))
    monkeypatch.setattr(m.instagram, "publish", fake("instagram", False))
    monkeypatch.setattr(m.linkedin, "publish", fake("linkedin", True))

    sample = root / "samples" / "2026-12-06"
    args = ["run", "--date", "2026-12-06", "--fixture", str(sample / "research_fixture.json"),
            "--components", str(sample / "components.json"), "--no-email"]
    assert m.main(args) == 0
    progress = json.loads((root / "state" / "curriculum_progress.json").read_text())
    history = json.loads((root / "state" / "posted_history.json").read_text())
    assert progress["next_index"] == 1
    assert sum(1 for h in history["items"] if h["type"] == "tool") == 1
    assert any("instagram" in s for s in sent)            # failure email

    # re-run publish: only the failed platform is retried; state does not double-advance
    monkeypatch.setattr(m.instagram, "publish", fake("instagram", True))
    assert m.main(["publish", "--date", "2026-12-06", "--no-email"]) == 0
    assert calls == {"facebook": 1, "instagram": 2, "linkedin": 1}
    assert json.loads((root / "state" / "curriculum_progress.json").read_text())["next_index"] == 1
    log = json.loads((root / "logs" / "2026-12-06.json").read_text())
    assert {r["platform"] for r in log["results"] if r["ok"]} == {"facebook", "instagram", "linkedin"}


def test_health_check_names_meta_app_block(calls, monkeypatch):
    from datetime import datetime, timezone
    from agent import token_health
    from agent.config import load_config
    monkeypatch.setenv("META_ACCESS_TOKEN", "T")
    blocked = http.HttpError('HTTP 400: {"error":{"message":"API access blocked.","code":200,"error_subcode":5258005}}', 400)
    calls.routes += [("GET", "/debug_token", blocked), ("GET", "/me", blocked)]
    warnings = token_health.check_meta(load_config(ROOT), datetime.now(timezone.utc))
    assert len(warnings) == 1 and "BLOCKED" in warnings[0] and "phone number" in warnings[0]
