"""SELECT part 2: rank by importance.

Order of importance (from your brief): actively exploited vulnerabilities,
major breaches, widely used software first. Every signal is explained in
`explain_score` so the daily log shows *why* an item won.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

from .models import NewsItem, ToolItem


def _contains_any(text: str, words: list[str]) -> list[str]:
    hits = []
    low = text.lower()
    for w in words:
        if re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", low):
            hits.append(w)
    return hits


def explain_score(item: NewsItem, rcfg: dict[str, Any], now: datetime | None = None) -> tuple[float, list[str]]:
    now = now or datetime.now(timezone.utc)
    text = f"{item.title} {item.summary}"
    score = 10.0 * item.weight
    why = [f"source weight {item.weight:g}"]

    if item.in_kev:
        score += 30
        why.append("CVE in CISA KEV (+30)")
    exploited = _contains_any(text, rcfg.get("exploited_keywords", []))
    if exploited:
        score += 25
        why.append(f"exploited signal {exploited[:2]} (+25)")
    elif _contains_any(text, rcfg.get("poc_keywords", [])):
        score += 8
        why.append("public proof-of-concept (+8)")
    breach = _contains_any(text, rcfg.get("breach_keywords", []))
    if breach:
        score += 12
        why.append(f"breach signal {breach[:2]} (+12)")
    vendors = _contains_any(text, rcfg.get("major_vendors", []))
    if vendors:
        bonus = min(15, 8 + 3 * (len(vendors) - 1))
        score += bonus
        why.append(f"widely used software {vendors[:3]} (+{bonus})")
    if item.cves:
        score += 4
        why.append("has CVE ID (+4)")
    if item.also_covered_by:
        bonus = min(12, 4 * len(item.also_covered_by))
        score += bonus
        why.append(f"covered by {len(item.also_covered_by) + 1} outlets (+{bonus})")
    if item.category == "advisory":
        score += 6
        why.append("official advisory (+6)")
    demote = _contains_any(text, rcfg.get("demote_keywords", []))
    if demote:
        score -= 25
        why.append(f"promo/low-value {demote[:2]} (-25)")

    age_h = max(0.0, (now - item.published).total_seconds() / 3600)
    recency = max(0.0, 8.0 - age_h / 3)          # up to +8 for very fresh items
    score += recency
    why.append(f"recency +{recency:.1f}")
    return round(score, 2), why


def rank_news(items: list[NewsItem], rcfg: dict[str, Any], now: datetime | None = None) -> list[NewsItem]:
    for it in items:
        it.score, _ = explain_score(it, rcfg, now)
    return sorted(items, key=lambda i: (-i.score, -i.published.timestamp()))


def pick_top(items: list[NewsItem], n: int, max_per_source: int = 2) -> list[NewsItem]:
    """Take the n best, but avoid one outlet filling the whole Top N."""
    picked: list[NewsItem] = []
    per_source: dict[str, int] = {}
    for it in items:
        if per_source.get(it.source, 0) >= max_per_source:
            continue
        picked.append(it)
        per_source[it.source] = per_source.get(it.source, 0) + 1
        if len(picked) == n:
            break
    return picked


def score_tool(tool: ToolItem, now: datetime | None = None, tcfg: dict[str, Any] | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    tcfg = tcfg or {}
    score = math.log10(max(tool.stars, 1)) * 10
    topics = {t.lower() for t in tool.topics}
    if topics & {t.lower() for t in tcfg.get("defensive_topics", [])}:
        score += 8                      # defensive / blue-team tools first
    if topics & {t.lower() for t in tcfg.get("offensive_topics", [])}:
        score -= 6                      # still allowed, but ranked lower
    try:
        created = datetime.fromisoformat(tool.created_at.replace("Z", "+00:00"))
        age_days = (now - created).days
        if age_days <= 120:
            # new projects gaining stars quickly are the "trending" ones
            score += 10 + min(20, tool.stars / max(age_days, 1))
    except ValueError:
        pass
    if tool.license:
        score += 3
    if len(tool.description) >= 40:
        score += 2
    return round(score, 2)


def rank_tools(tools: list[ToolItem], now: datetime | None = None, tcfg: dict[str, Any] | None = None) -> list[ToolItem]:
    for t in tools:
        t.score = score_tool(t, now, tcfg)
    return sorted(tools, key=lambda t: -t.score)
