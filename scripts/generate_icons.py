"""Generate futuristic ULTRON holographic orb icons (.ico and .png) for Windows desktop & tray."""
from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

OUT_DIR = Path(__file__).resolve().parent.parent / "desktop" / "assets"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def render_ultron_icon(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = size / 2.0, size / 2.0
    r_bg = size * 0.46

    # Outer dark obsidian circular badge
    draw.ellipse((cx - r_bg, cy - r_bg, cx + r_bg, cy + r_bg), fill=(4, 10, 22, 255))

    # Glow layer
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for frac, alpha, col in [
        (0.43, 90, (0, 229, 255)),
        (0.32, 130, (14, 165, 233)),
        (0.20, 180, (56, 189, 248)),
    ]:
        r = size * frac
        gdraw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(*col, alpha), width=max(2, int(size * 0.03)))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=size * 0.035))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # Outer metallic cyan HUD ring
    r1 = size * 0.42
    draw.ellipse((cx - r1, cy - r1, cx + r1, cy + r1), outline=(0, 229, 255, 230), width=max(2, int(size * 0.024)))

    # Segmented inner orbital arc
    r2 = size * 0.31
    for start, end in [(15, 110), (145, 235), (270, 345)]:
        draw.arc((cx - r2, cy - r2, cx + r2, cy + r2), start=start, end=end, fill=(56, 189, 248, 220), width=max(2, int(size * 0.022)))

    # Neural icosahedral lattice lines
    r3 = size * 0.21
    pts = []
    for i in range(6):
        ang = math.radians(i * 60 - 30)
        pts.append((cx + r3 * math.cos(ang), cy + r3 * math.sin(ang)))
    for i in range(6):
        p1 = pts[i]
        p2 = pts[(i + 1) % 6]
        draw.line([p1, p2], fill=(0, 229, 255, 210), width=max(1, int(size * 0.014)))
        draw.line([(cx, cy), p1], fill=(56, 189, 248, 160), width=max(1, int(size * 0.01)))

    # Bright holographic core
    r_core = size * 0.105
    draw.ellipse((cx - r_core, cy - r_core, cx + r_core, cy + r_core), fill=(0, 229, 255, 255))
    r_hot = size * 0.055
    draw.ellipse((cx - r_hot, cy - r_hot, cx + r_hot, cy + r_hot), fill=(224, 247, 255, 255))

    return img


def main() -> None:
    master = render_ultron_icon(512)
    master.save(OUT_DIR / "ultron.png", format="PNG")

    tray = master.resize((32, 32), Image.Resampling.LANCZOS)
    tray.save(OUT_DIR / "tray.png", format="PNG")

    master.save(
        OUT_DIR / "ultron.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated icons in {OUT_DIR}")


if __name__ == "__main__":
    main()
