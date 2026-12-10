"""Shared receipt layout: the parts every module prints the same way.

Modules build receipts from these helpers instead of placing text by hand, so every
receipt has the same top, section titles, rows and lists.

Type scale (IBM Plex Sans; Plex Mono only for code in Markdown):
    24 px bold     receipt title in capitals, tracked 1, in the receipt top (``print_top``);
                   the date beside it is 16 px semibold capitals, tracked 1
    40 px bold     a big figure, with words beside it (``print_big_figure``)
    18 px bold     section titles in capitals (``print_section``)
    18 px bold     emphasis: item titles, headlines in lists
    20 px bold     values in label/value rows, beside an 18 px medium label
    16 px medium   a detail beside bold text on one line (an email address after the name)
    18 px medium   body text (``print_body``)
    18 px regular  secondary lines: sources, hints, captions (``print_caption``); prints
                   in Medium too, since Regular strokes are one dot and look faded
    15 px          labels inside drawings only (forecast columns, grid numbers);
                   too small for anything read as running text

The shared parts (decided 2026-12-09):
    top          icon and title on the left, date stacked on the right, a double rule
    section      bold capitals with a rule running to the right edge
    divider      a dotted rule between items
    end          a small diamond between two short rules, closing every receipt
    numbered     a white number on a black square, the item beside it
    choices      black number tiles with the choice in bold (turn the dial to pick)
    QR beside    the code on the left, its text beside it
    rows         label and value joined by dot leaders
    notice       centred icon, bold problem, plain hint (``app.receipt_notices``)
    big figure   a big number with words on the same line

Spacing comes from the driver: ``SPACING_SMALL`` (4 dots), ``SPACING_MEDIUM`` (8) and
``SPACING_LARGE`` (16). ``space(printer, "medium")`` adds one of them on its own.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable, Optional, Sequence, Tuple, Union

from app import receipt_draw as rd
from app.config import current_datetime, format_time
from app.receipt_notices import print_as_of

_SPACING = {"small": "SPACING_SMALL", "medium": "SPACING_MEDIUM", "large": "SPACING_LARGE"}

# Receipt top
TOP_TITLE_SIZE = 24
TOP_TITLE_LINE = 28
TOP_TITLE_TRACKING = 1
TOP_TITLE_MAX_LINES = 3
TOP_ICON_SIZE = 26
TOP_SPACE_AFTER = 18  # space between the top and the first thing under it
TOP_DATE_SIZE = 16
TOP_DATE_LINE = 19
TOP_DATE_TRACKING = 1

BODY_SIZE = 18
BODY_LINE = 24

# Two treatments side by side should differ clearly, not just in weight: a row's
# value is bold and a size up from its label, a byline's detail a size down.
ROW_VALUE_SIZE = 20
DETAIL_SIZE = 16

# Section titles: bold capitals at body size (Travis picked this over small
# letter-spaced capitals, 2026-12-09).
SECTION_SIZE = 18
SECTION_TRACKING = 0
# Labels in capitals elsewhere (a calendar's day names, a word list) take this much.
CAPS_TRACKING = 1

# Space around the shared parts, matching the signed-off mockups.
SECTION_SPACE_ABOVE = 16
SECTION_SPACE_BELOW = 8
DIVIDER_SPACE = 12

_TOP_KIND = "top"


# --------------------------------------------------------------------------- basics


def content_width(printer) -> int:
    """The printable width in dots. Draw full-width images at this size so the
    driver never has to rescale them."""
    get_width = getattr(printer, "_get_content_width", None)
    if callable(get_width):
        return get_width()
    return getattr(printer, "PRINTER_WIDTH_DOTS", 384) - 4


def space(printer, size: Union[str, int] = "medium") -> None:
    """Add vertical space: a size from the driver's scale, or a number of dots."""
    dots = size if isinstance(size, int) else getattr(printer, _SPACING[size], 8)
    if hasattr(printer, "print_space"):
        printer.print_space(dots)
    else:
        printer.feed(1)


def print_drawn(printer, render, *, space_after: int = 0, text: str = "", kind: str = "") -> None:
    """Print a drawn block: ``render(width)`` returns a 1-bit image at most
    ``width`` dots wide. ``text`` is the block's words, printed instead by
    printers that can't draw (the console mock, tests)."""
    if hasattr(printer, "print_block"):
        printer.print_block(render, space_after=space_after, text=text)
        buffer = _buffer(printer)
        if kind and buffer and isinstance(buffer[-1], tuple) and isinstance(buffer[-1][1], dict):
            buffer[-1][1]["kind"] = kind
        return
    if text:
        printer.print_text(text)
        return
    if not hasattr(printer, "print_image"):
        return  # a text-only printer: a drawing with no words has nothing to show
    image = render(content_width(printer))
    if image is not None:
        printer.print_image(image)


def _buffer(printer) -> list:
    buffer = getattr(printer, "print_buffer", None)
    return buffer if isinstance(buffer, list) else []


def _last_kind(printer) -> str:
    buffer = _buffer(printer)
    if not buffer:
        return ""
    last = buffer[-1]
    if not (isinstance(last, tuple) and len(last) == 2):
        return "other"
    op_type, data = last
    if op_type == "block" and isinstance(data, dict):
        return data.get("kind") or "block"
    return op_type


# --------------------------------------------------------------------------- top


def _top_date_lines(tag: Optional[str], date_text: Optional[str], now: datetime, *, first: bool = True) -> list:
    """What stacks on the right of the top. Only the first top in a print shows
    today's date and time; later modules in the same print keep just their tag."""
    if date_text:
        return [date_text.upper()]
    if not first:
        return [tag.upper()] if tag else []
    day = f"{now.strftime('%a %b').upper()} {now.day}"
    if tag:
        return [tag.upper(), day]
    return [day, format_time(now).upper()]


def _starts_print(printer) -> bool:
    """True for the first receipt top since the printer's buffer was reset or sent."""
    return getattr(printer, "top_printed", False) is not True


def _render_top(width: int, title: str, icon: Optional[str], date_lines: Sequence[str]):
    title_font = rd.font("bold", TOP_TITLE_SIZE)
    date_font = rd.font("semibold", TOP_DATE_SIZE)
    date_lines = [rd.clean(line, date_font) for line in date_lines]
    date_width = max((rd.width_of(line, date_font, TOP_DATE_TRACKING) for line in date_lines), default=0)

    icon_room = TOP_ICON_SIZE + 8 if icon and rd.icon(icon, TOP_ICON_SIZE) is not None else 0
    title_width = max(80, width - icon_room - date_width - 12)
    title_text = rd.clean(title.upper(), title_font)
    lines = rd.clamp(
        rd.wrap(title_text, title_font, title_width, TOP_TITLE_TRACKING),
        TOP_TITLE_MAX_LINES, title_font, title_width, TOP_TITLE_TRACKING,
    )

    title_height = len(lines) * TOP_TITLE_LINE
    date_height = len(date_lines) * TOP_DATE_LINE
    head = max(title_height, date_height, TOP_ICON_SIZE)
    rule_top = head + 6
    height = rule_top + 6

    image, draw = rd.canvas(width, height)
    # Title and date share a bottom line; the icon sits beside the title's last line.
    y = head - title_height
    for line in lines:
        rd.text(draw, (icon_room, y + TOP_TITLE_LINE - 4), line, title_font, anchor="ls", tracking=TOP_TITLE_TRACKING)
        y += TOP_TITLE_LINE
    if icon_room:
        rd.paste_icon(image, icon, TOP_ICON_SIZE, 0, head - TOP_ICON_SIZE - 2)
    y = head - date_height
    for line in date_lines:
        rd.text(draw, (width, y + TOP_DATE_LINE - 4), line, date_font, anchor="rs", tracking=TOP_DATE_TRACKING)
        y += TOP_DATE_LINE
    rd.rule(draw, 0, width, rule_top)
    rd.rule(draw, 0, width, rule_top + 4)
    return image


def print_top(
    printer,
    title: str,
    icon: Optional[str] = None,
    *,
    tag: Optional[str] = None,
    detail: Optional[str] = None,
    saved_at: Optional[datetime] = None,
    date_text: Optional[str] = None,
    now: Optional[datetime] = None,
    **_unused,
) -> None:
    """The top of every receipt: icon and title on the left, the date stacked on the
    right, then a double rule. When several modules print in one go, only the first
    top shows the date.

    Long titles wrap at word breaks, up to three lines, then end with an ellipsis.
    ``tag`` is a one-word label shown above the date in place of the time, such as a
    puzzle's level ("EASY"). ``date_text`` replaces the date (On This Day for another
    date). ``detail`` is a caption under the rule, such as who a message is from.
    ``saved_at`` adds the "Offline · as of ..." note when printing cached data.
    """
    date_lines = _top_date_lines(tag, date_text, now or current_datetime(), first=_starts_print(printer))
    try:
        printer.top_printed = True
    except AttributeError:
        pass  # a printer that can't take attributes always shows the date
    print_drawn(
        printer,
        lambda width: _render_top(width, title or "", icon, date_lines),
        space_after=TOP_SPACE_AFTER,
        kind=_TOP_KIND,
        text="\n".join([(title or "").upper(), " ".join(date_lines)]),
    )
    if detail:
        print_caption(printer, detail)
    if saved_at:
        print_as_of(printer, saved_at)


# --------------------------------------------------------------------------- text


def print_body(printer, text: str) -> None:
    printer.print_body(text)


def print_caption(printer, text: str) -> None:
    """A secondary line: a source, a hint, a note under something."""
    printer.print_caption(text)


# --------------------------------------------------------------------------- sections


def _render_section(width: int, title: str):
    fnt = rd.font("bold", SECTION_SIZE)
    label = rd.clean(title.upper(), fnt)
    label = rd.clamp(rd.wrap(label, fnt, width - 24, SECTION_TRACKING), 1, fnt, width - 24, SECTION_TRACKING)[0]
    image, draw = rd.canvas(width, BODY_LINE)
    rd.text(draw, (0, 18), label, fnt, anchor="ls", tracking=SECTION_TRACKING)
    start = rd.width_of(label, fnt, SECTION_TRACKING) + 8
    if start < width:
        rd.rule(draw, start, width, BODY_LINE // 2 - 1)
    return image


def print_section(printer, title: str, *, first: bool = False, **_unused) -> None:
    """A section title in bold capitals with a rule running to the right edge.
    Leaves room above it, except straight after the receipt top."""
    if not first and _last_kind(printer) not in (_TOP_KIND, "space", ""):
        space(printer, SECTION_SPACE_ABOVE)
    print_drawn(printer, lambda width: _render_section(width, title), space_after=SECTION_SPACE_BELOW, text=title.upper())


def print_divider(printer) -> None:
    """A dotted rule between items in a list."""
    def render(width):
        image, draw = rd.canvas(width, 2)
        rd.dotted_line(draw, 0, width, 0)
        return image

    space(printer, DIVIDER_SPACE)
    print_drawn(printer, render, space_after=DIVIDER_SPACE)


# --------------------------------------------------------------------------- rows


def _render_row(width: int, label: str, value: str):
    label_font = rd.font("regular", BODY_SIZE)
    value_font = rd.font("bold", ROW_VALUE_SIZE)
    label = rd.clean(label, label_font)
    value = rd.clean(value, value_font)
    label_width = rd.width_of(label, label_font)
    value_width = rd.width_of(value, value_font)
    min_leader = 16
    if label_width + value_width + min_leader + 12 <= width:
        image, draw = rd.canvas(width, BODY_LINE + 2)
        rd.text(draw, (0, 18), label, label_font, anchor="ls")
        rd.text(draw, (width, 18), value, value_font, anchor="rs")
        rd.dotted_line(draw, label_width + 6, width - value_width - 6, 13)
        return image
    # Too long for one line: the value goes underneath, right-aligned.
    lines = rd.wrap(value, value_font, width - 24)
    image, draw = rd.canvas(width, BODY_LINE * (1 + len(lines)) + 2)
    rd.text(draw, (0, 18), label, label_font, anchor="ls")
    rd.dotted_line(draw, label_width + 6, width, 13)
    for index, line in enumerate(lines, start=1):
        rd.text(draw, (width, 18 + index * BODY_LINE), line, value_font, anchor="rs")
    return image


def print_row(printer, label: str, value: str, **_unused) -> None:
    """A label and its value joined by dot leaders: ``Uptime ...... 6 days``."""
    print_drawn(printer, lambda width: _render_row(width, label, str(value)), text=f"{label} {value}")


def print_rows(printer, rows: Iterable[Tuple[str, str]]) -> None:
    for label, value in rows:
        print_row(printer, label, value)


# --------------------------------------------------------------------------- lists

# A line in a numbered item: (text, style), or (text, style, detail) in a numbered
# item, where the detail follows the text in a smaller medium weight (an email address
# after the sender's name). Styles: "bold", "body", "caption", "underline" (bold and
# underlined, for an email subject).
Line = Tuple[str, ...]

_LINE_FONTS = {
    "bold": ("bold", BODY_SIZE),
    "underline": ("bold", BODY_SIZE),
    "body": ("medium", BODY_SIZE),
    "caption": ("regular", BODY_SIZE),
}

BADGE_SIZE = 26
BADGE_COLUMN = 36


def _badge(draw, x: int, y: int, label: str, size: int = BADGE_SIZE, font_size: int = 16) -> None:
    draw.rectangle([x, y, x + size - 1, y + size - 1], fill=rd.BLACK)
    fnt = rd.font("bold", font_size)
    rd.text(draw, (x + size // 2, y + size // 2), label, fnt, fill=rd.WHITE, anchor="mm")


DETAIL_GAP = 8
GAP_SIZE = 6  # a ("", "gap") line adds this much space between lines


def _render_numbered(width: int, label: str, lines: Sequence[Line], aside: str, max_lines: int):
    text_x = BADGE_COLUMN
    text_width = width - text_x
    drawn = []  # (text, style, font, detail or "")
    aside_font = rd.font("regular", BODY_SIZE)
    detail_font = rd.font("medium", DETAIL_SIZE)
    aside = rd.clean(aside or "", aside_font)
    aside_room = text_width - rd.width_of(aside, aside_font) - 10 if aside else text_width
    for index, line_spec in enumerate(lines):
        value, style = line_spec[0], line_spec[1]
        if style == "gap":
            drawn.append(("", "gap", None, ""))
            continue
        detail = rd.clean(line_spec[2], detail_font) if len(line_spec) > 2 and line_spec[2] else ""
        weight, size = _LINE_FONTS.get(style, _LINE_FONTS["body"])
        fnt = rd.font(weight, size)
        room = aside_room if index == 0 else text_width
        wrapped = rd.wrap(rd.clean(value, fnt), fnt, room)
        if max_lines and style in ("body", "caption"):
            wrapped = rd.clamp(wrapped, max_lines, fnt, room)
        for line in wrapped:
            drawn.append((line, style, fnt, ""))
        if detail:
            # The detail goes after the text on its last line if it fits, else on its own line.
            last_room = aside_room if len(drawn) == 1 else text_width
            last, last_style, last_font, _ = drawn[-1]
            if rd.width_of(last, last_font) + DETAIL_GAP + rd.width_of(detail, detail_font) <= last_room:
                drawn[-1] = (last, last_style, last_font, detail)
            else:
                for piece in rd.wrap(detail, detail_font, text_width):
                    drawn.append((piece, "detail", detail_font, ""))
    height = max(BADGE_SIZE, sum(GAP_SIZE if style == "gap" else BODY_LINE for _, style, _, _ in drawn))
    image, draw = rd.canvas(width, height)
    _badge(draw, 0, 0, label)
    top = 0
    for line, style, fnt, detail in drawn:
        if style == "gap":
            top += GAP_SIZE
            continue
        baseline = top + 18
        top += BODY_LINE
        rd.text(draw, (text_x, baseline), line, fnt, anchor="ls")
        if style == "underline" and line:
            rd.rule(draw, text_x, text_x + rd.width_of(line, fnt), baseline + 3)
        if detail:
            rd.text(draw, (text_x + rd.width_of(line, fnt) + DETAIL_GAP, baseline), detail, detail_font, anchor="ls")
    if aside:
        rd.text(draw, (width, 18), aside, aside_font, anchor="rs")
    return image


def print_numbered(
    printer,
    number: Union[int, str],
    lines: Union[str, Sequence[Line]],
    *,
    aside: str = "",
    max_body_lines: int = 0,
) -> None:
    """A numbered item: a white number on a black square, the item beside it.

    ``lines`` is a headline, or a list of ``(text, style)`` lines, styles "bold",
    "body", "caption" or "underline"; ``("", "gap")`` adds a little space. ``aside`` sits at the right of the first line,
    such as a time.
    """
    if isinstance(lines, str):
        lines = [(lines, "bold")]
    print_drawn(
        printer,
        lambda width: _render_numbered(width, str(number), list(lines), aside, max_body_lines),
        text="\n".join(
            [f"{number}. {' '.join(p for p in (lines[0][0], *lines[0][2:]) if p)}"]
            + [" ".join(p for p in (line[0], *line[2:]) if p) for line in lines[1:] if line[1] != "gap"]
            + ([aside] if aside else [])
        ),
    )


TILE_SIZE = 28


def _render_choice(width: int, key: str, choice: str, aside: str = ""):
    fnt = rd.font("bold", BODY_SIZE)
    aside_font = rd.font("regular", BODY_SIZE)
    aside = rd.clean(aside or "", aside_font)
    text_x = TILE_SIZE + 10
    room = width - text_x
    if aside:
        room -= rd.width_of(aside, aside_font) + 12
    lines = rd.wrap(rd.clean(choice, fnt), fnt, room)
    height = max(TILE_SIZE, 4 + len(lines) * BODY_LINE)
    image, draw = rd.canvas(width, height)
    _badge(draw, 0, 0, key, size=TILE_SIZE, font_size=BODY_SIZE)
    for row, line in enumerate(lines):
        rd.text(draw, (text_x, 20 + row * BODY_LINE), line, fnt, anchor="ls")
    if aside:
        rd.text(draw, (width, 20), aside, aside_font, anchor="rs")
    return image


def print_choice(printer, key: Union[int, str], choice: str, *, aside: str = "") -> None:
    """One choice to pick with the dial: a black number tile, the choice in bold."""
    text = f"[{key}] {choice}" + (f"  {aside}" if aside else "")
    print_drawn(printer, lambda width: _render_choice(width, str(key), choice, aside), space_after=6, text=text)


def print_choices(printer, choices: Iterable[Tuple[Union[int, str], str]]) -> None:
    """Choices to pick with the dial: black number tiles, each choice in bold."""
    for key, choice in choices:
        print_choice(printer, key, choice)


# --------------------------------------------------------------------------- QR and figures


def qr_image(data: str, target: int = 120, error_correction: str = "M", *, grow: bool = False):
    """A QR code as a crisp 1-bit image close to ``target`` dots wide.

    By default it is never wider than ``target``; ``grow`` rounds to the nearest size instead.
    """
    import qrcode

    level = getattr(qrcode.constants, f"ERROR_CORRECT_{(error_correction or 'M').upper()}", None)
    qr = qrcode.QRCode(error_correction=level or qrcode.constants.ERROR_CORRECT_M, box_size=1, border=0)
    qr.add_data(data)
    qr.make(fit=True)
    modules = qr.get_matrix()
    count = len(modules)
    box = round(target / count) if grow else target // count
    box = max(3, box)  # 3 dots a module is the smallest that scans well
    image, draw = rd.canvas(count * box, count * box)
    for row, cells in enumerate(modules):
        for col, on in enumerate(cells):
            if on:
                draw.rectangle([col * box, row * box, col * box + box - 1, row * box + box - 1], fill=rd.BLACK)
    return image


# Text beside a QR code stops after this many lines, so a long story summary
# doesn't run far down past its code.
QR_TEXT_MAX_LINES = 6


def _render_qr_beside(width: int, data: str, lines: Sequence[Line], size: int, error_correction: str = "M"):
    code = qr_image(data, size, error_correction)
    text_x = code.width + 14
    room = width - text_x
    drawn = []
    for value, style in lines:
        if style == "gap":
            drawn.append(("", None))
            continue
        weight, font_size = _LINE_FONTS.get(style, _LINE_FONTS["body"])
        fnt = rd.font(weight, font_size)
        wrapped = rd.wrap(rd.clean(value, fnt), fnt, room)
        if style in ("body", "caption"):
            wrapped = rd.clamp(wrapped, QR_TEXT_MAX_LINES, fnt, room)
        drawn.extend((line, fnt) for line in wrapped)
    height = max(code.height, sum(BODY_LINE if fnt else GAP_SIZE for _, fnt in drawn))
    image, draw = rd.canvas(width, height)
    image.paste(code, (0, 0))
    top = 0
    for line, fnt in drawn:
        if fnt is None:
            top += GAP_SIZE
            continue
        rd.text(draw, (text_x, top + 18), line, fnt, anchor="ls")
        top += BODY_LINE
    return image


def print_qr_beside(
    printer, data: str, lines: Union[str, Sequence[Line]], *, size: int = 120, error_correction: str = "M"
) -> None:
    """A QR code on the left with its text beside it."""
    if isinstance(lines, str):
        lines = [(lines, "body")]
    print_drawn(
        printer,
        lambda width: _render_qr_beside(width, data, list(lines), size, error_correction),
        text="\n".join(line for line, style in lines if style != "gap"),
    )


def _render_big_figure(width: int, figure: str, words: str, size: int):
    big = rd.font("bold", size)
    small = rd.font("medium", BODY_SIZE)
    figure = rd.clean(figure, big)
    words = rd.clean(words or "", small)
    figure_width = rd.width_of(figure, big)
    line_height = size + 4
    baseline = size - max(2, size // 10)
    gap = 10
    room = width - figure_width - gap
    word_lines = rd.wrap(words, small, room) if words and room > 80 else []
    if words and (not word_lines or len(word_lines) > 1):
        # Words don't fit beside the figure: they go on the line below.
        below = rd.wrap(words, small, width)
        image, draw = rd.canvas(width, line_height + len(below) * BODY_LINE)
        rd.text(draw, (0, baseline), figure, big, anchor="ls")
        for row, line in enumerate(below):
            rd.text(draw, (0, line_height + 18 + row * BODY_LINE), line, small, anchor="ls")
        return image
    image, draw = rd.canvas(width, line_height)
    rd.text(draw, (0, baseline), figure, big, anchor="ls")
    if word_lines:
        rd.text(draw, (figure_width + gap, baseline), word_lines[0], small, anchor="ls")
    return image


def print_big_figure(printer, figure: str, words: str = "", *, size: int = 40) -> None:
    """A big number with words on the same line: ``9h 20m of daylight``."""
    print_drawn(printer, lambda width: _render_big_figure(width, str(figure), words, size), space_after=4, text=f"{figure} {words}".strip())


def _render_headline(width: int, text: str, size: int, line: int, weight: str, align: str):
    fnt = rd.font(weight, size)
    lines = rd.wrap(rd.clean(text, fnt), fnt, width)
    image, draw = rd.canvas(width, len(lines) * line)
    baseline = line - (line - size) // 2 - max(2, size // 6)
    for row, value in enumerate(lines):
        if align == "center":
            rd.text(draw, (width // 2, row * line + baseline), value, fnt, anchor="ms")
        else:
            rd.text(draw, (0, row * line + baseline), value, fnt, anchor="ls")
    return image


def print_headline(
    printer, text: str, *, size: int = 24, line: Optional[int] = None, weight: str = "bold",
    align: str = "left", space_after: int = 4,
) -> None:
    """Large text that wraps: a headline, a word, a prompt. ``size`` 24 for
    headlines, 20 for a lead sentence, 40 for a single big word."""
    line = line or int(round(size * 1.25))
    print_drawn(printer, lambda width: _render_headline(width, text, size, line, weight, align), space_after=space_after, text=text)


def print_writing_lines(printer, count: int = 3, gap: int = 40) -> None:
    """Dotted lines to write on, ``gap`` dots apart."""
    def render(width):
        image, draw = rd.canvas(width, count * gap)
        for row in range(1, count + 1):
            rd.dotted_line(draw, 0, width, row * gap - 2)
        return image

    print_drawn(printer, render)


def print_callout(printer, text: str) -> None:
    """An aside set off by a bar on its left, in italics."""
    printer.print_quote(text)


# --------------------------------------------------------------------------- old names


def print_footer(printer, text: str, *, divider: bool = True) -> None:
    """A closing note in small print, such as instructions or a credit."""
    if divider:
        print_divider(printer)
    printer.print_caption(text)
