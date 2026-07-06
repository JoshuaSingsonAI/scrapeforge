"""
make_icons.py — Generates ScrapeForge extension icons at 16x16, 48x48, 128x128.
Run once: python make_icons.py
"""
import math
import os
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).parent / "extension" / "icons"
OUT.mkdir(parents=True, exist_ok=True)

SIZES = [16, 48, 128]

# Colour palette
BG_START  = (7, 13, 26)     # #070d1a
BG_END    = (11, 17, 45)    # #0b112d
CYAN      = (0, 212, 255)   # #00d4ff
GREEN     = (34, 197, 94)   # #22c55e
WEB_COLOR = (100, 160, 255) # web-strand blue


def lerp_color(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


def draw_icon(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # ── Background: rounded rect with gradient ────────────────────────────
    radius = max(2, size // 5)
    for y in range(size):
        t = y / size
        col = lerp_color(BG_START, BG_END, t)
        x0 = max(0, int(radius - math.sqrt(max(0, radius**2 - (y - radius)**2)))) if y < radius \
             else (max(0, int(radius - math.sqrt(max(0, radius**2 - (size - 1 - y - radius)**2)))) if y > size - 1 - radius else 0)
        x1 = size - x0
        if x1 > x0:
            d.line([(x0, y), (x1 - 1, y)], fill=(*col, 255))

    # ── Spider body (circle) ──────────────────────────────────────────────
    cx, cy = size // 2, size // 2
    body_r = max(2, size // 5)
    for ry in range(-body_r, body_r + 1):
        for rx in range(-body_r, body_r + 1):
            dist = math.sqrt(rx**2 + ry**2)
            if dist <= body_r:
                alpha = int(255 * (1 - max(0, dist - (body_r - 1))))
                px, py = cx + rx, cy + ry
                if 0 <= px < size and 0 <= py < size:
                    t = dist / body_r
                    col = lerp_color(CYAN, GREEN, t)
                    img.putpixel((px, py), (*col, alpha))

    if size >= 48:
        # ── Spider legs (8 lines) ─────────────────────────────────────────
        leg_len = size * 0.38
        leg_w = max(1, size // 32)
        angles = [-150, -120, -60, -30, 30, 60, 120, 150]  # degrees
        for ang in angles:
            rad = math.radians(ang)
            start_r = body_r + 1
            ex = cx + int(math.cos(rad) * leg_len)
            ey = cy + int(math.sin(rad) * leg_len)
            sx = cx + int(math.cos(rad) * start_r)
            sy = cy + int(math.sin(rad) * start_r)
            d.line([(sx, sy), (ex, ey)], fill=(*CYAN, 200), width=leg_w)
            # Elbow joint
            mid_r = leg_len * 0.5
            mx = cx + int(math.cos(rad) * mid_r)
            my = cy + int(math.sin(rad) * mid_r)
            # Slight kink for realism
            kink_x = mx + int(math.sin(rad) * (size * 0.06))
            kink_y = my - int(math.cos(rad) * (size * 0.06))
            d.line([(sx, sy), (kink_x, kink_y)], fill=(*CYAN, 180), width=leg_w)
            d.line([(kink_x, kink_y), (ex, ey)], fill=(*CYAN, 140), width=max(1, leg_w - 1))

        # ── Web strand (diagonal line across top-right) ───────────────────
        strand_w = max(1, size // 48)
        d.line([(size * 3 // 4, 0), (size - 1, size // 4)], fill=(*WEB_COLOR, 120), width=strand_w)
        d.line([(size * 2 // 3, 0), (size - 1, size // 3)], fill=(*WEB_COLOR, 80), width=strand_w)

    return img


for size in SIZES:
    icon = draw_icon(size)
    out_path = OUT / f"icon{size}.png"
    icon.save(out_path, "PNG")
    print(f"✓ {out_path} ({size}×{size})")

print("\nAll icons generated → extension/icons/")
