import base64
import json
import io

from PIL import Image
import requests

import app.main as main_module
from app.config import WebhookConfig
from app.modules import webhook


def _png_bytes(width: int = 16, height: int = 8) -> bytes:
    image = Image.new("RGB", (width, height), "black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class _ImageResponse:
    status_code = 200
    headers = {"content-type": "image/png"}
    text = "<binary image>"

    def __init__(self, payload: bytes):
        self.content = payload

    def json(self):
        raise ValueError("image response is not JSON")


class _RecordingPrinter:
    def __init__(self):
        self.images = []
        self.body = []

    def print_header(self, *args, **kwargs):  # noqa: ARG002
        return None

    def print_caption(self, *args, **kwargs):  # noqa: ARG002
        return None

    def print_line(self):
        return None

    def print_block(self, render, space_after=0, text=""):  # noqa: ARG002
        return None

    def print_body(self, text):
        self.body.append(text)

    def print_image(self, image):
        self.images.append(image.copy())


def test_webhook_prints_image_responses(monkeypatch):
    payload = _png_bytes()
    printer = _RecordingPrinter()

    monkeypatch.setattr(
        webhook.requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(  # noqa: ARG005
            payload
        ),
    )

    webhook.run_webhook(
        WebhookConfig(url="https://example.test/image.png"),
        printer,
        module_name="Image Hook",
    )

    assert len(printer.images) == 1
    assert printer.images[0].size == (16, 8)
    assert printer.body == []


def test_webhook_image_response_has_generous_height_cap(monkeypatch):
    monkeypatch.setattr(webhook, "WEBHOOK_IMAGE_MAX_HEIGHT_DOTS", 64)

    payload = _png_bytes(width=100, height=128)
    printer = _RecordingPrinter()

    monkeypatch.setattr(
        webhook.requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(  # noqa: ARG005
            payload
        ),
    )

    webhook.run_webhook(
        WebhookConfig(url="https://example.test/very-tall-image.png"),
        printer,
        module_name="Image Hook",
    )

    assert len(printer.images) == 1
    assert printer.images[0].height <= webhook.WEBHOOK_IMAGE_MAX_HEIGHT_DOTS
    assert printer.images[0].size == (50, 64)
    assert printer.body == []


def test_webhook_preview_reports_image_response(monkeypatch):
    payload = _png_bytes(width=12, height=6)

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(  # noqa: ARG005
            payload
        ),
    )

    result = main_module._preview_webhook_sync(
        {"url": "https://example.test/image.png"}
    )

    assert result["success"] is True
    assert result["content_type"] == "image"
    assert result["content"] == "Image response: image/png (12x6)"
    assert result["preview_data_url"].startswith("data:image/png;base64,")


def test_webhook_preview_caps_image_data_url(monkeypatch):
    monkeypatch.setattr(webhook, "WEBHOOK_IMAGE_MAX_HEIGHT_DOTS", 64)

    payload = _png_bytes(width=100, height=128)

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(  # noqa: ARG005
            payload
        ),
    )

    result = main_module._preview_webhook_sync(
        {"url": "https://example.test/very-tall-image.png"}
    )

    prefix = "data:image/png;base64,"
    assert result["success"] is True
    assert result["preview_data_url"].startswith(prefix)

    preview_bytes = base64.b64decode(result["preview_data_url"][len(prefix):])
    with Image.open(io.BytesIO(preview_bytes)) as preview:
        assert preview.height <= webhook.WEBHOOK_IMAGE_MAX_HEIGHT_DOTS
        assert preview.size == (50, 64)


def test_webhook_presets_include_sample_image():
    preset = webhook.WEBHOOK_PRESETS["sample_image"]

    assert preset["url"] == webhook.SAMPLE_IMAGE_WEBHOOK_URL
    assert preset["method"] == "GET"
    assert preset["json_path"] == ""


def test_webhook_request_uses_digest_auth(monkeypatch):
    captured = {}

    def fake_get(url, headers=None, timeout=None, auth=None):  # noqa: ARG001
        captured["auth"] = auth
        return _ImageResponse(_png_bytes())

    monkeypatch.setattr(webhook.requests, "get", fake_get)

    webhook.request_webhook_response(
        WebhookConfig(
            url="http://camera.local/cgi-bin/snapshot.cgi",
            auth_type="digest",
            auth_username="admin",
            auth_password="secret",
        )
    )

    assert isinstance(captured["auth"], requests.auth.HTTPDigestAuth)
    assert captured["auth"].username == "admin"
    assert captured["auth"].password == "secret"


def _preview_receipt(config: dict) -> Image.Image:
    import asyncio
    from app.config import ModuleInstance

    module = ModuleInstance(type="webhook", name="Front door", config=config)
    response = asyncio.run(main_module.preview_module(module))
    return Image.open(io.BytesIO(response.body)).convert("L")


def _black_dots(image: Image.Image) -> int:
    return image.histogram()[0]


def test_webhook_preview_waits_for_a_fetch_instead_of_showing_an_error(monkeypatch):
    printer = _RecordingPrinter()
    notices = []
    monkeypatch.setattr(webhook, "print_notice", lambda p, title, hint="", **kw: notices.append(title))  # noqa: ARG005

    import app.preview as preview

    with preview.preview_context():
        webhook.run_webhook(WebhookConfig(url="https://example.test/cam.png"), printer)

    assert notices == ["Nothing fetched yet."]
    assert printer.images == []


def test_try_it_answer_feeds_the_receipt_preview(monkeypatch):
    config = {"url": "https://example.test/cam.png"}
    before = _black_dots(_preview_receipt(config))

    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(_png_bytes(200, 120)),  # noqa: ARG005
    )
    assert main_module._preview_webhook_sync(config)["success"] is True

    # The saved answer prints a solid black picture: far more ink than the notice.
    assert _black_dots(_preview_receipt(config)) > before + 200 * 100

    # Another address doesn't borrow it.
    assert _black_dots(_preview_receipt({"url": "https://example.test/other.png"})) == before


def test_try_it_shows_a_colour_photo_in_black_and_white(monkeypatch):
    photo = Image.new("RGB", (40, 20), (200, 40, 40))
    buffer = io.BytesIO()
    photo.save(buffer, format="PNG")
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers=None, timeout=None, auth=None: _ImageResponse(buffer.getvalue()),  # noqa: ARG005
    )

    result = main_module._preview_webhook_sync({"url": "https://example.test/cam.png"})

    prefix = "data:image/png;base64,"
    with Image.open(io.BytesIO(base64.b64decode(result["preview_data_url"][len(prefix):]))) as shown:
        assert shown.mode == "1"


def test_webhook_prints_transparent_areas_as_white_paper():
    clear = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    prepared = webhook._prepare_image_for_print(clear)
    assert prepared.getextrema() == (255, 255)


def test_saved_replies_are_kept_apart_by_headers_and_sign_in():
    plain = WebhookConfig(url="https://example.test/me")
    keys = {
        webhook._reply_key(plain),
        webhook._reply_key(WebhookConfig(url="https://example.test/me", headers={"Authorization": "Bearer a"})),
        webhook._reply_key(WebhookConfig(url="https://example.test/me", headers={"Authorization": "Bearer b"})),
        webhook._reply_key(WebhookConfig(url="https://example.test/me", auth_type="basic", auth_username="x", auth_password="1")),
        webhook._reply_key(WebhookConfig(url="https://example.test/me", auth_type="basic", auth_username="x", auth_password="2")),
    }
    assert len(keys) == 5
    assert webhook._reply_key(plain) == webhook._reply_key(WebhookConfig(url="https://example.test/me"))


def test_try_it_counts_zero_and_false_as_values(monkeypatch):
    class _JsonResponse:
        status_code = 200
        headers = {"content-type": "application/json"}
        text = '{"count": 0, "open": false}'
        content = text.encode()

        def json(self):
            return {"count": 0, "open": False}

    monkeypatch.setattr(requests, "get", lambda *a, **k: _JsonResponse())  # noqa: ARG005
    for path, shown in (("count", "0"), ("open", "False")):
        result = main_module._preview_webhook_sync({"url": "https://example.test/x", "json_path": path})
        assert result["success"] is True
        assert result["content"] == shown


def test_header_names_differing_only_in_case_are_one_header():
    a = WebhookConfig(url="https://example.test/me", headers={"X-API-Key": "one"})
    b = WebhookConfig(url="https://example.test/me", headers={"x-api-key": "two"})
    same = WebhookConfig(url="https://example.test/me", headers={"x-api-key": "one"})
    assert webhook._reply_key(a) != webhook._reply_key(b)
    assert webhook._reply_key(a) == webhook._reply_key(same)


def test_old_saved_answers_expire(monkeypatch):
    import os
    import time
    from app import last_good

    action = WebhookConfig(url="https://example.test/old")
    key = webhook._reply_key(action)
    last_good.save(key, {"content_type": "text/plain", "content": base64.b64encode(b"hi").decode()})
    assert webhook._saved_reply(action) is not None

    old = time.time() - webhook.REPLY_MAX_AGE.total_seconds() - 60
    entry = last_good._path(key)
    data = json.loads(entry.read_text())
    data["saved_at"] = old
    entry.write_text(json.dumps(data))
    os.utime(entry, (old, old))
    assert webhook._saved_reply(action) is None

    # The next good fetch of any webhook clears it out.
    class _Text:
        status_code = 200
        headers = {"content-type": "text/plain"}
        text = "new"
        content = b"new"

    webhook.remember_reply(WebhookConfig(url="https://example.test/new"), _Text())
    assert not entry.exists()
