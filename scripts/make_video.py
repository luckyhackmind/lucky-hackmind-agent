"""Render the one-off explainer Reel: "What is a firewall?" (Lucky Hackmind).

Vertical 1080x1920, 30 fps, H.264 + AAC, about 46 s. Every line of text
comes from the fact-checked 28 Dec 2026 post (output/2026-12-28/draft.json)
or is general, well-known firewall basics.

    python scripts/make_video.py              # full render -> output/videos/<slug>/video.mp4
    python scripts/make_video.py --stills     # a few PNG frames only, to check the layout
    python scripts/make_video.py --voice      # with an AI voice-over (Kokoro, open-source, Apache-2.0)

Needs: ffmpeg on PATH, pip install cairocffi numpy
Voice-over also needs: pip install kokoro-onnx soundfile, and the model files
kokoro-v1.0.onnx + voices-v1.0.bin from github.com/thewh1teagle/kokoro-onnx releases
(set KOKORO_DIR to their folder). The script lines are in scripts/voiceover_firewall.json.
"""
from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
import wave
from pathlib import Path

import cairocffi as cairo
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SLUG = "2026-12-29-firewall-explainer"
OUT = ROOT / "output" / "videos" / SLUG
W, H, FPS = 1080, 1920, 30

# Theme (same as the daily image card, config/settings.yaml)
def hexrgb(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
BG, BG2 = hexrgb("#0A0F1C"), hexrgb("#101A33")
PANEL, BORDER = hexrgb("#131E36"), hexrgb("#22304F")
CYAN, LIME, PINK = hexrgb("#22D3EE"), hexrgb("#A3E635"), hexrgb("#F472B6")
RED = hexrgb("#F87171")
TEXT, MUTED = hexrgb("#EAF0FA"), hexrgb("#8EA0BF")
SANS = "Inter"
MONO = "DejaVu Sans Mono"

X0, X1 = 90, 990          # content column, clear of the Reels side buttons
FADE = 0.35


# ---------- helpers ----------
def clamp(x, a=0.0, b=1.0): return max(a, min(b, x))
def ease(x): x = clamp(x); return 1 - (1 - x) ** 3
def appear(t, start, dur=0.45): return ease((t - start) / dur)


def font(ctx, size, weight="bold", family=SANS):
    w = cairo.FONT_WEIGHT_BOLD if weight == "bold" else cairo.FONT_WEIGHT_NORMAL
    ctx.select_font_face(family, cairo.FONT_SLANT_NORMAL, w)
    ctx.set_font_size(size)


def wrap(ctx, text, width):
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if ctx.text_extents(trial)[4] <= width or not cur:
            cur = trial
        else:
            lines.append(cur); cur = word
    if cur: lines.append(cur)
    return lines


def text_block(ctx, text, x, y, size, color, width=X1 - X0, weight="bold", alpha=1.0,
               line=1.22, family=SANS, align="left"):
    """Draw wrapped text with its first baseline at y; returns the y below the block."""
    font(ctx, size, weight, family)
    for ln in wrap(ctx, text, width):
        dx = 0
        if align == "center":
            dx = (width - ctx.text_extents(ln)[4]) / 2
        ctx.set_source_rgba(*color, alpha)
        ctx.move_to(x + dx, y); ctx.show_text(ln)
        y += size * line
    return y


def rrect(ctx, x, y, w, h, r):
    ctx.new_sub_path()
    ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    ctx.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    ctx.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    ctx.close_path()


def panel(ctx, x, y, w, h, alpha=1.0, edge=BORDER, r=28):
    rrect(ctx, x, y, w, h, r)
    ctx.set_source_rgba(*PANEL, 0.92 * alpha); ctx.fill_preserve()
    ctx.set_line_width(3); ctx.set_source_rgba(*edge, alpha); ctx.stroke()


def pill(ctx, text, x, y, color, alpha=1.0, size=34):
    font(ctx, size)
    tw = ctx.text_extents(text)[4]
    rrect(ctx, x, y, tw + 44, size + 30, (size + 30) / 2)
    ctx.set_source_rgba(*color, 0.16 * alpha); ctx.fill_preserve()
    ctx.set_line_width(2.5); ctx.set_source_rgba(*color, alpha); ctx.stroke()
    ctx.set_source_rgba(*color, alpha); ctx.move_to(x + 22, y + size + 6); ctx.show_text(text)
    return x + tw + 44


def check(ctx, cx, cy, s, color, alpha=1.0, p=1.0):
    ctx.set_source_rgba(*color, alpha); ctx.set_line_width(s * 0.22)
    ctx.set_line_cap(cairo.LINE_CAP_ROUND); ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    pts = [(cx - s * 0.45, cy), (cx - s * 0.12, cy + s * 0.33), (cx + s * 0.5, cy - s * 0.36)]
    ctx.move_to(*pts[0])
    a = clamp(p * 2); ctx.line_to(pts[0][0] + (pts[1][0] - pts[0][0]) * a, pts[0][1] + (pts[1][1] - pts[0][1]) * a)
    if p > 0.5:
        b = clamp(p * 2 - 1); ctx.line_to(pts[1][0] + (pts[2][0] - pts[1][0]) * b, pts[1][1] + (pts[2][1] - pts[1][1]) * b)
    ctx.stroke()


def cross(ctx, cx, cy, s, color, alpha=1.0):
    ctx.set_source_rgba(*color, alpha); ctx.set_line_width(s * 0.22); ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    d = s * 0.38
    ctx.move_to(cx - d, cy - d); ctx.line_to(cx + d, cy + d)
    ctx.move_to(cx + d, cy - d); ctx.line_to(cx - d, cy + d); ctx.stroke()


def shield(ctx, cx, cy, s, color, alpha=1.0, fill=0.18):
    ctx.move_to(cx, cy - s)
    ctx.curve_to(cx + s * 0.55, cy - s * 0.78, cx + s * 0.85, cy - s * 0.72, cx + s * 0.85, cy - s * 0.72)
    ctx.curve_to(cx + s * 0.85, cy + s * 0.2, cx + s * 0.5, cy + s * 0.7, cx, cy + s)
    ctx.curve_to(cx - s * 0.5, cy + s * 0.7, cx - s * 0.85, cy + s * 0.2, cx - s * 0.85, cy - s * 0.72)
    ctx.curve_to(cx - s * 0.85, cy - s * 0.72, cx - s * 0.55, cy - s * 0.78, cx, cy - s)
    ctx.close_path()
    ctx.set_source_rgba(*color, fill * alpha); ctx.fill_preserve()
    ctx.set_line_width(s * 0.09); ctx.set_source_rgba(*color, alpha); ctx.stroke()


def bricks(ctx, x, y, w, h, alpha=1.0, glow=0.0):
    rows, bh = 3, h / 3
    for r in range(rows):
        off = 0 if r % 2 == 0 else 60
        bx = x - off
        while bx < x + w:
            x0, x1 = max(bx, x), min(bx + 120, x + w)
            rrect(ctx, x0 + 3, y + r * bh + 3, x1 - x0 - 6, bh - 6, 8)
            ctx.set_source_rgba(0.75, 0.33, 0.25, 0.9 * alpha); ctx.fill_preserve()
            ctx.set_source_rgba(0.95, 0.55, 0.42, 0.7 * alpha); ctx.set_line_width(2); ctx.stroke()
            bx += 120
    if glow > 0:
        rrect(ctx, x - 8, y - 8, w + 16, h + 16, 14)
        ctx.set_source_rgba(*CYAN, glow * alpha); ctx.set_line_width(5); ctx.stroke()


def cloud(ctx, cx, cy, s, color, alpha):
    ctx.set_source_rgba(*color, alpha)
    for dx, dy, r in ((-0.55, 0.12, 0.42), (0, -0.12, 0.55), (0.55, 0.12, 0.42), (0, 0.25, 0.45)):
        ctx.arc(cx + dx * s, cy + dy * s, r * s, 0, 2 * math.pi); ctx.fill()


def laptop(ctx, cx, cy, s, color, alpha):
    ctx.set_line_width(s * 0.08); ctx.set_source_rgba(*color, alpha)
    rrect(ctx, cx - s * 0.7, cy - s * 0.5, s * 1.4, s * 0.85, s * 0.08); ctx.stroke()
    ctx.move_to(cx - s, cy + s * 0.5); ctx.line_to(cx + s, cy + s * 0.5); ctx.stroke()


# ---------- background (drawn once) ----------
def make_background():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    ctx = cairo.Context(surf)
    g = cairo.LinearGradient(0, 0, W * 0.4, H)
    g.add_color_stop_rgb(0, *BG2); g.add_color_stop_rgb(1, *BG)
    ctx.set_source(g); ctx.paint()
    ctx.set_line_width(1.2); ctx.set_source_rgba(*BORDER, 0.35)
    for x in range(0, W + 1, 90):
        ctx.move_to(x, 0); ctx.line_to(x, H)
    for y in range(0, H + 1, 90):
        ctx.move_to(0, y); ctx.line_to(W, y)
    ctx.stroke()
    rg = cairo.RadialGradient(W * 0.85, H * 0.12, 0, W * 0.85, H * 0.12, 700)
    rg.add_color_stop_rgba(0, *CYAN, 0.18); rg.add_color_stop_rgba(1, *CYAN, 0)
    ctx.set_source(rg); ctx.paint()
    rg = cairo.RadialGradient(W * 0.1, H * 0.9, 0, W * 0.1, H * 0.9, 800)
    rg.add_color_stop_rgba(0, *PINK, 0.10); rg.add_color_stop_rgba(1, *PINK, 0)
    ctx.set_source(rg); ctx.paint()
    return surf


def chrome(ctx, t_global, total, a):
    """Brand header and progress bar on every frame."""
    shield(ctx, X0 + 26, 192, 26, CYAN, a, fill=0.3)
    font(ctx, 36); ctx.set_source_rgba(*TEXT, a); ctx.move_to(X0 + 70, 205); ctx.show_text("Lucky Hackmind")
    font(ctx, 28, "normal"); ctx.set_source_rgba(*MUTED, a); ctx.move_to(X0 + 70, 243); ctx.show_text("Daily cyber, made simple")
    rrect(ctx, X0, 120, X1 - X0, 8, 4); ctx.set_source_rgba(*BORDER, 0.9); ctx.fill()
    rrect(ctx, X0, 120, max(8, (X1 - X0) * t_global / total), 8, 4); ctx.set_source_rgba(*CYAN, 1); ctx.fill()


# ---------- scenes: each draws content for local time t (seconds) ----------
def s_hook(ctx, t, d):
    a = appear(t, 0.1)
    text_block(ctx, "What is a", X0, 560 + 40 * (1 - a), 92, MUTED, alpha=a)
    b = appear(t, 0.5)
    font(ctx, 168, family="Inter Display")
    ctx.set_source_rgba(*CYAN, b); ctx.move_to(X0 - 6, 760 + 40 * (1 - b)); ctx.show_text("FIREWALL?")
    c = appear(t, 1.1)
    shield(ctx, W / 2, 1110, 170 * (0.85 + 0.15 * c), CYAN, c, fill=0.14)
    bricks(ctx, W / 2 - 110, 1060, 220, 100, c)
    pulse = 0.5 + 0.5 * math.sin(t * 4)
    e = appear(t, 1.7)
    pill(ctx, "Explained in about a minute", X0, 1380, LIME, e * (0.75 + 0.25 * pulse), 40)


def s_gatekeeper(ctx, t, d):
    a = appear(t, 0.05)
    y = text_block(ctx, "A firewall is a", X0, 400, 76, TEXT, alpha=a)
    text_block(ctx, "gatekeeper", X0, y, 110, CYAN, alpha=a, family="Inter Display")
    b = appear(t, 0.5)
    cloud(ctx, W / 2, 700, 95, MUTED, 0.85 * b)
    font(ctx, 32); ctx.set_source_rgba(*BG, b); ctx.move_to(W / 2 - 72, 728); ctx.show_text("Internet")
    wall_y = 930
    bricks(ctx, 150, wall_y, 780, 105, b, glow=0.6 * b)
    laptop(ctx, W / 2, 1255, 110, TEXT, b)
    font(ctx, 32, "normal"); ctx.set_source_rgba(*MUTED, b); ctx.move_to(W / 2 - 108, 1370); ctx.show_text("Your network")
    # packets: green ones pass, red ones are stopped at the wall
    lanes = [250, 390, 540, 690, 830]
    for i in range(12):
        start = 0.9 + i * 0.42
        p = (t - start) / 1.5
        if p < 0 or p > 1.25:
            continue
        good = i % 3 != 1
        lx = lanes[(i * 2) % len(lanes)]
        col = LIME if good else RED
        if good:
            py = 790 + (1220 - 790) * clamp(p)
            alpha = 1 - clamp((p - 0.95) * 4)
            if wall_y - 10 < py < wall_y + 115:
                alpha *= 0.55
        else:
            py = 790 + (wall_y - 40 - 790) * clamp(p * 1.4)
            alpha = 1 - clamp((p - 0.85) * 3)
        rrect(ctx, lx - 34, py - 22, 68, 44, 12); ctx.set_source_rgba(*col, 0.9 * alpha); ctx.fill()
        if not good and p > 0.7:
            cross(ctx, lx, py, 30, TEXT, alpha)
        if good and p > 0.85:
            check(ctx, lx, 1150, 50, LIME, alpha, clamp((p - 0.85) * 6))
    c = appear(t, 1.2)
    panel(ctx, X0, 1460, X1 - X0, 190, c)
    font(ctx, 46); y = 1535
    ctx.set_source_rgba(*TEXT, c); ctx.move_to(X0 + 36, y); ctx.show_text("It checks traffic against")
    x = X0 + 36; ctx.move_to(x, y + 66)
    for word, col in (("ALLOW", LIME), (" or ", TEXT), ("DENY", RED), (" rules.", TEXT)):
        ctx.set_source_rgba(*col, c); ctx.show_text(word)


def s_analogy(ctx, t, d):
    a = appear(t, 0.05)
    y = text_block(ctx, "Think of a building's", X0, 400, 72, TEXT, alpha=a)
    y = text_block(ctx, "security desk", X0, y + 22, 104, CYAN, alpha=a, family="Inter Display")
    text_block(ctx, "with a guest list", X0, y, 72, TEXT, alpha=a)
    b = appear(t, 0.6)
    cx, top = X0 + 40, 820
    panel(ctx, cx, top + 30 * (1 - b), X1 - X0 - 80, 620, b, edge=CYAN)
    rrect(ctx, W / 2 - 110, top - 26 + 30 * (1 - b), 220, 56, 16); ctx.set_source_rgba(*MUTED, b); ctx.fill()
    font(ctx, 44); ctx.set_source_rgba(*TEXT, b); ctx.move_to(cx + 50, top + 120); ctx.show_text("GUEST LIST")
    rows = [("On the list", LIME, True), ("On the list", LIME, True), ("Not on the list", RED, False)]
    for i, (label, col, ok) in enumerate(rows):
        r = appear(t, 1.2 + i * 0.9)
        ry = top + 230 + i * 130
        ctx.set_source_rgba(*BORDER, r); ctx.set_line_width(2)
        ctx.move_to(cx + 50, ry + 40); ctx.line_to(X1 - 90, ry + 40); ctx.stroke()
        ctx.arc(cx + 92, ry - 12, 30, 0, 2 * math.pi); ctx.set_source_rgba(*col, 0.25 * r); ctx.fill()
        font(ctx, 48); ctx.set_source_rgba(*TEXT, r); ctx.move_to(cx + 150, ry + 4); ctx.show_text(label)
        verdict = "Let in" if ok else "Stopped"
        font(ctx, 40); tw = ctx.text_extents(verdict)[4]
        ctx.set_source_rgba(*col, r); ctx.move_to(X1 - 110 - tw, ry + 2); ctx.show_text(verdict)
        if ok:
            check(ctx, cx + 92, ry - 12, 40, LIME, r, r)
        else:
            cross(ctx, cx + 92, ry - 12, 40, RED, r)
    c = appear(t, 4.2)
    text_block(ctx, "Same idea for network traffic.", X0, 1570, 50, MUTED, alpha=c, weight="normal")


def s_default_deny(ctx, t, d):
    a = appear(t, 0.05)
    pill(ctx, "THE KEY IDEA", X0, 330, LIME, a, 34)
    text_block(ctx, "Default-deny", X0, 520, 120, CYAN, alpha=a, family="Inter Display")
    rules = [("ALLOW", "web browsing (HTTPS)", LIME), ("ALLOW", "email", LIME), ("DENY", "everything else", RED)]
    top = 640
    for i, (verb, what, col) in enumerate(rules):
        r = appear(t, 0.7 + i * 0.75)
        ry = top + i * 170 + 30 * (1 - r)
        last = i == 2
        panel(ctx, X0, ry, X1 - X0, 140, r, edge=col if last else BORDER)
        if last and t > 3.0:
            g = 0.5 + 0.5 * math.sin((t - 3.0) * 5)
            rrect(ctx, X0 - 6, ry - 6, X1 - X0 + 12, 152, 32)
            ctx.set_source_rgba(*RED, 0.35 * g * r); ctx.set_line_width(6); ctx.stroke()
        font(ctx, 46, family=MONO); ctx.set_source_rgba(*col, r); ctx.move_to(X0 + 40, ry + 88); ctx.show_text(verb)
        font(ctx, 46); ctx.set_source_rgba(*TEXT, r); ctx.move_to(X0 + 250, ry + 88); ctx.show_text(what)
    c = appear(t, 3.4)
    y = text_block(ctx, "Anything not clearly permitted is blocked.", X0, 1250, 60, TEXT, alpha=c)
    e = appear(t, 4.6)
    text_block(ctx, "That keeps mistakes and surprises to a minimum.", X0, y + 20, 48, MUTED, alpha=e, weight="normal")


def s_tip(ctx, t, d):
    a = appear(t, 0.05)
    pill(ctx, "THIS WEEK IN THE NEWS", X0, 330, PINK, a, 34)
    news = ["Vodafone confirms breach hitting UK customers",
            "Rogers warns customers after internal system breach"]
    y = 470
    for i, n in enumerate(news):
        r = appear(t, 0.35 + i * 0.5)
        panel(ctx, X0, y + 30 * (1 - r), X1 - X0, 150, r)
        text_block(ctx, n, X0 + 36, y + 64 + 30 * (1 - r), 42, TEXT, width=X1 - X0 - 72, alpha=r)
        y += 175
    b = appear(t, 1.6)
    text_block(ctx, "Got a breach notice?", X0, 950, 76, CYAN, alpha=b, family="Inter Display")
    steps = ["Change reused passwords", "Turn on multi-factor authentication",
             "Be wary of unexpected calls or texts about your account"]
    y = 1060
    for i, s in enumerate(steps):
        r = appear(t, 2.3 + i * 0.8)
        ctx.arc(X0 + 34, y + 2, 34, 0, 2 * math.pi); ctx.set_source_rgba(*LIME, 0.2 * r); ctx.fill()
        check(ctx, X0 + 34, y + 2, 34, LIME, r, r)
        y = text_block(ctx, s, X0 + 100, y + 18, 48, TEXT, width=X1 - X0 - 100, alpha=r) + 34


def s_tool(ctx, t, d):
    a = appear(t, 0.05)
    pill(ctx, "TOOL TO EXPLORE", X0, 330, CYAN, a, 34)
    text_block(ctx, "PacketTriage", X0, 530, 116, TEXT, alpha=a, family="Inter Display")
    y = text_block(ctx, "Analyzes a packet capture right in your browser and flags network problems.",
                   X0, 650, 50, MUTED, alpha=appear(t, 0.5), weight="normal")
    # mini packet timeline
    b = appear(t, 0.9)
    top = y + 40
    panel(ctx, X0, top, X1 - X0, 470, b)
    font(ctx, 30, family=MONO); ctx.set_source_rgba(*MUTED, b); ctx.move_to(X0 + 36, top + 62); ctx.show_text("capture.pcap  timeline")
    rng = np.random.default_rng(7)
    heights = rng.uniform(0.15, 1.0, 26)
    flagged = {9, 10, 19}
    reveal = clamp((t - 1.1) / 2.2)
    for i, hgt in enumerate(heights):
        if i / len(heights) > reveal:
            break
        bx = X0 + 40 + i * 31
        bh = 280 * hgt
        col = RED if i in flagged else CYAN
        rrect(ctx, bx, top + 410 - bh, 20, bh, 6); ctx.set_source_rgba(*col, 0.9 * b); ctx.fill()
    if reveal > 0.45:
        fl = appear(t, 2.3)
        pill(ctx, "issue found", X1 - 250, top + 26, RED, fl, 30)
    c = appear(t, 2.8)
    text_block(ctx, "For troubleshooters, DFIR learners and SOC analysts. Only analyze traffic you're authorized to.",
               X0, top + 560, 40, TEXT, alpha=c, weight="normal")


def s_outro(ctx, t, d):
    a = appear(t, 0.05)
    pill(ctx, "LEARNING PATHWAY · DAY 8", X0, 330, LIME, a, 34)
    text_block(ctx, "Learn it free", X0, 530, 104, CYAN, alpha=a, family="Inter Display")
    b = appear(t, 0.5)
    panel(ctx, X0, 610, X1 - X0, 220, b, edge=CYAN)
    text_block(ctx, "Cloudflare Learning:", X0 + 40, 690, 46, MUTED, alpha=b, weight="normal")
    text_block(ctx, "What is a firewall?", X0 + 40, 765, 56, TEXT, alpha=b)
    c = appear(t, 1.2)
    shield(ctx, W / 2, 1100, 140 * (0.9 + 0.1 * c), CYAN, c, fill=0.2)
    check(ctx, W / 2, 1100, 120, LIME, c, appear(t, 1.5, 0.6))
    e = appear(t, 1.9)
    text_block(ctx, "Follow Lucky Hackmind", X0, 1390, 66, TEXT, alpha=e, align="center")
    text_block(ctx, "for a new cyber lesson every day", X0, 1470, 46, MUTED, alpha=e, weight="normal", align="center")


SCENES = [(s_hook, 4.5), (s_gatekeeper, 7.6), (s_analogy, 6.6), (s_default_deny, 7.0),
          (s_tip, 7.6), (s_tool, 6.6), (s_outro, 5.6)]
TOTAL = sum(d for _, d in SCENES)


def draw_frame(ctx, bg, scene, t, d, t_global, d_anim=None):
    ctx.set_source_surface(bg); ctx.paint()
    # dip-to-background transitions inside each scene file
    a = min(clamp(t / FADE), clamp((d - t) / FADE)) if scene is not s_hook else min(1.0, clamp((d - t) / FADE))
    chrome(ctx, t_global, TOTAL, 1.0)
    ctx.push_group()
    # with a voice-over a scene can run longer than designed: stretch its animation to fit
    k = (d_anim / d) if d_anim else 1.0
    scene(ctx, t * k, d_anim or d)
    ctx.pop_group_to_source()
    ctx.paint_with_alpha(a)


def encode_scene(idx, scene, d, t0, bg, d_anim=None):
    final = OUT / f"scene{idx}.mp4"
    tmp = OUT / f"scene{idx}.part.mp4"
    n = round(d * FPS)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
           "-profile:v", "high", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
           "-r", str(FPS), str(tmp)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surf)
    for f in range(n):
        t = f / FPS
        draw_frame(ctx, bg, scene, t, d, t0 + t, d_anim)
        surf.flush()
        proc.stdin.write(bytes(surf.get_data()))
    proc.stdin.close()
    if proc.wait() != 0:
        sys.exit(f"ffmpeg failed on scene {idx}")
    os.replace(tmp, final)
    return final


# ---------- original background music (synthesized, no third-party audio) ----------
def make_music(path, seconds, sr=48000):
    t = np.arange(int(seconds * sr)) / sr
    out = np.zeros((len(t), 2))
    # A minor - F - C - G, 4 beats each at 80 bpm
    chords = [[57, 60, 64], [53, 57, 60], [48, 55, 64], [55, 59, 62]]
    beat = 60 / 80
    bar = 4 * beat
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)
    nbars = int(math.ceil(seconds / bar))
    for b in range(nbars):
        notes = chords[b % 4]
        s0 = int(b * bar * sr)
        s1 = min(len(t), int((b + 1) * bar * sr) + sr)   # 1 s overlap for a smooth pad
        seg = t[s0:s1] - b * bar
        env = np.minimum(1, seg / 0.8) * np.exp(-np.maximum(0, seg - bar) * 4)
        for k, m in enumerate(notes):
            f = hz(m)
            pad = np.sin(2 * np.pi * f * seg) + 0.5 * np.sin(2 * np.pi * f * 1.003 * seg) + 0.25 * np.sin(4 * np.pi * f * seg)
            pan = 0.35 + 0.15 * k
            out[s0:s1, 0] += pad * env * (1 - pan) * 0.06
            out[s0:s1, 1] += pad * env * pan * 0.06
        bass = np.sin(2 * np.pi * hz(notes[0] - 12) * seg) * env * 0.09
        out[s0:s1] += bass[:, None]
        # soft plucked arpeggio, eighth notes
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
    pcm = (out * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())


VO_LEAD, VO_TAIL = 0.45, 0.65    # seconds of quiet before/after each line inside its scene


def make_voice(lines, outdir, voice="af_heart", speed=1.08):
    """Speak each scene's line with Kokoro; returns a list of (samples, sample_rate)."""
    import soundfile as sf
    from kokoro_onnx import Kokoro
    kdir = Path(os.environ.get("KOKORO_DIR", "/tmp/kokoro"))
    k = Kokoro(str(kdir / "kokoro-v1.0.onnx"), str(kdir / "voices-v1.0.bin"))
    clips = []
    for i, text in enumerate(lines):
        samples, sr = k.create(text, voice=voice, speed=speed, lang="en-us")
        sf.write(str(outdir / f"vo{i}.wav"), samples, sr)
        clips.append((np.asarray(samples, dtype=np.float32), sr))
    return clips


def voice_track(clips, starts, total, path):
    sr = clips[0][1]
    out = np.zeros(int(total * sr) + sr, dtype=np.float32)
    for (x, _), st in zip(clips, starts):
        i = int(st * sr)
        out[i:i + len(x)] += x[: len(out) - i]
    out *= 0.9 / max(1e-9, np.abs(out).max())
    pcm = (out[: int(total * sr)] * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(pcm.tobytes())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stills", action="store_true")
    ap.add_argument("--voice", action="store_true", help="add the AI voice-over")
    ap.add_argument("--voice-name", default="af_heart")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    bg = make_background()

    scenes = [(fn, d, None) for fn, d in SCENES]       # (scene, real duration, designed duration)
    clips = None
    if args.voice and not args.stills:
        import json as _json
        lines = _json.loads((ROOT / "scripts" / "voiceover_firewall.json").read_text(encoding="utf-8"))
        assert len(lines) == len(SCENES), "one voice-over line per scene"
        clips = make_voice(lines, OUT, args.voice_name)
        scenes = []
        for (fn, d), (x, sr) in zip(SCENES, clips):
            need = round((VO_LEAD + len(x) / sr + VO_TAIL) * FPS) / FPS
            scenes.append((fn, max(d, need), d))
    global TOTAL
    TOTAL = sum(d for _, d, _ in scenes)

    if args.stills:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        ctx = cairo.Context(surf)
        t0 = 0.0
        moments = {0: 3.0, 1: 4.2, 2: 5.0, 3: 5.6, 4: 6.4, 5: 5.0, 6: 4.0}
        for i, (scene, d) in enumerate(SCENES):
            draw_frame(ctx, bg, scene, moments[i], d, t0 + moments[i])
            surf.write_to_png(str(OUT / f"still{i}.png"))
            t0 += d
        print("stills in", OUT)
        return

    files, t0, starts = [], 0.0, []
    for i, (scene, d, d_anim) in enumerate(scenes):
        starts.append(t0 + VO_LEAD)
        files.append(encode_scene(i, scene, d, t0, bg, d_anim)); t0 += d
        print(f"scene {i} done ({d:.2f}s)", flush=True)
    lst = OUT / "scenes.txt"
    lst.write_text("".join(f"file '{f.name}'\n" for f in files))
    silent = OUT / "silent.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c", "copy", str(silent)], check=True)
    music = OUT / "music.wav"
    make_music(music, TOTAL)
    tmp = OUT / "video.part.mp4"
    voice = OUT / "voice.wav"
    if clips:
        voice_track(clips, starts, TOTAL, voice)
        # music ducks under the voice (sidechain), then one loudness pass for phones
        fc = ("[1:a]volume=0.6[m];[2:a]aresample=48000,aformat=channel_layouts=stereo,asplit[v1][v2];"
              "[m][v1]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=450[md];"
              "[md][v2]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(music), "-i", str(voice),
                        "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
                        "-b:a", "160k", "-ar", "48000", "-ac", "2", "-shortest", "-movflags", "+faststart",
                        str(tmp)], check=True)
    else:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(music),
                        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                        "-ar", "48000", "-ac", "2", "-shortest", "-movflags", "+faststart", str(tmp)], check=True)
    os.replace(tmp, OUT / "video.mp4")
    for f in files + [lst, silent, music, voice] + sorted(OUT.glob("vo*.wav")):
        f.unlink(missing_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "3.0", "-i", str(OUT / "video.mp4"),
                    "-frames:v", "1", "-q:v", "3", str(OUT / "cover.jpg")], check=True)
    print("done:", OUT / "video.mp4")


if __name__ == "__main__":
    main()
