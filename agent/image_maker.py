"""CREATE IMAGES: a clean 1080x1080 branded card (JPEG, as Instagram requires)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONT_DIR / name
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default(size)


def _hex(c: str, alpha: int | None = None) -> tuple[int, ...]:
    c = c.lstrip("#")
    rgb = tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    return rgb + ((alpha,) if alpha is not None else ())


def wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
        if len(lines) == max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    used = " ".join(lines).split()
    if len(used) < len(words) and lines:  # overflow -> ellipsis on last line
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = last.rstrip(",;:") + "…"
    return lines


@dataclass
class CardData:
    brand: str
    date: str                   # YYYY-MM-DD
    headlines: list[str]        # top stories (card titles)
    ai_headline: str | None
    tool_title: str | None
    lesson_day: int | None
    lesson_title: str | None
    footer: str = ""


def render_card(data: CardData, theme: dict[str, str], out_path: Path, size: int = 1080, quality: int = 92) -> Path:
    S = size / 1080  # scale factor so a different size still looks right
    W = H = size
    bg, bg2 = _hex(theme["background"]), _hex(theme["background_2"])
    acc, acc2, acc3 = theme["accent"], theme["accent_2"], theme.get("accent_3", theme["accent"])

    # background gradient
    img = Image.new("RGB", (W, H), bg)
    grad = Image.linear_gradient("L").resize((W, H))
    img = Image.composite(Image.new("RGB", (W, H), bg2), img, grad)

    # soft glow
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W * 0.55, -H * 0.25, W * 1.25, H * 0.40], fill=_hex(acc, 70))
    gd.ellipse([-W * 0.30, H * 0.70, W * 0.35, H * 1.25], fill=_hex(acc3, 40))
    glow = glow.filter(ImageFilter.GaussianBlur(int(140 * S)))
    img = Image.alpha_composite(img.convert("RGBA"), glow)

    # faint grid
    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grid)
    step = int(54 * S)
    for x in range(0, W, step):
        gdraw.line([(x, 0), (x, H)], fill=_hex(theme["border"], 45), width=1)
    for y in range(0, H, step):
        gdraw.line([(0, y), (W, y)], fill=_hex(theme["border"], 45), width=1)
    img = Image.alpha_composite(img, grid)
    d = ImageDraw.Draw(img)

    f_mono = _font("DejaVuSansMono-Bold.ttf", int(22 * S))
    f_mono_s = _font("DejaVuSansMono-Bold.ttf", int(19 * S))
    f_title = _font("Inter-ExtraBold.otf", int(78 * S))
    f_head = _font("Inter-SemiBold.otf", int(33 * S))
    f_num = _font("Inter-ExtraBold.otf", int(30 * S))
    f_panel = _font("Inter-SemiBold.otf", int(28 * S))
    f_foot = _font("Inter-Regular.otf", int(22 * S))
    M = int(64 * S)  # margin
    text_c, muted = _hex(theme["text"]), _hex(theme["muted"])

    # header: brand pill + date
    brand = data.brand.upper()
    pw = d.textlength(brand, font=f_mono) + 40 * S
    d.rounded_rectangle([M, M, M + pw, M + 44 * S], radius=int(22 * S), outline=_hex(acc), width=max(2, int(2 * S)),
                        fill=_hex(theme["panel"]))
    d.text((M + 20 * S, M + 22 * S), brand, font=f_mono, fill=_hex(acc), anchor="lm")
    dt = datetime.strptime(data.date, "%Y-%m-%d").strftime("%a %d %b %Y").upper()
    d.text((W - M, M + 22 * S), dt, font=f_mono, fill=muted, anchor="rm")

    # title
    y = M + 84 * S
    d.text((M, y), "DAILY CYBER BRIEF", font=f_title, fill=text_c)
    y += 98 * S
    d.rectangle([M, y, M + 120 * S, y + 7 * S], fill=_hex(acc))
    d.rectangle([M + 128 * S, y, M + 168 * S, y + 7 * S], fill=_hex(acc2))
    d.rectangle([M + 176 * S, y, M + 196 * S, y + 7 * S], fill=_hex(acc3))

    # top stories
    y += 40 * S
    d.text((M, y), "// TOP STORIES", font=f_mono_s, fill=_hex(acc))
    y += 40 * S
    text_w = W - M * 2 - 84 * S
    for i, h in enumerate(data.headlines[:3], 1):
        lines = wrap(d, h, f_head, int(text_w), 2)
        row_h = max(70 * S, len(lines) * 42 * S + 10 * S)
        d.rounded_rectangle([M, y, M + 60 * S, y + 60 * S], radius=int(14 * S), fill=_hex(theme["panel"]),
                            outline=_hex(theme["border"]), width=2)
        d.text((M + 30 * S, y + 30 * S), f"{i:02d}", font=f_num, fill=_hex(acc), anchor="mm")
        ty = y + (6 * S if len(lines) == 2 else 12 * S)
        for ln in lines:
            d.text((M + 84 * S, ty), ln, font=f_head, fill=text_c)
            ty += 42 * S
        y += row_h + 18 * S

    def panel(x0: float, y0: float, x1: float, y1: float, label: str, color: str, body: str, lines_max: int) -> None:
        d.rounded_rectangle([x0, y0, x1, y1], radius=int(20 * S), fill=_hex(theme["panel"]),
                            outline=_hex(theme["border"]), width=2)
        d.rectangle([x0, y0 + 22 * S, x0 + 6 * S, y1 - 22 * S], fill=_hex(color))
        d.text((x0 + 28 * S, y0 + 22 * S), label, font=f_mono_s, fill=_hex(color))
        ty = y0 + 58 * S
        for ln in wrap(d, body, f_panel, int(x1 - x0 - 56 * S), lines_max):
            d.text((x0 + 28 * S, ty), ln, font=f_panel, fill=text_c)
            ty += 36 * S

    footer_y = H - M - 10 * S
    bottom = footer_y - 30 * S
    if data.ai_headline:
        ai_h = 140 * S
        panel(M, y, W - M, y + ai_h, "AI UPDATE", acc3, data.ai_headline, 2)
        y += ai_h + 20 * S
    half = (W - 2 * M - 20 * S) / 2
    if data.tool_title or data.lesson_title:
        ph = max(150 * S, bottom - y)
        if data.tool_title and data.lesson_title:
            panel(M, y, M + half, y + ph, "TOOL OF THE DAY", acc2, data.tool_title, 3)
            panel(M + half + 20 * S, y, W - M, y + ph, f"LEARN · DAY {data.lesson_day}", acc, data.lesson_title, 3)
        elif data.tool_title:
            panel(M, y, W - M, y + ph, "TOOL OF THE DAY", acc2, data.tool_title, 3)
        else:
            panel(M, y, W - M, y + ph, f"LEARN · DAY {data.lesson_day}", acc, data.lesson_title or "", 3)

    # footer
    d.text((M, footer_y), data.footer or f"Follow {data.brand} · sources linked in the post", font=f_foot, fill=muted,
           anchor="lm")
    d.text((W - M, footer_y), "#CyberSecurity", font=f_foot, fill=_hex(acc), anchor="rm")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(out_path, "JPEG", quality=quality, optimize=True, progressive=False)
    return out_path


def card_from_components(brand: str, date: str, comp: dict[str, Any], tool_name: str | None,
                         lesson_day: int | None, lesson_title: str | None, handle: str = "") -> CardData:
    tool_title = None
    if tool_name and comp.get("tool"):
        tool_title = comp["tool"].get("card_title") or tool_name
    ai = comp.get("ai") or []
    return CardData(
        brand=brand,
        date=date,
        headlines=[n["card_title"] for n in comp.get("news", [])],
        ai_headline=ai[0]["card_title"] if ai else None,
        tool_title=tool_title,
        lesson_day=lesson_day,
        lesson_title=lesson_title,
        footer=f"Follow {handle or brand} · sources linked in the post",
    )
