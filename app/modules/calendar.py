import hashlib
import requests
import pytz
import logging
from datetime import datetime, timedelta, date
from typing import List, Dict, Any, Optional
from icalendar import Calendar
from dateutil.rrule import rrulestr
from app.drivers.printer_mock import PrinterDriver
from app.config import CalendarConfig, current_date, format_time
import app.config
from app.module_registry import register_module
from app import last_good
from app.receipt_notices import print_as_of, print_not_set_up, print_notice
from PIL import Image, ImageDraw
import app.config  # Ensure app.config is imported for timezone access
from app import receipt_draw as rd
from app.receipt import print_divider, print_drawn, print_headline, print_section, print_top

APP_CONFIG = app.config  # Alias to avoid confusion if needed
logger = logging.getLogger(__name__)
MAX_ICS_BYTES = 10 * 1024 * 1024
ICS_CHUNK_BYTES = 64 * 1024
# Offline, print from the last calendar download for up to three days, marked with its time.
LAST_GOOD_MAX_AGE = timedelta(days=3)
MAX_EVENT_TITLE_CHARS = 240


class CalendarParseError(ValueError):
    """Raised when an iCal payload cannot be parsed."""


def _relative_day_label(target_date: date, today: date) -> str:
    """Format a day header relative to the configured local date."""
    if target_date == today:
        return "TODAY"
    if target_date == today + timedelta(days=1):
        return "TOMORROW"
    return target_date.strftime("%A").upper()


def _day_heading(target_date: date, today: date) -> str:
    """'TODAY · DEC 8', 'TOMORROW · DEC 9', 'FRIDAY · DEC 11'."""
    return f"{_relative_day_label(target_date, today)} · {target_date.strftime('%b').upper()} {target_date.day}"


def _event_title(summary: Any) -> str:
    """Return a printable event title with a high safety cap."""
    title = str(summary or "").strip() or "Untitled event"
    if len(title) <= MAX_EVENT_TITLE_CHARS:
        return title
    return title[: MAX_EVENT_TITLE_CHARS - 3].rstrip() + "..."


def fetch_ics(url: str) -> Optional[str]:
    """Fetches the ICS file content from a URL."""
    response = None
    try:
        response = requests.get(url, timeout=15, stream=True)
        response.raise_for_status()

        chunks = []
        total_bytes = 0
        response_encoding = getattr(response, "encoding", None) or "utf-8"
        for chunk in response.iter_content(chunk_size=ICS_CHUNK_BYTES):
            if not chunk:
                continue
            if isinstance(chunk, str):
                chunk = chunk.encode(response_encoding, errors="replace")
            total_bytes += len(chunk)
            if total_bytes > MAX_ICS_BYTES:
                logger.warning(
                    "Calendar feed exceeded maximum size of %s bytes.",
                    MAX_ICS_BYTES,
                )
                return None
            chunks.append(chunk)

        text = b"".join(chunks).decode(response_encoding, errors="replace")
        if not text.lstrip("\ufeff \t\r\n").upper().startswith("BEGIN:VCALENDAR"):
            logger.warning("Calendar feed response was not an ICS calendar.")
            return None
        return text
    except Exception as exc:
        logger.warning("Calendar feed request failed: %s", type(exc).__name__)
        return None
    finally:
        close = getattr(response, "close", None)
        if callable(close):
            close()


def parse_events(
    ics_content: str,
    days_to_show: int,
    timezone_str: str,
    *,
    raise_on_parse_error: bool = False,
) -> Dict[date, List[Dict]]:
    """
    Parses ICS content and returns events grouped by date.
    Only includes events for Today -> Today + days_to_show.
    """
    if not ics_content:
        if raise_on_parse_error:
            raise CalendarParseError("Calendar feed was empty.")
        return {}

    try:
        cal = Calendar.from_ical(ics_content)
    except Exception as exc:
        logger.warning("Calendar feed could not be parsed.", exc_info=True)
        if raise_on_parse_error:
            raise CalendarParseError("Calendar feed could not be parsed.") from exc
        return {}

    # Timezone setup
    try:
        local_tz = pytz.timezone(timezone_str)
    except:
        local_tz = pytz.UTC

    now = datetime.now(local_tz)
    today = now.date()
    end_date = today + timedelta(days=days_to_show)

    # We want a window of time to search for events
    # Start from beginning of today
    start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # End at end of the last day
    end_dt = start_dt + timedelta(days=days_to_show)

    events_by_day = {}

    for component in cal.walk():
        if component.name == "VEVENT":
            summary = str(component.get("summary"))
            dtstart = component.get("dtstart")

            if not dtstart:
                continue

            # Normalize start time to datetime
            start = dtstart.dt

            # Handle all-day events (date objects)
            is_all_day = False
            if not isinstance(start, datetime):
                is_all_day = True
                # Convert to datetime for comparison logic (midnight local)
                # Note: All day events in ICS usually don't have TZ, so we assume local context or keep naive?
                # Usually safe to treat as date.
                pass
            else:
                # Ensure timezone awareness
                if start.tzinfo is None:
                    start = local_tz.localize(start)
                else:
                    start = start.astimezone(local_tz)

            event_instances = []

            if "RRULE" in component:
                # Expand recurring events (RRULE + optional EXDATE/RDATE) inside the view window.
                try:
                    rrule_start = start
                    if is_all_day:
                        rrule_start = datetime.combine(start, datetime.min.time())

                    rule = rrulestr(
                        component["RRULE"].to_ical().decode(), dtstart=rrule_start
                    )

                    query_start = start_dt
                    query_end = end_dt

                    if rrule_start.tzinfo is None:
                        # Rule is naive, so query must be naive
                        if query_start.tzinfo is not None:
                            query_start = query_start.replace(tzinfo=None)
                        if query_end.tzinfo is not None:
                            query_end = query_end.replace(tzinfo=None)
                    else:
                        # Rule is aware, so query must be aware
                        if query_start.tzinfo is None:
                            query_start = local_tz.localize(query_start)
                        if query_end.tzinfo is None:
                            query_end = local_tz.localize(query_end)

                    exdate_keys = set()
                    exdate_prop = component.get("EXDATE")
                    if exdate_prop:
                        exdate_props = (
                            exdate_prop if isinstance(exdate_prop, list) else [exdate_prop]
                        )
                        for ex in exdate_props:
                            for ex_dt_val in getattr(ex, "dts", []):
                                ex_dt = ex_dt_val.dt
                                if isinstance(ex_dt, datetime):
                                    if ex_dt.tzinfo is None and rrule_start.tzinfo is not None:
                                        ex_dt = local_tz.localize(ex_dt)
                                    elif (
                                        ex_dt.tzinfo is not None
                                        and rrule_start.tzinfo is not None
                                    ):
                                        ex_dt = ex_dt.astimezone(local_tz)
                                    exdate_keys.add(ex_dt)
                                else:
                                    exdate_keys.add(ex_dt)

                    for dt in rule.between(query_start, query_end, inc=True):
                        if dt in exdate_keys or dt.date() in exdate_keys:
                            continue

                        if is_all_day:
                            event_instances.append((dt.date(), True))
                        else:
                            if dt.tzinfo is None and local_tz:
                                dt = local_tz.localize(dt)
                            event_instances.append((dt, False))

                    # Include RDATE manual additions that may not be part of RRULE expansion.
                    rdate_prop = component.get("RDATE")
                    if rdate_prop:
                        rdate_props = (
                            rdate_prop
                            if isinstance(rdate_prop, list)
                            else [rdate_prop]
                        )
                        for rdate_entry in rdate_props:
                            for rdate_dt_val in getattr(rdate_entry, "dts", []):
                                rdt = rdate_dt_val.dt
                                if isinstance(rdt, datetime):
                                    if rdt.tzinfo is None:
                                        rdt = local_tz.localize(rdt)
                                    else:
                                        rdt = rdt.astimezone(local_tz)
                                    if query_start <= rdt <= query_end:
                                        event_instances.append((rdt, False))
                                elif isinstance(rdt, date):
                                    if today <= rdt < end_date:
                                        event_instances.append((rdt, True))
                except Exception:
                    # Fallback to just the main event
                    if is_all_day:
                        event_instances.append((start, True))
                    else:
                        event_instances.append((start, False))
            else:
                # Single event
                event_instances.append((start, is_all_day))

            # Deduplicate recurring instances (can happen with overlapping RRULE/RDATE).
            deduped_instances = []
            seen_instance_keys = set()
            for evt_dt, evt_is_all_day in event_instances:
                key = (
                    evt_dt.isoformat()
                    if isinstance(evt_dt, datetime)
                    else str(evt_dt)
                )
                if key in seen_instance_keys:
                    continue
                seen_instance_keys.add(key)
                deduped_instances.append((evt_dt, evt_is_all_day))

            # Process instances
            for evt_dt, evt_is_all_day in deduped_instances:
                # Check bounds
                evt_date = (
                    evt_dt
                    if isinstance(evt_dt, date) and not isinstance(evt_dt, datetime)
                    else evt_dt.date()
                )

                if today <= evt_date < end_date:
                    if evt_date not in events_by_day:
                        events_by_day[evt_date] = []

                    time_str = "All Day"
                    if not evt_is_all_day:
                        time_str = format_time(evt_dt)

                    events_by_day[evt_date].append(
                        {
                            "time": time_str,
                            "summary": summary,
                            "sort_key": "00:00" if evt_is_all_day else time_str,
                            "datetime": evt_dt if not evt_is_all_day else None,
                            "is_all_day": evt_is_all_day,
                        }
                    )

    # Sort events within each day
    for d in events_by_day:
        events_by_day[d].sort(key=lambda x: x["sort_key"])

    return events_by_day


def _event_time(event) -> str:
    return "All day" if event.get("is_all_day") else str(event.get("time", ""))


def draw_day_agenda(day: date, events, width: int) -> Image.Image:
    """One day: a date tab (weekday over the date) with its events beside it,
    each a time over the title in bold."""
    tile_width = 58
    text_x = tile_width + 12
    time_font = rd.font("regular", 18)
    title_font = rd.font("bold", 18)
    lines = []
    for index, event in enumerate(events):
        if index:
            lines.append(("", None, 4))
        lines.append((_event_time(event), time_font, 0))
        for line in rd.wrap(rd.clean(_event_title(event.get("summary", "")), title_font), title_font, width - text_x):
            lines.append((line, title_font, 0))
    text_height = sum(4 if fnt is None else 24 for _, fnt, _ in lines) + 2
    height = max(62, text_height)
    image, draw = rd.canvas(width, height)
    draw.rectangle([0, 0, tile_width - 1, 61], outline=rd.BLACK, width=2)
    rd.rule(draw, 0, tile_width, 22)
    rd.text(draw, (tile_width // 2, 17), day.strftime("%a").upper(), rd.font("bold", 15), anchor="ms", tracking=1)
    rd.text(draw, (tile_width // 2, 53), str(day.day), rd.font("bold", 28), anchor="ms")
    y = 2
    for value, fnt, _ in lines:
        if fnt is None:
            y += 4
            continue
        rd.text(draw, (text_x, y + 18), value, fnt, anchor="ls")
        y += 24
    return image


def _print_agenda(printer, title: str, span: str, dates, all_events):
    """A heading for the range, then each day with events, dotted rules between."""
    def heading(width):
        big = rd.font("bold", 24)
        plain = rd.font("regular", 18)
        image, draw = rd.canvas(width, 32)
        rd.text(draw, (0, 24), title, big, anchor="ls")
        rd.text(draw, (width, 24), span, plain, anchor="rs")
        return image

    print_drawn(printer, heading, space_after=10, text=f"{title} {span}")
    for index, d in enumerate(dates):
        if index:
            print_divider(printer)
        events = sorted(all_events[d], key=lambda x: x["sort_key"])
        print_drawn(
            printer,
            lambda width, d=d, events=events: draw_day_agenda(d, events, width),
            text="\n".join(
                [_day_heading(d, current_date())]
                + [f"{_event_time(e)} {_event_title(e.get('summary', ''))}" for e in events]
            ),
        )


def _span_label(start: date, end: date) -> str:
    if start == end:
        return f"{start.strftime('%b')} {start.day}"
    if start.month == end.month:
        return f"{start.strftime('%b')} {start.day}\u2013{end.day}"
    return f"{start.strftime('%b')} {start.day}\u2013{end.strftime('%b')} {end.day}"


def _print_calendar_day_view(printer, sorted_dates, all_events):
    """Today's events under a date tab."""
    today = current_date()
    if today not in all_events:
        printer.print_body("Nothing on the calendar today. Enjoy the free time!")
        return
    _print_agenda(printer, "Today", _span_label(today, today), [today], all_events)


def _print_calendar_week_view(printer, sorted_dates, all_events):
    """The next seven days that have events, each under a date tab."""
    today = current_date()
    end = today + timedelta(days=6)
    dates = [d for d in sorted_dates if today <= d <= end]
    if not dates:
        printer.print_body("Nothing on the calendar this week. Enjoy the free time!")
        return
    _print_agenda(printer, "This week", _span_label(today, end), dates, all_events)


MONTH_ROW = 40
MONTH_HEAD = 24


def draw_month_grid(today: date, plan_days, width: int) -> Image.Image:
    """The month: past days crossed off, today in a black box, days with plans
    in bold and underlined."""
    month_start = date(today.year, today.month, 1)
    next_month = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    lead = (month_start.weekday() + 1) % 7
    days = (next_month - month_start).days
    weeks = (lead + days + 6) // 7
    column = width / 7
    image, draw = rd.canvas(width, MONTH_HEAD + weeks * MONTH_ROW)
    head_font = rd.font("bold", 15)
    for index, letter in enumerate("SMTWTFS"):
        rd.text(draw, (column * (index + 0.5), 16), letter, head_font, anchor="ms")
    regular = rd.font("medium", 18)
    bold = rd.font("bold", 18)
    planned_font = rd.font("bold", 20)
    for offset in range(days):
        day = month_start + timedelta(days=offset)
        cell = lead + offset
        cx = column * (cell % 7 + 0.5)
        top = MONTH_HEAD + (cell // 7) * MONTH_ROW
        baseline = top + 26
        label = str(day.day)
        if day == today:
            draw.rectangle([cx - 18, top + 4, cx + 17, top + 33], fill=rd.BLACK)
            rd.text(draw, (cx, baseline), label, bold, fill=rd.WHITE, anchor="ms")
            continue
        if day in plan_days:
            # Plex Sans Bold is the heaviest weight, so draw it twice a dot apart to go darker.
            rd.text(draw, (cx, baseline), label, planned_font, anchor="ms")
            rd.text(draw, (cx + 1, baseline), label, planned_font, anchor="ms")
            draw.rectangle([cx - 9, baseline + 8, cx + 8, baseline + 11], fill=rd.BLACK)
        else:
            rd.text(draw, (cx, baseline), label, regular, anchor="ms")
        if day < today:
            draw.line([(cx - 14, top + 32), (cx + 14, top + 8)], fill=rd.BLACK, width=2)
    return image


def _print_calendar_month_view(printer, sorted_dates, all_events):
    """The month as a big name, a count of days, a grid, then what's next."""
    today = current_date()
    month_start = date(today.year, today.month, 1)
    next_month = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    done = (today - month_start).days
    left = (next_month - today).days - 1

    def month_name(width):
        fnt = rd.font("bold", 36)
        image, draw = rd.canvas(width, 42)
        rd.text(draw, (width // 2, 34), month_start.strftime("%B").upper(), fnt, anchor="ms", tracking=6)
        return image

    print_drawn(printer, month_name, text=month_start.strftime("%B %Y").upper())
    counts = f"{done} days done \u00b7 {left} to go"
    print_headline(printer, counts, size=18, line=24, weight="regular", align="center", space_after=10)
    plan_days = {d for d, events in all_events.items() if events and month_start <= d < next_month}
    print_drawn(printer, lambda width: draw_month_grid(today, plan_days, width))

    upcoming = [d for d in sorted_dates if today <= d < next_month]
    if upcoming:
        print_section(printer, "Next up")
        for d in upcoming:
            events = sorted(all_events[d], key=lambda x: x["sort_key"])
            for index, event in enumerate(events):
                label = f"{d.strftime('%a').upper()} {d.day}" if index == 0 else ""
                title = _event_title(event.get("summary", ""))
                if not event.get("is_all_day") and event.get("time"):
                    title = f"{title}, {rd.keep_together(event['time'])}"
                print_drawn(
                    printer,
                    lambda width, label=label, title=title: _next_up_row(width, label, title),
                    text=f"{label} {title}".strip(),
                )


def _next_up_row(width: int, label: str, title: str) -> Image.Image:
    bold = rd.font("bold", 16)
    body = rd.font("medium", 18)
    lines = rd.wrap(rd.clean(title, body), body, width - 84)
    image, draw = rd.canvas(width, 24 * len(lines))
    rd.text(draw, (0, 18), label, bold, anchor="ls", tracking=1)
    for row, line in enumerate(lines):
        rd.text(draw, (84, 18 + row * 24), line, body, anchor="ls")
    return image


def _resolve_view_mode(config: CalendarConfig) -> str:
    """Resolve calendar view mode from modern or legacy config fields."""
    mode = (getattr(config, "view_mode", None) or "").strip().lower()
    if mode in {"day", "week", "month"}:
        return mode

    # Legacy fallback from previous numeric days_to_show options.
    legacy = getattr(config, "days_to_show", None)
    if legacy == 1:
        return "day"
    if legacy == 2:
        return "month"
    if legacy in {3, 7}:
        return "week"
    return "month"


@register_module(
    type_id="calendar",
    label="Calendar",
    description="Your events from Google, Apple or Outlook calendars",
    icon="calendar-blank",
    offline=False,
    category="content",
    config_schema={
        "type": "object",
        "description": "Your events from Google, Apple or Outlook calendars.",
        "properties": {
            "ical_sources": {
                "type": "array",
                "title": "Calendars",
                "items": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "title": "iCal link"},
                        "name": {"type": "string", "title": "Name"},
                    }
                }
            },
            "link_help": {
                "type": "null",
                "title": "Where do I find the link?",
            },
            "view_mode": {
                "type": "string",
                "title": "Show",
                "enum": ["day", "week", "month"],
                "enumNames": ["Today", "Next 7 days", "This month"],
                "default": "month"
            }
        }
    },
    ui_schema={
        "ical_sources": {
            "ui:widget": "calendar-list",
            "ui:addLabel": "Add a calendar",
            "ui:emptyText": "No calendars yet. Paste a calendar's iCal link to start.",
        },
        "link_help": {
            "ui:widget": "guide",
            "ui:options": {
                "openWhenEmpty": "ical_sources",
                "steps": [
                    "Google: Settings, pick the calendar, then copy “Secret address in iCal format”.",
                    "Apple: in Calendar, share the calendar as Public Calendar and copy its link.",
                    "Outlook: Settings, Calendar, Shared calendars, Publish, then copy the ICS link.",
                ],
            },
        },
        "view_mode": {
            "ui:enumHelp": {
                "day": "Today's events.",
                "week": "The week ahead, day by day.",
                "month": "The month with a calendar grid, then the events.",
            },
        },
    }
)
def format_calendar_receipt(
    printer: PrinterDriver, config: CalendarConfig, module_name: str = None
):
    """Fetches and prints the calendar agenda."""

    header_label = module_name or "CALENDAR"

    # Collect calendar sources
    sources = []
    if config.ical_sources:
        for src in config.ical_sources:
            if src.url:
                sources.append(src.url)

    def print_heading(saved_at=None):
        print_top(printer, header_label, icon="calendar-blank", saved_at=saved_at)

    if not sources and not config.mock_ics_content:
        print_heading()
        print_not_set_up(printer, "a calendar link (iCal URL)")
        return

    all_events = {}
    calendar_payloads = []

    view_mode = _resolve_view_mode(config)

    if view_mode == "month":
        # Parse events for the entire current month
        today = current_date()
        if today.month == 12:
            next_month = date(today.year + 1, 1, 1)
        else:
            next_month = date(today.year, today.month + 1, 1)
        parse_days = (next_month - today).days + 1  # Include today through end of month
    elif view_mode == "day":
        parse_days = 1
    else:
        parse_days = 7
    
    if config.mock_ics_content:
        calendar_payloads.append(config.mock_ics_content)

    failed_sources = 0
    oldest_saved_at = None
    for url in sources:
        key = "calendar_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
        ics_data = fetch_ics(url)
        if ics_data:
            last_good.save(key, ics_data)
        else:
            saved = last_good.load(key, max_age=LAST_GOOD_MAX_AGE)
            if saved and isinstance(saved[0], str):
                ics_data, saved_at = saved
                oldest_saved_at = min(oldest_saved_at or saved_at, saved_at)
        if ics_data:
            calendar_payloads.append(ics_data)
        else:
            failed_sources += 1

    print_heading(oldest_saved_at)

    if sources and failed_sources == len(sources) and not calendar_payloads:
        print_notice(
            printer,
            "Can't load your calendar right now.",
            "Check the calendar link in Settings, or PC-1's Wi-Fi.",
        )
        return

    parsed_payloads = 0
    for ics_data in calendar_payloads:
        try:
            events = parse_events(
                ics_data,
                parse_days,
                app.config.settings.timezone,
                raise_on_parse_error=True,
            )
        except CalendarParseError:
            continue

        parsed_payloads += 1
        for d, evts in events.items():
            if d not in all_events:
                all_events[d] = []
            all_events[d].extend(evts)

    if calendar_payloads and parsed_payloads == 0:
        print_notice(
            printer,
            "Can't read your calendar.",
            "The link doesn't look like an iCal feed. Check it in Settings.",
        )
        return

    if not all_events:
        printer.print_body("Nothing on the calendar. Enjoy the free time!")
        return

    sorted_dates = sorted(all_events.keys())

    # Use different visualizations by explicit view mode.
    if view_mode == "day":
        _print_calendar_day_view(printer, sorted_dates, all_events)
    elif view_mode == "month":
        _print_calendar_month_view(printer, sorted_dates, all_events)
    else:
        _print_calendar_week_view(printer, sorted_dates, all_events)
