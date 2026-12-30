"""Command line entry point.

  python -m agent.main draft     research -> select -> write -> image -> save draft
  python -m agent.main publish   publish the saved draft (skipped when DRY_RUN=true)
  python -m agent.main run       draft + publish in one go (handy locally)
  python -m agent.main health    token health check (emails warnings)
  python -m agent.main check-buffer   is TikTok / YouTube (through Buffer) ready?

DRY_RUN defaults to true: nothing is ever published unless DRY_RUN=false.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import history as hist
from . import notify, ranking, writer
from .config import Config, load_config
from .curriculum import Progress, flatten
from .formatting import PostBundle, build_posts, text_len
from .image_maker import card_from_components, render_card
from .models import Lesson, NewsItem, PublishResult, ToolItem
from .publishers import buffer, facebook, instagram, linkedin
from .research import ResearchResult, run_research, tool_text_excluded
from .token_health import run_health

log = logging.getLogger("agent")


# --------------------------------------------------------------------------
def local_date(cfg: Config, now: datetime) -> str:
    return now.astimezone(ZoneInfo(cfg.get("schedule.timezone", "Asia/Tokyo"))).strftime("%Y-%m-%d")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def set_github_output(**values: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            for k, v in values.items():
                fh.write(f"{k}={v}\n")


def step_summary(text: str) -> None:
    """Show text on the GitHub run page (does nothing locally)."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text.rstrip() + "\n\n")


def brand(cfg: Config) -> str:
    return cfg.get("brand.name", "Lucky Hackmind")


# --------------------------------------------------------------------------
# SELECT
# --------------------------------------------------------------------------
def select(cfg: Config, research: ResearchResult, history: hist.History, now: datetime
           ) -> tuple[list[NewsItem], list[NewsItem], ToolItem | None, dict[str, Any]]:
    thr = float(cfg.get("history.title_similarity", 0.82))
    rcfg = cfg.get("ranking", {}) or {}
    per_source = int(cfg.get("content.max_items_per_source", 2))

    for it in research.news + research.ai:          # mark items whose CVE is in CISA KEV
        if it.cves and set(it.cves) & research.kev_cves:
            it.in_kev = True
    news = hist.cluster_same_story(hist.remove_already_posted(research.news, history, thr), thr)
    news = ranking.rank_news(news, rcfg, now)
    top = ranking.pick_top(news, int(cfg.get("content.news_items", 3)), per_source)

    ai_n = int(cfg.get("content.ai_items", 1))
    ai: list[NewsItem] = []
    if ai_n > 0:
        ai_pool = hist.cluster_same_story(hist.remove_already_posted(research.ai, history, thr), thr)
        # an AI story already chosen as cyber news must not appear twice
        ai_pool = [a for a in ai_pool if not any(hist.same_story(a, t, thr) for t in top)]
        ai = ranking.pick_top(ranking.rank_news(ai_pool, rcfg, now), ai_n, 1)

    tool = None
    if cfg.get("content.include_tool", True):
        tcfg = cfg.get("tools_research", {}) or {}
        # re-apply the exclude list too, so tools saved earlier are filtered with today's rules
        pool = [t for t in research.tools
                if not tool_text_excluded(f"{t.full_name} {t.description} {' '.join(t.topics)}", tcfg)]
        tools = [t for t in ranking.rank_tools(pool, now, tcfg) if not history.has_tool(t)]
        tool = tools[0] if tools else None

    explain = {
        "news": [{"title": n.title, "source": n.source, "score": n.score,
                  "why": ranking.explain_score(n, rcfg, now)[1]} for n in top],
        "runner_ups": [{"title": n.title, "source": n.source, "score": n.score} for n in news[len(top):len(top) + 5]],
        "candidates": {"news": len(research.news), "ai": len(research.ai), "tools": len(research.tools)},
    }
    return top, ai, tool, explain


# --------------------------------------------------------------------------
# DRAFT
# --------------------------------------------------------------------------
def cmd_draft(cfg: Config, args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    date = args.date or local_date(cfg, now)
    out = cfg.output_dir / date
    out.mkdir(parents=True, exist_ok=True)
    history = hist.History.load(cfg.state_dir / "posted_history.json")
    history.prune(int(cfg.get("history.keep_days", 180)), now)

    try:
        # ---- RESEARCH ------------------------------------------------------
        if args.fixture:
            research = ResearchResult.from_dict(json.loads(Path(args.fixture).read_text(encoding="utf-8")))
            log.info("research: loaded fixture %s", args.fixture)
        else:
            research = run_research(cfg, now)
        news, ai, tool, explain = select(cfg, research, history, now)

        min_news = int(cfg.get("content.min_news_items", 3))
        fallback = int(cfg.get("content.fallback_lookback_hours", 48))
        if not args.fixture and len(news) < min_news and fallback > research.lookback_hours:
            log.info("only %d news items in %dh; widening to %dh", len(news), research.lookback_hours, fallback)
            research = run_research(cfg, now, lookback_hours=fallback)
            news, ai, tool, explain = select(cfg, research, history, now)

        # ---- QUALITY GATE --------------------------------------------------
        reasons = []
        if len(news) < min_news:
            reasons.append(f"only {len(news)} new, quality news items found (need {min_news})")
        if cfg.get("content.require_tool", True) and cfg.get("content.include_tool", True) and not tool:
            reasons.append("no suitable new security tool found")
        if reasons:
            return skip_day(cfg, date, out, reasons, research)

        # ---- LESSON --------------------------------------------------------
        lessons = flatten(cfg.curriculum)
        progress = Progress.load(cfg.state_dir / "curriculum_progress.json")
        lesson = progress.current(lessons, loop=bool(cfg.curriculum.get("loop", False)))
        day_number = progress.day_number() if lesson else None
        remaining = progress.remaining(lessons)

        # ---- WRITE ---------------------------------------------------------
        ctx = writer.build_context(news, ai, tool, lesson, day_number, date)
        if args.components:
            components = json.loads(Path(args.components).read_text(encoding="utf-8"))
            problems = writer.validate(components, ctx)
            if problems:
                raise writer.WriterError("components file failed fact checks: " + "; ".join(problems))
            log.info("write: using components file %s (fact checks passed)", args.components)
        else:
            components = writer.generate(cfg, ctx)

        posts = build_posts(cfg.get, brand(cfg), date, news, ai, tool, lesson, day_number, components)

        # ---- IMAGE ---------------------------------------------------------
        card = card_from_components(brand(cfg), date, components, tool.name if tool else None,
                                    day_number, lesson.title if lesson else None, cfg.get("brand.handle", ""))
        card_path = render_card(card, cfg.get("image.theme"), out / "card.jpg",
                                int(cfg.get("image.size", 1080)), int(cfg.get("image.jpeg_quality", 92)))
        cfg.cards_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(card_path, cfg.cards_dir / f"{date}.jpg")

        # ---- SAVE ----------------------------------------------------------
        draft_video: dict[str, Any] = {"status": "off"}
        draft = {
            "status": "ready",
            "date": date,
            "created_at": now.isoformat(),
            "day_number": day_number,
            "drafted_at_index": progress.next_index,
            "news": [n.to_dict() for n in news],
            "ai": [n.to_dict() for n in ai],
            "tool": tool.to_dict() if tool else None,
            "lesson": lesson.to_dict() if lesson else None,
            "components": components,
            "posts": posts.to_dict(),
            "image_url": cfg.card_public_url(date),
            "selection": explain,
            "feed_errors": research.feed_errors,
            "video": draft_video,
        }
        # ---- VIDEO (optional; a failure here never stops the image post) ---
        if cfg.get("video.enabled", False):
            draft["video"] = make_daily_video(cfg, draft, out)
        write_json(out / "draft.json", draft)
        write_json(out / "status.json", {"status": "ready", "date": date})
        (out / "facebook.txt").write_text(posts.facebook + "\n", encoding="utf-8")
        (out / "instagram.txt").write_text(posts.instagram + "\n", encoding="utf-8")
        (out / "linkedin.txt").write_text(posts.linkedin + "\n", encoding="utf-8")
        (out / "preview.md").write_text(preview_markdown(draft, posts), encoding="utf-8")
        (cfg.output_dir / "LATEST").write_text(date + "\n", encoding="utf-8")
        log.info("draft saved to %s", out)
        for w in posts.warnings:
            log.warning("format: %s", w)

        if lesson is None:
            notify.send_email(f"[{brand(cfg)}] Learning Pathway finished",
                              "The curriculum has no lessons left, so today's post has no lesson section.\n"
                              "Add more lessons to config/curriculum.yaml (or set loop: true).")
        elif remaining <= int(cfg.curriculum.get("warn_when_remaining", 7)):
            log.warning("only %d lessons left in the curriculum", remaining)

        if cfg.approval_mode and not args.no_email:
            send_draft_email(cfg, draft, posts, card_path, out)
        set_github_output(status="ready", date=date)
        return 0
    except Exception as exc:
        log.exception("draft failed")
        write_json(out / "status.json", {"status": "failed", "date": date, "error": str(exc)[:1000]})
        set_github_output(status="failed", date=date)
        notify.send_email(f"[{brand(cfg)}] Daily run FAILED ({date})",
                          f"The draft step failed, so nothing was posted today.\n\nError:\n{exc}\n\n{notify.run_link()}")
        return 1


def skip_day(cfg: Config, date: str, out: Path, reasons: list[str], research: ResearchResult) -> int:
    log.warning("skipping today: %s", reasons)
    write_json(out / "status.json", {"status": "skipped", "date": date, "reasons": reasons,
                                     "feed_errors": research.feed_errors})
    set_github_output(status="skipped", date=date)
    notify.send_email(
        f"[{brand(cfg)}] Nothing posted today ({date})",
        "Research did not find enough quality content, so nothing was posted (as your rules require).\n\n"
        "Reasons:\n- " + "\n- ".join(reasons) +
        ("\n\nFeeds with errors:\n- " + "\n- ".join(research.feed_errors) if research.feed_errors else "") +
        f"\n\n{notify.run_link()}")
    return 0


def preview_markdown(draft: dict[str, Any], posts: PostBundle) -> str:
    lines = [f"# Draft for {draft['date']}", "", f"Image card: `card.jpg`  (public URL once deployed: {draft['image_url'] or 'n/a'})", ""]
    if posts.warnings:
        lines += ["**Warnings:** " + "; ".join(posts.warnings), ""]
    lines += ["## Why these stories", ""]
    for n in draft["selection"]["news"]:
        lines.append(f"- **{n['title']}** ({n['source']}, score {n['score']}): " + ", ".join(n["why"]))
    for name, text, limit in (("Facebook", posts.facebook, None), ("Instagram", posts.instagram, 2200),
                              ("LinkedIn", posts.linkedin, 3000)):
        lim = f" / limit {limit}" if limit else ""
        lines += ["", f"## {name} ({text_len(text)} characters{lim})", "", "```text", text, "```"]
    lines += ["", f"LinkedIn main text: {text_len(posts.linkedin_body)} characters (target 1300).", ""]
    return "\n".join(lines)


def make_daily_video(cfg: Config, draft: dict[str, Any], out: Path) -> dict[str, Any]:
    from . import video_maker
    try:
        result = video_maker.render_video(
            draft, out, brand=brand(cfg), theme=cfg.get("image.theme"),
            voice=cfg.get("video.voice", "af_heart"), speed=float(cfg.get("video.speed", 1.08)),
            max_seconds=float(cfg.get("video.max_seconds", 85)))
        captions = video_maker.build_captions(draft, brand(cfg),
                                              int(cfg.get("platforms.instagram.max_hashtags", 10)))
        url = cfg.video_public_url(draft["date"])
        video_maker.save_video_post(out, captions, result, url)
        return {"status": "ready", "url": url, "duration": result.duration}
    except Exception as exc:
        log.exception("video failed (the image post is not affected)")
        return {"status": "failed", "error": str(exc)[:500]}


def send_draft_email(cfg: Config, draft: dict[str, Any], posts: PostBundle, card: Path,
                     out: Path | None = None) -> None:
    link = notify.run_link()
    mode = "DRY RUN (nothing will be posted)" if cfg.dry_run else "LIVE"
    video = draft.get("video") or {}
    attachments = [card]
    video_note = ""
    if video.get("status") == "ready" and out is not None:
        vfile = out / "video.mp4"
        when = cfg.get("video.not_before", "18:00")
        video_note = (f"VIDEO: a {video.get('duration', 0):.0f}-second Reel with voice-over is attached. "
                      f"Approving also posts it (after {when} your time).\n\n")
        if cfg.get("video.attach_to_email", True) and vfile.exists() and vfile.stat().st_size < 20_000_000:
            attachments.append(vfile)
    elif video.get("status") == "failed":
        video_note = f"VIDEO: could not be made today, so only the image post will go out.\n({video.get('error', '')})\n\n"
    body = (
        f"Today's draft is ready for review. Mode: {mode}\n\n" + video_note
        + ("To publish it: open the link below, then click 'Review deployments' > Approve.\n"
           f"{link}\n\nTo skip today: click Reject (or just ignore it).\n\n" if link else "")
        + "=" * 60 + "\nFACEBOOK\n" + "=" * 60 + f"\n{posts.facebook}\n\n"
        + "=" * 60 + "\nINSTAGRAM\n" + "=" * 60 + f"\n{posts.instagram}\n\n"
        + "=" * 60 + "\nLINKEDIN\n" + "=" * 60 + f"\n{posts.linkedin}\n"
    )
    notify.send_email(f"[{brand(cfg)}] Draft for {draft['date']}: please review", body, attachments=attachments)


# --------------------------------------------------------------------------
# PUBLISH
# --------------------------------------------------------------------------
def wait_for_url(url: str, seconds: int) -> bool:
    import requests
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            r = requests.head(url, timeout=15, allow_redirects=True)
            if r.status_code == 200 and "image" in r.headers.get("Content-Type", "image"):
                return True
        except requests.RequestException:
            pass
        time.sleep(10)
    return False


def cmd_publish(cfg: Config, args: argparse.Namespace) -> int:
    now = datetime.now(timezone.utc)
    date = args.date or (cfg.output_dir / "LATEST").read_text(encoding="utf-8").strip()
    out = cfg.output_dir / date
    draft_path = out / "draft.json"
    if not draft_path.exists():
        log.error("no draft for %s", date)
        return 1
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    if draft.get("status") != "ready":
        log.info("draft status is %s; nothing to publish", draft.get("status"))
        return 0

    age_h = (now - datetime.fromisoformat(draft["created_at"])).total_seconds() / 3600
    max_age = float(cfg.get("content.max_draft_age_hours", 30))
    if age_h > max_age:
        msg = f"Draft for {date} is {age_h:.0f}h old (limit {max_age:.0f}h); not posting stale news."
        log.warning(msg)
        notify.send_email(f"[{brand(cfg)}] Draft expired ({date})", msg)
        return 0

    log_path = cfg.logs_dir / f"{date}.json"
    prior = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    done = {r["platform"] for r in prior.get("results", []) if r.get("ok") and not r.get("skipped")}

    posts = PostBundle.from_dict(draft["posts"])
    image_path = out / "card.jpg"
    image_url = draft.get("image_url") or cfg.card_public_url(date)
    results: list[PublishResult] = []
    platforms = [p for p in ("facebook", "instagram", "linkedin") if cfg.platform_enabled(p)]

    if cfg.dry_run:
        log.info("DRY_RUN=true: not publishing. Posts are in %s", out)
        results = [PublishResult(p, True, skipped=True, error="dry run") for p in platforms]
    else:
        graph_v = cfg.get("apis.graph_api_version", "v27.0")
        meta_token = cfg.secret("META_ACCESS_TOKEN")
        needs_url = [p for p in platforms if p in ("facebook", "instagram") and p not in done]
        url_ok = True
        if needs_url:
            url_ok = bool(image_url) and wait_for_url(image_url, int(cfg.get("hosting.wait_for_image_seconds", 300)))
        for p in platforms:
            if p in done:
                log.info("%s already published for %s; skipping", p, date)
                continue
            if p in ("facebook", "instagram") and not url_ok:
                results.append(PublishResult(p, False, error=f"image not reachable at {image_url or '(no URL)'}; "
                                                             "check GitHub Pages is enabled"))
                continue
            if p == "facebook":
                results.append(facebook.publish(
                    graph_version=graph_v, page_id=cfg.secret("META_PAGE_ID") or "", text=posts.facebook,
                    image_url=image_url, user_token=meta_token, page_token=cfg.secret("META_PAGE_ACCESS_TOKEN")))
            elif p == "instagram":
                results.append(instagram.publish(
                    graph_version=graph_v, ig_user_id=cfg.secret("META_IG_USER_ID") or "", token=meta_token,
                    caption=posts.instagram, image_url=image_url, alt_text=posts.alt_text))
            elif p == "linkedin":
                results.append(linkedin.publish(
                    token=cfg.secret("LINKEDIN_ACCESS_TOKEN"), person_urn=cfg.secret("LINKEDIN_PERSON_URN"),
                    version=cfg.get("apis.linkedin_version", "202611"), body=posts.linkedin_body,
                    hashtags=posts.linkedin_hashtags, image_path=image_path, alt_text=posts.alt_text))

    live_ok = [r for r in results if r.ok and not r.skipped]
    if live_ok or done:
        record_published(cfg, draft, date)

    merged = [r for r in prior.get("results", []) if r.get("platform") in done] + [r.to_dict() for r in results]
    write_json(log_path, {
        "date": date, "dry_run": cfg.dry_run, "published_at": now.isoformat(),
        "results": merged, "selection": draft.get("selection"), "feed_errors": draft.get("feed_errors", []),
        "posts": {"facebook": posts.facebook, "instagram": posts.instagram, "linkedin": posts.linkedin},
    })
    for r in results:
        log.info("%-9s ok=%s %s %s", r.platform, r.ok, r.url or r.post_id, r.error)

    failed = [r for r in results if not r.ok]
    if failed:
        notify.send_email(
            f"[{brand(cfg)}] Posting problem on {', '.join(r.platform for r in failed)} ({date})",
            "\n".join(f"{r.platform}: FAILED\n  {r.error}\n" for r in failed) +
            "\n" + "\n".join(f"{r.platform}: ok {r.url}" for r in live_ok) + f"\n\n{notify.run_link()}")
    return 0 if (not failed or live_ok) else 1


def record_published(cfg: Config, draft: dict[str, Any], date: str) -> None:
    history = hist.History.load(cfg.state_dir / "posted_history.json")
    if not any(h.get("date") == date for h in history.items):
        for n in draft["news"]:
            history.add_news(NewsItem.from_dict(n), date, "news")
        for n in draft["ai"]:
            history.add_news(NewsItem.from_dict(n), date, "ai")
        if draft.get("tool"):
            history.add_tool(ToolItem.from_dict(draft["tool"]), date)
        history.save()
    if draft.get("lesson"):
        progress = Progress.load(cfg.state_dir / "curriculum_progress.json")
        if progress.advance(Lesson.from_dict(draft["lesson"]), date, int(draft["drafted_at_index"])):
            progress.save()


# --------------------------------------------------------------------------
def cmd_health(cfg: Config, args: argparse.Namespace) -> int:
    warnings = run_health(cfg)
    for w in warnings:
        log.warning("health: %s", w)
    if warnings and not args.no_email:
        notify.send_email(f"[{brand(cfg)}] Token health warning",
                          "Please check these before they stop your daily posts:\n\n- " + "\n- ".join(warnings))
    if not warnings:
        log.info("health: all tokens look fine")
    return 0


VIDEO_PLATFORMS = ("facebook", "instagram", "linkedin", "youtube", "tiktok")
BUFFER_PLATFORMS = ("youtube", "tiktok")      # posted through Buffer, videos only
PLATFORM_NAMES = {"facebook": "Facebook", "instagram": "Instagram", "linkedin": "LinkedIn", **buffer.NAMES}


def video_platforms(cfg: Config) -> list[str]:
    """Platforms that get videos. YouTube and TikTok join in once BUFFER_API_KEY is set."""
    out = []
    for p in VIDEO_PLATFORMS:
        if not cfg.platform_enabled(p):
            continue
        if p in BUFFER_PLATFORMS and not cfg.secret("BUFFER_API_KEY"):
            log.info("%s is not connected yet (no BUFFER_API_KEY secret); skipping it", PLATFORM_NAMES[p])
            continue
        out.append(p)
    return out


def post_video_to(platform: str, cfg: Config, meta: dict[str, Any], video: Path, url: str) -> PublishResult:
    """Post one video to one platform. Never raises; the result says what happened."""
    title = meta.get("title", "")
    if platform == "facebook":
        return facebook.publish_reel(
            graph_version=cfg.get("apis.graph_api_version", "v27.0"), page_id=cfg.secret("META_PAGE_ID") or "",
            video_path=video, description=meta["facebook"], title=title,
            user_token=cfg.secret("META_ACCESS_TOKEN"), page_token=cfg.secret("META_PAGE_ACCESS_TOKEN"))
    if platform == "instagram":
        return instagram.publish_reel(
            graph_version=cfg.get("apis.graph_api_version", "v27.0"), ig_user_id=cfg.secret("META_IG_USER_ID") or "",
            token=cfg.secret("META_ACCESS_TOKEN"), caption=meta["instagram"], video_path=video, video_url=url,
            thumb_offset_ms=meta.get("cover_ms"))
    if platform == "linkedin":
        return linkedin.publish_video(
            token=cfg.secret("LINKEDIN_ACCESS_TOKEN"), person_urn=cfg.secret("LINKEDIN_PERSON_URN"),
            version=cfg.get("apis.linkedin_version", "202611"), body=meta["linkedin"],
            hashtags=meta.get("linkedin_hashtags", []), video_path=video, title=title)
    if platform in BUFFER_PLATFORMS:
        # videos made before YouTube/TikTok were added have no caption of their own
        text = meta.get(platform) or meta["facebook" if platform == "youtube" else "instagram"]
        return buffer.publish_video(
            service=platform, api_key=cfg.secret("BUFFER_API_KEY"), text=text, video_url=url, title=title,
            category_id=str(cfg.get("platforms.youtube.category_id", "27")),
            privacy=cfg.get("platforms.youtube.privacy", "public"),
            ai_generated=bool(cfg.get("buffer.ai_label", True)), cover_ms=meta.get("cover_ms"),
            channel=str(cfg.get(f"buffer.channels.{platform}", "") or ""))
    return PublishResult(platform, False, error=f"unknown platform {platform}")


def results_table(title: str, results: list[PublishResult]) -> str:
    rows = [f"### {title}", "", "| Platform | Result | Link |", "|---|---|---|"]
    for r in results:
        state = "not posted (dry run)" if r.skipped else ("✅ posted" if r.ok else "❌ failed")
        detail = " ".join(filter(None, [r.url, r.error])).replace("|", "/").replace("\n", " ")
        rows.append(f"| {PLATFORM_NAMES.get(r.platform, r.platform)} | {state} | {detail or '-'} |")
    return "\n".join(rows)


def cmd_check_buffer(cfg: Config, args: argparse.Namespace) -> int:
    """Is everything ready for TikTok and YouTube? Reads only; never posts."""
    lines, problems = [], 0
    if args.schema_only:
        try:
            found = buffer.schema_problems(None)
            lines += [f"❌ {x}" for x in found] or ["✅ Buffer's API still has every field the agent uses"]
            problems = len(found)
        except Exception as exc:
            lines.append(f"ℹ️ Buffer doesn't show its API format without a key ({exc})")
    else:
        key = cfg.secret("BUFFER_API_KEY")
        wanted = [p for p in BUFFER_PLATFORMS if cfg.platform_enabled(p)]
        if not key:
            problems += 1
            lines.append("❌ The secret BUFFER_API_KEY is not there yet. Add it in this repository: Settings → Secrets "
                         "and variables → Actions → New repository secret (the name must match exactly).")
        else:
            try:
                channels = buffer.list_channels(key)
                lines.append("✅ The Buffer key works")
                for p in wanted:
                    try:
                        ch = buffer.pick_channel(channels, p, str(cfg.get(f"buffer.channels.{p}", "") or ""))
                        lines.append(f"✅ {PLATFORM_NAMES[p]}: connected ({ch.name})")
                    except buffer.BufferError as exc:
                        problems += 1
                        lines.append(f"❌ {PLATFORM_NAMES[p]}: {exc}")
                try:
                    found = buffer.schema_problems(key)
                    problems += len(found)
                    lines += [f"❌ {x}" for x in found] or ["✅ Buffer's API still has every field the agent uses"]
                except Exception as exc:
                    lines.append(f"ℹ️ Could not check Buffer's API format ({exc}); this is usually harmless")
            except Exception as exc:
                problems += 1
                lines.append(f"❌ {exc}")
        for p in BUFFER_PLATFORMS:
            if p not in wanted:
                lines.append(f"ℹ️ {PLATFORM_NAMES[p]} is turned off in config/settings.yaml")
        lines.append("" if problems else
                     "\n**Ready.** Every daily video you approve now also goes to "
                     f"{' and '.join(PLATFORM_NAMES[p] for p in wanted) or 'no extra platform'}.")
    for line in lines:
        if line:
            log.info("%s", line.strip())
    step_summary("### TikTok and YouTube check\n\n" + "\n\n".join(x for x in lines if x))
    return 1 if problems else 0


def cmd_video(cfg: Config, args: argparse.Namespace) -> int:
    """Publish a one-off video from output/videos/<slug>/ (video.mp4 + post.json).

    Platforms already posted (published.json) are skipped, so a re-run never
    posts the same video twice. Daily history and lesson progress are untouched.
    """
    folder = cfg.output_dir / "videos" / args.slug
    video, meta_path = folder / "video.mp4", folder / "post.json"
    if not video.exists() or not meta_path.exists():
        log.error("need %s and %s", video, meta_path)
        return 1
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    log_path = folder / "published.json"
    prior = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    done = {r["platform"] for r in prior.get("results", []) if r.get("ok") and not r.get("skipped")}
    platforms = video_platforms(cfg)
    now = datetime.now(timezone.utc)
    results: list[PublishResult] = []
    if cfg.dry_run:
        log.info("DRY_RUN=true: not publishing the video in %s", folder)
        results = [PublishResult(p, True, skipped=True, error="dry run") for p in platforms]
    else:
        for p in platforms:
            if p in done:
                log.info("%s already has this video; skipping", p)
                continue
            results.append(post_video_to(p, cfg, meta, video, cfg.video_public_url(args.slug)))
    merged = [r for r in prior.get("results", []) if r.get("platform") in done] + [r.to_dict() for r in results]
    write_json(log_path, {"slug": args.slug, "dry_run": cfg.dry_run, "published_at": now.isoformat(), "results": merged})
    for r in results:
        log.info("%-9s ok=%s %s %s", r.platform, r.ok, r.url or r.post_id, r.error)
    failed = [r for r in results if not r.ok]
    live_ok = [r for r in results if r.ok and not r.skipped]
    if failed:
        notify.send_email(
            f"[{brand(cfg)}] Video posting problem on {', '.join(r.platform for r in failed)}",
            "\n".join(f"{r.platform}: FAILED\n  {r.error}\n" for r in failed) +
            "\n" + "\n".join(f"{r.platform}: ok {r.url}" for r in live_ok) + f"\n\n{notify.run_link()}")
    elif live_ok:
        notify.send_email(f"[{brand(cfg)}] Video posted",
                          "\n".join(f"{r.platform}: {r.url or r.post_id}" for r in live_ok))
    return 0 if (not failed or live_ok) else 1


def video_due(cfg: Config, now: datetime, date: str) -> bool:
    """True once it is video.not_before (your time) on the post's own day, or any later day
    (so a draft approved after midnight still gets its video straight away)."""
    tz = ZoneInfo(cfg.get("schedule.timezone", "Asia/Tokyo"))
    hh, mm = (int(x) for x in str(cfg.get("video.not_before", "18:00")).split(":"))
    y, mo, d = (int(x) for x in date.split("-"))
    return now.astimezone(tz) >= datetime(y, mo, d, hh, mm, tzinfo=tz)


def morning_post_published(cfg: Config, date: str) -> bool:
    """The video goes out only if you approved the day's post and it was published."""
    p = cfg.logs_dir / f"{date}.json"
    if not p.exists():
        return False
    data = json.loads(p.read_text(encoding="utf-8"))
    return any(r.get("ok") and not r.get("skipped") for r in data.get("results", []))


def fetch_video(url: str, dest: Path) -> bool:
    import requests
    try:
        with requests.get(url, stream=True, timeout=120) as r:
            if r.status_code != 200:
                return False
            tmp = dest.with_suffix(".part")
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
            tmp.replace(dest)
        log.info("downloaded %s (%d bytes)", url, dest.stat().st_size)
        return dest.stat().st_size > 10_000
    except requests.RequestException:
        return False


def cmd_video_daily(cfg: Config, args: argparse.Namespace) -> int:
    """Post the day's video to every platform that doesn't have it yet
    (evening run, right after a late approval, or "Post now")."""
    now = datetime.now(timezone.utc)
    date = args.date or local_date(cfg, now)
    out = cfg.output_dir / date
    meta_path = out / "video_post.json"
    if not cfg.get("video.enabled", False) or not meta_path.exists():
        log.info("no video for %s", date)
        step_summary(f"There is no video for {date} yet. It is made with the morning draft.")
        return 0
    if args.if_due and not video_due(cfg, now, date):
        log.info("video for %s waits until %s", date, cfg.get("video.not_before"))
        return 0
    if not cfg.dry_run and not morning_post_published(cfg, date):
        log.info("the %s post was not approved/published; the video is not posted either", date)
        step_summary(f"The {date} post has not been approved yet, so its video was not posted.")
        return 0
    draft = json.loads((out / "draft.json").read_text(encoding="utf-8"))
    age_h = (now - datetime.fromisoformat(draft["created_at"])).total_seconds() / 3600
    if age_h > float(cfg.get("content.max_draft_age_hours", 30)):
        log.warning("video for %s is %.0fh old; not posting stale news", date, age_h)
        return 0
    log_path = cfg.logs_dir / f"{date}-video.json"
    prior = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    done = {r["platform"] for r in prior.get("results", []) if r.get("ok") and not r.get("skipped")}
    platforms = [p for p in video_platforms(cfg) if p not in done]
    if not platforms:
        log.info("video for %s already posted everywhere", date)
        step_summary(f"The {date} video is already posted everywhere. Nothing to do.")
        return 0
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    video = out / "video.mp4"
    url = meta.get("video_url") or cfg.video_public_url(date)
    results: list[PublishResult] = []
    if cfg.dry_run:
        results = [PublishResult(p, True, skipped=True, error="dry run") for p in platforms]
    elif not video.exists() and not fetch_video(url, video):
        results = [PublishResult(p, False, error=f"video file not found at {url}") for p in platforms]
    else:
        results = [post_video_to(p, cfg, meta, video, url) for p in platforms]
    merged = [r for r in prior.get("results", []) if r.get("platform") in done] + [r.to_dict() for r in results]
    write_json(log_path, {"date": date, "dry_run": cfg.dry_run, "published_at": now.isoformat(), "results": merged})
    for r in results:
        log.info("video %-9s ok=%s %s %s", r.platform, r.ok, r.url or r.post_id, r.error)
    step_summary(results_table(f"Video for {date}", results))
    failed = [r for r in results if not r.ok]
    live_ok = [r for r in results if r.ok and not r.skipped]
    if failed:
        notify.send_email(
            f"[{brand(cfg)}] Video posting problem on {', '.join(r.platform for r in failed)} ({date})",
            "\n".join(f"{r.platform}: FAILED\n  {r.error}\n" for r in failed) +
            "\n" + "\n".join(f"{r.platform}: ok {r.url}" for r in live_ok) + f"\n\n{notify.run_link()}")
    return 0 if (not failed or live_ok) else 1


def cmd_remake_video(cfg: Config, args: argparse.Namespace) -> int:
    """Make a day's video again from its draft (e.g. after changing the video style).
    Refused once that video has been posted anywhere, so a post never changes under you."""
    now = datetime.now(timezone.utc)
    date = args.date or local_date(cfg, now)
    out = cfg.output_dir / date
    if not (out / "draft.json").exists():
        log.error("no draft for %s", date)
        return 1
    vlog = cfg.logs_dir / f"{date}-video.json"
    if vlog.exists() and not args.force:
        posted = [r["platform"] for r in json.loads(vlog.read_text(encoding="utf-8")).get("results", [])
                  if r.get("ok") and not r.get("skipped")]
        if posted:
            log.error("the %s video is already posted on %s; not remaking it", date, ", ".join(posted))
            return 1
    draft = json.loads((out / "draft.json").read_text(encoding="utf-8"))
    draft["video"] = make_daily_video(cfg, draft, out)
    write_json(out / "draft.json", draft)
    log.info("video for %s: %s", date, draft["video"])
    return 0 if draft["video"].get("status") == "ready" else 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("draft", "publish", "run", "health"):
        sp = sub.add_parser(name)
        sp.add_argument("--date", help="YYYY-MM-DD (default: today in your timezone)")
        sp.add_argument("--no-email", action="store_true", help="don't send emails")
        if name in ("draft", "run"):
            sp.add_argument("--fixture", help="use saved research JSON instead of live research (testing)")
            sp.add_argument("--components", help="use a saved components JSON instead of calling Claude (testing); "
                                                  "it still goes through the fact checker")
    vp = sub.add_parser("video", help="publish a one-off video from output/videos/<slug>/")
    vp.add_argument("--slug", required=True)
    dv = sub.add_parser("video-daily", help="post the day's video Reel")
    dv.add_argument("--date", help="YYYY-MM-DD (default: today in your timezone)")
    dv.add_argument("--if-due", action="store_true", help="only after video.not_before (your time)")
    rv = sub.add_parser("remake-video", help="make a day's video again from its draft")
    rv.add_argument("--date", help="YYYY-MM-DD (default: today in your timezone)")
    rv.add_argument("--force", action="store_true", help="remake even if it was already posted")
    cb = sub.add_parser("check-buffer", help="check the TikTok / YouTube connection (never posts)")
    cb.add_argument("--schema-only", action="store_true", help="only check Buffer's API format (no key needed)")
    args = p.parse_args(argv)
    cfg = load_config()
    log.info("mode: %s, approval: %s", "DRY RUN" if cfg.dry_run else "LIVE", cfg.approval_mode)
    if args.cmd == "draft":
        return cmd_draft(cfg, args)
    if args.cmd == "publish":
        return cmd_publish(cfg, args)
    if args.cmd == "health":
        return cmd_health(cfg, args)
    if args.cmd == "video":
        return cmd_video(cfg, args)
    if args.cmd == "video-daily":
        return cmd_video_daily(cfg, args)
    if args.cmd == "remake-video":
        return cmd_remake_video(cfg, args)
    if args.cmd == "check-buffer":
        return cmd_check_buffer(cfg, args)
    rc = cmd_draft(cfg, args)
    if rc:
        return rc
    date = args.date or local_date(cfg, datetime.now(timezone.utc))
    status = json.loads((cfg.output_dir / date / "status.json").read_text(encoding="utf-8"))
    return cmd_publish(cfg, args) if status.get("status") == "ready" else 0


if __name__ == "__main__":
    sys.exit(main())
