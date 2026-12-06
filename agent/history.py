"""SELECT part 1: de-duplication against what was already posted, and
clustering of the same story reported by several outlets."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .models import NewsItem, ToolItem

TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "cmpid", "ito"}
STOPWORDS = {"a", "an", "the", "to", "of", "in", "on", "for", "and", "or", "with", "by", "as", "at", "is", "are", "from", "new", "its", "after"}


def normalize_url(url: str) -> str:
    """Canonical form so the same article with different tracking junk matches."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(sorted(query)), ""))


def normalize_title(title: str) -> str:
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", title.lower())
    return " ".join(w for w in words if w not in STOPWORDS)


def title_similarity(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    sa, sb = set(na.split()), set(nb.split())
    jaccard = len(sa & sb) / max(1, len(sa | sb))
    return max(ratio, jaccard)


def same_story(a: NewsItem, b: NewsItem, threshold: float) -> bool:
    if normalize_url(a.url) == normalize_url(b.url):
        return True
    if a.cves and b.cves and set(a.cves) & set(b.cves):
        return True
    return title_similarity(a.title, b.title) >= threshold


# --------------------------------------------------------------------------
class History:
    """posted_history.json: everything already published (news, AI, tools)."""

    def __init__(self, path: Path, data: dict[str, Any] | None = None):
        self.path = path
        self.data = data or {"items": []}

    @classmethod
    def load(cls, path: Path) -> "History":
        if path.exists():
            return cls(path, json.loads(path.read_text(encoding="utf-8") or '{"items": []}'))
        return cls(path)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    @property
    def items(self) -> list[dict[str, Any]]:
        return self.data.setdefault("items", [])

    def prune(self, keep_days: int, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        cutoff = (now - timedelta(days=keep_days)).date().isoformat()
        # tools are kept forever so a tool is never featured twice
        self.data["items"] = [i for i in self.items if i.get("type") == "tool" or i.get("date", "") >= cutoff]

    # ---- checks ----------------------------------------------------------
    def has_news(self, item: NewsItem, threshold: float) -> bool:
        url = normalize_url(item.url)
        for h in self.items:
            if h.get("type") not in ("news", "ai"):
                continue
            if h.get("url_norm") == url:
                return True
            if item.cves and set(item.cves) & set(h.get("cves", [])):
                return True
            if title_similarity(item.title, h.get("title", "")) >= threshold:
                return True
        return False

    def has_tool(self, tool: ToolItem) -> bool:
        key = tool.full_name.lower()
        return any(h.get("type") == "tool" and h.get("key") == key for h in self.items)

    # ---- recording -------------------------------------------------------
    def add_news(self, item: NewsItem, date: str, kind: str = "news") -> None:
        self.items.append({
            "type": kind, "date": date, "title": item.title, "url": item.url,
            "url_norm": normalize_url(item.url), "cves": item.cves, "source": item.source,
        })

    def add_tool(self, tool: ToolItem, date: str) -> None:
        self.items.append({"type": "tool", "date": date, "key": tool.full_name.lower(), "url": tool.url, "title": tool.full_name})


# --------------------------------------------------------------------------
def remove_already_posted(items: list[NewsItem], history: History, threshold: float) -> list[NewsItem]:
    return [i for i in items if not history.has_news(i, threshold)]


def cluster_same_story(items: list[NewsItem], threshold: float) -> list[NewsItem]:
    """Merge duplicates of one story. Keeps the highest-weight source and
    records the others in also_covered_by (wider coverage = more important)."""
    ordered = sorted(items, key=lambda i: (-i.weight, i.published))
    kept: list[NewsItem] = []
    for item in ordered:
        for k in kept:
            if same_story(item, k, threshold):
                if item.source != k.source and item.source not in k.also_covered_by:
                    k.also_covered_by.append(item.source)
                k.cves = list(dict.fromkeys(k.cves + item.cves))
                k.in_kev = k.in_kev or item.in_kev
                break
        else:
            kept.append(item)
    return kept
