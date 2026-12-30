"""Daily explainer video (vertical Reel) with an AI voice-over.

Built only from the day's fact-checked post (draft.json): the same news titles
and summaries, tool, lesson and tip. Nothing new is written here, so nothing
can slip past the fact checker.

  scenes  -> one line of narration each (Kokoro TTS, open-source, Apache-2.0)
  render  -> 1080x1920, 30 fps, H.264 + AAC 48 kHz (Reels spec), one file per scene
  mix     -> original synthesized music that ducks under the voice, -14 LUFS

Needs ffmpeg, cairocffi, numpy, kokoro-onnx, soundfile (requirements-video.txt).
The Kokoro model (~350 MB) is downloaded once into KOKORO_DIR (default
~/.cache/kokoro) from the kokoro-onnx GitHub release.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

log = logging.getLogger(__name__)

W, H, FPS = 1080, 1920, 30
X0, X1 = 90, 990
FADE = 0.35
VO_LEAD, VO_TAIL = 0.45, 0.65
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
WORDS_PER_SEC = 2.27         # Kokoro at speed 1.0 (measured on a real day); scaled by speed


# ---------------------------------------------------------------------------
# SCRIPT: scenes and narration from the draft
# ---------------------------------------------------------------------------
@dataclass
class Scene:
    kind: str                     # hook | news | lesson | tool | tip | outro
    voice: str                    # what is spoken
    pill: str = ""
    title: str = ""
    body: str = ""
    note: str = ""                # small line under the body (source, authorized use)
    color: str = "accent"
    duration: float = 0.0         # filled in after the voice is made
    voice_seconds: float = 0.0
    read_only_body: bool = False  # body is shown but not spoken: show it at once, give time to read


def speakable(text: str) -> str:
    """Make text read naturally aloud: no URLs or hashtags, CVE ids spaced out."""
    t = re.sub(r"https?://\S+", "", text)
    t = re.sub(r"#(\w+)", r"\1", t)
    t = re.sub(r"\bCVE-(\d{4})-(\d+)\b", lambda m: f"CVE {m.group(1)} {' '.join(m.group(2))}", t)
    t = t.replace("e.g.", "for example").replace("i.e.", "that is").replace("&", " and ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text.strip())
    return [p for p in parts if p]


def tool_name_and_short(comp: dict[str, Any], tool: dict[str, Any]) -> tuple[str, str]:
    """'shirudo: eBPF security platform' -> ('shirudo', 'eBPF security platform')."""
    card = comp.get("tool", {}).get("card_title", "")
    name, _, short = card.partition(":")
    return (name.strip() or tool.get("name", "")), short.strip()


def build_scenes(draft: dict[str, Any], brand: str, level: int = 0) -> list[Scene]:
    """Scenes in this order (no date anywhere):
         1. the day's lesson, in simple words (the first thing people hear)
         2. the lesson explained   3. top stories   4. quick tip   5. tool of the day (short, last)
         6. follow
    Lower levels make a shorter video:
       0: news title + first summary sentence, full lesson
       1: same, lesson cut to two sentences
       2: news titles only (summary stays on screen), lesson two sentences
       3: as 2, lesson one sentence
    """
    comp = draft["components"]
    news = draft.get("news", [])
    lesson = draft.get("lesson") or {}
    tool = draft.get("tool") or {}
    day = draft.get("day_number")
    lesson_title = lesson.get("title", "") if comp.get("lesson") else ""

    if lesson_title:
        hook = Scene("hook", speakable(f"Learn cybersecurity in simple words, one lesson a day. "
                                       f"Today's lesson: {lesson_title}."),
                     pill=f"DAILY CYBER LEARNING · DAY {day}" if day else "DAILY CYBER LEARNING",
                     note="Today's lesson", title=lesson_title, body="explained simply")
    else:
        hook = Scene("hook", "Learn cybersecurity in simple words, one step a day.",
                     pill="DAILY CYBER LEARNING", note="Today in cyber", title="Cyber, made simple",
                     body="one step a day")
    scenes = [hook]

    if lesson_title:
        expl = comp["lesson"].get("explanation", "")
        keep = {0: 99, 1: 2, 2: 2, 3: 1}[min(level, 3)]
        expl = " ".join(sentences(expl)[:keep])
        if expl:
            scenes.append(Scene("lesson", speakable(expl),
                                pill=f"LEARNING PATHWAY · DAY {day}" if day else "LEARNING PATHWAY",
                                title=lesson_title, body=expl,
                                note=f"Free resource: {lesson.get('resource_name', '')}" if lesson.get("resource_name") else "",
                                color="lime"))

    items = comp.get("news", [])
    order = ["First", "Second", "Third", "Fourth", "Fifth"]
    for i, item in enumerate(items):
        src = news[i].get("source", "") if i < len(news) else ""
        first = (sentences(item.get("summary", "")) or [""])[0]
        lead = order[min(i, 4)] if len(items) > 1 else "The top story"
        intro = "Now, the top stories. " if i == 0 else ""
        voice = f"{intro}{lead}, {item['card_title']}." + (f" {first}" if level < 2 and first else "")
        scenes.append(Scene("news", speakable(voice), pill=f"TOP STORY {i + 1}/{len(items)}",
                            title=item["card_title"], body=first, note=f"Source: {src}" if src else "",
                            color="pink", read_only_body=level >= 2))

    if comp.get("tip"):
        scenes.append(Scene("tip", speakable(f"Here's a quick security tip. {comp['tip']}"), pill="SECURITY TIP",
                            title="Quick tip", body=comp["tip"], color="lime"))

    if comp.get("tool") and tool:
        name, short = tool_name_and_short(comp, tool)
        if short:
            # capitalise "web scanner" -> "Web scanner", but leave "eBPF ..." / "iOS ..." alone
            body = short if (len(short) > 1 and short[1].isupper()) else short[:1].upper() + short[1:]
        else:
            body = (sentences(comp["tool"].get("what_it_does", "")) or [""])[0]
        spoken = f"And the tool of the day: {name}" + (f", {short}" if short else "") + ". For authorized use only."
        where = f"GitHub: {tool['full_name']} · " if tool.get("full_name") else ""
        scenes.append(Scene("tool", speakable(spoken), pill="TOOL OF THE DAY", title=name, body=body,
                            note=f"{where}for authorized use only" if where else "For authorized use only",
                            color="accent"))

    scenes.append(Scene("outro", f"Sources are in the caption. Follow {brand} to learn something new every day.",
                        pill="", title=f"Follow {brand}", body="Learn something new every day",
                        note="Sources are in the caption"))
    return scenes


def estimate_seconds(scenes: list[Scene], speed: float) -> float:
    words = sum(len(s.voice.split()) for s in scenes)
    return words / (WORDS_PER_SEC * speed) + len(scenes) * (VO_LEAD + VO_TAIL)


def choose_level(draft: dict[str, Any], brand: str, max_seconds: float, speed: float) -> int:
    for level in range(4):
        if estimate_seconds(build_scenes(draft, brand, level), speed) <= max_seconds:
            return level
    return 3


# ---------------------------------------------------------------------------
# CAPTIONS for the video post (same order as the video, no date)
# ---------------------------------------------------------------------------
def build_captions(draft: dict[str, Any], brand: str, max_ig_hashtags: int = 10) -> dict[str, Any]:
    comp = draft["components"]
    news = draft.get("news", [])
    lesson = draft.get("lesson") or {}
    tool = draft.get("tool") or {}
    day = draft.get("day_number")
    titles = [n["card_title"] for n in comp.get("news", [])]
    tags = [t if t.startswith("#") else f"#{t}" for t in comp.get("hashtags", [])]
    li_tags = (draft.get("posts", {}).get("linkedin_hashtags") or tags)[:5]
    name, short = tool_name_and_short(comp, tool) if (comp.get("tool") and tool) else ("", "")
    lesson_title = lesson.get("title", "") if comp.get("lesson") else ""
    first_expl = (sentences(comp.get("lesson", {}).get("explanation", "")) or [""])[0]

    opener = "Learn cybersecurity in simple words, one lesson a day."
    lesson_line = (f"Day {day}: {lesson_title}. {first_expl}" if day else f"{lesson_title}. {first_expl}").strip() \
        if lesson_title else ""
    stories = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
    tip = f"Quick tip: {comp['tip']}" if comp.get("tip") else ""
    tool_line = (f"Tool of the Day: {name}" + (f", {short}" if short else "") + " (authorized use only)") if name else ""

    def link(label: str, url: str) -> str:
        return f"• {label} {url}" if label[-1:] in "?!.:" else f"• {label}: {url}"

    links = []
    if lesson.get("resource_url"):
        links.append(link(lesson.get("resource_name") or "Free resource", lesson["resource_url"]))
    links += [link(n.get("source", "Source"), n["url"]) for n in news[:len(titles)] if n.get("url")]
    if tool.get("url") and name:
        links.append(link(name, tool["url"]))
    names = []
    for n in [lesson.get("resource_name", "")] + [n.get("source", "") for n in news[:len(titles)]] + [name]:
        if n and n not in names:
            names.append(n)

    def blocks(emoji: bool) -> str:
        e = (lambda x, t: f"{x} {t}") if emoji else (lambda x, t: t)
        parts = [e("🎓", opener) + ("\n" + lesson_line if lesson_line else ""),
                 (e("📰", "Top stories") + "\n" + stories) if stories else "",
                 e("💡", tip) if tip else "",
                 e("🛠️", tool_line) if tool_line else ""]
        return "\n\n".join(p for p in parts if p)

    follow = f"Follow {brand} to learn something new every day."
    fb = blocks(True) + "\n\n🔗 Sources\n" + "\n".join(links) + f"\n\n{follow}\n\n" + " ".join(tags[:5])
    ig = blocks(True) + f"\n\nSources: {', '.join(names)}" + \
        f"\n🔗 Source links are in today's post on our Facebook page ({brand})" + \
        f"\n\n{follow}\n\n" + " ".join(tags[:max_ig_hashtags])
    li = blocks(False) + "\n\nSources:\n" + "\n".join(links) + "\n\nFollow along for a new lesson every day."
    # YouTube: links are fine in the description. TikTok: links are not clickable, so name the sources.
    yt = blocks(False) + "\n\nSources:\n" + "\n".join(links) + \
        f"\n\nSubscribe to {brand} for a new cyber lesson every day.\n\n" + " ".join(tags[:4] + ["#Shorts"])
    tt = blocks(True) + f"\n\nSources: {', '.join(names)}" + \
        f"\n🔗 Source links are in today's post on our Facebook page ({brand})" + \
        f"\n\n{follow}\n\n" + " ".join(tags[:5])
    title = (f"Day {day}: {lesson_title}, explained simply" if day else f"{lesson_title}, explained simply") \
        if lesson_title else "Cybersecurity, made simple"
    return {"title": title, "facebook": fb, "instagram": ig, "linkedin": li, "youtube": yt, "tiktok": tt,
            "linkedin_hashtags": li_tags, "cover_ms": 2500}


# ---------------------------------------------------------------------------
# VOICE
# ---------------------------------------------------------------------------
def model_dir() -> Path:
    return Path(os.environ.get("KOKORO_DIR", Path.home() / ".cache" / "kokoro"))


def ensure_model() -> Path:
    import requests
    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        f = d / name
        if f.exists() and f.stat().st_size > 1_000_000:
            continue
        log.info("downloading voice model %s", name)
        tmp = f.with_suffix(f.suffix + ".part")
        with requests.get(MODEL_URL + name, stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(1 << 20):
                    fh.write(chunk)
        tmp.replace(f)
    return d


def kokoro_tts(voice: str, speed: float) -> Callable[[str], tuple[np.ndarray, int]]:
    from kokoro_onnx import Kokoro
    d = ensure_model()
    k = Kokoro(str(d / MODEL_FILES[0]), str(d / MODEL_FILES[1]))

    def speak(text: str) -> tuple[np.ndarray, int]:
        samples, sr = k.create(text, voice=voice, speed=speed, lang="en-us")
        return np.asarray(samples, dtype=np.float32), sr
    return speak


# ---------------------------------------------------------------------------
# DRAWING (cairo)
# ---------------------------------------------------------------------------
def _rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease(x): x = clamp(x); return 1 - (1 - x) ** 3
def appear(t, start, dur=0.45): return ease((t - start) / dur)


class Painter:
    def __init__(self, theme: dict[str, str], brand: str, handle_line: str):
        import cairocffi as cairo
        self.cairo = cairo
        self.c = {k: _rgb(v) for k, v in theme.items()}
        self.c.setdefault("red", _rgb("#F87171"))
        self.brand, self.handle_line = brand, handle_line
        self.bg = self._background()

    # helpers ---------------------------------------------------------------
    def font(self, ctx, size, bold=True, mono=False):
        cairo = self.cairo
        fam = "DejaVu Sans Mono" if mono else "Inter"
        ctx.select_font_face(fam, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        ctx.set_font_size(size)

    def wrap(self, ctx, text, width):
        lines, cur = [], ""
        for word in text.split():
            trial = f"{cur} {word}".strip()
            if ctx.text_extents(trial)[4] <= width or not cur:
                cur = trial
            else:
                lines.append(cur); cur = word
        if cur:
            lines.append(cur)
        return lines

    def fit(self, ctx, text, width, max_h, sizes, bold=True, line=1.22):
        for s in sizes:
            self.font(ctx, s, bold)
            lines = self.wrap(ctx, text, width)
            if len(lines) * s * line <= max_h:
                return s, lines
        s = sizes[-1]
        self.font(ctx, s, bold)
        lines = self.wrap(ctx, text, width)
        keep = max(1, int(max_h // (s * line)))
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = lines[-1].rstrip(".,;: ") + "…"
        return s, lines

    def rrect(self, ctx, x, y, w, h, r):
        ctx.new_sub_path()
        ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
        ctx.close_path()

    def pill(self, ctx, text, x, y, color, alpha=1.0, size=34):
        self.font(ctx, size)
        tw = ctx.text_extents(text)[4]
        self.rrect(ctx, x, y, tw + 44, size + 30, (size + 30) / 2)
        ctx.set_source_rgba(*color, 0.16 * alpha); ctx.fill_preserve()
        ctx.set_line_width(2.5); ctx.set_source_rgba(*color, alpha); ctx.stroke()
        ctx.set_source_rgba(*color, alpha); ctx.move_to(x + 22, y + size + 6); ctx.show_text(text)

    def shield(self, ctx, cx, cy, s, color, alpha=1.0, fill=0.18):
        ctx.move_to(cx, cy - s)
        ctx.curve_to(cx + s * 0.55, cy - s * 0.78, cx + s * 0.85, cy - s * 0.72, cx + s * 0.85, cy - s * 0.72)
        ctx.curve_to(cx + s * 0.85, cy + s * 0.2, cx + s * 0.5, cy + s * 0.7, cx, cy + s)
        ctx.curve_to(cx - s * 0.5, cy + s * 0.7, cx - s * 0.85, cy + s * 0.2, cx - s * 0.85, cy - s * 0.72)
        ctx.curve_to(cx - s * 0.85, cy - s * 0.72, cx - s * 0.55, cy - s * 0.78, cx, cy - s)
        ctx.close_path()
        ctx.set_source_rgba(*color, fill * alpha); ctx.fill_preserve()
        ctx.set_line_width(s * 0.09); ctx.set_source_rgba(*color, alpha); ctx.stroke()

    def check(self, ctx, cx, cy, s, color, alpha=1.0, p=1.0):
        cairo = self.cairo
        ctx.set_source_rgba(*color, alpha); ctx.set_line_width(s * 0.22)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        pts = [(cx - s * 0.45, cy), (cx - s * 0.12, cy + s * 0.33), (cx + s * 0.5, cy - s * 0.36)]
        ctx.move_to(*pts[0])
        a = clamp(p * 2)
        ctx.line_to(pts[0][0] + (pts[1][0] - pts[0][0]) * a, pts[0][1] + (pts[1][1] - pts[0][1]) * a)
        if p > 0.5:
            b = clamp(p * 2 - 1)
            ctx.line_to(pts[1][0] + (pts[2][0] - pts[1][0]) * b, pts[1][1] + (pts[2][1] - pts[1][1]) * b)
        ctx.stroke()

    def _background(self):
        cairo = self.cairo
        c = self.c
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
        ctx = cairo.Context(surf)
        g = cairo.LinearGradient(0, 0, W * 0.4, H)
        g.add_color_stop_rgb(0, *c["background_2"]); g.add_color_stop_rgb(1, *c["background"])
        ctx.set_source(g); ctx.paint()
        ctx.set_line_width(1.2); ctx.set_source_rgba(*c["border"], 0.35)
        for x in range(0, W + 1, 90):
            ctx.move_to(x, 0); ctx.line_to(x, H)
        for y in range(0, H + 1, 90):
            ctx.move_to(0, y); ctx.line_to(W, y)
        ctx.stroke()
        for (px, py, col, a, r) in ((0.85, 0.12, "accent", 0.18, 700), (0.1, 0.9, "accent_3", 0.10, 800)):
            rg = cairo.RadialGradient(W * px, H * py, 0, W * px, H * py, r)
            rg.add_color_stop_rgba(0, *c[col], a); rg.add_color_stop_rgba(1, *c[col], 0)
            ctx.set_source(rg); ctx.paint()
        return surf

    def chrome(self, ctx, t_global, total):
        c = self.c
        self.shield(ctx, X0 + 26, 192, 26, c["accent"], 1, fill=0.3)
        self.font(ctx, 36); ctx.set_source_rgba(*c["text"], 1); ctx.move_to(X0 + 70, 205); ctx.show_text(self.brand)
        self.font(ctx, 28, bold=False); ctx.set_source_rgba(*c["muted"], 1)
        ctx.move_to(X0 + 70, 243); ctx.show_text(self.handle_line)
        self.rrect(ctx, X0, 120, X1 - X0, 8, 4); ctx.set_source_rgba(*c["border"], 0.9); ctx.fill()
        self.rrect(ctx, X0, 120, max(8, (X1 - X0) * t_global / total), 8, 4)
        ctx.set_source_rgba(*c["accent"], 1); ctx.fill()

    # scenes ----------------------------------------------------------------
    def scene(self, ctx, sc: Scene, t: float):
        c = self.c
        color = {"accent": c["accent"], "lime": c["accent_2"], "pink": c["accent_3"]}.get(sc.color, c["accent"])
        speak = max(1.0, sc.voice_seconds)
        if sc.kind == "hook":
            a = appear(t, 0.05)
            self.pill(ctx, sc.pill, X0, 470 + 30 * (1 - a), c["accent_2"], a, 36)
            b = appear(t, 0.3)
            self.font(ctx, 62, bold=False); ctx.set_source_rgba(*c["muted"], b)
            ctx.move_to(X0, 680 + 24 * (1 - b)); ctx.show_text(sc.note)
            size, lines = self.fit(ctx, sc.title, X1 - X0, 330, [150, 132, 116, 100, 88, 76], line=1.08)
            e = appear(t, 0.55)
            y = 690 + size * 1.08
            self.font(ctx, size)
            for ln in lines:
                ctx.set_source_rgba(*c["accent"], e); ctx.move_to(X0 - 4, y + 30 * (1 - e)); ctx.show_text(ln)
                y += size * 1.08
            f = appear(t, 0.95)
            self.font(ctx, 56); ctx.set_source_rgba(*c["text"], f)
            ctx.move_to(X0, y + 6); ctx.show_text(sc.body)
            g = appear(t, 1.25)
            cy = min(y + 330, 1450)
            self.shield(ctx, W / 2, cy, 140 * (0.85 + 0.15 * g), c["accent"], g, fill=0.16)
            self.check(ctx, W / 2, cy, 120, c["accent_2"], g, appear(t, 1.5, 0.6))
            return
        if sc.kind == "outro":
            a = appear(t, 0.05)
            self.shield(ctx, W / 2, 760, 170 * (0.9 + 0.1 * a), c["accent"], a, fill=0.2)
            self.check(ctx, W / 2, 760, 145, c["accent_2"], a, appear(t, 0.4, 0.6))
            b = appear(t, 0.7)
            for txt, y, size, col, bold in ((sc.title, 1110, 70, c["text"], True), (sc.body, 1190, 46, c["muted"], False)):
                self.font(ctx, size, bold)
                tw = ctx.text_extents(txt)[4]
                ctx.set_source_rgba(*col, b); ctx.move_to((W - tw) / 2, y); ctx.show_text(txt)
            e = appear(t, 1.3)
            self.font(ctx, 40)
            tw = ctx.text_extents(sc.note)[4] + 44
            self.pill(ctx, sc.note, (W - tw) / 2, 1290, c["accent_2"], e, 40)
            return

        # news / lesson / tool / tip: pill, title, body revealed line by line with the voice
        a = appear(t, 0.05)
        self.pill(ctx, sc.pill, X0, 330, color, a, 34)
        tsize, tlines = self.fit(ctx, sc.title, X1 - X0, 380, [96, 86, 76, 68, 60])
        y = 470
        self.font(ctx, tsize)
        for ln in tlines:
            ctx.set_source_rgba(*c["text"] if sc.kind == "news" else color, a)
            ctx.move_to(X0, y + 24 * (1 - a)); ctx.show_text(ln)
            y += tsize * 1.18
        y += 30
        if sc.body:
            room = 1560 - y - (90 if sc.note else 0)
            bsize, blines = self.fit(ctx, sc.body, X1 - X0 - 60, room - 60, [54, 50, 46, 42, 38], bold=False, line=1.3)
            box_h = len(blines) * bsize * 1.3 + 60
            pa = appear(t, 0.3)
            self.rrect(ctx, X0, y, X1 - X0, box_h, 28)
            ctx.set_source_rgba(*c["panel"], 0.92 * pa); ctx.fill_preserve()
            ctx.set_line_width(3); ctx.set_source_rgba(*c["border"], pa); ctx.stroke()
            self.font(ctx, bsize, bold=False)
            yy = y + 30 + bsize
            # lines appear in step with the narration (title is spoken first)
            span = speak * 0.85
            for i, ln in enumerate(blines):
                start = 0.5 if sc.read_only_body else VO_LEAD + span * (0.15 + 0.85 * i / max(1, len(blines)))
                la = appear(t, start, 0.35)
                ctx.set_source_rgba(*c["text"], la * pa); ctx.move_to(X0 + 30, yy); ctx.show_text(ln)
                yy += bsize * 1.3
            y += box_h + 40
        if sc.note:
            na = appear(t, 0.8)
            self.font(ctx, 34, bold=False); ctx.set_source_rgba(*c["muted"], na)
            ctx.move_to(X0, y + 34); ctx.show_text(sc.note)


# ---------------------------------------------------------------------------
# MUSIC (synthesized here, no third-party audio)
# ---------------------------------------------------------------------------
def make_music(path: Path, seconds: float, sr: int = 48000) -> None:
    t = np.arange(int(seconds * sr)) / sr
    out = np.zeros((len(t), 2))
    chords = [[57, 60, 64], [53, 57, 60], [48, 55, 64], [55, 59, 62]]
    beat = 60 / 80
    bar = 4 * beat
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)  # noqa: E731
    for b in range(int(math.ceil(seconds / bar))):
        notes = chords[b % 4]
        s0 = int(b * bar * sr)
        s1 = min(len(t), int((b + 1) * bar * sr) + sr)
        seg = t[s0:s1] - b * bar
        env = np.minimum(1, seg / 0.8) * np.exp(-np.maximum(0, seg - bar) * 4)
        for k, m in enumerate(notes):
            f = hz(m)
            pad = np.sin(2 * np.pi * f * seg) + 0.5 * np.sin(2 * np.pi * f * 1.003 * seg) + 0.25 * np.sin(4 * np.pi * f * seg)
            pan = 0.35 + 0.15 * k
            out[s0:s1, 0] += pad * env * (1 - pan) * 0.06
            out[s0:s1, 1] += pad * env * pan * 0.06
        out[s0:s1] += (np.sin(2 * np.pi * hz(notes[0] - 12) * seg) * env * 0.09)[:, None]
        for e in range(8):
            ps = int((b * bar + e * beat / 2) * sr)
            if ps >= len(t):
                break
            pe = min(len(t), ps + int(0.6 * sr))
            pt = t[ps:pe] - t[ps]
            m = notes[[0, 1, 2, 1, 0, 2, 1, 2][e]] + 12
            pl = np.sin(2 * np.pi * hz(m) * pt) * np.exp(-pt * 7) * 0.05
            out[ps:pe, 0] += pl * (0.7 if e % 2 else 0.3)
            out[ps:pe, 1] += pl * (0.3 if e % 2 else 0.7)
    fade = np.minimum(1, t / 1.0) * np.minimum(1, (seconds - t) / 2.0)
    out *= fade[:, None]
    out /= max(1e-9, np.abs(out).max()) / 0.45
    _write_wav(path, out, sr)


def _write_wav(path: Path, x: np.ndarray, sr: int) -> None:
    x = np.clip(x, -1, 1)
    ch = 1 if x.ndim == 1 else x.shape[1]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(ch); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


# ---------------------------------------------------------------------------
# RENDER
# ---------------------------------------------------------------------------
@dataclass
class VideoResult:
    path: Path
    duration: float
    level: int
    scenes: list[dict[str, Any]] = field(default_factory=list)


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def render_video(draft: dict[str, Any], out_dir: Path, *, brand: str, theme: dict[str, str],
                 handle_line: str = "Daily cyber, made simple", voice: str = "af_heart", speed: float = 1.08,
                 max_seconds: float = 85.0, tts: Callable[[str], tuple[np.ndarray, int]] | None = None) -> VideoResult:
    import cairocffi as cairo

    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "_video_work"
    work.mkdir(exist_ok=True)
    speak = tts or kokoro_tts(voice, speed)

    level = choose_level(draft, brand, max_seconds, speed)
    while True:
        scenes = build_scenes(draft, brand, level)
        clips = [speak(s.voice) for s in scenes]
        for s, (x, sr) in zip(scenes, clips):
            s.voice_seconds = len(x) / sr
            s.duration = max(3.0, round((VO_LEAD + s.voice_seconds + VO_TAIL) * FPS) / FPS)
            if s.read_only_body and s.body:
                s.duration = max(s.duration, 6.0)
        total = sum(s.duration for s in scenes)
        if total <= max_seconds or level >= 3:
            break
        log.info("video would be %.1fs; shortening (level %d -> %d)", total, level, level + 1)
        level += 1
    if total > 90:
        raise RuntimeError(f"video is {total:.0f}s, over the 90 s Reel limit")

    painter = Painter(theme, brand, handle_line)
    files, t0, starts = [], 0.0, []
    for i, sc in enumerate(scenes):
        starts.append(t0 + VO_LEAD)
        final = work / f"scene{i}.mp4"
        tmp = work / f"scene{i}.part.mp4"
        n = round(sc.duration * FPS)
        proc = subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
             "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-profile:v", "high", "-g", "60", "-keyint_min", "60",
             "-sc_threshold", "0", "-r", str(FPS), str(tmp)], stdin=subprocess.PIPE)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        ctx = cairo.Context(surf)
        for f in range(n):
            t = f / FPS
            ctx.set_source_surface(painter.bg); ctx.paint()
            painter.chrome(ctx, t0 + t, total)
            a = clamp((sc.duration - t) / FADE) if i == 0 else min(clamp(t / FADE), clamp((sc.duration - t) / FADE))
            ctx.push_group()
            painter.scene(ctx, sc, t)
            ctx.pop_group_to_source()
            ctx.paint_with_alpha(a)
            surf.flush()
            proc.stdin.write(bytes(surf.get_data()))
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed on scene {i}")
        os.replace(tmp, final)
        files.append(final)
        t0 += sc.duration

    (work / "scenes.txt").write_text("".join(f"file '{f.name}'\n" for f in files))
    silent, music, vo = work / "silent.mp4", work / "music.wav", work / "voice.wav"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(work / "scenes.txt"),
          "-c", "copy", str(silent)])
    make_music(music, total)
    sr = clips[0][1]
    track = np.zeros(int(total * sr), dtype=np.float32)
    for (x, _), st in zip(clips, starts):
        i0 = int(st * sr)
        track[i0:i0 + len(x)] += x[: max(0, len(track) - i0)]
    track *= 0.9 / max(1e-9, float(np.abs(track).max()))
    _write_wav(vo, track, sr)
    fc = ("[1:a]volume=0.6[m];[2:a]aresample=48000,aformat=channel_layouts=stereo,asplit[v1][v2];"
          "[m][v1]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=450[md];"
          "[md][v2]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
    tmp = out_dir / "video.part.mp4"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(music), "-i", str(vo),
          "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
          "-ar", "48000", "-ac", "2", "-shortest", "-movflags", "+faststart", str(tmp)])
    path = out_dir / "video.mp4"
    os.replace(tmp, path)
    for f in work.iterdir():
        f.unlink()
    work.rmdir()
    log.info("video: %s (%.1fs, level %d)", path, total, level)
    return VideoResult(path, round(total, 2), level,
                       [{"kind": s.kind, "voice": s.voice, "seconds": round(s.duration, 2)} for s in scenes])


def save_video_post(out_dir: Path, captions: dict[str, Any], result: VideoResult, url: str) -> None:
    data = dict(captions, duration=result.duration, level=result.level, scenes=result.scenes, video_url=url)
    (out_dir / "video_post.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
