"""Shared receipt parts for modules that can't print their usual content.

Every module says what went wrong and what to do about it the same way: a bold line,
then a plain hint. A module printing a saved result while offline adds an "as of" line
under the date, so the reader knows how old it is.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.config import current_datetime, format_time

SETTINGS_HINT = "Open Settings at pc-1.local."
OFFLINE_HINT = "Check PC-1's Wi-Fi, or try again in a bit."


NOTICE_ICON_SIZE = 40


def _render_notice(width: int, title: str, hint: str, icon: str):
    from app import receipt_draw as rd

    bold = rd.font("bold", 18)
    plain = rd.font("regular", 18)
    room = width - 12
    title_lines = rd.wrap(rd.clean(title, bold), bold, room)
    hint_lines = rd.wrap(rd.clean(hint, plain), plain, room) if hint else []
    glyph = rd.icon(icon, NOTICE_ICON_SIZE) if icon else None
    top = 10
    y = top + (NOTICE_ICON_SIZE + 6 if glyph is not None else 0)
    height = y + 24 * (len(title_lines) + len(hint_lines)) + 4
    image, draw = rd.canvas(width, height)
    if glyph is not None:
        rd.paste_icon(image, icon, NOTICE_ICON_SIZE, (width - NOTICE_ICON_SIZE) // 2, top)
    for line in title_lines:
        rd.text(draw, (width // 2, y + 18), line, bold, anchor="ms")
        y += 24
    for line in hint_lines:
        rd.text(draw, (width // 2, y + 18), line, plain, anchor="ms")
        y += 24
    return image


def print_notice(printer, title: str, hint: str = "", *, icon: str = "warning") -> None:
    """Print the shared "couldn't print this" notice, centred: an icon, the problem
    in bold, then a plain hint saying what to do."""
    from app.receipt import print_drawn

    print_drawn(
        printer,
        lambda width: _render_notice(width, title, hint, icon),
        space_after=4,
        text="\n".join(part for part in (title, hint) if part),
    )


def print_offline(printer, service: str) -> None:
    """The service couldn't be reached and there's nothing saved to show instead."""
    print_notice(printer, f"Can't reach {service} right now.", OFFLINE_HINT, icon="wifi-slash")


def print_not_set_up(printer, what: str) -> None:
    """The module needs a setting before it can print anything."""
    print_notice(printer, f"Add {what} to get started.", SETTINGS_HINT, icon="gear")


def format_as_of(saved_at: datetime, now: Optional[datetime] = None) -> str:
    """'Offline · as of 7:05 AM', '... yesterday 7:05 PM' or '... Mon, Dec 7, 7:05 AM'."""
    now = now or current_datetime()
    if saved_at.tzinfo is None:
        saved_at = saved_at.replace(tzinfo=timezone.utc)
    local = saved_at.astimezone(now.tzinfo) if now.tzinfo else saved_at.astimezone().replace(tzinfo=None)
    time_text = format_time(local)
    if local.date() == now.date():
        when = time_text
    elif local.date() == (now - timedelta(days=1)).date():
        when = f"yesterday {time_text}"
    else:
        when = f"{local.strftime('%a, %b')} {local.day}, {time_text}"
    return f"Offline · as of {when}"


def print_as_of(printer, saved_at: datetime) -> None:
    """Note under the date line that this receipt shows a saved result."""
    printer.print_caption(format_as_of(saved_at))
