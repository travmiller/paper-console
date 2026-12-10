"""Keep the characters the receipt font can draw.

Receipts are bitmaps drawn in IBM Plex Sans, so any character the font has prints as
itself: degrees, dashes, curly quotes, arrows, accented Latin, Cyrillic. Characters
the font lacks would print as an empty box, so they get a plain stand-in from
``FALLBACKS``, then their Unicode decomposition (``ﬁ`` -> ``fi``), or are left out.
"""

from __future__ import annotations

import os
import re
import unicodedata
from functools import lru_cache

from PIL import ImageFont

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_FONT_PATHS = [
    os.path.join(_PROJECT_ROOT, "web/public/fonts/IBM_Plex_Sans/static/IBMPlexSans-Medium.ttf"),
    os.path.join(_PROJECT_ROOT, "web/dist/fonts/IBM_Plex_Sans/static/IBMPlexSans-Medium.ttf"),
]

# Characters dropped outright: invisible formatting marks.
_INVISIBLE = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"}

# Stand-ins for characters Plex Sans doesn't have, used only when the glyph is missing.
FALLBACKS = {
    "\u2605": "*",  # ★
    "\u2606": "*",  # ☆
    "\u26a0": "!",  # ⚠
    "\u25b2": "\u2191",  # ▲ -> ↑
    "\u25b3": "\u2191",  # △ -> ↑
    "\u25bc": "\u2193",  # ▼ -> ↓
    "\u25bd": "\u2193",  # ▽ -> ↓
    "\u25b6": "\u2192",  # ▶ -> →
    "\u25ba": "\u2192",  # ► -> →
    "\u25c0": "\u2190",  # ◀ -> ←
    "\u25c4": "\u2190",  # ◄ -> ←
    "\u25cf": "\u2022",  # ● -> •
    "\u25cb": "o",  # ○
    "\u25a0": "#",  # ■
    "\u25a1": "[ ]",  # □
    "\u2610": "[ ]",  # ☐
    "\u2611": "[x]",  # ☑
    "\u2612": "[x]",  # ☒
    "\u2714": "\u2713",  # ✔ -> ✓
    "\u2717": "x",  # ✗
    "\u2718": "x",  # ✘
    "\u2665": "<3",  # ♥
    "\u2764": "<3",  # ❤
    "\u2192": "->",  # → (only if a font lacks it)
    "\u2190": "<-",  # ←
    "\u2191": "^",  # ↑
    "\u2193": "v",  # ↓
    "\u2022": "*",  # •
    "\u00b0": "o",  # °
    "\u2013": "-",  # –
    "\u2014": "-",  # —
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\u2026": "...",  # …
    "\u2501": "-",  # ━
    "\u2500": "-",  # ─
}


@lru_cache(maxsize=1)
def _default_font():
    for path in _DEFAULT_FONT_PATHS:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, 18)
            except OSError:
                continue
    return None


def _font_key(font) -> str:
    return getattr(font, "path", None) or str(id(font))


_NOTDEF: dict[str, tuple] = {}
_HAS: dict[tuple[str, str], bool] = {}


def _mask_signature(font, char: str) -> tuple:
    mask = font.getmask(char)
    return (mask.size, bytes(mask))


def has_glyph(char: str, font=None) -> bool:
    """True if ``font`` (default: the receipt font) draws ``char`` as a real glyph."""
    font = font or _default_font()
    if font is None or not hasattr(font, "getmask"):
        return 0x20 <= ord(char) <= 0x7E
    if 0x20 <= ord(char) <= 0x7E:
        return True
    key = _font_key(font)
    cached = _HAS.get((key, char))
    if cached is not None:
        return cached
    if key not in _NOTDEF:
        # A private-use code point no font maps: whatever it draws is the "missing" box.
        _NOTDEF[key] = _mask_signature(font, "\U000f0000")
    try:
        result = _mask_signature(font, char) != _NOTDEF[key]
    except Exception:
        result = False
    _HAS[(key, char)] = result
    return result


def _printable_char(char: str, font, depth: int = 0) -> str:
    if char == "\n":
        return char
    if char == "\t":
        return " "
    if char in _INVISIBLE:
        return ""
    if char == "\u00a0" or unicodedata.category(char) == "Zs":
        return " "
    if unicodedata.category(char).startswith("C"):
        return ""
    if has_glyph(char, font):
        return char
    if depth > 2:
        return ""
    if char in FALLBACKS:
        return "".join(_printable_char(c, font, depth + 1) for c in FALLBACKS[char])
    decomposed = unicodedata.normalize("NFKD", char)
    if decomposed != char:
        return "".join(
            _printable_char(c, font, depth + 1)
            for c in decomposed
            if not unicodedata.combining(c)
        )
    return ""


_OPENS_AFTER = set(" \t\n([{<\u2014\u2013-/")
# Words that start with an apostrophe for a dropped letter: rock 'n' roll, 'til, 'em.
_ELISION = re.compile(r"(n'|(em|til|tis|twas|cause|round|bout)\b)", re.I)


def smart_quotes(text: str) -> str:
    """Turn straight quotes into typographic ones: it's -> it’s, "hi" -> “hi”.

    Receipts print in a proportional typeface, where straight quotes look like
    typewriter marks. A quote opens after a space, a bracket or a dash, or at the
    start; otherwise it closes. An apostrophe before two digits ('90s) or a shortened
    word ('n', 'til, 'em) closes."""
    if "'" not in text and '"' not in text:
        return text
    out = []
    for index, char in enumerate(text):
        if char not in "'\"":
            out.append(char)
            continue
        before = text[index - 1] if index else " "
        opens = before in _OPENS_AFTER
        if char == "'":
            if opens and (text[index + 1:index + 3].isdigit() or _ELISION.match(text, index + 1)):
                opens = False  # '90s, rock 'n' roll
            out.append("\u2018" if opens else "\u2019")
        else:
            out.append("\u201c" if opens else "\u201d")
    return "".join(out)


def printable_text(text: str, font=None) -> str:
    """Return ``text`` with every character the font can't draw replaced or removed.

    Straight quotes become curly ones, except in a monospaced font (code)."""
    if not text:
        return ""
    font = font or _default_font()
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "Mono" not in str(getattr(font, "path", "")):
        text = smart_quotes(text)
    if text.isascii():
        return "".join(c if (0x20 <= ord(c) <= 0x7E or c == "\n") else ("" if c != "\t" else " ") for c in text)
    return "".join(_printable_char(c, font) for c in unicodedata.normalize("NFC", text))
