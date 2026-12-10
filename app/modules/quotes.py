import json
from typing import Dict, Any
from pathlib import Path
from app.fresh_pick import pick_fresh
from app.module_registry import register_module
from app import receipt_draw as rd
from app.receipt import print_drawn, print_top


# Resolve path relative to the app package directory.
def _get_quotes_db_path() -> Path:
    """Get the quotes database path relative to the app package."""
    return Path(__file__).resolve().parent.parent / "data" / "quotes.json"


LOCAL_DB_PATH = _get_quotes_db_path()


def get_random_quote() -> Dict[str, str]:
    """Reads a random quote from the local database."""
    try:
        quotes_path = _get_quotes_db_path()
        with open(quotes_path, "r", encoding="utf-8") as f:
            quotes = json.load(f)
            if not quotes:
                return {"quoteText": "No quotes found.", "quoteAuthor": "System"}
            if not isinstance(quotes, list):
                return {
                    "quoteText": "Invalid quotes database format.",
                    "quoteAuthor": "System",
                }
            return pick_fresh("quotes", quotes)[0]
    except FileNotFoundError:
        return {
            "quoteText": "Offline quotes database is missing.",
            "quoteAuthor": "System",
        }
    except json.JSONDecodeError as e:
        return {
            "quoteText": f"Invalid JSON in quotes database: {e}",
            "quoteAuthor": "System",
        }
    except Exception as e:
        return {
            "quoteText": f"Error reading quotes database: {str(e)}",
            "quoteAuthor": "System",
        }


@register_module(
    type_id="quotes",
    label="Daily Quote",
    description="A quote from 2,000+ hand-picked favourites, no internet needed",
    icon="quotes",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "description": "A quote from 2,000+ hand-picked favourites. Recent quotes don't repeat. No internet needed.",
        "properties": {},
    },
)
def format_quotes_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None
):
    """Prints a random quote."""
    quote = get_random_quote()
    text = quote.get("quoteText", "")
    author = quote.get("quoteAuthor", "Unknown")

    print_top(printer, module_name or "QUOTE", icon="quotes")

    # Keep line breaks (verse is stored one line per row); tidy spaces within lines.
    lines = [" ".join(line.split()) for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    print_drawn(printer, lambda width: _render_pull_quote(width, text, author), text=f"\u201c{text}\u201d\n\u2014 {author}")


def _render_pull_quote(width: int, text: str, author: str):
    """The quote in large italics under a big quotation mark, then the author
    after a short rule."""
    quote_font = rd.font("medium_italic", 22)
    author_font = rd.font("bold", 18)
    quote_lines = rd.wrap(rd.clean(text, quote_font), quote_font, width)
    author_lines = rd.wrap(rd.clean(author, author_font), author_font, width - 38) if author else []
    quote_top = 44 + 10
    author_top = quote_top + len(quote_lines) * 30 + 14
    image, draw = rd.canvas(width, author_top + len(author_lines) * 24)
    rd.quote_mark(draw, 0, 0)
    for row, line in enumerate(quote_lines):
        rd.text(draw, (0, quote_top + 22 + row * 30), line, quote_font, anchor="ls")
    for row, line in enumerate(author_lines):
        rd.text(draw, (38, author_top + 18 + row * 24), line, author_font, anchor="ls")
    if author_lines:
        rd.rule(draw, 0, 28, author_top + 11)
    return image
