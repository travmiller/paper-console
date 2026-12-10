import json
import logging
import random
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

import feedparser
import requests

from app.config import current_date
from app.module_registry import register_module
from app import last_good
from app.receipt import print_callout, print_headline, print_section, print_top, space
from app.receipt_notices import print_notice

logger = logging.getLogger(__name__)

FEED_URL = "https://www.merriam-webster.com/wotd/feed/rss2"
WORDS_PATH = Path(__file__).resolve().parent.parent / "data" / "words_of_the_day.json"

ONLINE = "online"
BUILT_IN = "built_in"
LAST_GOOD_KEY = "wotd_merriam_webster"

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
    """Today's Merriam-Webster word, or None when it can't be fetched.

    Offline, a word already fetched today is reused, so every print that day agrees.
    """
    today = current_date().isoformat()
    try:
        response = requests.get(FEED_URL, timeout=10)
        response.raise_for_status()
        feed = feedparser.parse(response.content)
    except Exception:
        saved = last_good.load(LAST_GOOD_KEY)
        if saved and isinstance(saved[0], dict) and saved[0].get("day") == today:
            return saved[0]["entry"]
        logger.info("Word of the Day: Merriam-Webster unavailable, using a built-in word")
        return None
    if not feed.entries:
        return None
    entry = feed.entries[0]
    word = (entry.get("title") or "").strip()
    definition = (entry.get("merriam_shortdef") or "").strip()
    if not word or not definition:
        return None
    result = {"word": word, "definition": definition}
    last_good.save(LAST_GOOD_KEY, {"day": today, "entry": result})
    return result


@register_module(
    type_id="wotd",
    label="Word of the Day",
    description="A word, its meaning, an example and where it comes from. Uses Merriam-Webster when online.",
    icon="book-open-text",
    offline=True,
    category="content",
    config_schema={
        "type": "object",
        "description": "A word, its meaning, an example and where it comes from.",
        "properties": {
            "source": {
                "type": "string",
                "title": "Source",
                "enum": [ONLINE, BUILT_IN],
                "enumNames": ["Online", "Built-in only"],
                "default": ONLINE,
            },
        },
    },
    ui_schema={
        "source": {
            "ui:enumHelp": {
                ONLINE: "Merriam-Webster's word of the day, or a built-in word when there's no internet.",
                BUILT_IN: "1,000+ words with their origin stories. Nearly three years before one repeats.",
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

    print_top(printer, module_name or "WORD OF THE DAY", icon="book-open-text")

    if entry is None:
        print_notice(printer, "No word today.", "The word list is missing. Install the latest update in Settings.")
        return

    print_headline(printer, entry["word"], size=40, line=44, space_after=2)
    details = " · ".join(part for part in (entry.get("pronunciation"), entry.get("part_of_speech")) if part)
    if details:
        printer.print_caption(details)
    space(printer, 10)
    print_headline(printer, entry["definition"], size=20, line=28)
    if entry.get("example"):
        space(printer, 8)
        print_callout(printer, entry["example"])
    if entry.get("origin"):
        print_section(printer, "Origin")
        printer.print_caption(entry["origin"])
