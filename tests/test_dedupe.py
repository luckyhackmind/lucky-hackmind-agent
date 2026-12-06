from agent import history as hist
from conftest import make_news


def test_normalize_url_strips_tracking_and_www():
    a = hist.normalize_url("http://www.Example.com/news/story/?utm_source=rss&utm_medium=feed#top")
    b = hist.normalize_url("https://example.com/news/story")
    assert a == b


def test_normalize_url_keeps_meaningful_query():
    assert hist.normalize_url("https://x.com/a?id=5") != hist.normalize_url("https://x.com/a?id=6")


def test_history_blocks_same_url(tmp_path, sample_items):
    h = hist.History(tmp_path / "h.json")
    h.add_news(sample_items[0], "2026-12-06")
    again = make_news("Totally different title", url="https://bleepingcomputer.com/news/security/fortinet-flaw")
    assert h.has_news(again, 0.82)


def test_history_blocks_same_cve_different_outlet(tmp_path, sample_items):
    h = hist.History(tmp_path / "h.json")
    h.add_news(sample_items[0], "2026-12-06")
    other = make_news("Hackers hit firewalls", url="https://thehackernews.com/x", cves=["CVE-2026-11111"])
    assert h.has_news(other, 0.82)


def test_history_blocks_near_identical_title(tmp_path):
    h = hist.History(tmp_path / "h.json")
    h.add_news(make_news("Microsoft fixes Outlook zero-day exploited in attacks", url="https://a.com/1"), "2026-12-01")
    assert h.has_news(make_news("Microsoft fixes Outlook zero-day exploited in attacks!", url="https://b.com/2"), 0.82)
    assert not h.has_news(make_news("Google Chrome update adds new privacy features", url="https://c.com/3"), 0.82)


def test_history_roundtrip_and_tool(tmp_path, tool):
    p = tmp_path / "h.json"
    h = hist.History(p)
    h.add_tool(tool, "2026-12-06")
    h.save()
    assert hist.History.load(p).has_tool(tool)


def test_prune_keeps_tools_forever(tmp_path, tool, now):
    h = hist.History(tmp_path / "h.json")
    h.add_news(make_news("Old story", url="https://a.com/old"), "2025-01-01")
    h.add_tool(tool, "2025-01-01")
    h.prune(180, now)
    assert [i["type"] for i in h.items] == ["tool"]


def test_cluster_merges_same_story_across_outlets():
    a = make_news("Ivanti warns of exploited VPN bug CVE-2026-2222", url="https://bleepingcomputer.com/a",
                  cves=["CVE-2026-2222"])
    a.weight = 1.15
    b = make_news("Ivanti VPN flaw under attack", url="https://thehackernews.com/b", source="The Hacker News",
                  cves=["CVE-2026-2222"])
    c = make_news("Unrelated story about passwords", url="https://therecord.media/c", source="The Record")
    out = hist.cluster_same_story([b, a, c], 0.82)
    assert len(out) == 2
    merged = next(i for i in out if "Ivanti" in i.title)
    assert merged.source == "BleepingComputer"          # higher weight kept
    assert merged.also_covered_by == ["The Hacker News"]
