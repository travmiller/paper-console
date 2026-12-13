import base64
import binascii
import io
import ipaddress
import json
import logging
import socket
from typing import Any, Callable, Dict, Optional
from urllib.parse import urljoin, urlsplit

import requests
from PIL import Image

from app import receipt_markdown
from app.config import PrintWebhookConfig
from app.drivers.printer_mock import PrinterDriver
from app.module_registry import register_module
from app import receipt
from app.receipt import print_top
from app.receipt_notices import print_notice

logger = logging.getLogger(__name__)

INCOMING_WEBHOOK_MAX_WIDTH_DOTS = 384
INCOMING_WEBHOOK_DEFAULT_MAX_HEIGHT_DOTS = 4096
INCOMING_WEBHOOK_JSON_MEDIA_TYPE = "application/vnd.pc1.print+json"
# Matches nginx's client_max_body_size 3M on devices (scripts/setup_pi.sh),
# which rejects larger requests before they reach the app.
INCOMING_WEBHOOK_MAX_REQUEST_BYTES = 3 * 1024 * 1024
INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
INCOMING_WEBHOOK_EMBEDDED_IMAGE_MAX_PIXELS = 16 * 1024 * 1024
INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_REDIRECTS = 3
MARKDOWN_MEDIA_TYPES = ("text/markdown", "text/x-markdown")


def normalize_content_type(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _format_size_limit_mb(max_bytes: int) -> str:
    return f"{max_bytes / (1024 * 1024):g} MB"


def _host_is_private_or_local(host: str) -> bool:
    lowered = (host or "").strip().lower()
    if not lowered:
        return False
    if lowered in {"localhost", "pc-1.local"}:
        return True

    try:
        addr = ipaddress.ip_address(lowered)
    except ValueError:
        return False

    return any(
        (
            addr.is_loopback,
            addr.is_private,
            addr.is_link_local,
            addr.is_multicast,
            addr.is_reserved,
            addr.is_unspecified,
        )
    )


def validate_remote_image_url(url: str) -> str:
    candidate = str(url or "").strip()
    parsed = urlsplit(candidate)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("image_url must use http:// or https://")
    if not parsed.hostname:
        raise ValueError("image_url item requires a valid URL")
    if _host_is_private_or_local(parsed.hostname):
        raise ValueError("image_url must target a public host")

    try:
        resolved = socket.getaddrinfo(
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ValueError("image_url host could not be resolved") from exc

    addresses = {entry[4][0] for entry in resolved if entry[4]}
    if not addresses:
        raise ValueError("image_url host could not be resolved")

    if any(_host_is_private_or_local(address) for address in addresses):
        raise ValueError("image_url must target a public host")

    return candidate


def endpoint_for_module(module_id: str, config: Dict[str, Any]) -> str:
    endpoint_path = (config.get("endpoint_path") or module_id).strip().strip("/")
    return f"/hook/{endpoint_path}"


def prepare_image_for_print(
    image: Image.Image,
    *,
    max_width: int = INCOMING_WEBHOOK_MAX_WIDTH_DOTS,
    max_height: int = INCOMING_WEBHOOK_DEFAULT_MAX_HEIGHT_DOTS,
) -> Image.Image:
    prepared = image.copy()
    if prepared.mode == "P" and "transparency" in prepared.info:
        prepared = prepared.convert("RGBA")
    if prepared.mode in ("RGBA", "LA", "PA"):
        # Transparent pixels usually store black; lay the image on white
        # paper so a transparent background doesn't print as a black block.
        background = Image.new("RGBA", prepared.size, (255, 255, 255, 255))
        background.alpha_composite(prepared.convert("RGBA"))
        prepared = background.convert("RGB")
    prepared.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    return prepared


def load_embedded_image_data_uri(
    data_uri: str,
    *,
    max_height: int = INCOMING_WEBHOOK_DEFAULT_MAX_HEIGHT_DOTS,
) -> Image.Image:
    header, separator, encoded = str(data_uri or "").partition(",")
    image_types = {
        "data:image/jpeg;base64": "image/jpeg",
        "data:image/png;base64": "image/png",
    }
    content_type = image_types.get(header.lower())
    if not separator or not content_type:
        raise ValueError("Only embedded PNG and JPEG data images are supported.")

    max_bytes = INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES
    max_encoded_length = ((max_bytes + 2) // 3) * 4
    if len(encoded) > max_encoded_length:
        raise ValueError(
            f"Embedded image is too large. Max {_format_size_limit_mb(max_bytes)}."
        )
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Embedded image data is not valid base64.") from exc
    return load_image_bytes_for_print(
        image_bytes,
        content_type,
        max_height=max_height,
    )


def load_image_bytes_for_print(
    image_bytes: bytes,
    content_type: str,
    *,
    max_height: int = INCOMING_WEBHOOK_DEFAULT_MAX_HEIGHT_DOTS,
) -> Image.Image:
    image_types = {
        "image/jpeg": "JPEG",
        "image/png": "PNG",
    }
    image_format = image_types.get(normalize_content_type(content_type))
    if not image_format:
        raise ValueError("Only PNG and JPEG images are supported.")

    max_bytes = INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES
    if len(image_bytes) > max_bytes:
        raise ValueError(
            f"Image is too large. Max {_format_size_limit_mb(max_bytes)}."
        )

    _validate_raster_image_bytes(image_bytes)
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            if image.format != image_format:
                raise ValueError("Image format does not match its content type.")
            if image.width * image.height > INCOMING_WEBHOOK_EMBEDDED_IMAGE_MAX_PIXELS:
                raise ValueError("Image dimensions are too large to print.")
            image.load()
            return prepare_image_for_print(image, max_height=max_height)
    except OSError as exc:
        raise ValueError("Image could not be decoded.") from exc


def _validate_raster_image_bytes(image_bytes: bytes) -> None:
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image.verify()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            "Unsupported or invalid image. Send a raster image such as PNG or JPEG."
        ) from exc


def _decode_image_data(item: Dict[str, Any]) -> bytes:
    raw_data = item.get("data") or item.get("image_data") or ""
    if not isinstance(raw_data, str) or not raw_data.strip():
        raise ValueError("image_data item requires non-empty 'data'")

    raw_data = raw_data.strip()
    if "," in raw_data and raw_data.lower().startswith("data:"):
        raw_data = raw_data.split(",", 1)[1]

    try:
        return base64.b64decode(raw_data, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("image_data item is not valid base64") from exc


def _read_limited_response_bytes(response, *, max_bytes: int) -> bytes:
    error_message = f"Remote image is too large. Max {_format_size_limit_mb(max_bytes)}."
    content_length = (response.headers.get("content-length") or "").strip()
    if content_length:
        try:
            if int(content_length) > max_bytes:
                raise ValueError(error_message)
        except ValueError as exc:
            if str(exc) == error_message:
                raise

    if hasattr(response, "iter_content"):
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(error_message)
            chunks.append(chunk)
        return b"".join(chunks)

    body = response.content or b""
    if len(body) > max_bytes:
        raise ValueError(error_message)
    return body


def fetch_remote_image_bytes(
    url: str,
    *,
    max_bytes: Optional[int] = None,
) -> bytes:
    if max_bytes is None:
        max_bytes = INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_BYTES

    current_url = validate_remote_image_url(url)
    redirects_followed = 0

    while True:
        response = requests.get(
            current_url,
            timeout=10,
            stream=True,
            allow_redirects=False,
        )
        try:
            if response.status_code in {301, 302, 303, 307, 308}:
                location = (response.headers.get("location") or "").strip()
                if not location:
                    response.raise_for_status()
                if redirects_followed >= INCOMING_WEBHOOK_REMOTE_IMAGE_MAX_REDIRECTS:
                    raise ValueError("Remote image redirected too many times")
                current_url = validate_remote_image_url(urljoin(current_url, location))
                redirects_followed += 1
                continue

            response.raise_for_status()
            image_bytes = _read_limited_response_bytes(response, max_bytes=max_bytes)
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

        _validate_raster_image_bytes(image_bytes)
        return image_bytes


def parse_request_payload(
    *,
    content_type: str,
    body: bytes,
    config: PrintWebhookConfig,
    module_name: str,
) -> Dict[str, Any]:
    normalized_type = normalize_content_type(content_type)

    if normalized_type == "text/plain":
        if not config.accept_text:
            raise ValueError("text/plain is disabled for this module")
        return {
            "job_type": "text",
            "title": module_name or "WEBHOOK",
            "text": body.decode("utf-8", errors="replace"),
        }

    if normalized_type in MARKDOWN_MEDIA_TYPES:
        if not config.accept_text:
            raise ValueError("text is disabled for this module")
        text = body.decode("utf-8", errors="replace")
        # A leading "# Heading" becomes the receipt's title box.
        title, text = receipt_markdown.split_title(text)
        return {
            "job_type": "markdown",
            "title": title or module_name or "WEBHOOK",
            "text": text,
        }

    if normalized_type.startswith("image/"):
        if not config.accept_images:
            raise ValueError("image uploads are disabled for this module")
        if normalized_type == "image/svg+xml":
            raise ValueError("SVG is not supported. Send a raster image such as PNG or JPEG.")
        _validate_raster_image_bytes(body)
        return {
            "job_type": "image",
            "title": module_name or "WEBHOOK",
            "image_bytes": body,
        }

    if normalized_type in ("application/json", INCOMING_WEBHOOK_JSON_MEDIA_TYPE):
        if not config.accept_json:
            raise ValueError("JSON payloads are disabled for this module")
        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError("Malformed JSON body") from exc

        if not isinstance(payload, dict):
            raise ValueError("JSON payload must be an object")

        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ValueError("JSON payload must include a non-empty 'items' array")

        normalized_items = []
        for raw_item in items:
            if not isinstance(raw_item, dict):
                raise ValueError("Each print item must be an object")

            item_type = (raw_item.get("type") or "").strip().lower()
            if item_type == "text":
                text = raw_item.get("text")
                if not isinstance(text, str) or not text:
                    raise ValueError("text item requires non-empty 'text'")
                normalized_items.append({"type": "text", "text": text})
                continue

            if item_type == "markdown":
                text = raw_item.get("text")
                if not isinstance(text, str) or not text:
                    raise ValueError("markdown item requires non-empty 'text'")
                normalized_items.append({"type": "markdown", "text": text})
                continue

            if item_type == "image_url":
                url = raw_item.get("url")
                if not isinstance(url, str) or not url:
                    raise ValueError("image_url item requires non-empty 'url'")
                normalized_items.append(
                    {"type": "image_url", "url": validate_remote_image_url(url)}
                )
                continue

            if item_type == "image_data":
                normalized_items.append(
                    {"type": "image_data", "image_bytes": _decode_image_data(raw_item)}
                )
                continue

            raise ValueError(f"Unsupported print item type: {item_type or 'unknown'}")

        if "title" in payload and payload.get("title") is None:
            parsed_title: Any = None
        else:
            parsed_title = str(payload.get("title") or module_name or "WEBHOOK")

        return {
            "job_type": "json",
            "title": parsed_title,
            "subtitle": str(payload.get("subtitle") or "").strip(),
            "items": normalized_items,
        }

    raise ValueError(f"Unsupported content type: {normalized_type or 'unknown'}")


def _print_image_bytes(
    printer: PrinterDriver,
    image_bytes: bytes,
    *,
    max_height: int,
) -> None:
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            printer.print_image(
                prepare_image_for_print(image, max_height=max(1, int(max_height)))
            )
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to print print webhook image: %s", exc)
        print_notice(printer, "Couldn't open the picture.", "Send a PNG or JPEG.", icon="image-broken")


def _print_markdown(
    printer: PrinterDriver,
    text: str,
    config: PrintWebhookConfig,
    image_loader: Optional[Callable[[str], object]] = None,
) -> None:
    if image_loader is None:
        def load_remote_image(url: str):
            image_bytes = fetch_remote_image_bytes(validate_remote_image_url(url))
            with Image.open(io.BytesIO(image_bytes)) as image:
                return prepare_image_for_print(
                    image,
                    max_height=config.max_image_height_dots,
                )

        image_loader = load_remote_image

    receipt_markdown.print_markdown(
        printer,
        text,
        load_image=image_loader if config.accept_images else None,
    )


def print_parsed_job(
    printer: PrinterDriver,
    job: Dict[str, Any],
    config: PrintWebhookConfig,
    module_name: str,
    *,
    markdown_image_loader: Optional[Callable[[str], object]] = None,
) -> None:
    """Print a job: the module's top, the job's own title as a headline, the content,
    then any sender details. A JSON job with ``"title": null`` prints the content alone."""
    show_top = not ("title" in job and job.get("title") is None)
    if show_top:
        name = (module_name or "WEBHOOK").strip()
        receipt.print_top(printer, name, icon="plugs-connected")
        title = (job.get("title") or "").strip()
        if title and title.casefold() != name.casefold():
            receipt.print_headline(printer, title, space_after=4)
        subtitle = (job.get("subtitle") or "").strip()
        if subtitle:
            receipt.print_caption(printer, subtitle)
            receipt.space(printer, 6)

    _print_job_content(
        printer,
        job,
        config,
        markdown_image_loader=markdown_image_loader,
    )

    details = [line for line in job.get("metadata_lines") or [] if line]
    if show_top and details:
        receipt.print_divider(printer)
        for line in details:
            receipt.print_caption(printer, line)


def _print_job_content(
    printer: PrinterDriver,
    job: Dict[str, Any],
    config: PrintWebhookConfig,
    *,
    markdown_image_loader: Optional[Callable[[str], object]] = None,
) -> None:
    if job["job_type"] == "text":
        printer.print_body(job.get("text") or "")
        return

    if job["job_type"] == "markdown":
        _print_markdown(
            printer,
            job.get("text") or "",
            config,
            image_loader=markdown_image_loader,
        )
        return

    if job["job_type"] == "image":
        _print_image_bytes(
            printer,
            job.get("image_bytes") or b"",
            max_height=config.max_image_height_dots,
        )
        return

    if job["job_type"] != "json":
        print_notice(printer, "Couldn't print this job.", "Send text, markdown, an image or JSON items.")
        return

    for index, item in enumerate(job.get("items") or []):
        if index:
            receipt.space(printer, 8)
        item_type = item.get("type")
        if item_type == "text":
            printer.print_body(item.get("text") or "")
        elif item_type == "markdown":
            _print_markdown(
                printer,
                item.get("text") or "",
                config,
                image_loader=markdown_image_loader,
            )
        elif item_type == "image_url":
            try:
                _print_image_bytes(
                    printer,
                    fetch_remote_image_bytes(item["url"]),
                    max_height=config.max_image_height_dots,
                )
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed to fetch print webhook image_url: %s", exc)
                print_notice(printer, "Couldn't fetch a picture.", "Check that its link opens in a browser.", icon="image-broken")
        elif item_type == "image_data":
            _print_image_bytes(
                printer,
                item.get("image_bytes") or b"",
                max_height=config.max_image_height_dots,
            )
        else:
            print_notice(printer, f"Can't print a {item_type!r} item.", "Use text, markdown, image_url or image_data.")

    if not job.get("items"):
        printer.print_body("No content.")


@register_module(
    type_id="print_webhook",
    label="Print Endpoint",
    description="Lets apps and automations send things to print",
    icon="plugs-connected",
    offline=False,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "Lets apps, scripts and AI agents send things to print.",
        "properties": {
            "address": {"type": "null", "title": "Address"},
            "endpoint_path": {
                "type": "string",
                "title": "Address ending",
                "description": "Letters, numbers and hyphens. Blank makes one from the module's name.",
            },
            "token": {
                "type": "string",
                "title": "Token",
                "description": "Senders include it as a Bearer token. Leave blank to accept anyone on your Wi-Fi.",
            },
            "accept_text": {
                "type": "boolean",
                "title": "Plain text and Markdown",
                "default": True,
            },
            "accept_images": {
                "type": "boolean",
                "title": "Pictures",
                "description": "PNG or JPEG",
                "default": True,
            },
            "accept_json": {
                "type": "boolean",
                "title": "JSON print jobs",
                "description": "A title, then text and pictures",
                "default": True,
            },
            "print_when_channel_active": {
                "type": "boolean",
                "title": "Only when the dial is on this channel",
                "description": "Off: it prints whatever channel is showing.",
                "default": True,
            },
            "print_sender_ip": {
                "type": "boolean",
                "title": "Sender's IP address",
                "default": False,
            },
            "print_content_type": {
                "type": "boolean",
                "title": "Content type",
                "default": False,
            },
            "print_user_agent": {
                "type": "boolean",
                "title": "User agent",
                "default": False,
            },
            "max_image_height_dots": {
                "type": "integer",
                "title": "Tallest image",
                "description": "Taller pictures shrink to fit.",
                "default": INCOMING_WEBHOOK_DEFAULT_MAX_HEIGHT_DOTS,
                "minimum": 64,
                "maximum": 8192,
            },
            "delivery_help": {"type": "null", "title": "How to send something"},
        },
    },
    ui_schema={
        "address": {"ui:widget": "endpoint-address"},
        "endpoint_path": {"ui:placeholder": "front-door"},
        "token": {
            "ui:widget": "password",
            "ui:optional": True,
            "ui:options": {"copy": True, "regenerate": True},
        },
        "accept_text": {"ui:section": "What prints", "ui:checklist": True},
        "accept_images": {"ui:checklist": True},
        "accept_json": {"ui:checklist": True},
        "print_sender_ip": {
            "ui:more": True,
            "ui:checklist": "Footer details",
            "ui:checklistHelp": "Details about each request, printed at the bottom of its receipt.",
        },
        "print_content_type": {"ui:more": True, "ui:checklist": "Footer details"},
        "print_user_agent": {"ui:more": True, "ui:checklist": "Footer details"},
        "max_image_height_dots": {"ui:more": True, "ui:unit": "dots"},
        "delivery_help": {
            "ui:widget": "print-webhook-help",
            "ui:options": {"openUntilSaved": True},
        },
    },
)
def format_print_webhook_receipt(
    printer: PrinterDriver,
    config: Optional[Dict[str, Any]] = None,
    module_name: str = None,
    module_id: str = None,
) -> None:
    config = config or {}
    module_name = module_name or "PRINT WEBHOOK"

    print_top(printer, module_name, icon="plugs-connected")
    receipt.print_headline(printer, "Ready for things to print.", size=20, space_after=6)
    receipt.print_rows(printer, [
        ("Address", endpoint_for_module(module_id or "MODULE_ID", config)),
        ("Token", str(config.get("token") or "").strip() or "Off"),
    ])
    receipt.print_footer(printer, "Send text, markdown or a picture to the address. Settings shows examples.")
