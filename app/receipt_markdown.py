"""Markdown to receipt: print the markdown people and agents write in PC-1 styles.

Covers the subset that reads well on 58 mm paper: headings, paragraphs,
bullet, numbered and task lists (with drawn checkboxes), quotes, rules,
code blocks, standalone images and simple tables. Inline emphasis is
dropped rather than mixed into a line, links print as their text and can
be listed as QR codes at the end. Anything else prints as plain text.

The parser is line-based on purpose: no dependency to install on devices,
and every construct maps onto a printer driver call.
"""

from __future__ import annotations

import logging
import re
from typing import Callable, Dict, List, Optional, Tuple

from app import receipt
from app import receipt_draw as rd

logger = logging.getLogger(__name__)

MAX_LIST_LEVEL = 3
MAX_LINK_QR_CODES = 3
# Each image is fetched while the printer waits; more print as alt text.
MAX_IMAGES = 4

# Gaps between blocks, in printer dot rows (8 rows = 1 mm).
GAP_BLOCK = 8
GAP_LIST_ITEM = 2
GAP_BEFORE_HEADING = 14
GAP_AFTER_HEADING = 2

_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TASK = re.compile(r"^(\s*)[-*+]\s+\[( |x|X)\]\s+(.*)$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d{1,9})[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_IMAGE_LINE = re.compile(r"^\s*!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)\s*$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

_INLINE_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_CODE_SPAN = re.compile(r"`([^`]+)`")
_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_STRIKE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_EM_STAR = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])")
_EM_UNDERSCORE = re.compile(r"(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])")
_BREAK_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")


def split_title(text: str) -> Tuple[Optional[str], str]:
    """Return (title, rest) when the first non-blank line is a level-1 heading."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        match = _HEADING.match(line)
        if match and len(match.group(1)) == 1:
            title, _ = _inline(match.group(2))
            if title:
                return title, "\n".join(lines[index + 1 :])
        break
    return None, text or ""


def parse(text: str) -> List[Dict]:
    """Parse markdown into a flat list of receipt blocks.

    Block shapes: heading{level,text}, paragraph{text}, item{marker,label,
    checked,level,text}, quote{text}, code{text}, rule{}, image{url,alt}.
    Text is already inline-cleaned; links found are in block["links"].
    """
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").expandtabs(4).split("\n")
    blocks: List[Dict] = []
    paragraph: List[str] = []
    quote: List[str] = []
    indents: List[int] = []  # open list indentation columns, for nesting levels
    table: List[List[str]] = []

    def flush_paragraph():
        if paragraph:
            _add(blocks, "paragraph", _join_soft_lines(paragraph))
            paragraph.clear()

    def flush_quote():
        if quote:
            _add(blocks, "quote", _join_soft_lines(quote))
            quote.clear()

    def flush_table():
        if table:
            for block in _table_blocks(table, ("table", len(blocks))):
                blocks.append(block)
            table.clear()

    def flush_all():
        flush_paragraph()
        flush_quote()
        flush_table()

    def list_level(indent: int) -> int:
        while indents and indent < indents[-1]:
            indents.pop()
        if not indents or indent > indents[-1]:
            indents.append(indent)
        return min(MAX_LIST_LEVEL, len(indents) - 1)

    list_id = -1
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1

        fence = _FENCE.match(line)
        if fence:
            flush_all()
            indents.clear()
            code: List[str] = []
            while index < len(lines) and not lines[index].lstrip().startswith(fence.group(1)):
                code.append(lines[index])
                index += 1
            index += 1  # closing fence (or end of text)
            blocks.append({"type": "code", "text": "\n".join(code).strip("\n")})
            continue

        if not line.strip():
            flush_all()
            continue

        if _TABLE_ROW.match(line):
            flush_paragraph()
            flush_quote()
            if not _TABLE_SEPARATOR.match(line):
                table.append([cell.strip() for cell in line.strip().strip("|").split("|")])
            continue
        flush_table()

        quote_match = _QUOTE.match(line)
        if quote_match:
            flush_paragraph()
            indents.clear()
            quote.append(quote_match.group(1))
            continue
        flush_quote()

        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            indents.clear()
            _add(blocks, "heading", heading.group(2), level=len(heading.group(1)))
            continue

        if _RULE.match(line):
            flush_paragraph()
            indents.clear()
            blocks.append({"type": "rule"})
            continue

        image = _IMAGE_LINE.match(line)
        if image:
            flush_paragraph()
            indents.clear()
            blocks.append({"type": "image", "alt": image.group(1).strip(), "url": image.group(2)})
            continue

        task = _TASK.match(line)
        bullet = None if task else _BULLET.match(line)
        ordered = None if (task or bullet) else _ORDERED.match(line)
        if task or bullet or ordered:
            flush_paragraph()
            match = task or bullet or ordered
            level = list_level(len(match.group(1)))
            # Items of one list share an id, so a new list gets a full gap.
            # Switching between numbered and unnumbered items starts a new list.
            numbered = ordered is not None
            previous = blocks[-1] if blocks else None
            if not (
                previous is not None
                and previous["type"] == "item"
                and previous.get("list") == list_id
                and (level > 0 or (previous["marker"] == "number") == numbered)
            ):
                list_id = len(blocks)
            if task:
                _add(blocks, "item", task.group(3), marker="checkbox",
                     checked=task.group(2) in "xX", level=level, list=list_id)
            elif bullet:
                _add(blocks, "item", bullet.group(2), marker="bullet", level=level, list=list_id)
            else:
                _add(blocks, "item", ordered.group(3), marker="number",
                     label=f"{int(ordered.group(2))}.", level=level, list=list_id)
            continue

        # A non-blank line right after a list item continues that item.
        if blocks and blocks[-1]["type"] == "item" and not paragraph and line.startswith(" "):
            continuation, links = _inline(line.strip())
            blocks[-1]["text"] = f"{blocks[-1]['text']} {continuation}".strip()
            blocks[-1]["links"].extend(links)
            continue

        indents.clear()
        paragraph.append(line)

    flush_all()
    return [block for block in blocks if block["type"] in ("rule", "image") or block.get("text")]


def print_markdown(
    printer,
    text: str,
    *,
    load_image: Optional[Callable[[str], object]] = None,
    links_as_qr: bool = True,
) -> None:
    """Print markdown on ``printer`` using its receipt styles.

    ``load_image(url)`` returns a print-ready PIL image or raises; when it is
    not given, images print as their alt text.
    """
    blocks = parse(text)
    if not blocks:
        printer.print_body("No content.")
        return

    links: List[Tuple[str, str]] = []
    previous: Optional[Dict] = None
    images = 0
    for block in blocks:
        if previous is not None:
            _print_gap(printer, previous, block)
        if block["type"] == "image":
            images += 1
        _print_block(printer, block, load_image if images <= MAX_IMAGES else None)
        for link in block.get("links", ()):
            if link not in links:
                links.append(link)
        previous = block

    if links_as_qr and links:
        receipt.print_section(printer, "Links" if len(links) > 1 else "Link")
        for index, (label, url) in enumerate(links[:MAX_LINK_QR_CODES]):
            if index:
                printer.print_space(GAP_BLOCK)
            lines = [(label, "bold"), (_short_url(url), "caption")] if label != url else [(_short_url(url), "bold")]
            receipt.print_qr_beside(printer, url, lines)


def _add(blocks: List[Dict], kind: str, raw_text: str, **fields) -> None:
    text, links = _inline(raw_text)
    blocks.append({"type": kind, "text": text, "links": links, **fields})


def _join_soft_lines(lines: List[str]) -> str:
    """Join source lines into one paragraph, keeping explicit hard breaks."""
    out = ""
    for line in lines:
        hard_break = line.endswith("  ") or line.endswith("\\")
        piece = line.rstrip()
        if piece.endswith("\\"):
            piece = piece[:-1].rstrip()
        out += piece.strip() + ("\n" if hard_break else " ")
    return out.strip()


def _inline(text: str) -> Tuple[str, List[Tuple[str, str]]]:
    """Strip inline markdown; return clean text and (label, url) links."""
    links: List[Tuple[str, str]] = []

    def keep_link(match: re.Match) -> str:
        label, url = match.group(1).strip(), match.group(2).strip()
        if url.lower().startswith(("http://", "https://")):
            links.append((_inline(label)[0] or url, url))
        return label

    def keep_autolink(match: re.Match) -> str:
        url = match.group(1)
        links.append((url, url))
        return _short_url(url)

    # Protect code spans first: nothing inside them is markdown.
    codes: List[str] = []

    def stash_code(match: re.Match) -> str:
        codes.append(match.group(1))
        return f"\x00{len(codes) - 1}\x00"

    text = _CODE_SPAN.sub(stash_code, text)
    text = _BREAK_TAG.sub("\n", text)
    text = _INLINE_IMAGE.sub(lambda m: m.group(1), text)
    text = _LINK.sub(keep_link, text)
    text = _AUTOLINK.sub(keep_autolink, text)
    text = _HTML_TAG.sub("", text)
    for pattern in (_STRONG, _STRIKE):
        text = pattern.sub(lambda m: m.group(m.lastindex), text)
    text = _EM_STAR.sub(lambda m: m.group(1), text)
    text = _EM_UNDERSCORE.sub(lambda m: m.group(1), text)
    text = _ESCAPE.sub(lambda m: m.group(1), text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip(), links


def _table_blocks(rows: List[List[str]], list_id: object) -> List[Dict]:
    """Tables don't fit 58 mm: print each data row as one list item."""
    header, data = (rows[0], rows[1:]) if len(rows) > 1 else ([], rows)
    blocks: List[Dict] = []
    for row in data:
        cells = [_inline(cell) for cell in row]
        links = [link for _, cell_links in cells for link in cell_links]
        values = [cell for cell, _ in cells]
        if not any(values):
            continue
        first, rest = values[0], values[1:]
        parts = []
        for column, value in enumerate(rest, start=1):
            if not value:
                continue
            name = _inline(header[column])[0] if column < len(header) else ""
            parts.append(f"{name}: {value}" if name and len(rest) > 1 else value)
        text = f"{first}: {', '.join(parts)}" if first and parts else (first or ", ".join(parts))
        blocks.append(
            {"type": "item", "marker": "bullet", "level": 0, "text": text, "links": links, "list": list_id}
        )
    return blocks


def _print_gap(printer, previous: Dict, block: Dict) -> None:
    if "rule" in (block["type"], previous["type"]):
        return  # the dotted divider brings its own space
    if block["type"] == "heading":
        gap = GAP_BEFORE_HEADING
    elif previous["type"] == "heading":
        gap = GAP_AFTER_HEADING
    elif (
        previous["type"] == "item"
        and block["type"] == "item"
        and previous.get("list") == block.get("list")
    ):
        gap = GAP_LIST_ITEM
    else:
        gap = GAP_BLOCK
    printer.print_space(gap)


def _print_block(printer, block: Dict, load_image) -> None:
    kind = block["type"]
    if kind == "heading":
        if block["level"] <= 2:
            receipt.print_headline(printer, block["text"], size=22 if block["level"] == 1 else 20, space_after=0)
        else:
            receipt.print_section(printer, block["text"])
    elif kind == "paragraph":
        printer.print_body(block["text"])
    elif kind == "item":
        printer.print_list_item(
            block["text"],
            marker=block["marker"],
            label=block.get("label", ""),
            checked=block.get("checked", False),
            level=block.get("level", 0),
        )
    elif kind == "quote":
        printer.print_quote(block["text"])
    elif kind == "code":
        receipt.print_drawn(printer, lambda width: _render_code(width, block["text"]), text=block["text"])
    elif kind == "rule":
        receipt.print_divider(printer)
    elif kind == "image":
        image = None
        if load_image is not None:
            try:
                image = load_image(block["url"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("Markdown image not printed (%s): %s", block["url"], exc)
        if image is not None:
            printer.print_image(image)
        else:
            printer.print_caption(f"[Image: {block['alt'] or _short_url(block['url'])}]")


CODE_PAD = 10


def _render_code(width: int, text: str):
    """Code in a thin box, in Plex Mono so characters line up."""
    fnt = rd.font("mono", 18)
    lines = []
    room = width - 2 * CODE_PAD
    for raw in text.split("\n"):
        # Keep the line's indent: wrap the rest, then indent every piece of it.
        stripped = raw.lstrip(" ")
        indent = " " * (len(raw) - len(stripped))
        pieces = rd.wrap(rd.clean(stripped, fnt), fnt, max(40, room - rd.width_of(indent, fnt))) or [""]
        lines += [indent + piece for piece in pieces]
    height = 2 * 8 + len(lines) * 24
    image, draw = rd.canvas(width, height)
    draw.rectangle([0, 0, width - 1, height - 1], outline=rd.BLACK, width=2)
    for row, line in enumerate(lines):
        rd.text(draw, (CODE_PAD, 8 + 18 + row * 24), line, fnt, anchor="ls")
    return image


def print_code(printer, text: str, *, max_lines: int = 0) -> None:
    """Code or raw data in a thin box, in Plex Mono with its quotes left straight.

    ``max_lines`` stops long text early and says how many lines were left out."""
    lines = (text or "").rstrip("\n").split("\n")
    if max_lines and len(lines) > max_lines:
        hidden = len(lines) - max_lines
        lines = lines[:max_lines]
        receipt.print_drawn(printer, lambda width: _render_code(width, "\n".join(lines)), text="\n".join(lines))
        printer.print_caption(f"+{hidden} more lines")
        return
    receipt.print_drawn(printer, lambda width: _render_code(width, "\n".join(lines)), text="\n".join(lines))


def _short_url(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", url).rstrip("/")
