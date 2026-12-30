"""TikTok and YouTube through Buffer, with Buffer replaced by a fake."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent import http
from agent import main as m
from agent import token_health
from agent import video_maker as vm
from agent.publishers import buffer

ROOT = Path(__file__).resolve().parents[1]
URL = "https://example.github.io/r/videos/2026-12-30.mp4"


class Resp:
    def __init__(self, data):
        self._data, self.headers = data, {}

    def json(self):
        return self._data


class FakeBuffer:
    """Answers like api.buffer.com and remembers what it was sent."""

    def __init__(self, channels=None, statuses=("sending", "sent"), answer=None, link="https://t/v/1"):
        self.channels = channels if channels is not None else [
            {"id": "yt1", "name": "Lucky Hackmind", "service": "youtube", "isDisconnected": False, "isLocked": False},
            {"id": "tt1", "name": "luckyhackmind", "service": "tiktok", "isDisconnected": False, "isLocked": False}]
        self.statuses, self.answer, self.link = list(statuses), answer, link
        self.created, self.head, self.polls = [], [], 0
        self.fail_polls = False

    def request(self, method, url, **kw):
        if method == "HEAD":
            self.head.append(url)
            return Resp({})
        assert method == "POST" and url == buffer.API
        assert kw["headers"]["Authorization"] == "Bearer key"
        q, v = kw["json"]["query"], kw["json"]["variables"]
        if "organizations" in q:
            return Resp({"data": {"account": {"organizations": [{"id": "org1", "name": "Mine"}]}}})
        if "channels(input" in q:
            assert v == {"input": {"organizationId": "org1"}}
            return Resp({"data": {"channels": self.channels}})
        if "createPost" in q:
            assert kw["idempotent"] is False          # never retried blindly: no double posts
            self.created.append(v["input"])
            return Resp({"data": {"createPost": self.answer or {
                "__typename": "PostActionSuccess", "post": {"id": "p1", "status": "scheduled", "externalLink": None}}}})
        if "post(input" in q:
            self.polls += 1
            if self.fail_polls:
                raise http.HttpError("HTTP 502", status=502)
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return Resp({"data": {"post": {
                "id": "p1", "status": status, "externalLink": self.link if status == "sent" else None,
                "error": {"message": "Video too long"} if status == "error" else None}}})
        raise AssertionError(q)


@pytest.fixture
def fake(monkeypatch):
    f = FakeBuffer()
    monkeypatch.setattr(http, "request", lambda *a, **k: f.request(*a, **k))
    monkeypatch.setattr(buffer, "_wait", lambda s: None)
    return f


def send(service, **kw):
    args = dict(service=service, api_key="key", text="Learn.\n\n#CyberSecurity", video_url=URL,
                title="Day 10: Why Linux matters in security, explained simply", cover_ms=2500)
    return buffer.publish_video(**{**args, **kw})


def test_tiktok_post_goes_out_now_with_ai_label_and_link(fake):
    r = send("tiktok")
    assert r.ok and r.platform == "tiktok" and r.url == "https://t/v/1" and not r.error
    sent = fake.created[0]
    assert sent["channelId"] == "tt1" and sent["mode"] == "shareNow" and sent["schedulingType"] == "automatic"
    assert sent["assets"] == [{"video": {"url": URL, "metadata": {"thumbnailOffset": 2500}}}]
    assert sent["metadata"] == {"tiktok": {"isAiGenerated": True}}
    assert fake.head == [URL]


def test_youtube_post_has_title_category_and_privacy(fake):
    r = send("youtube", title="Day 10: <b>" + "very long lesson title " * 10)
    assert r.ok
    sent = fake.created[0]
    yt = sent["metadata"]["youtube"]
    assert sent["channelId"] == "yt1" and sent["assets"] == [{"video": {"url": URL}}]
    assert len(yt["title"]) <= 100 and "<" not in yt["title"] and yt["title"].endswith("…")
    assert (yt["categoryId"], yt["privacy"], yt["madeForKids"], yt["isAiGenerated"]) == ("27", "public", False, True)


def test_long_captions_are_shortened_but_keep_the_hashtags():
    text = "\n".join(f"line {i}" for i in range(900)) + "\n\n#One #Two"
    out = buffer._fit(text, 2200)
    assert len(out) <= 2200 and out.endswith("\n\n#One #Two") and "…" in out
    assert buffer._fit("short", 2200) == "short"


@pytest.mark.parametrize("channels, words", [
    ([], "No TikTok account is connected"),
    ([{"id": "a", "name": "x", "service": "tiktok", "isDisconnected": True, "isLocked": False}], "reconnect"),
    ([{"id": "a", "name": "x", "service": "tiktok", "isDisconnected": False, "isLocked": True}], "locked"),
    ([{"id": "a", "name": "x", "service": "tiktok"}, {"id": "b", "name": "y", "service": "tiktok"}], "2 TikTok accounts"),
])
def test_channel_problems_are_explained_and_nothing_is_posted(fake, channels, words):
    fake.channels = channels
    r = send("tiktok")
    assert not r.ok and words in r.error and fake.created == []


def test_named_channel_is_used_when_there_are_two(fake):
    fake.channels = [{"id": "a", "name": "other", "service": "tiktok"}, {"id": "b", "name": "LuckyHackmind", "service": "tiktok"}]
    assert send("tiktok", channel="@luckyhackmind").ok and fake.created[0]["channelId"] == "b"


def test_buffer_refusal_and_platform_error_are_reported(fake):
    fake.answer = {"__typename": "InvalidInputError", "message": "Title is required"}
    r = send("youtube")
    assert not r.ok and "Title is required" in r.error
    fake.answer, fake.statuses = None, ["error"]
    r = send("youtube")
    assert not r.ok and "Video too long" in r.error


def test_accepted_post_is_never_sent_again_when_status_is_unreadable(fake):
    fake.fail_polls = True
    r = send("tiktok", poll_seconds=60)
    assert r.ok and "still working" in r.error and len(fake.created) == 1 and fake.polls >= 2


def test_bad_key_gives_a_clear_message(monkeypatch):
    def refuse(*a, **k):
        if a[0] == "HEAD":
            return Resp({})
        raise http.HttpError("POST -> HTTP 401", status=401)
    monkeypatch.setattr(http, "request", refuse)
    r = send("tiktok")
    assert not r.ok and "BUFFER_API_KEY" in r.error and "publish.buffer.com/settings/api" in r.error


# ---- how the agent uses it ------------------------------------------------
class Cfg:
    dry_run = False

    def __init__(self, tmp_path, key="key", off=()):
        self.key, self.off = key, off
        self.output_dir, self.logs_dir = tmp_path / "output", tmp_path / "logs"

    def get(self, k, d=None):
        return {"video.enabled": True, "video.not_before": "00:00", "schedule.timezone": "Asia/Tokyo",
                "content.max_draft_age_hours": 10 ** 6}.get(k, d)

    def secret(self, k):
        return self.key if k == "BUFFER_API_KEY" else "x"

    def platform_enabled(self, p):
        return p not in self.off

    def video_public_url(self, name):
        return f"https://example.github.io/r/videos/{name}.mp4"


def test_without_a_key_nothing_changes(tmp_path):
    assert m.video_platforms(Cfg(tmp_path, key=None)) == ["facebook", "instagram", "linkedin"]
    assert m.video_platforms(Cfg(tmp_path)) == ["facebook", "instagram", "linkedin", "youtube", "tiktok"]
    assert m.video_platforms(Cfg(tmp_path, off=("tiktok",))) == ["facebook", "instagram", "linkedin", "youtube"]


def test_connecting_later_posts_only_to_the_new_platforms(tmp_path, monkeypatch, fake):
    """The first three already have the day's video; TikTok and YouTube were just connected.
    The video was made before they had captions of their own."""
    cfg = Cfg(tmp_path)
    out = cfg.output_dir / "2026-12-30"
    out.mkdir(parents=True)
    cfg.logs_dir.mkdir()
    (out / "video.mp4").write_bytes(b"0" * 20000)
    (out / "video_post.json").write_text(json.dumps({"title": "Day 10: T", "facebook": "FB text", "instagram": "IG text",
                                                     "linkedin": "LI", "cover_ms": 2500, "video_url": URL}))
    (out / "draft.json").write_text(json.dumps({"created_at": "2026-12-29T22:35:00+00:00"}))
    (cfg.logs_dir / "2026-12-30.json").write_text(json.dumps({"results": [{"platform": "facebook", "ok": True, "skipped": False}]}))
    (cfg.logs_dir / "2026-12-30-video.json").write_text(json.dumps({"results": [
        {"platform": p, "ok": True, "skipped": False, "url": "u"} for p in ("facebook", "instagram", "linkedin")]}))
    for mod, name in ((m.facebook, "publish_reel"), (m.instagram, "publish_reel"), (m.linkedin, "publish_video")):
        monkeypatch.setattr(mod, name, lambda **k: pytest.fail("already posted there"))
    monkeypatch.setattr(m.notify, "send_email", lambda *a, **k: pytest.fail("no email expected"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = type("A", (), {"date": "2026-12-30", "if_due": False})()

    assert m.cmd_video_daily(cfg, args) == 0
    assert [(c["channelId"], c["text"]) for c in fake.created] == [("yt1", "FB text"), ("tt1", "IG text")]
    log = json.loads((cfg.logs_dir / "2026-12-30-video.json").read_text())
    assert [r["platform"] for r in log["results"]] == ["facebook", "instagram", "linkedin", "youtube", "tiktok"]
    assert "| TikTok | ✅ posted | https://t/v/1 |" in summary.read_text()

    assert m.cmd_video_daily(cfg, args) == 0 and len(fake.created) == 2      # never twice


def test_daily_health_check_warns_about_a_lost_channel(tmp_path, fake):
    cfg = Cfg(tmp_path)
    assert token_health.check_buffer(cfg) == []
    fake.channels[1]["isDisconnected"] = True
    warnings = token_health.check_buffer(cfg)
    assert len(warnings) == 1 and "TikTok" in warnings[0] and "reconnect" in warnings[0]
    assert token_health.check_buffer(Cfg(tmp_path, key=None)) == []          # optional: silent until set up


def test_check_command(tmp_path, monkeypatch, fake):
    summary = tmp_path / "s.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(buffer, "schema_problems", lambda key=None: [])
    args = type("A", (), {"schema_only": False})()
    assert m.cmd_check_buffer(Cfg(tmp_path), args) == 0
    assert "YouTube: connected (Lucky Hackmind)" in summary.read_text() and "Ready." in summary.read_text()
    assert m.cmd_check_buffer(Cfg(tmp_path, key=None), args) == 1            # secret missing -> red, with the reason
    assert "BUFFER_API_KEY is not there yet" in summary.read_text()
    fake.channels.pop()
    assert m.cmd_check_buffer(Cfg(tmp_path), args) == 1
    assert "No TikTok account is connected" in summary.read_text()


def test_schema_check_names_missing_fields(monkeypatch):
    def answer(*a, **k):
        name = k["json"]["variables"]["name"]
        fields = set(buffer.USED_FIELDS[name]) - ({"isAiGenerated"} if name.startswith("TikTok") else set())
        return Resp({"data": {"__type": {"inputFields": [{"name": f} for f in fields]}}})
    monkeypatch.setattr(http, "request", answer)
    assert buffer.schema_problems("key") == ["TikTokPostMetadataInput no longer has: isAiGenerated"]


def test_captions_for_youtube_and_tiktok():
    comps = json.loads((ROOT / "samples" / "2026-12-06" / "components.json").read_text())
    draft = {"date": "2026-12-28", "day_number": 8, "components": comps,
             "news": [{"source": "CISA", "url": "https://example.com/a"}] * 3,
             "lesson": {"title": "Firewalls", "resource_name": "Cloudflare", "resource_url": "https://example.com/l"},
             "tool": {"name": "tool", "url": "https://github.com/a/tool"}, "posts": {}}
    c = vm.build_captions(draft, "Lucky Hackmind")
    assert "http" not in c["tiktok"] and c["tiktok"].count("#") <= 5 and len(c["tiktok"]) <= 2200
    assert "https://example.com/a" in c["youtube"] and "Subscribe to Lucky Hackmind" in c["youtube"]
    assert "#Shorts" in c["youtube"] and len(c["youtube"]) <= 4900
    for text in (c["youtube"], c["tiktok"]):
        assert text.index("Tool of the Day") > text.index("Top stories") and "authorized use only" in text
