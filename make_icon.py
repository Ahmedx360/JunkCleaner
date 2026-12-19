"""Generate icon.ico for the Windows Cleaner app.

Build-time only (the app itself needs no extra packages). Requires Pillow:

    python -m pip install pillow
    python make_icon.py [output.ico]

The icon is a blue rounded square with a white broom and two sparkles, drawn
procedurally so it stays crisp at every size. GitHub Actions runs this script
before PyInstaller; run it manually if you build the .exe yourself.
"""
from __future__ import annotations

import sys

from PIL import Image, ImageDraw

SIZE = 256
OUTPUT = "icon.ico"
TOP = (56, 112, 224)
BOTTOM = (24, 58, 140)


def gradient_color(y: int, size: int = SIZE):
    """The background colour at row y of the vertical gradient."""
    t = y / max(1, size - 1)
    return tuple(int(TOP[i] + (BOTTOM[i] - TOP[i]) * t) for i in range(3)) + (255,)


def draw_base(size: int) -> Image.Image:
    """Rounded square with a vertical blue gradient."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.new("RGBA", (size, size))
    gd = ImageDraw.Draw(grad)
    for y in range(size):
        gd.line([(0, y), (size, y)], fill=gradient_color(y, size))
    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    radius = max(4, size // 6)
    md.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)
    return img


def draw_broom(img: Image.Image) -> None:
    """White push-broom: handle plus a toothed head."""
    d = ImageDraw.Draw(img)

    # handle: thick diagonal from the top-right down to the head
    d.line([(178, 46), (112, 148)], fill=(255, 255, 255, 255), width=20)
    # head: rounded rectangle at the bottom of the handle
    d.rounded_rectangle([56, 148, 176, 208], radius=10, fill=(255, 255, 255, 255))
    # teeth: three notches cut into the bottom edge, matching the gradient
    for x in (78, 116, 154):
        d.rectangle([x, 190, x + 10, 208], fill=gradient_color(199))


def draw_sparkles(img: Image.Image) -> None:
    """Two small four-point stars in the upper-left corner."""
    d = ImageDraw.Draw(img)

    def star(cx, cy, r):
        inner = r * 0.38
        points = [(cx, cy - r), (cx + inner, cy - inner), (cx + r, cy),
                  (cx + inner, cy + inner), (cx, cy + r), (cx - inner, cy + inner),
                  (cx - r, cy), (cx - inner, cy - inner)]
        d.polygon(points, fill=(190, 224, 255, 255))

    star(64, 62, 22)
    star(108, 34, 12)


def build(path: str) -> None:
    base = draw_base(SIZE)
    draw_broom(base)
    draw_sparkles(base)
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    base.save(path, format="ICO", sizes=sizes)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else OUTPUT
    build(out)
    print(f"wrote {out}")
