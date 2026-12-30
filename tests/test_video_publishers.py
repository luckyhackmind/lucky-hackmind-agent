"""Video publishing flows, with the network replaced by a fake."""
from __future__ import annotations

import json

import pytest

from agent import http
from agent.publishers import facebook, instagram, linkedin


class Resp:
    def __init__(self, data=None, headers=None):
        self._data, self.headers = data or {}, headers or {}

    def json(self):
        return self._data


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(bytes(range(256)) * 40)   # 10,240 bytes
    return p


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)


def test_linkedin_uploads_parts_in_order_and_posts_video(monkeypatch, video):
    calls = []

    def fake(method, url, **kw):
        calls.append((method, url, kw))
        if "initializeUpload" in url:
            return Resp({"value": {"video": "urn:li:video:V1", "uploadToken": "tok", "uploadInstructions": [
                {"uploadUrl": "https://up/1", "firstByte": 0, "lastByte": 4999},
                {"uploadUrl": "https://up/2", "firstByte": 5000, "lastByte": 10239}]}})
        if url.startswith("https://up/"):
            return Resp(headers={"ETag": "etag-" + url[-1]})
        if url.endswith("/videos/urn%3Ali%3Avideo%3AV1"):
            return Resp({"status": "AVAILABLE"})
        if url.endswith("/posts"):
            return Resp(headers={"x-restli-id": "urn:li:share:9"})
        return Resp({})

    monkeypatch.setattr(http, "request", fake)
    r = linkedin.publish_video(token="t", person_urn="urn:li:person:abc", version="202611", body="Hi (test)",
                               hashtags=["#CyberSecurity"], video_path=video, title="T")
    assert r.ok and r.post_id == "urn:li:share:9"
    puts = [c for c in calls if c[0] == "PUT"]
    assert [len(c[2]["data"]) for c in puts] == [5000, 5240]
    fin = next(c for c in calls if "finalizeUpload" in c[1])[2]["json"]["finalizeUploadRequest"]
    assert fin == {"video": "urn:li:video:V1", "uploadToken": "tok", "uploadedPartIds": ["etag-1", "etag-2"]}
    post = next(c for c in calls if c[1].endswith("/posts"))[2]["json"]
    assert post["content"]["media"] == {"id": "urn:li:video:V1", "title": "T"}
    assert post["commentary"].startswith("Hi \\(test\\)")


def test_linkedin_video_processing_failure_is_reported(monkeypatch, video):
    def fake(method, url, **kw):
        if "initializeUpload" in url:
            return Resp({"value": {"video": "urn:li:video:V1", "uploadInstructions": [
                {"uploadUrl": "https://up/1", "firstByte": 0, "lastByte": 10239}]}})
        if url.startswith("https://up/"):
            return Resp(headers={"ETag": "e"})
        if "finalizeUpload" in url:
            return Resp({})
        if "/videos/" in url:
            return Resp({"status": "PROCESSING_FAILED", "processingFailureReason": "bad codec"})
        raise AssertionError("must not create a post")

    monkeypatch.setattr(http, "request", fake)
    r = linkedin.publish_video(token="t", person_urn="urn:li:person:abc", version="202611", body="x",
                               hashtags=[], video_path=video)
    assert not r.ok and "bad codec" in r.error


def test_instagram_reel_resumable_upload(monkeypatch, video):
    calls = []

    def fake(method, url, **kw):
        calls.append((method, url, kw))
        if url.endswith("/IG/media"):
            return Resp({"id": "C1", "uri": "https://rupload.facebook.com/ig-api-upload/v27.0/C1"})
        if "rupload" in url:
            return Resp({"success": True})
        if url.endswith("/C1"):
            return Resp({"status_code": "FINISHED"})
        if url.endswith("/media_publish"):
            return Resp({"id": "M1"})
        return Resp({"permalink": "https://www.instagram.com/reel/x/"})

    monkeypatch.setattr(http, "request", fake)
    r = instagram.publish_reel(graph_version="v27.0", ig_user_id="IG", token="tok", caption="c",
                               video_path=video, thumb_offset_ms=3000)
    assert r.ok and r.url.endswith("/reel/x/")
    create = calls[0][2]["data"]
    assert create["media_type"] == "REELS" and create["upload_type"] == "resumable" and create["thumb_offset"] == "3000"
    up = calls[1][2]
    assert up["headers"]["Authorization"] == "OAuth tok" and up["headers"]["file_size"] == "10240"
    assert up["headers"]["offset"] == "0" and len(up["data"]) == 10240


def test_facebook_reel_start_upload_finish(monkeypatch, video):
    calls = []

    def fake(method, url, **kw):
        calls.append((method, url, kw))
        if url.endswith("/video_reels") and kw["data"]["upload_phase"] == "start":
            return Resp({"video_id": "V9", "upload_url": "https://rupload.facebook.com/video-upload/v27.0/V9"})
        if url.endswith("/V9"):
            return Resp({"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}})
        return Resp({"success": True})

    monkeypatch.setattr(http, "request", fake)
    r = facebook.publish_reel(graph_version="v27.0", page_id="P", video_path=video, description="d",
                              page_token="pt")
    assert r.ok and r.url == "https://www.facebook.com/reel/V9"
    finish = [c for c in calls if c[1].endswith("/video_reels")][1][2]
    assert finish["data"]["upload_phase"] == "finish" and finish["data"]["video_state"] == "PUBLISHED"
    assert finish["idempotent"] is False


def test_video_command_skips_platforms_already_posted(monkeypatch, tmp_path):
    from agent import main as m

    folder = tmp_path / "output" / "videos" / "s"
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"0" * 100)
    (folder / "post.json").write_text(json.dumps({"facebook": "f", "instagram": "i", "linkedin": "l"}))
    (folder / "published.json").write_text(json.dumps({"results": [
        {"platform": "facebook", "ok": True, "skipped": False, "url": "u"}]}))

    class Cfg:
        dry_run = False
        output_dir = tmp_path / "output"
        def get(self, k, d=None): return d
        def secret(self, k): return "x"
        def platform_enabled(self, p): return p in ("facebook", "instagram", "linkedin")
        def video_public_url(self, name): return ""

    seen = []
    monkeypatch.setattr(m.facebook, "publish_reel", lambda **k: seen.append("facebook"))
    monkeypatch.setattr(m.instagram, "publish_reel", lambda **k: seen.append("instagram") or m.PublishResult("instagram", True, url="i"))
    monkeypatch.setattr(m.linkedin, "publish_video", lambda **k: seen.append("linkedin") or m.PublishResult("linkedin", True, url="l"))
    monkeypatch.setattr(m.notify, "send_email", lambda *a, **k: True)
    assert m.cmd_video(Cfg(), type("A", (), {"slug": "s"})()) == 0
    assert seen == ["instagram", "linkedin"]
    log = json.loads((folder / "published.json").read_text())
    assert [r["platform"] for r in log["results"]] == ["facebook", "instagram", "linkedin"]


def test_instagram_reel_prefers_public_url(monkeypatch, video):
    calls = []

    def fake(method, url, **kw):
        calls.append((method, url, kw))
        if url.endswith("/IG/media"):
            return Resp({"id": "C2"})
        if url.endswith("/C2"):
            return Resp({"status_code": "FINISHED"})
        if url.endswith("/media_publish"):
            return Resp({"id": "M2"})
        return Resp({"permalink": "p"})

    monkeypatch.setattr(http, "request", fake)
    r = instagram.publish_reel(graph_version="v27.0", ig_user_id="IG", token="tok", caption="c",
                               video_path=video, video_url="https://example.github.io/r/videos/x.mp4")
    assert r.ok
    assert calls[0][2]["data"]["video_url"].endswith("/x.mp4") and "upload_type" not in calls[0][2]["data"]
    assert not any("rupload" in c[1] for c in calls)


def test_instagram_falls_back_to_direct_upload(monkeypatch, video):
    calls = []

    def fake(method, url, **kw):
        calls.append(url)
        if url.endswith("/IG/media"):
            return Resp({"id": "BAD" if "video_url" in kw["data"] else "C3"})
        if url.endswith("/BAD"):
            return Resp({"status_code": "ERROR"})
        if "rupload" in url:
            return Resp({"success": True})
        if url.endswith("/C3"):
            return Resp({"status_code": "FINISHED"})
        if url.endswith("/media_publish"):
            return Resp({"id": "M3"})
        return Resp({})

    monkeypatch.setattr(http, "request", fake)
    r = instagram.publish_reel(graph_version="v27.0", ig_user_id="IG", token="tok", caption="c",
                               video_path=video, video_url="https://e/x.mp4")
    assert r.ok and r.post_id == "M3" and any("rupload" in u for u in calls)
