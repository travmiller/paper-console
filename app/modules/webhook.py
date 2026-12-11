import requests
import base64
import hashlib
import json
import io
import logging
from datetime import timedelta
from typing import Optional
from PIL import Image
from app.drivers.printer_mock import PrinterDriver
from app.config import WebhookConfig
from app.module_registry import register_module
from app.receipt_notices import print_notice
from app.modules.print_image import _on_white
from app import last_good, preview
from urllib.parse import urlsplit

from app.receipt import print_caption, print_divider, print_headline, print_rows, print_top, space
from app.receipt_markdown import print_code

logger = logging.getLogger(__name__)

WEBHOOK_IMAGE_MAX_WIDTH_DOTS = 384
WEBHOOK_IMAGE_MAX_HEIGHT_DOTS = 4096
SAMPLE_IMAGE_WEBHOOK_URL = (
    "https://placehold.co/384x192/ffffff/000000.png?text=PC-1+Image+Webhook"
)


# Preset configurations for common webhooks
WEBHOOK_PRESETS = {
    "custom": {
        "label": "Custom",
        "url": "",
        "method": "GET",
        "headers": {},
        "body": "",
        "json_path": "",
        "auth_type": "none",
        "auth_username": "",
        "auth_password": ""
    },
    "dad_jokes": {
        "label": "Dad Jokes",
        "url": "https://icanhazdadjoke.com/",
        "method": "GET",
        "headers": {"Accept": "application/json"},
        "body": "",
        "json_path": "joke",
        "auth_type": "none",
        "auth_username": "",
        "auth_password": ""
    },
    "chuck_norris": {
        "label": "Chuck Norris Facts",
        "url": "https://api.chucknorris.io/jokes/random",
        "method": "GET",
        "headers": {},
        "body": "",
        "json_path": "value",
        "auth_type": "none",
        "auth_username": "",
        "auth_password": ""
    },
    "cat_facts": {
        "label": "Cat Facts",
        "url": "https://catfact.ninja/fact",
        "method": "GET",
        "headers": {},
        "body": "",
        "json_path": "fact",
        "auth_type": "none",
        "auth_username": "",
        "auth_password": ""
    },
    "sample_image": {
        "label": "Sample Image",
        "url": SAMPLE_IMAGE_WEBHOOK_URL,
        "method": "GET",
        "headers": {},
        "body": "",
        "json_path": "",
        "auth_type": "none",
        "auth_username": "",
        "auth_password": ""
    }
}


def _response_content_type(response) -> str:
    return (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()


def _response_is_image(response) -> bool:
    return _response_content_type(response).startswith("image/")


def _prepare_image_for_print(image: Image.Image) -> Image.Image:
    """Greyscale on white paper, shrunk to a generous receipt-safe box.

    Transparent areas become white: PNG transparency usually stores black pixels,
    which would otherwise print as a dark block.
    """
    image = _on_white(image)
    image.thumbnail(
        (WEBHOOK_IMAGE_MAX_WIDTH_DOTS, WEBHOOK_IMAGE_MAX_HEIGHT_DOTS),
        Image.Resampling.LANCZOS,
    )
    return image


def _print_image_response(response, printer: PrinterDriver) -> bool:
    try:
        with Image.open(io.BytesIO(response.content)) as image:
            image.load()
            printer.print_image(_prepare_image_for_print(image))
        return True
    except Exception as exc:
        logger.error("Failed to print webhook image response: %s", exc)
        print_notice(printer, "Couldn't open the picture it sent.", "Check the URL in Settings.", icon="image-broken")
        return False


MAX_SAVED_TEXT_CHARS = 200_000
REPLY_KEY_PREFIX = "webhook-"
REPLY_MAX_AGE = timedelta(days=30)  # a preview older than this asks for a new fetch


class SavedReply:
    """The parts of a webhook answer that printing reads, rebuilt from the last fetch.

    It answers like a ``requests`` response (``status_code``, ``headers``, ``content``,
    ``text``, ``json()``), so a preview prints it through the same code as a live fetch.
    """

    def __init__(self, content_type: str, content: bytes):
        self.status_code = 200
        self.headers = {"content-type": content_type}
        self.content = content
        self.text = content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


def _reply_key(action: WebhookConfig) -> str:
    """One saved answer per request: address, method, body, headers and sign-in.

    Change any of them (a new API key, another account) and the preview waits for a new
    fetch instead of showing an answer meant for a different request.
    """
    source = json.dumps(
        [
            (action.method or "GET").upper(),
            action.url or "",
            action.body or "",
            # Header names are case-insensitive: one entry per name, as requests sends it.
            sorted({str(k).lower(): str(v) for k, v in (action.headers or {}).items()}.items()),
            (action.auth_type or "none").lower(),
            action.auth_username or "",
            action.auth_password or "",
        ]
    )
    return REPLY_KEY_PREFIX + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]


def remember_reply(action: WebhookConfig, response) -> None:
    """Keep a good answer so the settings preview can draw it without going online.

    A picture is kept already shrunk to the paper, so a big camera frame stays small.
    """
    try:
        if _response_is_image(response):
            with Image.open(io.BytesIO(response.content)) as image:
                image.load()
                small = _prepare_image_for_print(image)
            out = io.BytesIO()
            small.save(out, format="PNG", optimize=True)
            content_type, content = "image/png", out.getvalue()
        else:
            if len(response.text) > MAX_SAVED_TEXT_CHARS:
                return  # cut short, JSON wouldn't parse: the preview asks for a fetch instead
            content_type = _response_content_type(response) or "text/plain"
            content = response.text.encode("utf-8")
    except Exception:
        logger.warning("Could not keep the webhook answer for previews", exc_info=True)
        return
    last_good.save(
        _reply_key(action),
        {"content_type": content_type, "content": base64.b64encode(content).decode("ascii")},
    )
    if not preview.is_active():
        last_good.prune(REPLY_KEY_PREFIX, REPLY_MAX_AGE)  # answers for old addresses or keys


def forget_reply(config: dict, keep_for=()) -> None:
    """Delete the saved answer for a webhook module's request (when the module goes),
    unless one of the ``keep_for`` configs sends the same request and still needs it."""
    try:
        key = _reply_key(WebhookConfig(**(config or {})))
        for other in keep_for:
            try:
                if _reply_key(WebhookConfig(**(other or {}))) == key:
                    return
            except Exception:
                continue
        last_good.forget(key)
    except Exception:
        logger.warning("Could not delete a saved webhook answer", exc_info=True)


def _saved_reply(action: WebhookConfig) -> Optional[SavedReply]:
    saved = last_good.load(_reply_key(action), max_age=REPLY_MAX_AGE)
    if not saved or not isinstance(saved[0], dict):
        return None
    try:
        return SavedReply(saved[0]["content_type"], base64.b64decode(saved[0]["content"]))
    except Exception:
        return None


def _fetch_reply(action: WebhookConfig, printer: PrinterDriver, name: str):
    """The answer to print, or None after printing why there isn't one.

    A settings preview can't go online, so it uses the last answer PC-1 fetched.
    """
    if preview.is_active():
        reply = _saved_reply(action)
        if reply is None:
            print_notice(
                printer,
                "Nothing fetched yet.",
                "Tap Try it to fetch an answer for this preview.",
                icon="webhooks-logo",
            )
        return reply

    try:
        response = request_webhook_response(action)
    except Exception:
        print_notice(printer, f"Can't reach {name}.", "Check the URL in Settings, or PC-1's Wi-Fi.", icon="link-break")
        return None

    if response.status_code >= 400:
        print_notice(
            printer,
            f"Can't reach {name}.",
            f"It answered {response.status_code}. Check the URL in Settings, or try again in a minute.",
            icon="link-break",
        )
        return None

    remember_reply(action, response)
    return response


def _webhook_auth(action: WebhookConfig):
    auth_type = (action.auth_type or "none").strip().lower()
    username = action.auth_username or ""
    password = action.auth_password or ""

    if auth_type == "basic":
        return requests.auth.HTTPBasicAuth(username, password)
    if auth_type == "digest":
        return requests.auth.HTTPDigestAuth(username, password)
    return None


def request_webhook_response(action: WebhookConfig):
    headers = action.headers or {}
    auth = _webhook_auth(action)

    if action.method.upper() == "POST":
        json_body = None
        if action.body:
            try:
                json_body = json.loads(action.body)
            except json.JSONDecodeError:
                json_body = {}

        return requests.post(
            action.url, json=json_body, headers=headers, auth=auth, timeout=10
        )

    return requests.get(action.url, headers=headers, auth=auth, timeout=10)


HEADLINE_KEYS = ("message", "title", "headline", "text", "summary")
MAX_ROWS = 20
MAX_CODE_LINES = 40  # raw JSON printed as code stops here


def _label(key: str) -> str:
    """``pickup_time`` or ``pickupTime`` as "Pickup time"."""
    words = []
    for part in str(key).replace("-", "_").replace(".", " ").split("_"):
        word = ""
        for char in part:
            if char.isupper() and word and not word[-1].isupper():
                words.append(word)
                word = ""
            word += char
        if word:
            words.append(word)
    text = " ".join(w.strip() for w in words if w.strip()).lower()
    return text[:1].upper() + text[1:]


def _value_text(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if value is None:
        return "None"
    if isinstance(value, list):
        if all(not isinstance(v, (dict, list)) for v in value):
            return ", ".join(_value_text(v) for v in value)
        return f"{len(value)} items"
    if isinstance(value, dict):
        return f"{len(value)} fields"
    return str(value)


def _flat_rows(data: dict, prefix: str = ""):
    """Scalar fields as (label, value) rows; one level of nested objects is spelled out."""
    rows = []
    for key, value in data.items():
        label = f"{prefix} {_label(key).lower()}" if prefix else _label(key)
        if isinstance(value, dict) and value and not prefix:
            rows += _flat_rows(value, label)
        else:
            rows.append((label, _value_text(value)))
    return rows


def _print_object(printer: PrinterDriver, data: dict) -> None:
    """A JSON object reply: its message as a headline, the other fields as rows."""
    data = dict(data)
    for key in HEADLINE_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip() and len(value) <= 200:
            print_headline(printer, value.strip(), size=22, space_after=6)
            del data[key]
            break
    rows = _flat_rows(data)
    print_rows(printer, rows[:MAX_ROWS])
    if len(rows) > MAX_ROWS:
        print_caption(printer, f"+{len(rows) - MAX_ROWS} more fields")


def _print_reply(printer: PrinterDriver, data) -> None:
    if isinstance(data, dict):
        _print_object(printer, data)
    elif isinstance(data, list) and all(not isinstance(v, (dict, list)) for v in data):
        for value in data:
            printer.print_body(_value_text(value))
    elif isinstance(data, list) and data and all(isinstance(v, dict) for v in data):
        for index, item in enumerate(data[:5]):
            if index:
                print_divider(printer)
            _print_object(printer, item)
        if len(data) > 5:
            print_caption(printer, f"+{len(data) - 5} more")
    else:
        # Nested data prints as it came, in a code box, so its quotes and indents stay put.
        print_code(printer, json.dumps(data, indent=2, ensure_ascii=False), max_lines=MAX_CODE_LINES)


def _json_path_value(data, path: str):
    value = data
    for key in path.split("."):
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and key.isdigit() and int(key) < len(value):
            value = value[int(key)]
        else:
            return None
    return value


def _source_line(action: WebhookConfig) -> str:
    host = urlsplit(action.url or "").hostname or ""
    return " \u00b7 ".join(x for x in (host, (action.method or "GET").upper()) if x)


@register_module(
    type_id="webhook",
    label="Webhook",
    description="Fetches a web address or API and prints the answer",
    icon="webhooks-logo",
    offline=False,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "Fetches a web address or API and prints the answer.",
        "properties": {
             "preset": {
                 "type": "string",
                 "title": "Start from",
                 "description": "Fills in the fields below. Change anything after.",
                 "enum": ["custom", "dad_jokes", "chuck_norris", "cat_facts", "sample_image"],
                 "default": "custom"
             },
             "url": {"type": "string", "title": "URL"},
             "method": {"type": "string", "title": "Method", "enum": ["GET", "POST"], "default": "GET"},
             "body": {"type": "string", "title": "Body (JSON)"},
             "json_path": {
                 "type": "string",
                 "title": "Value to print",
                 "description": "For JSON answers, the path to one value, such as data.message. Blank prints the whole answer.",
             },
             "headers": {
                 "type": "object",
                 "title": "Headers",
                 "description": "Extra HTTP headers to send, such as an API key.",
                 "default": {}
             },
             "auth_type": {
                 "type": "string",
                 "title": "Sign-in",
                 "enum": ["none", "basic", "digest"],
                 "enumNames": ["None", "Basic", "Digest"],
                 "default": "none"
             },
             "auth_username": {"type": "string", "title": "Username"},
             "auth_password": {"type": "string", "title": "Password"},
             "test_button": {"type": "null", "title": ""}
        },
        "required": ["url"]
    },
    ui_schema={
        "preset": {"ui:widget": "preset-select", "ui:options": {"presets": WEBHOOK_PRESETS}},
        "url": {"ui:section": "Request", "ui:placeholder": "https://example.com/api"},
        "body": {
            "ui:widget": "textarea",
            "ui:placeholder": "{\"message\":\"hello\"}",
            "ui:showWhen": {"field": "method", "value": "POST"}
        },
        "json_path": {"ui:optional": True, "ui:placeholder": "data.message"},
        "headers": {"ui:more": True, "ui:widget": "key-value-list", "ui:addLabel": "Add a header"},
        "auth_type": {
            "ui:more": True,
            "ui:enumHelp": {
                "none": "",
                "basic": "A username and password, sent with each request.",
                "digest": "A username and password, for servers that ask for digest sign-in.",
            },
        },
        "auth_username": {
            "ui:more": True,
            "ui:placeholder": "admin",
            "ui:showWhen": {"field": "auth_type", "values": ["basic", "digest"]}
        },
        "auth_password": {
            "ui:more": True,
            "ui:widget": "password",
            "ui:showWhen": {"field": "auth_type", "values": ["basic", "digest"]}
        },
        "test_button": {"ui:widget": "webhook-test"}
    },
)
def run_webhook(action: WebhookConfig, printer: PrinterDriver, module_name: str = None):
    """Fetch the address and print the answer.

    A JSON object prints its message as a headline and its fields as rows. With a JSON
    path, just that value prints. Text prints as it is; a picture prints full width.
    """
    header_label = module_name or "WEBHOOK"
    name = module_name or "the webhook"
    print_top(printer, header_label, icon="webhooks-logo")

    response = _fetch_reply(action, printer, name)
    if response is None:
        return

    if _response_is_image(response):
        _print_image_response(response, printer)
        return

    try:
        data = response.json()
    except Exception:
        data = None

    if action.json_path:
        value = _json_path_value(data, action.json_path) if data is not None else None
        if value is None or value == {}:
            print_notice(
                printer,
                f"Couldn't find {action.json_path} in the answer.",
                "Check the JSON path in Settings.",
                icon="magnifying-glass",
            )
            return
        if isinstance(value, (dict, list)):
            _print_reply(printer, value)
        else:
            printer.print_body(str(value))
    elif data is not None:
        _print_reply(printer, data)
    elif response.text.strip():
        printer.print_body(response.text.strip())
    else:
        printer.print_body("It answered with nothing to print.")

    space(printer, 6)
    print_caption(printer, _source_line(action))
