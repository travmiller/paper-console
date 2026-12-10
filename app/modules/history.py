import json
from typing import Dict, Any, List
from pathlib import Path
from datetime import date, datetime
from app.config import current_date
from app import receipt_draw as rd
from app.receipt import print_drawn, print_headline, print_section, print_top
from app.receipt_notices import print_notice
from app.fresh_pick import pick_fresh
from app.module_registry import register_module

# One file per month (01.json ... 12.json), built by scripts/datasets/build_history.py
# from Wikipedia's "On this day" feed (CC BY-SA 4.0).
HISTORY_DIR = Path(__file__).resolve().parent.parent / "data" / "history"

# The data keeps things light: no wars, disasters or deaths. Cheerful events
# (firsts, inventions, premieres, discoveries) are marked "highlight", and
# random picks come from those.


def load_day(target_date: date) -> Dict[str, Any]:
    """All entries for a calendar day."""
    path = HISTORY_DIR / f"{target_date.month:02d}.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get(str(target_date.day), {})


def get_events_for_date(target_date: date) -> List[str]:
    """Events for a calendar day as "YEAR: text", curated ones first."""
    try:
        events = load_day(target_date).get("events", [])
    except FileNotFoundError:
        return ["Offline history database is missing."]
    except Exception:
        return ["Error reading history database."]
    events = sorted(events, key=lambda e: not e.get("highlight"))
    return [f"{e['year']}: {e['text']}" for e in events]


def _highlight_count(target_date: date) -> int:
    try:
        return sum(1 for e in load_day(target_date).get("events", []) if e.get("highlight"))
    except Exception:
        return 0


def get_events_for_today() -> List[str]:
    """Reads events for the current date from the local database."""
    return get_events_for_date(current_date())


def _resolve_reference_date(config: Dict[str, Any] | None) -> date:
    if not config:
        return current_date()

    raw_value = config.get("reference_date")
    if isinstance(raw_value, datetime):
        return raw_value.date()
    if isinstance(raw_value, date):
        return raw_value
    if isinstance(raw_value, str):
        try:
            return datetime.fromisoformat(raw_value).date()
        except ValueError:
            try:
                return date.fromisoformat(raw_value)
            except ValueError:
                pass
    return current_date()


@register_module(
    type_id="history",
    label="On This Day",
    description="Cheerful moments from history: firsts, inventions, premieres and discoveries on today's date",
    icon="hourglass",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "description": "Cheerful moments from history on today's date: firsts, inventions, premieres and discoveries. No internet needed.",
        "properties": {
            "count": {
                "type": "integer",
                "title": "Events to print",
                "description": "Firsts, inventions and premieres come first.",
                "default": 1,
                "minimum": 1,
                "maximum": 10,
            }
        }
    }
)
def format_history_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None
):
    """Prints 'On This Day' historical events."""

    target_date = _resolve_reference_date(config)
    events = get_events_for_date(target_date)

    # Filter/Select events
    count = 1
    if config and "count" in config:
        try:
            count = int(config["count"])
        except:
            pass

    if len(events) > count:
        if config and config.get("reference_date"):
            selected_events = events[:count]
        else:
            pool = events[: max(_highlight_count(target_date), count)]
            selected_events = pick_fresh("history", pool, count)
    else:
        selected_events = events

    # Header
    date_text = None
    if target_date != current_date():
        # Events come from many years, so name the day without a year or weekday.
        date_text = f"{target_date.strftime('%B')} {target_date.day}"
    print_top(printer, module_name or "ON THIS DAY", icon="hourglass", date_text=date_text)

    if not selected_events:
        print_notice(printer, "Nothing on record for this day.", "Try again tomorrow.")
    else:
        # Prepare timeline items
        timeline_items = []
        for event in selected_events:
            year = 0
            description = event
            
            # Try to parse year from various formats:
            # "1920: Description" or "1920 - Description" or "1920 Description"
            if " - " in event:
                # Format: "YEAR - Description"
                year_str, description = event.split(" - ", 1)
                try:
                    year = int(year_str.strip())
                except:
                    year = 0
            elif ": " in event:
                # Format: "YEAR: Description" (most common in history.json)
                parts = event.split(": ", 1)
                if len(parts) == 2:
                    year_str = parts[0].strip()
                    description = parts[1].strip()
                    try:
                        year = int(year_str)
                    except:
                        year = 0
            else:
                # Try to extract year from start of string if it starts with digits
                parts = event.split(None, 1)  # Split on first whitespace
                if parts and parts[0].isdigit():
                    try:
                        year = int(parts[0])
                        description = parts[1] if len(parts) > 1 else event
                    except:
                        description = event
            
            timeline_items.append({"year": year, "text": description})

        # The first pick leads under its big year; the rest follow on a timeline.
        lead, rest = timeline_items[0], sorted(timeline_items[1:], key=lambda item: item["year"])
        if lead["year"]:
            print_headline(printer, str(lead["year"]), size=96, line=96, align="center", space_after=0)
            today = current_date()
            ago = today.year - lead["year"]
            if ago > 0:
                caption = f"{ago} years ago today" if target_date == today else f"{ago} years ago"
                print_drawn(printer, lambda width: _centred_line(width, caption), space_after=12, text=caption)
        print_headline(printer, lead["text"], size=18, line=24, align="center", space_after=0)
        if rest:
            print_section(printer, f"Also on {target_date.strftime('%b')} {target_date.day}")
            print_drawn(
                printer,
                lambda width: _render_timeline(width, rest),
                text="\n".join(f"{item['year']} {item['text']}" for item in rest),
            )


def _centred_line(width: int, text: str):
    fnt = rd.font("regular", 18)
    image, draw = rd.canvas(width, 24)
    rd.text(draw, (width // 2, 18), rd.clean(text, fnt), fnt, anchor="ms")
    return image


def _render_timeline(width: int, items):
    """Events down a vertical line, each with a ring, its year in bold, then the text."""
    year_font = rd.font("bold", 18)
    body_font = rd.font("medium", 18)
    text_x = 24
    blocks = []
    for item in items:
        lines = [(str(item["year"]) if item["year"] else "", year_font)]
        lines += [(line, body_font) for line in rd.wrap(rd.clean(item["text"], body_font), body_font, width - text_x)]
        blocks.append(lines)
    height = sum(len(lines) * 24 + 10 for lines in blocks) - 10
    image, draw = rd.canvas(width, height)
    y = 0
    ring_ys = []
    for lines in blocks:
        ring_ys.append(y + 6)
        for row, (line, fnt) in enumerate(lines):
            rd.text(draw, (text_x, y + 18 + row * 24), line, fnt, anchor="ls")
        y += len(lines) * 24 + 10
    if len(ring_ys) > 1:
        draw.rectangle([6, ring_ys[0] + 6, 7, ring_ys[-1] + 6], fill=rd.BLACK)
    for ring_y in ring_ys:
        draw.ellipse([1, ring_y, 13, ring_y + 12], fill=rd.WHITE, outline=rd.BLACK, width=2)
    return image