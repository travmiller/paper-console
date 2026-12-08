import json
from typing import Dict, Any, List
from pathlib import Path
from datetime import date, datetime
from app.utils import wrap_text, wrap_text_pixels
from app.config import current_date
from PIL import Image, ImageDraw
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
        "properties": {
            "count": {"type": "integer", "title": "Number of Events", "default": 1}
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

    import random
    if len(events) > count:
        if config and config.get("reference_date"):
            selected_events = events[:count]
        else:
            pool = events[: max(_highlight_count(target_date), count)]
            selected_events = random.sample(pool, count)
    else:
        selected_events = events

    # Header
    printer.print_header(module_name or "ON THIS DAY", icon="hourglass")
    printer.print_caption(target_date.strftime("%B %d, %Y"))
    printer.print_line()

    if not selected_events:
        printer.print_body("No historical records")
        printer.print_body("found for today.")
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

        timeline_items.sort(key=lambda item: item["year"])

        # Print timeline graphic
        # Print timeline graphic
        width = getattr(printer, "PRINTER_WIDTH_DOTS", 384)
        regular_font = getattr(printer, "_get_font", lambda s: None)("regular")
        
        img = draw_timeline_image(
            width, 
            timeline_items, 
            item_height=24, 
            font=regular_font
        )
        printer.print_image(img)


def draw_timeline_image(
    width: int, 
    items: list, 
    item_height: int, 
    font
) -> Image.Image:
    """Draw a timeline graphic to an image."""
    
    # Calculate total height first (to create image)
    total_height = 0
    # Line height default
    line_height = getattr(font, "size", 24) if font else 24
    
    # We need to calculate height for each item to know total image height
    item_heights = []
    
    for item in items:
        # Calculate year width
        year = str(item.get("year", ""))
        year_width = 0
        if font and year and year != "0":
            try:
                bbox = font.getbbox(year)
                year_width = bbox[2] - bbox[0] if bbox else len(year) * 8
            except:
                year_width = len(year) * 8
        
        # Position vertical line after year with padding
        line_x = year_width + 12
        text_x = line_x + 10
        
        # Calculate available width for text
        max_text_width = width - text_x - 10
        
        # Calculate text height
        text = item.get("text", "")
        if font and text:
            wrapped_lines = wrap_text_pixels(text, font, max_text_width)
            actual_height = max(item_height, (len(wrapped_lines) * line_height) + 8)
        else:
            actual_height = item_height
            
        item_heights.append(actual_height)
        total_height += actual_height
        
    # Create image
    img = Image.new("1", (width, total_height), 1)  # White background
    draw = ImageDraw.Draw(img)
    
    current_y = 0
    x = 0
    
    for i, item in enumerate(items):
        item_y = current_y
        actual_height = item_heights[i]
        
        # Draw year label
        year = str(item.get("year", ""))
        year_width = 0
        if font and year and year != "0":
            try:
                bbox = font.getbbox(year)
                year_width = bbox[2] - bbox[0] if bbox else len(year) * 8
            except:
                year_width = len(year) * 8
            draw.text((x, item_y - 4), year, font=font, fill=0)
            
        # Draw vertical line
        line_x = x + year_width + 12
        text_x = line_x + 10
        max_text_width = width - text_x - 10
        
        # Draw text
        text = item.get("text", "")
        if font and text:
            wrapped_lines = wrap_text_pixels(text, font, max_text_width)
            text_y = item_y - 4
            for line in wrapped_lines:
                if line.strip():
                    draw.text((text_x, text_y), line, font=font, fill=0)
                    text_y += line_height
        elif text:
            draw.text((text_x, item_y - 4), text, fill=0)
            
        # Draw vertical timeline line to next item (if not last item)
        if i < len(items) - 1:
            line_end_y = item_y + actual_height
            draw.line([(line_x, item_y), (line_x, line_end_y)], fill=0, width=2)
            
        current_y += actual_height
        
    return img
