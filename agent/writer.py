"""WRITE: Claude turns the selected items into short, original post components.

Claude writes only the *pieces* (summaries, why-it-matters, lesson text, tip,
hashtags). Links, source names, CVE lists and layout are added by code in
formatting.py, so a link can never be invented or mangled.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

from .config import Config
from .factcheck import check_components, check_structure
from .models import Lesson, NewsItem, ToolItem

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You write the daily post for "{brand}", a cybersecurity and AI education page.
Audience: {audience}
Language: {language}. Tone: professional, clear, friendly, educational. No hype, no fear-mongering, no clickbait.

STRICT RULES (an automatic checker rejects drafts that break them):
1. Use ONLY facts found in the provided items. Never invent facts, CVE IDs, numbers, dates, names, quotes or statistics. If unsure, leave it out.
2. Summarise in your OWN words. Never copy a sentence or a run of 10+ words from the item text (titles included); change both the wording and the sentence structure. No quotation marks around source text.
3. Do NOT include any URLs or web addresses. Links are added automatically.
4. Educational and defensive only: no exploit code, no commands, no payloads, no step-by-step attack instructions. Describe risks and defences, not how to attack.
5. Security tools: describe them as for defenders, learning, or AUTHORIZED testing only.
6. Write for a mixed audience: plain words first; one precise technical detail is fine when it helps analysts (e.g. "it is listed in CISA's KEV catalog").
7. Output ONLY a single JSON object, no markdown fences, no commentary."""

OUTPUT_SPEC = """Return JSON with exactly this shape:
{{
  "news": [   // one object per news item, SAME ORDER and refs as given: {news_refs}
    {{"ref": "N1",
      "card_title": "max 60 chars, punchy but accurate headline for the image card",
      "summary": "1-2 sentences, max 40 words, what happened",
      "why_it_matters": "1 sentence, max 25 words, who is affected / what to do"}}
  ],
  "ai": [     // same rules, refs: {ai_refs}  (empty list if none given)
    {{"ref": "A1", "card_title": "...", "summary": "...", "why_it_matters": "..."}}
  ],
  "tool": {{    // {tool_note}
    "card_title": "max 45 chars, e.g. 'ToolName: one-line purpose'",
    "what_it_does": "1 sentence, max 30 words",
    "who_its_for": "1 short sentence, max 20 words"
  }},
  "lesson": {{  // {lesson_note}
    "explanation": "2-3 short sentences explaining the concept simply, with a relatable analogy if helpful, max 60 words"
  }},
  "tip": "one practical, defensive security tip for everyday people or analysts, max 30 words, no statistics",
  "hashtags": ["#CyberSecurity", "..."],   // 10 relevant hashtags, most relevant first, letters/digits only
  "alt_text": "image description for screen readers, max 300 chars"
}}"""


def build_context(news: list[NewsItem], ai: list[NewsItem], tool: ToolItem | None,
                  lesson: Lesson | None, day_number: int | None, date: str) -> dict[str, Any]:
    def item_dict(prefix: str, i: int, n: NewsItem) -> dict[str, Any]:
        d = {
            "ref": f"{prefix}{i + 1}",
            "title": n.title,
            "source": n.source,
            "published_utc": n.published.strftime("%Y-%m-%d %H:%M"),
            "text": n.summary,
        }
        if n.cves:
            d["cves"] = n.cves
        if n.in_kev:
            d["in_cisa_kev"] = True
        if n.also_covered_by:
            d["also_reported_by"] = n.also_covered_by
        return d

    ctx: dict[str, Any] = {
        "date": date,
        "news": [item_dict("N", i, n) for i, n in enumerate(news)],
        "ai": [item_dict("A", i, n) for i, n in enumerate(ai)],
    }
    if tool:
        ctx["tool"] = {
            "name": tool.name, "repo": tool.full_name, "description": tool.description,
            "stars": tool.stars, "license": tool.license, "language": tool.language, "topics": tool.topics[:8],
        }
    if lesson:
        ctx["lesson"] = {"day": day_number, "module": lesson.module, "title": lesson.title,
                         "concept_to_explain": lesson.concept, "resource": lesson.resource_name}
    return ctx


def source_text_for(ctx: dict[str, Any]) -> tuple[str, str]:
    """(fact_text, copy_text) used by the fact checker."""
    third_party: list[str] = []
    for section in ("news", "ai"):
        for it in ctx.get(section, []):
            third_party += [it["title"], it.get("text", ""), " ".join(it.get("cves", []))]
    if "tool" in ctx:
        t = ctx["tool"]
        third_party += [t["name"], t["repo"], t.get("description", ""), str(t.get("stars", "")), t.get("license", "")]
    own = []
    if "lesson" in ctx:
        own += [ctx["lesson"]["title"], ctx["lesson"]["concept_to_explain"], ctx["lesson"]["resource"]]
    copy_text = "\n".join(third_party)
    return copy_text + "\n" + "\n".join(own), copy_text


def build_messages(cfg: Config, ctx: dict[str, Any], feedback: list[str] | None = None) -> tuple[str, list[dict[str, str]]]:
    system = SYSTEM_PROMPT.format(
        brand=cfg.get("brand.name", ""), audience=cfg.get("audience", "").strip(), language=cfg.get("language", "English"))
    spec = OUTPUT_SPEC.format(
        news_refs=[n["ref"] for n in ctx["news"]],
        ai_refs=[n["ref"] for n in ctx["ai"]],
        tool_note="describe the tool given" if "tool" in ctx else "no tool today: return {}",
        lesson_note="explain concept_to_explain for the lesson given" if "lesson" in ctx else "no lesson today: return {}",
    )
    user = f"Today's material (JSON):\n{json.dumps(ctx, ensure_ascii=False, indent=2)}\n\n{spec}"
    if feedback:
        user += "\n\nYour previous draft was REJECTED by the fact checker for these reasons. Fix every one:\n- " + "\n- ".join(feedback)
    return system, [{"role": "user", "content": user}]


def parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("model reply contained no JSON object")
    return json.loads(text[start:end + 1])


def validate(components: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
    fact_text, copy_text = source_text_for(ctx)
    allowed = {str(ctx.get("lesson", {}).get("day", "")), ctx["date"][:4]}
    problems = check_structure(
        components,
        [n["ref"] for n in ctx["news"]],
        [n["ref"] for n in ctx["ai"]],
        want_tool="tool" in ctx,
        want_lesson="lesson" in ctx,
    )
    problems += check_components(components, fact_text, allowed_numbers=allowed, copy_text=copy_text)
    return problems


class WriterError(RuntimeError):
    pass


def generate(cfg: Config, ctx: dict[str, Any], client: Any | None = None) -> dict[str, Any]:
    """Call Claude, check the result, and retry once with the checker's feedback."""
    if client is None:
        import anthropic  # imported lazily so tests don't need the package
        client = anthropic.Anthropic(api_key=cfg.secret("ANTHROPIC_API_KEY", required=True))
    feedback: list[str] | None = None
    attempts = int(cfg.get("writer.max_attempts", 3))
    for attempt in range(1, attempts + 1):
        system, messages = build_messages(cfg, ctx, feedback)
        # Claude 5.x models: no temperature/top_p/top_k (they return 400), thinking
        # runs by default and counts toward max_tokens, so leave room for it.
        resp = client.messages.create(
            model=cfg.get("writer.model", "claude-sonnet-5-5"),
            max_tokens=int(cfg.get("writer.max_tokens", 8000)),
            system=system,
            messages=messages,
            output_config={"effort": cfg.get("writer.effort", "medium")},
        )
        stop = getattr(resp, "stop_reason", "")
        if stop == "refusal":
            raise WriterError("Claude declined to write today's post (stop_reason=refusal)")
        # read only text blocks: a reply can start with a thinking block
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if stop == "max_tokens" and not text.strip().endswith("}"):
            feedback = ["your reply was cut off; keep every field short and return the complete JSON"]
            log.warning("attempt %d: reply hit max_tokens", attempt)
            continue
        try:
            components = parse_json(text)
        except (ValueError, json.JSONDecodeError) as exc:
            feedback = [f"reply was not valid JSON: {exc}"]
            log.warning("attempt %d: invalid JSON", attempt)
            continue
        feedback = validate(components, ctx)
        if not feedback:
            log.info("writer: draft passed fact checks on attempt %d", attempt)
            return components
        log.warning("attempt %d rejected: %s", attempt, feedback)
    raise WriterError("Claude's draft failed the fact checks: " + "; ".join(feedback or []))


def now_date_str(now: datetime) -> str:
    return now.strftime("%Y-%m-%d")
