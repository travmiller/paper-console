from datetime import timedelta
from typing import Dict, Any

import requests
from urllib.parse import urlparse, urlunparse
from app.config import settings
from app.module_registry import register_module
from app import last_good
from app.receipt_notices import print_as_of, print_notice
from app.receipt import print_divider, print_headline, print_numbered, print_qr_beside, print_section, print_top

# Offline, reprint the last headlines for up to three days, marked with when they were fetched.
LAST_GOOD_MAX_AGE = timedelta(days=3)


def clean_url(url: str) -> str:
    """Clean URL by removing query parameters and fragments.
    
    News URLs often have very long tracking parameters that bloat QR codes.
    Most articles load fine with just the base path.
    """
    if not url:
        return url
    try:
        parsed = urlparse(url)
        # Keep only scheme, netloc, and path (remove query and fragment)
        clean = urlunparse((parsed.scheme, parsed.netloc, parsed.path, '', '', ''))
        return clean
    except Exception:
        return url


def get_newsapi_articles(config: Dict[str, Any] = None):
    """Fetches news from NewsAPI."""
    if config is None:
        config = {}

    news_api_key = config.get("news_api_key")
    country = str(config.get("country", "us")).strip().lower()[:2] or "us"
    try:
        page_size = int(config.get("page_size", 3))
    except (TypeError, ValueError):
        page_size = 3
    page_size = max(1, min(page_size, 10))

    if not news_api_key:
        return []

    articles = []

    try:
        url = "https://newsapi.org/v2/top-headlines"
        params = {
            "country": country,
            "apiKey": news_api_key,
            "pageSize": page_size,
        }
        response = requests.get(url, params=params, timeout=10)
        data = response.json()

        if data.get("status") == "ok":
            for item in data.get("articles", []):
                articles.append(
                    {
                        "source": item["source"]["name"],
                        "title": item["title"],
                        "summary": item.get("description") or "",
                        "url": item.get("url") or "",
                    }
                )
    except Exception:
        pass

    return articles


# --- FORMATTER ---


from app.utils import wrap_text


@register_module(
    type_id="news",
    label="News API",
    description="Top headlines from NewsAPI (needs an API key). RSS Feeds has news with no key.",
    icon="newspaper",
    offline=False,
    category="content",
    config_schema={
        "type": "object",
        "properties": {
            "news_api_key": {
                "type": "string", 
                "title": "NewsAPI key",
                "description": "Get a free API key at https://newsapi.org/"
            },
            "country": {
                "type": "string",
                "title": "Country code",
                "description": "Two-letter ISO country code (example: us, gb, ca)",
                "default": "us"
            },
            "page_size": {
                "type": "integer",
                "title": "Stories per print",
                "description": "How many top headlines to print.",
                "default": 3,
                "minimum": 1,
                "maximum": 10
            }
        },
        "required": ["news_api_key"]
    },
    ui_schema={
        "news_api_key": {"ui:widget": "password"},
        "country": {"ui:placeholder": "us"},
    }
)
def format_news_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None
):
    """Compiles and prints the NewsAPI receipt."""
    config = config or {}
    has_key = bool(config.get("news_api_key"))
    news_data = get_newsapi_articles(config) if has_key else []

    saved_at = None
    key = f"news_{str(config.get('country', 'us')).strip().lower()[:2] or 'us'}"
    if news_data:
        last_good.save(key, news_data)
    elif has_key:
        saved = last_good.load(key, max_age=LAST_GOOD_MAX_AGE)
        if saved:
            news_data, saved_at = saved

    # Header with date
    print_top(printer, module_name or "NEWS", icon="newspaper", saved_at=saved_at)

    if not has_key:
        print_notice(
            printer,
            "Add a NewsAPI key to get started.",
            "Or try RSS Feeds: news from BBC, NPR and more, no key needed.",
        )
    elif not news_data:
        print_notice(
            printer,
            "No headlines from NewsAPI right now.",
            "Check the API key in Settings, or PC-1's Wi-Fi.",
        )
    else:
        print_stories(printer, news_data)


def print_stories(printer, stories, *, more_title: str = "Also today"):
    """The first story leads: source, headline, then its QR code with the summary
    beside it. The rest follow numbered, each with its source."""
    lead, rest = stories[0], stories[1:]
    if lead.get("source"):
        printer.print_caption(lead["source"])
    print_headline(printer, lead["title"], size=24, line=30, space_after=8)
    summary = lead.get("summary") or ""
    url = clean_url(lead.get("url", ""))
    if url:
        print_qr_beside(printer, url, [(summary or "Scan to read the full story.", "caption")])
    elif summary:
        printer.print_caption(summary)
    if rest:
        print_section(printer, more_title)
        for index, story in enumerate(rest, start=2):
            if index > 2:
                print_divider(printer)
            lines = [(story["title"], "bold")]
            if story.get("source"):
                lines.append((story["source"], "caption"))
            print_numbered(printer, index - 1, lines)
