"""The plain-text printing guide that PC-1 serves at /agents.txt.

It tells an AI agent (or a person writing a script) where this device's
Print Endpoints are and how to write for 58 mm paper. It is generated
from the live settings, so it always lists the real endpoints. It never
includes a token: it only says which endpoints need one.
"""

from __future__ import annotations

from typing import Mapping, Optional

from app.config import ChannelConfig, ModuleInstance, PrintWebhookConfig
from app.modules import print_webhook

# Fallback when the printer driver has no font metrics (mock printer).
DEFAULT_BODY_COLUMNS = 44
# Ask before printing more than this much paper in one receipt.
LONG_RECEIPT_CM = 30
MAX_REQUEST_MB = print_webhook.INCOMING_WEBHOOK_MAX_REQUEST_BYTES // (1024 * 1024)


_SAMPLE = "The quick brown fox jumps over the lazy dog, then naps in the sun."


def body_columns(printer) -> int:
    """Characters per line of body text, measured from the driver's font.

    The font is proportional, so this uses the average width of an English sentence."""
    try:
        font = printer._get_font("regular")
        width = printer.PRINTER_WIDTH_DOTS - 4
        return max(10, int(width // (font.getlength(_SAMPLE) / len(_SAMPLE))))
    except Exception:  # noqa: BLE001
        return DEFAULT_BODY_COLUMNS


def _channels_for_module(channels: Mapping[int, ChannelConfig], module_id: str) -> list[int]:
    return sorted(
        position
        for position, channel in channels.items()
        if any(assignment.module_id == module_id for assignment in channel.modules)
    )


def build_agent_guide(
    *,
    base_url: str,
    modules: Mapping[str, ModuleInstance],
    channels: Mapping[int, ChannelConfig],
    dial_position: Optional[int],
    printer,
) -> str:
    base_url = base_url.rstrip("/")
    columns = body_columns(printer)

    endpoints = []
    for module in modules.values():
        if module.type != "print_webhook":
            continue
        config = PrintWebhookConfig(**(module.config or {}))
        url = f"{base_url}{print_webhook.endpoint_for_module(module.id, module.config or {})}"
        notes = []
        if config.print_when_channel_active:
            positions = _channels_for_module(channels, module.id)
            if positions:
                on = " or ".join(str(p) for p in positions)
                ready = dial_position in positions
                notes.append(f"prints only when the dial is on channel {on} (now {'yes' if ready else 'no'})")
            else:
                notes.append("not on any channel, so it can't print until it is assigned to one")
        else:
            notes.append("prints on any channel")
        notes.append("needs a bearer token (ask the owner)" if config.token else "no token")
        accepts = [
            kind
            for kind, enabled in (
                ("markdown and plain text", config.accept_text),
                ("images", config.accept_images),
                ("JSON", config.accept_json),
            )
            if enabled
        ]
        notes.append("accepts " + ", ".join(accepts) if accepts else "accepts nothing (all types disabled)")
        endpoints.append(f"- {module.name or 'Print Endpoint'}: POST {url}\n    " + "; ".join(notes))

    if endpoints:
        endpoint_text = "\n".join(endpoints)
        example_url = next(
            (
                f"{base_url}{print_webhook.endpoint_for_module(m.id, m.config or {})}"
                for m in modules.values()
                if m.type == "print_webhook"
            ),
        )
    else:
        endpoint_text = (
            "- None yet. The owner can add a \"Print Endpoint\" module in the\n"
            f"  settings at {base_url}/ (Modules > Add > Print Endpoint)."
        )
        example_url = f"{base_url}/hook/<endpoint>"

    return f"""# Paper Console PC-1: printing guide for agents

This device is a small thermal receipt printer on the local network.
Print on it by POSTing to a Print Endpoint. Paper is a physical, limited
resource on someone's desk: print only when asked or clearly useful.

## Print Endpoints on this device

{endpoint_text}

## Print markdown and wait for the result

    curl -X POST '{example_url}?wait=true' \\
      -H 'Content-Type: text/markdown' \\
      --data-binary @note.md

Add -H 'Authorization: Bearer <token>' when the endpoint needs a token.

With ?wait=true the reply comes when the receipt is done:
- 200 {{"status": "printed", "rows": 640, "length_mm": 80}}
- 409 cancelled (someone held the button), 503 out of paper,
  423 busy with another receipt (try again shortly), 500 printer error.
- 202 {{"status": "printing"}} if it is still printing after 50 s.
Without ?wait the reply is 202 as soon as the job is accepted.

Check first if you like: GET {base_url}/api/printer/status
  -> {{"ready": true, "reason": "idle"}}; reason is idle, printing,
     paper_out, hold or unavailable.

## Writing for paper

- Paper is 58 mm wide: about {columns} characters per line of body text.
- A leading "# Heading" becomes the receipt's title box.
- Supported markdown: ## and ### headings, paragraphs, - bullets,
  1. numbered lists, - [ ] checkboxes (printed as real tick boxes),
  > quotes, --- rules, ``` code blocks, ![alt](https://...) images.
- Tables print as one line per row; inline bold and italics print plain.
- Links print as text, with QR codes for up to 3 links at the end.
- No emoji or non-Latin characters: they are dropped.
- Keep it short: one topic per receipt. Ask before printing more than
  about {LONG_RECEIPT_CM} cm (a long list, a whole article).

## Other content types

- text/plain: printed as-is.
- image/png or image/jpeg: dithered to black and white, 384 dots wide.
- application/json: {{"title": "...", "subtitle": "...", "items": [
    {{"type": "markdown", "text": "..."}}, {{"type": "text", "text": "..."}},
    {{"type": "image_url", "url": "https://..."}}]}}
- Keep each request under {MAX_REQUEST_MB} MB.
"""
