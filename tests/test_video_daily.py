"""Daily video: narration, captions, length levels and when it is posted."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent import video_maker as vm

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def draft():
    comps = json.loads((ROOT / "samples" / "2026-12-06" / "components.json").read_text())
    return {
        "date": "2026-12-28", "day_number": 8, "components": comps,
        "news": [{"source": "BleepingComputer", "url": "https://example.com/a", "title": "x"},
                 {"source": "The Record", "url": "https://example.com/b", "title": "y"},
                 {"source": "CISA", "url": "https://example.com/c", "title": "z"}],
        "lesson": {"title": "Firewalls", "resource_name": "Cloudflare Learning", "resource_url": "https://example.com/l"},
        "tool": {"name": "tool", "url": "https://github.com/a/tool"},
        "posts": {"linkedin_hashtags": ["#CyberSecurity", "#InfoSec", "#BlueTeam"]},
        "created_at": "2026-12-27T22:10:00+00:00",
    }


def test_narration_comes_only_from_the_checked_post(draft):
    scenes = vm.build_scenes(draft, "Lucky Hackmind", 0)
    kinds = [s.kind for s in scenes]
    assert kinds[0] == "hook" and kinds[-1] == "outro"
    news = draft["components"]["news"]
    for sc, item in zip([s for s in scenes if s.kind == "news"], news):
        assert item["card_title"] in sc.voice
        assert sc.body == vm.sentences(item["summary"])[0]
    tool = next(s for s in scenes if s.kind == "tool")
    assert "authorized" in tool.voice
    assert "http" not in " ".join(s.voice for s in scenes)


def test_shorter_levels_make_shorter_videos(draft):
    est = [vm.estimate_seconds(vm.build_scenes(draft, "B", lv), 1.08) for lv in range(4)]
    assert est == sorted(est, reverse=True)
    lv = vm.choose_level(draft, "B", 30, 1.08)
    assert lv == 3 or est[lv] <= 30 * 0.95


def test_speakable_cleans_text():
    assert vm.speakable("See https://x.y/z #InfoSec now") == "See InfoSec now"
    assert vm.speakable("CVE-2026-1234 is bad") == "CVE 2026 1 2 3 4 is bad"


def test_captions_fit_each_platform(draft):
    c = vm.build_captions(draft, "Lucky Hackmind", 10)
    assert "http" not in c["instagram"] and len(c["instagram"]) <= 2200
    assert c["instagram"].count("#") <= 10
    assert "https://example.com/a" in c["facebook"] and "https://example.com/a" in c["linkedin"]
    assert len(c["linkedin"]) <= 3000 and 3 <= len(c["linkedin_hashtags"]) <= 5
    assert "authorized use only" in c["facebook"]


def test_render_with_fake_voice(draft, tmp_path):
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    pytest.importorskip("cairocffi")
    import numpy as np
    import yaml
    theme = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())["image"]["theme"]
    small = dict(draft, components=dict(draft["components"], news=draft["components"]["news"][:1]))
    fake = lambda text: (np.zeros(int(24000 * 0.5), dtype=np.float32) + 0.01, 24000)  # noqa: E731
    r = vm.render_video(small, tmp_path, brand="B", theme=theme, tts=fake, max_seconds=85)
    assert r.path.exists() and r.path.stat().st_size > 10_000
    assert not (tmp_path / "_video_work").exists()


def _cfg(m, tmp_path, dry=False, not_before="18:00"):
    class Cfg:
        dry_run = dry
        output_dir = tmp_path / "output"
        logs_dir = tmp_path / "logs"
        def get(self, k, d=None):
            return {"video.enabled": True, "video.not_before": not_before, "schedule.timezone": "Asia/Tokyo",
                    "content.max_draft_age_hours": 30}.get(k, d)
        def secret(self, k): return "x"
        def platform_enabled(self, p): return True
        def video_public_url(self, name): return f"https://example.github.io/r/videos/{name}.mp4"
    return Cfg()


def test_video_waits_for_evening_and_for_your_approval(tmp_path, monkeypatch, draft):
    from agent import main as m
    cfg = _cfg(m, tmp_path)
    out = cfg.output_dir / "2026-12-28"
    out.mkdir(parents=True)
    (out / "video_post.json").write_text(json.dumps({"facebook": "f", "instagram": "i", "linkedin": "l"}))
    (out / "video.mp4").write_bytes(b"0" * 20000)
    (out / "draft.json").write_text(json.dumps(draft))
    calls = []
    monkeypatch.setattr(m.facebook, "publish_reel", lambda **k: calls.append("fb") or m.PublishResult("facebook", True))
    monkeypatch.setattr(m.instagram, "publish_reel", lambda **k: calls.append("ig") or m.PublishResult("instagram", True))
    monkeypatch.setattr(m.linkedin, "publish_video", lambda **k: calls.append("li") or m.PublishResult("linkedin", True))
    monkeypatch.setattr(m.buffer, "publish_video",
                        lambda **k: calls.append(k["service"]) or m.PublishResult(k["service"], True))
    monkeypatch.setattr(m.notify, "send_email", lambda *a, **k: True)
    args = type("A", (), {"date": "2026-12-28", "if_due": True})()

    morning = datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)      # 09:30 JST
    evening = datetime(2026, 12, 28, 9, 30, tzinfo=timezone.utc)      # 18:30 JST
    next_morning = datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc)  # 06:00 JST next day
    assert not m.video_due(cfg, morning, "2026-12-28") and m.video_due(cfg, evening, "2026-12-28")
    assert m.video_due(cfg, next_morning, "2026-12-28")                 # late approval: post right away
    assert not m.video_due(cfg, next_morning, "2026-12-29")

    class Clock(datetime):
        now_value = evening
        @classmethod
        def now(cls, tz=None): return cls.now_value
    monkeypatch.setattr(m, "datetime", Clock)

    assert m.cmd_video_daily(cfg, args) == 0 and calls == []       # morning post not approved yet
    cfg.logs_dir.mkdir()
    (cfg.logs_dir / "2026-12-28.json").write_text(json.dumps({"results": [{"platform": "facebook", "ok": True, "skipped": False}]}))
    assert m.cmd_video_daily(cfg, args) == 0 and calls == ["fb", "ig", "li", "youtube", "tiktok"]
    assert m.cmd_video_daily(cfg, args) == 0 and len(calls) == 5   # never twice


def test_video_opens_with_the_lesson_has_no_date_and_ends_with_the_tool(draft):
    import re
    for level in range(4):
        scenes = vm.build_scenes(draft, "Lucky Hackmind", level)
        kinds = [s.kind for s in scenes]
        assert kinds[:2] == ["hook", "lesson"]
        assert kinds[-2:] == ["tool", "outro"]
        assert "lesson" in scenes[0].voice.lower() and "Firewalls" in scenes[0].voice
        everything = " ".join(s.voice + s.title + s.body + s.pill + s.note for s in scenes)
        assert not re.search(r"December|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|2026-12-28", everything)
    c = vm.build_captions(draft, "Lucky Hackmind", 10)
    for text in (c["facebook"], c["instagram"], c["linkedin"], c["youtube"], c["tiktok"], c["title"]):
        assert "December" not in text and "2026-12-28" not in text
    for text in (c["facebook"], c["instagram"], c["linkedin"], c["youtube"], c["tiktok"]):
        assert text.splitlines()[0].endswith("Learn cybersecurity in simple words, one lesson a day.")
        assert text.index("Tool of the Day") > text.index("Quick tip") > text.index("Top stories")
    assert c["title"] == "Day 8: Firewalls, explained simply"


def test_remake_is_refused_once_the_video_is_posted(tmp_path, monkeypatch, draft):
    from agent import main as m
    cfg = _cfg(m, tmp_path)
    out = cfg.output_dir / "2026-12-28"
    out.mkdir(parents=True)
    (out / "draft.json").write_text(json.dumps(draft))
    made = []
    monkeypatch.setattr(m, "make_daily_video", lambda c, d, o: made.append(1) or {"status": "ready"})
    args = type("A", (), {"date": "2026-12-28", "force": False})()
    assert m.cmd_remake_video(cfg, args) == 0 and made == [1]
    cfg.logs_dir.mkdir()
    (cfg.logs_dir / "2026-12-28-video.json").write_text(json.dumps({"results": [
        {"platform": "facebook", "ok": True, "skipped": False}]}))
    assert m.cmd_remake_video(cfg, args) == 1 and made == [1]
