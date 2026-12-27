"""Transparent PNG Infographic & Callout Card Generator using Pillow.

Generates crisp Vietnamese-safe overlay cards (glass/dark/light/badge) ready to
drop onto a CapCut PC video overlay track via pycapcut.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

# Cross-platform Vietnamese-compatible sans-serif font search order
FONT_CANDIDATES_BOLD = [
    # Windows
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\tahomabd.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    # Linux
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

FONT_CANDIDATES_REGULAR = [
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\tahoma.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]

THEMES: Dict[str, Dict[str, Tuple[int, int, int, int]]] = {
    "dark_glass": {
        "bg": (16, 20, 30, 224),
        "border": (255, 255, 255, 42),
        "accent": (56, 189, 248, 255),
        "badge_bg": (56, 189, 248, 38),
        "title": (248, 250, 252, 255),
        "body": (203, 213, 225, 255),
    },
    "warm_editorial": {
        "bg": (28, 25, 23, 232),
        "border": (251, 191, 36, 90),
        "accent": (251, 191, 36, 255),
        "badge_bg": (251, 191, 36, 36),
        "title": (255, 251, 235, 255),
        "body": (231, 229, 228, 255),
    },
    "clean_light": {
        "bg": (255, 255, 255, 238),
        "border": (15, 23, 42, 30),
        "accent": (37, 99, 235, 255),
        "badge_bg": (37, 99, 235, 26),
        "title": (15, 23, 42, 255),
        "body": (51, 65, 85, 255),
    },
}


def _load_font(size: int, bold: bool = False, font_path: Optional[str] = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: List[str] = []
    if font_path:
        candidates.append(font_path)
    candidates.extend(FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR)
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(text: str, font: ImageFont.ImageFont, max_width: int, draw: ImageDraw.ImageDraw) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines: List[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        bbox = draw.textbbox((0, 0), trial, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def generate_infographic_card(
    output_path: Path,
    title: str,
    bullets: Optional[Iterable[str]] = None,
    badge: Optional[str] = None,
    stat_value: Optional[str] = None,
    width: int = 920,
    theme: str = "dark_glass",
    font_path: Optional[str] = None,
) -> Path:
    """Render a transparent-background PNG Infographic card suitable for 9:16 or 16:9 CapCut overlays."""
    palette = THEMES.get(theme, THEMES["dark_glass"])
    pad_x = 44
    pad_y = 36
    content_width = width - pad_x * 2

    badge_font = _load_font(26, bold=True, font_path=font_path)
    stat_font = _load_font(68, bold=True, font_path=font_path)
    title_font = _load_font(44, bold=True, font_path=font_path)
    body_font = _load_font(32, bold=False, font_path=font_path)

    # Measure layout on a scratch canvas first so card height fits text dynamically
    scratch = Image.new("RGBA", (width, 100), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scratch)

    cursor_y = pad_y
    badge_box = None
    if badge:
        bb = sdraw.textbbox((0, 0), badge.upper(), font=badge_font)
        bw = (bb[2] - bb[0]) + 34
        bh = (bb[3] - bb[1]) + 18
        badge_box = (pad_x, cursor_y, pad_x + bw, cursor_y + bh)
        cursor_y += bh + 20

    stat_lines: List[str] = []
    if stat_value:
        stat_lines = textwrap.wrap(stat_value, width=18)
        cursor_y += len(stat_lines) * 78 + 10

    title_lines = _wrap_text(title, title_font, content_width, sdraw)
    cursor_y += len(title_lines) * 56

    bullet_blocks: List[List[str]] = []
    if bullets:
        cursor_y += 18
        for item in bullets:
            wrapped = _wrap_text(item, body_font, content_width - 36, sdraw)
            if wrapped:
                bullet_blocks.append(wrapped)
                cursor_y += len(wrapped) * 44 + 14

    card_height = cursor_y + pad_y

    img = Image.new("RGBA", (width, card_height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Main rounded card container + left accent bar
    draw.rounded_rectangle(
        (4, 4, width - 5, card_height - 5),
        radius=28,
        fill=palette["bg"],
        outline=palette["border"],
        width=2,
    )
    draw.rounded_rectangle(
        (16, 26, 24, card_height - 26),
        radius=4,
        fill=palette["accent"],
    )

    y = pad_y
    if badge and badge_box:
        draw.rounded_rectangle(badge_box, radius=14, fill=palette["badge_bg"])
        draw.text(
            (badge_box[0] + 17, badge_box[1] + 7),
            badge.upper(),
            font=badge_font,
            fill=palette["accent"],
        )
        y = badge_box[3] + 20

    if stat_lines:
        for line in stat_lines:
            draw.text((pad_x, y), line, font=stat_font, fill=palette["accent"])
            y += 78
        y += 10

    for line in title_lines:
        draw.text((pad_x, y), line, font=title_font, fill=palette["title"])
        y += 56

    if bullet_blocks:
        y += 18
        for block in bullet_blocks:
            draw.ellipse(
                (pad_x + 4, y + 14, pad_x + 16, y + 26),
                fill=palette["accent"],
            )
            for idx, line in enumerate(block):
                draw.text(
                    (pad_x + 32, y),
                    line,
                    font=body_font,
                    fill=palette["body"],
                )
                y += 44
            y += 14

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path.resolve()
