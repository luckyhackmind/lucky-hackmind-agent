import yaml

from agent import ranking
from conftest import ROOT, make_news

RCFG = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())["ranking"]


def test_exploited_kev_vuln_ranks_first(sample_items, now):
    sample_items[0].in_kev = True
    ranked = ranking.rank_news(sample_items, RCFG, now)
    assert "Fortinet" in ranked[0].title


def test_breach_beats_generic(sample_items, now):
    ranked = ranking.rank_news(sample_items, RCFG, now)
    titles = [r.title for r in ranked]
    assert titles.index("Retailer confirms data breach affecting customers") < titles.index("New phishing trend targets students")


def test_promotional_content_is_demoted(sample_items, now):
    ranked = ranking.rank_news(sample_items, RCFG, now)
    assert ranked[-1].title.startswith("Webinar")


def test_recency_breaks_ties(now):
    old = make_news("Same kind of story", url="https://a.com/1", hours_ago=20)
    new = make_news("Same kind of story two", url="https://a.com/2", hours_ago=1)
    ranked = ranking.rank_news([old, new], RCFG, now)
    assert ranked[0] is new


def test_vendor_match_is_whole_word(now):
    # "Oracle" should match, "oracles" in prose should not inflate unrelated items
    a = make_news("Oracle patches database flaw", url="https://a.com/1")
    b = make_news("Prediction oracles in DeFi explained", url="https://a.com/2")
    s_a, _ = ranking.explain_score(a, RCFG, now)
    s_b, _ = ranking.explain_score(b, RCFG, now)
    assert s_a > s_b


def test_pick_top_limits_per_source(now):
    items = [make_news(f"Story {i}", url=f"https://a.com/{i}", source="OneSite") for i in range(5)]
    items.append(make_news("Other", url="https://b.com/x", source="OtherSite"))
    picked = ranking.pick_top(items, 3, max_per_source=2)
    assert [p.source for p in picked].count("OneSite") == 2
    assert len(picked) == 3


def test_tool_ranking_prefers_fast_growing_new_repo(tool, now):
    old_big = tool.__class__(**{**tool.to_dict(), "full_name": "a/old", "stars": 5000, "created_at": "2018-01-01T00:00:00Z"})
    new_hot = tool.__class__(**{**tool.to_dict(), "full_name": "a/new", "stars": 3000, "created_at": "2026-11-20T00:00:00Z"})
    assert ranking.rank_tools([old_big, new_hot], now)[0].full_name == "a/new"
