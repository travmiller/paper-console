"""Today's links: the page a digest receipt's one QR code opens.

A receipt that lists several stories prints one code instead of one per story. The
code opens this page on PC-1 itself, which lists the stories from the last digest as
links. Nothing leaves the device: the phone must be on the same Wi-Fi.
"""

from __future__ import annotations

import html
from typing import Dict, List

from app import last_good

LINKS_KEY = "links_page"
LINKS_PATH = "/links"


def save_links(title: str, stories: List[Dict[str, str]]) -> None:
    """Remember the stories a digest just printed, for the links page."""
    rows = [
        {"title": str(s.get("title") or ""), "source": str(s.get("source") or ""), "url": str(s.get("url") or "")}
        for s in stories
        if s.get("url")
    ]
    last_good.save(LINKS_KEY, {"title": title, "stories": rows})


def links_url() -> str:
    """The address of the links page, by IP when PC-1 knows it: phones open an IP
    address more reliably than a .local name."""
    ip = ""
    try:
        from app.wifi_manager import get_wifi_status

        ip = str(get_wifi_status().get("ip") or "").split("/")[0]
    except Exception:
        ip = ""
    host = ip or "pc-1.local"
    return f"http://{host}{LINKS_PATH}"


def render_links_html() -> str:
    saved = last_good.load(LINKS_KEY)
    data, saved_at = saved if saved else ({"title": "Today's links", "stories": []}, None)
    title = html.escape(data.get("title") or "Today's links")
    items = []
    for story in data.get("stories", []):
        url = story.get("url", "")
        if not url.startswith(("http://", "https://")):
            continue
        source = f'<span class="src">{html.escape(story.get("source", ""))}</span>' if story.get("source") else ""
        items.append(f'<li><a href="{html.escape(url, quote=True)}">{html.escape(story.get("title", url))}</a>{source}</li>')
    when = ""
    if saved_at:
        from app.config import current_datetime, format_time

        local = saved_at.astimezone(current_datetime().tzinfo)
        when = f'<p class="when">Printed {local.strftime("%b")} {local.day}, {format_time(local)}</p>'
    body = "<ol>" + "".join(items) + "</ol>" if items else "<p>No links yet. Print a digest first.</p>"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
body{{margin:0;font:17px/1.45 ui-monospace,"IBM Plex Mono",Menlo,monospace;background:#fafaf7;color:#111}}
main{{max-width:640px;margin:0 auto;padding:24px 18px 48px}}
h1{{font-size:22px;margin:0 0 4px;text-transform:uppercase;letter-spacing:.02em}}
.when{{margin:0 0 20px;color:#666;font-size:14px}}
ol{{padding-left:28px;margin:0}}
li{{margin:0 0 16px}}
a{{color:#111;font-weight:700;text-decoration-thickness:2px;text-underline-offset:3px}}
.src{{display:block;color:#666;font-size:14px}}
@media (prefers-color-scheme:dark){{body{{background:#161615;color:#eee}}a{{color:#eee}}.when,.src{{color:#aaa}}}}
</style></head><body><main><h1>{title}</h1>{when}{body}</main></body></html>"""
