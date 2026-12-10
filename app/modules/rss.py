import hashlib
from datetime import timedelta

import feedparser
import requests
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from bs4 import BeautifulSoup
import re
from app.config import settings
from app import last_good
from app.receipt_notices import print_as_of, print_not_set_up, print_notice
from app.modules.news import clean_url
from app.module_registry import register_module
from app.links_page import links_url, save_links
from app.receipt import print_divider, print_headline, print_numbered, print_qr_beside, print_section, print_top, space

# Maximum size for RSS feed content (500KB)
MAX_FEED_SIZE = 500 * 1024
# Offline, reprint the last stories for up to three days, marked with when they were fetched.
LAST_GOOD_MAX_AGE = timedelta(days=3)


def clean_text(text: str) -> str:
    """Cleans text by removing HTML, normalizing encoding, and removing non-printable characters."""
    if not text:
        return ""

    # Handle bytes - decode to string first
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8", errors="replace")
        except:
            try:
                text = text.decode("latin-1", errors="replace")
            except:
                return ""

    # Convert to string if needed
    if not isinstance(text, str):
        try:
            text = str(text)
        except:
            return ""

    # Remove HTML tags using BeautifulSoup, preserving paragraph structure
    try:
        soup = BeautifulSoup(text, "html.parser")
        # Use separator="\n" to preserve paragraph structure from HTML
        text = soup.get_text(separator="\n", strip=False)
    except:
        # Fallback: simple regex removal
        text = re.sub(r"<[^>]+>", "", text)

    # Remove HTML entities (decode common ones)
    import html

    try:
        text = html.unescape(text)
    except:
        # Fallback manual replacement
        text = text.replace("&nbsp;", " ")
        text = text.replace("&amp;", "&")
        text = text.replace("&lt;", "<")
        text = text.replace("&gt;", ">")
        text = text.replace("&quot;", '"')
        text = text.replace("&#39;", "'")
        text = text.replace("&apos;", "'")

    # Drop control characters but keep accents and typographic punctuation; the
    # printer swaps anything its font lacks for a close match (see app.glyphs).
    text = "".join(char for char in text if char.isprintable() or char in "\n\t\r")

    # Normalize whitespace but preserve newlines for paragraph structure
    # Normalize multiple spaces/tabs to single space (within lines)
    text = re.sub(r'[ \t]+', ' ', text)
    # Normalize newlines (remove spaces around newlines, limit consecutive newlines)
    text = re.sub(r'[ \t]*\n[ \t]*', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)  # Max 2 consecutive newlines

    return text.strip()


# Keyless news sources people can tick in Settings, in the order they're listed there.
RSS_PRESETS = {
    "good_news": {"label": "Good News Network", "url": "https://www.goodnewsnetwork.org/feed/"},
    "bbc_news": {"label": "BBC News", "url": "https://feeds.bbci.co.uk/news/rss.xml"},
    "npr_news": {"label": "NPR News", "url": "https://feeds.npr.org/1001/rss.xml"},
    "guardian_world": {"label": "The Guardian: World", "url": "https://www.theguardian.com/world/rss"},
    "bbc_science": {
        "label": "BBC Science",
        "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    },
    "nasa": {"label": "NASA", "url": "https://www.nasa.gov/feed/"},
    "hacker_news": {"label": "Hacker News", "url": "https://hnrss.org/frontpage"},
}
# What a new RSS module starts with (Settings sends this; see web/src/App.jsx).
DEFAULT_SOURCES = ["good_news"]
MAX_STORIES = 10


def selected_sources(config: Dict[str, Any]) -> List[Tuple[Optional[str], str]]:
    """The feeds to fetch as (label, url): ticked sources first, then the user's own.

    Own feeds have no label; the feed's own title is used once it's fetched.
    """
    sources = config.get("sources")
    pairs: List[Tuple[Optional[str], str]] = []
    for key in sources if isinstance(sources, list) else []:
        preset = RSS_PRESETS.get(key)
        if preset:
            pairs.append((preset["label"], preset["url"]))
    for url in config.get("rss_feeds") or []:
        if isinstance(url, str) and url.strip():
            pairs.append((None, url.strip()))

    seen = set()
    unique = []
    for label, url in pairs:
        if url not in seen:
            seen.add(url)
            unique.append((label, url))
    return unique


def _stories_per_source(config: Dict[str, Any]) -> int:
    try:
        count = int(config.get("num_articles", 2))
    except (TypeError, ValueError):
        count = 2
    return max(1, min(count, MAX_STORIES))


def _fallback_label(url: str) -> str:
    host = urlparse(url).netloc or url
    return host[4:] if host.startswith("www.") else host


def fetch_feed(url: str):
    """Fetch and parse one feed; returns the parsed feed, or None if it failed or was empty."""
    try:
        response = requests.get(url, headers={"User-Agent": "Paper Console/1"}, timeout=10)
        response.raise_for_status()
        feed = feedparser.parse(response.content[:MAX_FEED_SIZE])
    except Exception:
        return None
    return feed if feed.entries else None


def fetch_stories(config: Dict[str, Any]) -> Tuple[List[Dict[str, str]], List[str]]:
    """Fetch stories from every selected source.

    Returns (stories, failed): stories in source order, at most MAX_STORIES in all,
    and the names of sources that couldn't be loaded.
    """
    per_source = _stories_per_source(config)
    stories: List[Dict[str, str]] = []
    failed: List[str] = []
    for label, url in selected_sources(config):
        if len(stories) >= MAX_STORIES:
            break
        feed = fetch_feed(url)
        if feed is None:
            failed.append(label or _fallback_label(url))
            continue
        feed_info = feed.feed if hasattr(feed, "feed") else {}
        source = label or clean_text(feed_info.get("title", "")) or _fallback_label(url)
        for entry in feed.entries[:per_source]:
            stories.append(
                {
                    "source": source,
                    "title": clean_text(entry.get("title", "")) or "Untitled",
                    "summary": _story_summary(entry),
                    "url": entry.get("link", ""),
                }
            )
    return stories[:MAX_STORIES], failed


def _story_summary(entry) -> str:
    """The entry's summary, or "" when it only repeats the headline. Some feeds
    (NASA's APOD posts) fill it with the page's title and menu text."""
    summary = clean_text(entry.get("summary", entry.get("description", "")))
    title = clean_text(entry.get("title", ""))
    key = " ".join(title.lower().split())[:24]
    if key and key in " ".join(summary.lower().split()):
        return ""
    return summary


def get_rss_articles(config: Dict[str, Any] = None) -> List[Dict[str, str]]:
    """Fetch stories from the selected sources (see fetch_stories)."""
    return fetch_stories(config or {})[0]


def qr_style(config: Dict[str, Any]) -> str:
    """'each', 'one' or 'none'. Older settings had a show_qr switch."""
    style = str(config.get("qr_codes") or "").strip().lower()
    if style in ("each", "one", "none"):
        return style
    return "none" if config.get("show_qr") is False else "each"


def _print_stories_with_codes(printer, stories) -> None:
    """Each source as a section; each story's headline, then its code with the
    summary beside it."""
    previous_source = None
    for story in stories:
        if story["source"] != previous_source:
            print_section(printer, story["source"], first=previous_source is None)
            previous_source = story["source"]
        else:
            print_divider(printer)
        print_headline(printer, story["title"], size=18, line=24, space_after=6)
        url = clean_url(story.get("url", ""))
        summary = story.get("summary") or ""
        if url:
            print_qr_beside(printer, url, [(summary or "Scan to read the full story.", "caption")])
        elif summary:
            printer.print_caption(summary)


def _print_digest(printer, stories) -> None:
    """Each source as a section, its stories numbered down the receipt."""
    previous_source = None
    for number, story in enumerate(stories, start=1):
        if story["source"] != previous_source:
            print_section(printer, story["source"], first=previous_source is None)
            previous_source = story["source"]
        else:
            space(printer, 6)
        print_numbered(printer, number, [(story["title"], "body")])


@register_module(
    type_id="rss",
    label="News & blogs",
    description="Stories from news sites and blogs, no API key needed",
    icon="rss",
    offline=False,
    category="content",
    config_schema={
        "type": "object",
        "description": "Stories from news sites and blogs. No account or API key needed.",
        "properties": {
            "sources": {
                "type": "array",
                "title": "News sources",
                "items": {
                    "type": "string",
                    "enum": list(RSS_PRESETS),
                    "enumNames": [preset["label"] for preset in RSS_PRESETS.values()],
                },
                "uniqueItems": True,
            },
            "rss_feeds": {
                "type": "array",
                "title": "Your own feeds",
                "description": "The RSS or Atom link of any site or blog.",
                "items": {"type": "string"},
            },
            "num_articles": {
                "type": "integer",
                "title": "Stories per source",
                "description": f"Up to {MAX_STORIES} stories print in all.",
                "default": 2,
                "minimum": 1,
                "maximum": MAX_STORIES,
            },
            "qr_codes": {
                "type": "string",
                "title": "QR codes",
                "enum": ["each", "one", "none"],
                "enumNames": ["Each story", "One for all", "None"],
                "default": "each",
            },
        },
    },
    ui_schema={
        "sources": {"ui:widget": "checkboxes"},
        "rss_feeds": {
            "ui:addLabel": "Add a feed",
            "ui:emptyText": "No feeds of your own yet.",
            "items": {"ui:placeholder": "https://example.com/feed.xml"},
        },
        "qr_codes": {
            "ui:enumHelp": {
                "each": "Every story gets its own code. Scan one to read it.",
                "one": "One code opens a page of today's links on PC-1. Your phone needs to be on the same Wi-Fi.",
                "none": "Just the stories.",
            },
        },
    },
)
def format_rss_receipt(printer, config: Dict[str, Any] = None, module_name: str = None):
    """Prints stories from the selected feeds, grouped by source."""
    config = config or {}
    sources = selected_sources(config)
    stories, failed = fetch_stories(config) if sources else ([], [])

    saved_at = None
    key = "rss_" + hashlib.sha1(
        "\n".join([url for _, url in sources] + [str(_stories_per_source(config))]).encode("utf-8")
    ).hexdigest()[:16]
    if stories:
        last_good.save(key, stories)
    elif sources:
        saved = last_good.load(key, max_age=LAST_GOOD_MAX_AGE)
        if saved:
            stories, saved_at = saved
            failed = []

    print_top(printer, module_name or "RSS FEEDS", icon="rss", saved_at=saved_at)

    if not sources:
        print_not_set_up(printer, "a news source or feed")
        return
    if not stories:
        print_notice(
            printer,
            "No stories from your feeds right now.",
            "Check the feed URLs in Settings, or PC-1's Wi-Fi.",
        )
        return

    style = qr_style(config)
    if style == "each":
        _print_stories_with_codes(printer, stories)
    else:
        _print_digest(printer, stories)
        if style == "one":
            save_links(module_name or "News & blogs", stories)
            print_divider(printer)
            print_qr_beside(
                printer,
                links_url(),
                [(f"All {len(stories)} stories", "bold"), ("One scan opens today's links on your phone.", "caption")],
            )

    if failed:
        print_divider(printer)
        printer.print_caption(f"Couldn't load {', '.join(failed)} this time.")
