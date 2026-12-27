"""RESEARCH: collect candidate news, AI news, KEV entries and security tools."""
from __future__ import annotations

import calendar
import html
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import feedparser

from . import http
from .config import Config
from .models import NewsItem, ToolItem

log = logging.getLogger(__name__)

CVE_RE = re.compile(r"\bCVE-\d{4}-\d{4,7}\b", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


@dataclass
class ResearchResult:
    news: list[NewsItem] = field(default_factory=list)       # news + advisory + kev
    ai: list[NewsItem] = field(default_factory=list)
    tools: list[ToolItem] = field(default_factory=list)
    kev_cves: set[str] = field(default_factory=set)
    feed_errors: list[str] = field(default_factory=list)
    lookback_hours: int = 24

    def to_dict(self) -> dict[str, Any]:
        return {
            "news": [n.to_dict() for n in self.news],
            "ai": [n.to_dict() for n in self.ai],
            "tools": [t.to_dict() for t in self.tools],
            "kev_cves": sorted(self.kev_cves),
            "feed_errors": self.feed_errors,
            "lookback_hours": self.lookback_hours,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ResearchResult":
        return cls(
            news=[NewsItem.from_dict(x) for x in d.get("news", [])],
            ai=[NewsItem.from_dict(x) for x in d.get("ai", [])],
            tools=[ToolItem.from_dict(x) for x in d.get("tools", [])],
            kev_cves=set(d.get("kev_cves", [])),
            feed_errors=list(d.get("feed_errors", [])),
            lookback_hours=int(d.get("lookback_hours", 24)),
        )


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def clean_text(raw: str, limit: int = 700) -> str:
    text = html.unescape(TAG_RE.sub(" ", raw or ""))
    text = WS_RE.sub(" ", text).strip()
    return text[:limit]


def extract_cves(*texts: str) -> list[str]:
    found: list[str] = []
    for t in texts:
        for m in CVE_RE.findall(t or ""):
            cve = m.upper()
            if cve not in found:
                found.append(cve)
    return found


def _entry_time(entry: Any) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        st = entry.get(key)
        if st:
            return datetime.fromtimestamp(calendar.timegm(st), tz=timezone.utc)
    return None


# --------------------------------------------------------------------------
# RSS feeds
# --------------------------------------------------------------------------
def parse_feed(content: bytes | str, feed_cfg: dict[str, Any], since: datetime) -> list[NewsItem]:
    parsed = feedparser.parse(content)
    items: list[NewsItem] = []
    for entry in parsed.entries:
        published = _entry_time(entry)
        if published is None or published < since:
            continue
        title = clean_text(entry.get("title", ""), 300)
        link = (entry.get("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        summary = clean_text(entry.get("summary", "") or entry.get("description", ""))
        items.append(
            NewsItem(
                title=title,
                url=link,
                source=feed_cfg["name"],
                published=published,
                summary=summary,
                category=feed_cfg.get("category", "news"),
                weight=float(feed_cfg.get("weight", 1.0)),
                cves=extract_cves(title, summary),
            )
        )
    return items


def fetch_feeds(feeds: list[dict[str, Any]], since: datetime) -> tuple[list[NewsItem], list[str]]:
    items: list[NewsItem] = []
    errors: list[str] = []
    for feed in feeds:
        try:
            resp = http.request("GET", feed["url"], retries=3, timeout=25)
            got = parse_feed(resp.content, feed, since)
            log.info("feed %-28s %d recent items", feed["name"], len(got))
            items.extend(got)
        except Exception as exc:  # one bad feed must not stop research
            msg = f"{feed.get('name')}: {exc}"
            log.warning("feed error %s", msg)
            errors.append(msg[:300])
    return items, errors


# --------------------------------------------------------------------------
# CISA KEV
# --------------------------------------------------------------------------
def parse_kev(data: dict[str, Any], since: datetime, weight: float = 1.25) -> tuple[set[str], list[NewsItem]]:
    all_cves: set[str] = set()
    new_items: list[NewsItem] = []
    for v in data.get("vulnerabilities", []):
        cve = (v.get("cveID") or "").upper()
        if not cve:
            continue
        all_cves.add(cve)
        try:
            added = datetime.strptime(v.get("dateAdded", ""), "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        # KEV only has dates, so allow "added today or yesterday" for a 24h window
        if added < since - timedelta(hours=24):
            continue
        title = f"CISA adds {cve} ({v.get('vendorProject', '')} {v.get('product', '')}) to Known Exploited Vulnerabilities"
        summary = clean_text(
            f"{v.get('vulnerabilityName', '')}. {v.get('shortDescription', '')} "
            f"Required action: {v.get('requiredAction', '')} "
            f"Known ransomware use: {v.get('knownRansomwareCampaignUse', 'Unknown')}."
        )
        new_items.append(
            NewsItem(
                title=WS_RE.sub(" ", title),
                url=f"https://www.cisa.gov/known-exploited-vulnerabilities-catalog?search_api_fulltext={cve}",
                source="CISA KEV",
                published=added,
                summary=summary,
                category="kev",
                weight=weight,
                cves=[cve],
                in_kev=True,
            )
        )
    return all_cves, new_items


def fetch_kev(cfg: dict[str, Any], since: datetime) -> tuple[set[str], list[NewsItem], str | None]:
    try:
        resp = http.request("GET", cfg["url"], retries=3, timeout=40)
        cves, items = parse_kev(resp.json(), since, float(cfg.get("weight", 1.25)))
        return cves, (items if cfg.get("as_news_items", True) else []), None
    except Exception as exc:
        log.warning("KEV fetch failed: %s", exc)
        return set(), [], f"CISA KEV: {exc}"[:300]


# --------------------------------------------------------------------------
# GitHub security tools
# --------------------------------------------------------------------------
def tool_text_excluded(hay: str, tcfg: dict[str, Any]) -> bool:
    """True if a tool must never be featured.

    exclude_keywords: any one of them blocks the tool.
    exclude_combos:   each combo is a list of word groups; the tool is blocked when
                      every group has a match (e.g. "autonomous" + "pentest"), so a
                      new wording of the same thing is still caught.
    """
    hay = hay.lower()
    if any(k.lower() in hay for k in tcfg.get("exclude_keywords", [])):
        return True
    for combo in tcfg.get("exclude_combos", []):
        if all(any(w.lower() in hay for w in group) for group in combo):
            return True
    return False


def _tool_excluded(repo: dict[str, Any], tcfg: dict[str, Any]) -> bool:
    hay = f"{repo.get('full_name', '')} {repo.get('description') or ''} {' '.join(repo.get('topics') or [])}"
    return tool_text_excluded(hay, tcfg)


def repo_to_tool(repo: dict[str, Any]) -> ToolItem:
    lic = (repo.get("license") or {}) or {}
    return ToolItem(
        name=repo.get("name", ""),
        full_name=repo.get("full_name", ""),
        url=repo.get("html_url", ""),
        description=clean_text(repo.get("description") or "", 300),
        stars=int(repo.get("stargazers_count", 0)),
        license=lic.get("spdx_id") or lic.get("name") or "",
        topics=list(repo.get("topics") or []),
        language=repo.get("language") or "",
        created_at=repo.get("created_at", ""),
        pushed_at=repo.get("pushed_at", ""),
    )


def filter_repos(repos: list[dict[str, Any]], tcfg: dict[str, Any]) -> list[ToolItem]:
    seen: set[str] = set()
    out: list[ToolItem] = []
    for repo in repos:
        fn = repo.get("full_name", "")
        if not fn or fn in seen:
            continue
        seen.add(fn)
        if repo.get("archived") or repo.get("fork") or not (repo.get("description") or "").strip():
            continue
        if _tool_excluded(repo, tcfg):
            continue
        tool = repo_to_tool(repo)
        if tcfg.get("require_license", True) and tool.license in ("", "NOASSERTION"):
            continue
        out.append(tool)
    return out


def fetch_tools(tcfg: dict[str, Any], now: datetime) -> tuple[list[ToolItem], str | None]:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    new_since = (now - timedelta(days=int(tcfg.get("new_repo_days", 120)))).date().isoformat()
    pushed_since = (now - timedelta(days=int(tcfg.get("pushed_within_days", 14)))).date().isoformat()
    repos: list[dict[str, Any]] = []
    # GitHub's search API allows ~30 requests/min with a token, ~10 without.
    pause = 2.2 if token else 6.5
    try:
        for topic in tcfg.get("topics", []):
            queries = [
                f"topic:{topic} created:>={new_since} stars:>={tcfg.get('new_repo_min_stars', 80)}",
                f"topic:{topic} pushed:>={pushed_since} stars:>={tcfg.get('established_min_stars', 1500)}",
            ]
            for q in queries:
                resp = http.request(
                    "GET",
                    "https://api.github.com/search/repositories",
                    params={"q": q, "sort": "stars", "order": "desc", "per_page": 15},
                    headers=dict(headers),
                    retries=3,
                )
                repos.extend(resp.json().get("items", []))
                time.sleep(pause)
        return filter_repos(repos, tcfg), None
    except Exception as exc:
        log.warning("GitHub tool search failed: %s", exc)
        return filter_repos(repos, tcfg), f"GitHub search: {exc}"[:300]


# --------------------------------------------------------------------------
# orchestrator
# --------------------------------------------------------------------------
def run_research(cfg: Config, now: datetime | None = None, lookback_hours: int | None = None) -> ResearchResult:
    now = now or datetime.now(timezone.utc)
    hours = lookback_hours or int(cfg.get("content.lookback_hours", 24))
    since = now - timedelta(hours=hours)
    feeds = cfg.sources.get("feeds", [])
    result = ResearchResult(lookback_hours=hours)

    items, errors = fetch_feeds(feeds, since)
    result.feed_errors.extend(errors)

    kev_cfg = cfg.sources.get("kev", {}) or {}
    if kev_cfg.get("enabled", True):
        kev_cves, kev_items, err = fetch_kev(kev_cfg, since)
        result.kev_cves = kev_cves
        items.extend(kev_items)
        if err:
            result.feed_errors.append(err)

    for it in items:
        if it.cves and any(c in result.kev_cves for c in it.cves):
            it.in_kev = True

    result.news = [i for i in items if i.category in ("news", "advisory", "kev")]
    result.ai = [i for i in items if i.category == "ai"]

    tools, err = fetch_tools(cfg.get("tools_research", {}) or {}, now)
    result.tools = tools
    if err:
        result.feed_errors.append(err)
    return result
