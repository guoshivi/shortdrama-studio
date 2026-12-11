"""Pillow + NumPy vertical short-drama poster compositor."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .paths import find_chinese_font


def _fit_cover(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Resize and center-crop an image to fill (target_w, target_h) without distortion."""
    src_w, src_h = img.size
    scale = max(target_w / src_w, target_h / src_h)
    new_w = max(target_w, int(round(src_w * scale)))
    new_h = max(target_h, int(round(src_h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    return resized.crop((left, top, left + target_w, top + target_h))


def _create_fallback_background(width: int, height: int) -> Image.Image:
    """Create a rich cinematic dark-amber gradient background when no image engine is configured."""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    r = np.clip(22 + 55 * (1.0 - y) + 38 * np.exp(-((x - 0.5) ** 2 + (y - 0.35) ** 2) * 5.0), 0, 255)
    g = np.clip(24 + 34 * (1.0 - y) + 24 * np.exp(-((x - 0.5) ** 2 + (y - 0.35) ** 2) * 5.0), 0, 255)
    b = np.clip(38 + 48 * (1.0 - y) + 18 * np.exp(-((x - 0.5) ** 2 + (y - 0.35) ** 2) * 5.0), 0, 255)
    arr = np.stack([r, g, b], axis=-1).astype(np.uint8)
    return Image.fromarray(arr, mode="RGB")


def _apply_cinematic_scrim(img: Image.Image) -> Image.Image:
    """Add smooth top and bottom dark gradients so title typography stays crisp and readable."""
    w, h = img.size
    rgba = img.convert("RGBA")

    y = np.linspace(0.0, 1.0, h, dtype=np.float32)
    alpha_1d = np.zeros(h, dtype=np.float32)
    # Top subtle vignette (0..0.22)
    top_mask = y < 0.22
    alpha_1d[top_mask] = np.maximum(alpha_1d[top_mask], (1.0 - y[top_mask] / 0.22) ** 1.6 * 120.0)
    # Bottom strong gradient for title area (0.58..1.0)
    bot_mask = y > 0.58
    alpha_1d[bot_mask] = np.maximum(alpha_1d[bot_mask], ((y[bot_mask] - 0.58) / 0.42) ** 1.35 * 215.0)

    overlay = np.zeros((h, w, 4), dtype=np.uint8)
    overlay[:, :, 0] = 10
    overlay[:, :, 1] = 12
    overlay[:, :, 2] = 18
    overlay[:, :, 3] = np.clip(alpha_1d[:, None], 0, 255).astype(np.uint8)

    scrim = Image.fromarray(overlay, mode="RGBA")
    return Image.alpha_composite(rgba, scrim)


def _split_title_lines(title: str) -> list[str]:
    title = title.strip()
    if len(title) <= 5:
        return [title]
    if len(title) <= 10:
        mid = (len(title) + 1) // 2
        return [title[:mid], title[mid:]]
    # Up to 3 lines for longer titles
    chunk = max(4, (len(title) + 2) // 3)
    return [title[i : i + chunk] for i in range(0, len(title), chunk)][:3]


def _load_font(size: int, font_path: Optional[str] = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fp = font_path or find_chinese_font()
    if fp and Path(fp).is_file():
        try:
            return ImageFont.truetype(fp, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def compose_poster(
    title: str,
    output_path: str,
    bg_image_path: Optional[str] = None,
    tagline: str = "精品竖屏短剧 · 全集热播",
    size: tuple[int, int] = (1080, 1440),
    font_path: Optional[str] = None,
) -> Path:
    """Compose a vertical poster JPEG with bold Chinese title typography over an AI background."""
    w, h = size
    if bg_image_path and Path(bg_image_path).is_file():
        with Image.open(bg_image_path) as raw:
            base = _fit_cover(raw.convert("RGB"), w, h)
    else:
        base = _create_fallback_background(w, h)

    canvas = _apply_cinematic_scrim(base)
    lines = _split_title_lines(title or "未命名短剧")

    # Dynamically fit font size so the widest line stays within 84% of poster width
    max_text_w = int(w * 0.84)
    font_size = 152 if len(lines) == 1 else 124
    font = _load_font(font_size, font_path)
    probe_draw = ImageDraw.Draw(canvas)

    while font_size > 48:
        font = _load_font(font_size, font_path)
        widest = max(
            probe_draw.textbbox((0, 0), ln, font=font, stroke_width=6)[2] for ln in lines
        )
        if widest <= max_text_w:
            break
        font_size -= 6

    line_heights = []
    line_widths = []
    for ln in lines:
        bbox = probe_draw.textbbox((0, 0), ln, font=font, stroke_width=6)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])

    line_gap = int(font_size * 0.24)
    total_title_h = sum(line_heights) + line_gap * (len(lines) - 1)
    start_y = int(h * 0.86) - total_title_h

    # Soft blurred shadow layer
    shadow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    cur_y = start_y
    for ln, lw, lh in zip(lines, line_widths, line_heights):
        x = (w - lw) // 2
        s_draw.text((x + 4, cur_y + 8), ln, font=font, fill=(0, 0, 0, 210), stroke_width=8, stroke_fill=(0, 0, 0, 210))
        cur_y += lh + line_gap
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=8))
    canvas = Image.alpha_composite(canvas, shadow_layer)

    # Crisp foreground title (warm gold-white tint with dark stroke)
    draw = ImageDraw.Draw(canvas)
    cur_y = start_y
    for ln, lw, lh in zip(lines, line_widths, line_heights):
        x = (w - lw) // 2
        draw.text(
            (x, cur_y),
            ln,
            font=font,
            fill=(255, 246, 224, 255),
            stroke_width=6,
            stroke_fill=(24, 18, 12, 235),
        )
        cur_y += lh + line_gap

    # Accent divider + subtle tagline below title
    if tagline:
        accent_y = cur_y + 18
        bar_w = int(w * 0.22)
        draw.rounded_rectangle(
            [(w - bar_w) // 2, accent_y, (w + bar_w) // 2, accent_y + 4],
            radius=2,
            fill=(245, 194, 92, 220),
        )
        sub_font = _load_font(32, font_path)
        sb = draw.textbbox((0, 0), tagline, font=sub_font)
        sw = sb[2] - sb[0]
        draw.text(
            ((w - sw) // 2, accent_y + 20),
            tagline,
            font=sub_font,
            fill=(235, 235, 242, 225),
            stroke_width=2,
            stroke_fill=(0, 0, 0, 180),
        )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out, format="JPEG", quality=93, optimize=True)
    return out
