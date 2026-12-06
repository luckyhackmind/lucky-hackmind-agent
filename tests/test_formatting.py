import re

import pytest

from agent.config import load_config
from agent.formatting import build_posts, clean_hashtags, text_len
from agent.publishers.linkedin import build_commentary, escape_little_text
from conftest import ROOT, make_news

CFG = load_config(ROOT)


def components(long=False):
    s = "This is a fairly long summary sentence about what happened today in plain words." * (3 if long else 1)
    item = {"card_title": "Short card title", "summary": s, "why_it_matters": "Patch now if you use it, and check logs."}
    return {
        "news": [dict(item, ref=f"N{i}") for i in (1, 2, 3)],
        "ai": [dict(item, ref="A1")],
        "tool": {"card_title": "DefendKit: log triage", "what_it_does": "Helps sort logs quickly.",
                 "who_its_for": "SOC analysts and students."},
        "lesson": {"explanation": "Data travels in small packets, like postcards through sorting offices."},
        "tip": "Turn on automatic updates for your browser and phone.",
        "hashtags": ["#CyberSecurity", "#InfoSec", "#BlueTeam", "#AI", "#SOC", "#Learning", "#Tech", "#Privacy",
                     "#CyberAwareness", "#OpenSource", "#ExtraTag", "#bad tag!"],
        "alt_text": "Card with headlines",
    }


def build(sample_items, tool, lesson, long=False):
    news = sample_items[:3]
    ai = [make_news("AI story", url="https://ai.example.com/story", source="MIT Technology Review (AI)")]
    return build_posts(CFG.get, "Lucky Hackmind", "2026-12-07", news, ai, tool, lesson, 1, components(long))


def test_linkedin_main_text_within_target(sample_items, tool, lesson):
    b = build(sample_items, tool, lesson)
    assert text_len(b.linkedin_body) <= 1300
    assert 3 <= len(b.linkedin_hashtags) <= 5
    assert text_len(b.linkedin) <= 3000


def test_linkedin_shortens_long_content_and_keeps_links(sample_items, tool, lesson):
    b = build(sample_items, tool, lesson, long=True)
    assert text_len(b.linkedin) <= 3000
    for n in sample_items[:3]:
        assert n.url in b.linkedin_body            # sources are always linked


def test_instagram_has_no_links_and_max_10_hashtags(sample_items, tool, lesson):
    b = build(sample_items, tool, lesson, long=True)
    assert "http" not in b.instagram and "www." not in b.instagram
    assert text_len(b.instagram) <= 2200
    assert len(re.findall(r"(?<!\w)#\w+", b.instagram)) <= 10
    assert "link in bio" in b.instagram.lower()


def test_facebook_includes_every_source_link_and_auth_note(sample_items, tool, lesson):
    b = build(sample_items, tool, lesson)
    for n in sample_items[:3]:
        assert n.url in b.facebook
    assert tool.url in b.facebook and lesson.resource_url in b.facebook
    assert "authorized testing only" in b.facebook


def test_clean_hashtags_filters_and_dedupes():
    assert clean_hashtags(["#A1b", "a1b", "#bad tag!", "ok"], 10) == ["#A1b", "#badtag", "#ok"]
    assert len(clean_hashtags([f"#t{i}x" for i in range(20)], 10)) == 10


def test_text_len_counts_emoji_as_two_utf16_units():
    assert text_len("🔐") == 2 and text_len("abc") == 3


@pytest.mark.parametrize("raw,expected", [
    ("Q3 (up) #win", r"Q3 \(up\) \#win"),
    ("a_b*c~d", r"a\_b\*c\~d"),
    ("x@[y]", r"x\@\[y\]"),
    ("back\\slash", "back\\\\slash"),
])
def test_linkedin_little_text_escaping(raw, expected):
    assert escape_little_text(raw) == expected


def test_linkedin_hashtags_use_template():
    out = build_commentary("Hello (world)", ["#CyberSecurity", "#Blue_Team"])
    assert out.startswith(r"Hello \(world\)")
    assert "{hashtag|\\#|CyberSecurity}" in out
    assert "{hashtag|\\#|Blue\\_Team}" in out


def test_first_sentence_ignores_abbreviations():
    from agent.formatting import first_sentence
    assert first_sentence("They told U.S. officials. More text.") == "They told U.S. officials."
    assert first_sentence("Version 2.5 shipped. Next.") == "Version 2.5 shipped."


def test_linkedin_keeps_news_summaries_when_close_to_target(sample_items, tool, lesson):
    b = build(sample_items, tool, lesson)
    assert components()["news"][0]["summary"].split(".")[0] in b.linkedin_body
