import json
import logging
import random
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import feedparser
import requests

from app.config import current_date, format_print_datetime
from app.module_registry import register_module

logger = logging.getLogger(__name__)

FEED_URL = "https://www.merriam-webster.com/wotd/feed/rss2"
WORDS_PATH = Path(__file__).resolve().parent.parent / "data" / "words_of_the_day.json"

ONLINE = "online"
BUILT_IN = "built_in"

_words_cache: Optional[List[Dict[str, str]]] = None


def load_words() -> List[Dict[str, str]]:
    """The bundled words, in a fixed shuffled order so neighbouring days differ."""
    global _words_cache
    if _words_cache is None:
        words = json.loads(WORDS_PATH.read_text(encoding="utf-8"))
        random.Random(1).shuffle(words)
        _words_cache = words
    return _words_cache


def built_in_word(day: date) -> Optional[Dict[str, str]]:
    """The same word all day; the list repeats only after every word has had a turn."""
    try:
        words = load_words()
    except Exception:
        logger.exception("Word of the Day: could not load %s", WORDS_PATH)
        return None
    return words[day.toordinal() % len(words)] if words else None


def online_word() -> Optional[Dict[str, str]]:
    """Today's Merriam-Webster word, or None when it can't be fetched."""
    try:
        response = requests.get(FEED_URL, timeout=10)
        response.raise_for_status()
        feed = feedparser.parse(response.content)
    except Exception:
        logger.info("Word of the Day: Merriam-Webster unavailable, using a built-in word")
        return None
    if not feed.entries:
        return None
    entry = feed.entries[0]
    word = (entry.get("title") or "").strip()
    definition = (entry.get("merriam_shortdef") or "").strip()
    if not word or not definition:
        return None
    return {"word": word, "definition": definition}


@register_module(
    type_id="wotd",
    label="Word of the Day",
    description="A word, its meaning, an example and where it comes from. Uses Merriam-Webster when online.",
    icon="book",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "properties": {
            "source": {
                "type": "string",
                "title": "Source",
                "description": "Online uses Merriam-Webster's word, or a built-in word when there's no internet. The 1,000+ built-in words, each with its origin story, last nearly three years without repeating.",
                "enum": [ONLINE, BUILT_IN],
                "enumNames": [
                    "Online, with built-in backup",
                    "Built-in words only",
                ],
                "default": ONLINE,
            },
        },
    },
)
def format_text_receipt(printer, config: Dict[str, Any] = None, module_name: str = None):
    config = config or {}
    entry = online_word() if config.get("source", ONLINE) == ONLINE else None
    if entry is None:
        entry = built_in_word(current_date())
    elif not entry.get("origin"):
        # Merriam-Webster's feed has no etymology; borrow ours when we have the word.
        try:
            known = {w["word"].lower(): w for w in load_words()}
        except Exception:
            known = {}
        if entry["word"].lower() in known:
            entry = {**entry, "origin": known[entry["word"].lower()]["origin"]}

    printer.print_header(module_name or "WORD OF THE DAY", icon="book")
    printer.print_caption(format_print_datetime())
    printer.print_line()

    if entry is None:
        printer.print_body("No word today. The word list is missing.")
        return

    printer.print_bold(entry["word"])
    pronunciation = f"/{entry['pronunciation']}/" if entry.get("pronunciation") else None
    details = "  ".join(part for part in (entry.get("part_of_speech"), pronunciation) if part)
    if details:
        printer.print_caption(details)
    printer.feed(1)
    printer.print_body(entry["definition"])
    if entry.get("example"):
        printer.feed(1)
        printer.print_caption(f"“{entry['example']}”")
    if entry.get("origin"):
        printer.feed(1)
        printer.print_bold("Origin")
        printer.print_caption(entry["origin"])
