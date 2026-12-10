"""Drawing helpers for the shared receipt blocks in ``app.receipt``.

Blocks are drawn as 1-bit images at the printable width, in the same IBM Plex Sans
the driver prints text with, then handed to the driver with ``print_block``. Black is
0 and paper is 1, as in the driver's bitmap.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from typing import Callable, List, Optional

from PIL import Image, ImageDraw, ImageFont

from app.glyphs import printable_text

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FONT_DIRS = [
    os.path.join(_ROOT, "web/public/fonts"),
    os.path.join(_ROOT, "web/dist/fonts"),
    os.path.join(_ROOT, "fonts"),
]
_ICON_DIR = os.path.join(_ROOT, "icons", "regular")

# Font weights by name, relative to a font folder. Receipts print in IBM Plex Sans; body
# text is Medium. "regular" names the weight for secondary lines (captions, sources,
# hints); it uses the Medium file too, because Regular prints one-dot strokes at 203 dpi
# that read as faded on paper. "mono" is for code, where characters must line up.
_SANS = "IBM_Plex_Sans/static/IBMPlexSans-"
_WEIGHT_FILES = {
    "regular": _SANS + "Medium.ttf",
    "medium": _SANS + "Medium.ttf",
    "semibold": _SANS + "SemiBold.ttf",
    "bold": _SANS + "Bold.ttf",
    "italic": _SANS + "MediumItalic.ttf",
    "medium_italic": _SANS + "MediumItalic.ttf",
    "mono": "IBM_Plex_Mono/IBMPlexMono-Medium.ttf",
}

# Icon names the receipts use that differ from the Phosphor file names.
ICON_ALIASES = {
    "mail": "envelope-simple",
    "email": "envelope-simple",
    "settings": "gear",
    "home": "house",
    "calendar": "calendar-blank",
    "wifi": "wifi-high",
    "list": "list",
    "alert": "warning",
}

BLACK = 0
WHITE = 1


@lru_cache(maxsize=None)
def font(weight: str = "medium", size: int = 18) -> ImageFont.FreeTypeFont:
    filename = _WEIGHT_FILES.get(weight, _WEIGHT_FILES["medium"])
    for base in _FONT_DIRS:
        path = os.path.join(base, filename)
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def clean(text: str, fnt: Optional[ImageFont.FreeTypeFont] = None) -> str:
    """Keep only characters the font can draw (see ``app.glyphs``)."""
    return "\u00a0".join(printable_text(part, fnt) for part in str(text or "").split("\u00a0"))


def keep_together(text: str) -> str:
    """Join a short phrase with non-breaking spaces so it never wraps apart."""
    return str(text).replace(" ", "\u00a0")


def width_of(text: str, fnt: ImageFont.FreeTypeFont, tracking: int = 0) -> int:
    """Width in dots; ``tracking`` adds that many dots between letters."""
    if not text:
        return 0
    return int(round(fnt.getlength(text.replace("\u00a0", " ")))) + tracking * (len(text) - 1)


def wrap(text: str, fnt: ImageFont.FreeTypeFont, width: int, tracking: int = 0) -> List[str]:
    """Wrap ``text`` to ``width`` dots at spaces, splitting words that can't fit.
    Newlines start new lines; blank lines are kept."""
    lines: List[str] = []
    for paragraph in str(text or "").split("\n"):
        # Only ordinary spaces break lines, so "9:30\u00a0AM" stays together.
        words = [word for word in paragraph.split(" ") if word]
        if not words:
            lines.append("")
            continue
        line = ""
        for word in words:
            candidate = f"{line} {word}" if line else word
            if width_of(candidate, fnt, tracking) <= width:
                line = candidate
                continue
            if line:
                lines.append(line)
            # A word wider than the line is split across lines.
            while width_of(word, fnt, tracking) > width:
                cut = len(word)
                while cut > 1 and width_of(word[:cut], fnt, tracking) > width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        lines.append(line)
    return lines


def clamp(lines: List[str], max_lines: int, fnt: ImageFont.FreeTypeFont, width: int, tracking: int = 0) -> List[str]:
    """Keep the first ``max_lines`` lines, ending the last with an ellipsis if cut."""
    if len(lines) <= max_lines:
        return lines
    kept = lines[:max_lines]
    last = kept[-1].rstrip()
    while last and width_of(last + "…", fnt, tracking) > width:
        last = last[:-1].rstrip()
    kept[-1] = last + "…"
    return kept


def canvas(width: int, height: int):
    image = Image.new("1", (max(1, width), max(1, height)), WHITE)
    return image, ImageDraw.Draw(image)


def text(draw: ImageDraw.ImageDraw, xy, value: str, fnt, fill=BLACK, anchor: Optional[str] = None,
         tracking: int = 0) -> None:
    """Draw ``value`` at ``xy``. ``tracking`` adds dots between letters, for labels in
    capitals, which look cramped at their natural spacing."""
    value = value.replace("\u00a0", " ")
    if not tracking or len(value) < 2:
        draw.text(xy, value, font=fnt, fill=fill, anchor=anchor)
        return
    anchor = anchor or "la"
    x, y = xy
    total = width_of(value, fnt, tracking)
    if anchor[0] == "m":
        x -= total / 2
    elif anchor[0] == "r":
        x -= total
    for index, char in enumerate(value):
        left = x + fnt.getlength(value[:index]) + index * tracking
        draw.text((round(left), y), char, font=fnt, fill=fill, anchor="l" + anchor[1])


def dotted_line(draw: ImageDraw.ImageDraw, x0: int, x1: int, y: int, dot: int = 2, gap: int = 4) -> None:
    """A row of square dots ``dot`` dots thick, starting at ``x0``."""
    x = x0
    while x + dot <= x1:
        draw.rectangle([x, y, x + dot - 1, y + dot - 1], fill=BLACK)
        x += dot + gap


def rule(draw: ImageDraw.ImageDraw, x0: int, x1: int, y: int, thickness: int = 2) -> None:
    draw.rectangle([x0, y, x1 - 1, y + thickness - 1], fill=BLACK)


@lru_cache(maxsize=128)
def icon(name: str, size: int) -> Optional[Image.Image]:
    """A Phosphor icon as a 1-bit image, or None when there's no such icon."""
    if not name:
        return None
    file_name = ICON_ALIASES.get(name.lower(), name.lower())
    path = os.path.join(_ICON_DIR, f"{file_name}.png")
    if not os.path.exists(path):
        return None
    try:
        source = Image.open(path).convert("RGBA")
    except OSError:
        return None
    white = Image.new("RGBA", source.size, (255, 255, 255, 255))
    flat = Image.alpha_composite(white, source).convert("L")
    small = flat.resize((size, size), Image.Resampling.LANCZOS)
    return small.point(lambda v: 255 if v >= 150 else 0).convert("1", dither=Image.Dither.NONE)


def paste_icon(image: Image.Image, name: str, size: int, x: int, y: int) -> bool:
    glyph = icon(name, size)
    if glyph is None:
        return False
    # Paste only the ink, so the icon never blanks out anything under it.
    image.paste(BLACK, (x, y), Image.eval(glyph, lambda v: 255 - v).convert("1"))
    return True


def smooth_path(image: Image.Image, points: list, *, width: int, dash=None, scale: int = 4) -> None:
    """Draw a smooth curve onto a 1-bit image.

    The curve is drawn at ``scale`` times the size with round joins, shrunk by area
    averaging and thresholded, so it prints as an even line of dots instead of
    straight jagged segments. ``dash`` is (on, off) in dots, measured along the curve.
    """
    if len(points) < 2:
        return
    w, h = image.size
    layer = Image.new("L", (w * scale, h * scale), 255)
    draw = ImageDraw.Draw(layer)
    pts = [(x * scale, y * scale) for x, y in points]
    line_width = width * scale

    if dash is None:
        runs = [pts]
    else:
        on, off = dash[0] * scale, dash[1] * scale
        runs, current, drawing, left = [], [pts[0]], True, on
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            seg = math.hypot(x1 - x0, y1 - y0)
            pos = 0.0
            while seg - pos > left:
                pos += left
                t = pos / seg
                point = (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)
                if drawing:
                    current.append(point)
                    runs.append(current)
                current = [point]
                drawing = not drawing
                left = on if drawing else off
            left -= seg - pos
            if drawing:
                current.append((x1, y1))
            else:
                current = [(x1, y1)]
        if drawing and len(current) > 1:
            runs.append(current)

    radius = line_width / 2
    for run in runs:
        if len(run) > 1:
            draw.line(run, fill=0, width=line_width, joint="curve")
        for x, y in (run[0], run[-1]):
            draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=0)

    small = layer.resize((w, h), Image.BOX)
    mask = small.point(lambda value: 255 if value < 128 else 0, mode="L")
    image.paste(0, mask=mask)


def bezier(p0, p1, p2, p3, steps: int = 12):
    """Points along a cubic curve, for drawing smooth shapes as polygons."""
    points = []
    for i in range(1, steps + 1):
        t = i / steps
        u = 1 - t
        points.append((
            u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
            u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1],
        ))
    return points


def quote_mark(draw: ImageDraw.ImageDraw, x: int, y: int) -> None:
    """The big opening quotation mark of a pull quote, 52 x 44 dots."""
    for dx in (0, 28):
        ox, oy = x + dx, y
        shape = [(ox + 4, oy + 44), (ox + 4, oy + 26)]
        shape += bezier((ox + 4, oy + 26), (ox + 4, oy + 12), (ox + 10, oy + 4), (ox + 22, oy + 0))
        shape += [(ox + 24, oy + 6)]
        shape += bezier((ox + 24, oy + 6), (ox + 16, oy + 9), (ox + 13, oy + 14), (ox + 13, oy + 20))
        shape += [(ox + 22, oy + 20), (ox + 22, oy + 44)]
        draw.polygon(shape, fill=BLACK)


Render = Callable[[int], Image.Image]
