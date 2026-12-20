"""Turn the checked components into one post per platform, within limits.

Links, source names and star counts come from the research data, never from
the model.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from .models import Lesson, NewsItem, ToolItem

TAG_OK = re.compile(r"^#[A-Za-z][A-Za-z0-9_]{1,40}$")
AUTH_NOTE = "For learning, defence and authorized testing only."


def text_len(text: str) -> int:
    """Length in UTF-16 code units: how Instagram and LinkedIn count."""
    return len(text.encode("utf-16-le")) // 2


def clean_hashtags(tags: list[str], limit: int, must_have: list[str] | None = None) -> list[str]:
    out: list[str] = []
    for t in list(must_have or []) + list(tags or []):
        t = t.strip()
        if not t.startswith("#"):
            t = "#" + t
        t = "#" + re.sub(r"[^A-Za-z0-9_]", "", t[1:])
        if TAG_OK.match(t) and t.lower() not in {x.lower() for x in out}:
            out.append(t)
        if len(out) >= limit:
            break
    return out


def display_name(name: str) -> str:
    """'betterleaks' -> 'Betterleaks' (repo names are often all lowercase)."""
    return name[:1].upper() + name[1:] if name.islower() else name


def human_stars(n: int) -> str:
    """3012 -> '3.0k'. Rounded on purpose: star counts change by the hour."""
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


ABBREVIATIONS = ["U.S.", "U.K.", "E.U.", "e.g.", "i.e.", "vs.", "Inc.", "Ltd.", "Corp.", "Dr.", "Mr.", "Ms.", "No.", "approx."]


def first_sentence(text: str) -> str:
    """First sentence, without being fooled by 'U.S.' or 'e.g.'."""
    protected = text.strip()
    for i, abbr in enumerate(ABBREVIATIONS):
        protected = protected.replace(abbr, f"\x00{i}\x00")
    m = re.match(r"(.+?[.!?])(?=\s+[A-Z0-9\"'(]|\s*$)", protected, re.S)
    out = m.group(1) if m else protected
    for i, abbr in enumerate(ABBREVIATIONS):
        out = out.replace(f"\x00{i}\x00", abbr)
    return out


def nice_date(date_str: str) -> str:
    d = datetime.strptime(date_str, "%Y-%m-%d")
    return f"{d.strftime('%a')}, {d.day} {d.strftime('%b %Y')}"


@dataclass
class PostBundle:
    date: str
    day_number: int | None
    facebook: str = ""
    instagram: str = ""
    linkedin_body: str = ""
    linkedin_hashtags: list[str] = field(default_factory=list)
    alt_text: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def linkedin(self) -> str:
        return self.linkedin_body + ("\n\n" + " ".join(self.linkedin_hashtags) if self.linkedin_hashtags else "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date, "day_number": self.day_number,
            "facebook": self.facebook, "instagram": self.instagram,
            "linkedin_body": self.linkedin_body, "linkedin_hashtags": self.linkedin_hashtags,
            "alt_text": self.alt_text, "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PostBundle":
        return cls(**d)


# --------------------------------------------------------------------------
class Formatter:
    def __init__(self, settings: Callable[[str, Any], Any], brand: str, date: str,
                 news: list[NewsItem], ai: list[NewsItem], tool: ToolItem | None,
                 lesson: Lesson | None, day_number: int | None, comp: dict[str, Any]):
        self.get = settings
        self.brand = brand
        self.date = date
        self.news = news
        self.ai = ai
        self.tool = tool
        self.lesson = lesson
        self.day = day_number
        self.c = comp

    # ---- shared pieces ----------------------------------------------------
    def _news_pairs(self) -> list[tuple[NewsItem, dict[str, Any]]]:
        return list(zip(self.news, self.c.get("news", [])))

    def _ai_pairs(self) -> list[tuple[NewsItem, dict[str, Any]]]:
        return list(zip(self.ai, self.c.get("ai", [])))

    def _tool_meta(self) -> str:
        t = self.tool
        bits = [f"{human_stars(t.stars)} GitHub stars"]
        if t.license:
            bits.append(f"{t.license} license")
        if t.language:
            bits.append(t.language)
        return " · ".join(bits)

    # ---- Facebook ---------------------------------------------------------
    def facebook(self) -> str:
        L: list[str] = [f"🛡️ Daily Cyber Brief · {nice_date(self.date)}", ""]
        L.append(f"📰 TOP {len(self.news)} CYBER NEWS")
        for i, (item, c) in enumerate(self._news_pairs(), 1):
            L += ["", f"{i}. {c['card_title']}", f"{c['summary']}", f"Why it matters: {c['why_it_matters']}",
                  f"Source: {item.source} · {item.url}"]
        for item, c in self._ai_pairs():
            L += ["", "🤖 AI UPDATE", c["card_title"], c["summary"], f"Why it matters: {c['why_it_matters']}",
                  f"Source: {item.source} · {item.url}"]
        if self.tool and self.c.get("tool"):
            t, c = self.tool, self.c["tool"]
            L += ["", f"🛠️ TOOL OF THE DAY: {display_name(t.name)}", c["what_it_does"], c["who_its_for"],
                  self._tool_meta(), t.url, AUTH_NOTE]
        if self.lesson and self.c.get("lesson"):
            L += ["", f"🎓 LEARNING PATHWAY · Day {self.day}: {self.lesson.title}",
                  self.c["lesson"]["explanation"],
                  f"Free resource: {self.lesson.resource_name}", self.lesson.resource_url]
        L += ["", "💡 TIP OF THE DAY", self.c["tip"], "",
              f"Follow {self.brand} for a new brief every morning."]
        tags = clean_hashtags(self.c.get("hashtags", []), int(self.get("platforms.facebook.max_hashtags", 5)))
        if tags:
            L += ["", " ".join(tags)]
        return "\n".join(L).strip()

    # ---- Instagram (no clickable links in captions) -------------------------
    def instagram(self, level: int = 0) -> str:
        L: list[str] = [f"🛡️ Daily Cyber Brief · {nice_date(self.date)}", "", "📰 Top stories"]
        for i, (_, c) in enumerate(self._news_pairs(), 1):
            L.append(f"{i}. {c['card_title']}" + ("" if level >= 2 else f": {first_sentence(c['summary']) if level else c['summary']}"))
        for _, c in self._ai_pairs():
            L += ["", f"🤖 AI update: {c['card_title']}" + ("" if level >= 2 else f". {first_sentence(c['summary'])}")]
        if self.tool and self.c.get("tool"):
            L += ["", f"🛠️ Tool of the Day: {display_name(self.tool.name)}" + ("" if level >= 3 else f". {self.c['tool']['what_it_does']}"),
                  "(Authorized use only.)"]
        if self.lesson and self.c.get("lesson"):
            L += ["", f"🎓 Learning Pathway · Day {self.day}: {self.lesson.title}"]
            if level < 3:
                L.append(self.c["lesson"]["explanation"])
            L.append(f"Free resource: {self.lesson.resource_name}")
        L += ["", f"💡 Tip: {self.c['tip']}"]
        sources = list(dict.fromkeys([n.source for n in self.news + self.ai] + (["GitHub"] if self.tool else [])))
        L += ["", "Sources: " + ", ".join(sources),
              f"🔗 Full links in today's post on our Facebook page ({self.brand}) · link in bio"]
        tags = clean_hashtags(self.c.get("hashtags", []), int(self.get("platforms.instagram.max_hashtags", 10)))
        if tags:
            L += ["", " ".join(tags)]
        return "\n".join(L).strip()

    # ---- LinkedIn -----------------------------------------------------------
    # Shortening steps, least important first. Source links are never removed.
    LINKEDIN_LEVELS = 10

    def linkedin_body(self, level: int = 0) -> str:
        L: list[str] = [f"Daily Cyber Brief | {nice_date(self.date)}", "",
                        f"Top {len(self.news)} in cybersecurity today:"]
        for i, (item, c) in enumerate(self._news_pairs(), 1):
            summary = c["summary"] if level < 5 else first_sentence(c["summary"])
            body = summary if level >= 1 else f"{summary} {c['why_it_matters']}"
            L += ["", f"{i}. {c['card_title']}"]
            if level < 9:                       # last resort: headline + link only
                L.append(body)
            L.append(item.url)
        for item, c in (self._ai_pairs() if level < 8 else []):   # level 8: AI item moves to FB/IG only
            L += ["", f"AI update: {c['card_title']}"]
            if level < 2:
                L.append(first_sentence(c["summary"]))
            L.append(item.url)
        if self.tool and self.c.get("tool"):
            line = f"Tool of the Day: {display_name(self.tool.name)}"
            if level < 4:
                line += f". {self.c['tool']['what_it_does']}"
            L += ["", line + f" ({human_stars(self.tool.stars)} GitHub stars). Authorized use only.", self.tool.url]
        if self.lesson and self.c.get("lesson"):
            L += ["", f"Learning Pathway, Day {self.day}: {self.lesson.title}"]
            if level < 3:
                L.append(self.c["lesson"]["explanation"])
            L.append(f"Free resource: {self.lesson.resource_name} {self.lesson.resource_url}" if level < 6
                     else f"Free resource: {self.lesson.resource_url}")
        if level < 7:
            L += ["", f"Tip: {self.c['tip']}"]
        return "\n".join(L).strip()

    # ---- build all ----------------------------------------------------------
    def build(self) -> PostBundle:
        b = PostBundle(date=self.date, day_number=self.day)
        b.facebook = self.facebook()
        b.alt_text = str(self.c.get("alt_text", "")).strip()[:1000]

        ig_limit = int(self.get("platforms.instagram.caption_limit", 2200))
        for level in range(0, 4):
            b.instagram = self.instagram(level)
            if text_len(b.instagram) <= ig_limit:
                break
        if text_len(b.instagram) > ig_limit:
            b.warnings.append("Instagram caption still over limit; trimmed")
            b.instagram = b.instagram[: ig_limit - 1] + "…"

        target = int(self.get("platforms.linkedin.target_chars", 1300))
        hard = int(self.get("platforms.linkedin.hard_limit", 3000))
        b.linkedin_hashtags = clean_hashtags(self.c.get("hashtags", []),
                                             int(self.get("platforms.linkedin.max_hashtags", 5)))
        bodies = [self.linkedin_body(lv) for lv in range(self.LINKEDIN_LEVELS)]
        chosen = next((lv for lv, t in enumerate(bodies) if text_len(t) <= target), len(bodies) - 1)
        # Target is "about 1,300". Rather than strip every news summary (last
        # level), accept the previous level if it is within 10% of the target.
        if chosen == len(bodies) - 1 and text_len(bodies[chosen - 1]) <= target * 1.10:
            chosen -= 1
            b.warnings.append(f"LinkedIn main text is {text_len(bodies[chosen])} chars "
                              f"(slightly over the {target} target, kept to preserve news summaries)")
        b.linkedin_body = bodies[chosen]
        if text_len(b.linkedin_body) > target and not b.warnings:
            b.warnings.append(f"LinkedIn main text is {text_len(b.linkedin_body)} chars (target {target}); "
                              "all shortening steps applied")
        if text_len(b.linkedin) > hard:
            raise ValueError("LinkedIn post exceeds the hard limit even at maximum shortening")
        minimum = int(self.get("platforms.linkedin.min_hashtags", 3))
        if len(b.linkedin_hashtags) < minimum:
            b.warnings.append(f"only {len(b.linkedin_hashtags)} valid LinkedIn hashtags")
        return b


def build_posts(cfg_get: Callable[[str, Any], Any], brand: str, date: str, news: list[NewsItem],
                ai: list[NewsItem], tool: ToolItem | None, lesson: Lesson | None,
                day_number: int | None, components: dict[str, Any]) -> PostBundle:
    return Formatter(cfg_get, brand, date, news, ai, tool, lesson, day_number, components).build()
